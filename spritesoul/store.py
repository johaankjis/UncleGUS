"""External memory stores: an in-memory FakeRedis and an Upstash REST client.

Both implement the same two-call interface consumed by ``Soul``::

    execute(cmd: list) -> Any
    pipeline(cmds: list[list]) -> list[Any]

with Redis command semantics for at least: GET SET INCR DEL HSET HSETNX HGET
HGETALL HMGET HKEYS HLEN HDEL LPUSH RPUSH LRANGE LTRIM SADD SISMEMBER.

Every failure mode -- network error, timeout, HTTP non-200, ``{"error": ...}``
-- raises :class:`SoulUnavailable`. Nothing here ever returns a half-success.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx


class SoulUnavailable(Exception):
    """The external memory store could not be reached or rejected a command."""


class _WrongType(Exception):
    """Internal: wrong value type for a command; surfaced as SoulUnavailable."""


def _int_arg(v, what: str) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        raise SoulUnavailable(f"{what} must be an integer") from None


class FakeRedis:
    """In-memory Redis-ish store for tests and offline demos.

    ``path=`` persists the whole keyspace to a JSON file after every applied
    command, so a brand-new ``FakeRedis(path=...)`` reconstructs the same
    memory -- a stand-in for "Redis outside the checkpoint". Keep the file
    OUTSIDE the Soul's ``local_dir`` or it would roll back with the machine.

    Failure injection (for crash-window tests):

    * ``fail_after=n`` -- the first ``n`` commands succeed, then every command
      raises ``SoulUnavailable``. ``n`` counts *commands*: every command inside
      a pipeline counts on its own, so a failure can strike between any two
      commands, with the earlier commands already applied (a realistic torn
      pipeline).
    * ``fail_when=fn`` -- raises as soon as ``fn(commands_applied_so_far)``
      is true.
    * ``clear_failures()`` removes the injection; the store works again.

    ``calls`` reports how many commands have been applied, so tests can aim
    the injection at an exact command index (``store.fail_after =
    store.calls + k``).
    """

    def __init__(self, path=None, *, fail_after=None, fail_when=None):
        self.path = Path(path) if path is not None else None
        self.fail_after = fail_after
        self.fail_when = fail_when
        self._data: dict = {}
        self._calls = 0
        if self.path is not None and self.path.exists():
            self._load()

    # -- store interface ----------------------------------------------------

    @property
    def calls(self) -> int:
        return self._calls

    def clear_failures(self) -> None:
        self.fail_after = None
        self.fail_when = None

    def execute(self, cmd):
        return self._run(list(cmd))

    def pipeline(self, cmds):
        out = []
        for cmd in cmds:
            out.append(self._run(list(cmd)))
        return out

    # -- internals -----------------------------------------------------------

    def _run(self, cmd):
        self._guard()
        try:
            result = self._apply(cmd)
        except _WrongType as e:
            raise SoulUnavailable(f"WRONGTYPE: {e}") from None
        self._calls += 1
        if self.path is not None:
            self._save()
        return result

    def _guard(self) -> None:
        if self.fail_after is not None and self._calls >= self.fail_after:
            raise SoulUnavailable(
                f"injected store failure: dead after {self.fail_after} commands"
            )
        if self.fail_when is not None and self.fail_when(self._calls):
            raise SoulUnavailable(
                f"injected store failure at command #{self._calls}"
            )

    def _apply(self, cmd):
        if not cmd or not isinstance(cmd[0], str):
            raise SoulUnavailable("invalid command")
        op = cmd[0].upper()
        a = cmd[1:]
        try:
            return self._dispatch(op, a)
        except IndexError:
            raise SoulUnavailable(f"wrong number of arguments for {op}") from None

    # -- command implementations ----------------------------------------------

    def _dispatch(self, op, a):
        if op == "GET":
            return self._as_str(self._key(a[0]))
        if op == "SET":
            self._data[self._key(a[0])] = self._s(a[1])
            return "OK"
        if op == "INCR":
            key = self._key(a[0])
            cur = self._as_str(key)
            if cur is None:
                cur = "0"
            n = _int_arg(cur, "INCR value")
            self._data[key] = str(n + 1)
            return n + 1
        if op == "DEL":
            n = 0
            for k in a:
                if self._data.pop(self._key(k), None) is not None:
                    n += 1
            return n
        if op == "HSET":
            key = self._key(a[0])
            if len(a) % 2 != 1:
                raise SoulUnavailable("HSET: wrong number of arguments")
            h = self._as_hash(key, create=True)
            new = 0
            for i in range(1, len(a), 2):
                f = str(a[i])
                if f not in h:
                    new += 1
                h[f] = self._s(a[i + 1])
            return new
        if op == "HSETNX":
            key = self._key(a[0])
            h = self._as_hash(key, create=True)
            f = str(a[1])
            if f in h:
                return 0
            h[f] = self._s(a[2])
            return 1
        if op == "HGET":
            h = self._as_hash(self._key(a[0]))
            return None if h is None else h.get(str(a[1]))
        if op == "HMGET":
            h = self._as_hash(self._key(a[0]))
            return [None if h is None else h.get(str(f)) for f in a[1:]]
        if op == "HKEYS":
            h = self._as_hash(self._key(a[0]))
            return [] if h is None else list(h.keys())
        if op == "HGETALL":
            # Upstash REST shape: a flat [f1, v1, f2, v2, ...] list,
            # empty for a missing key (what the path wire's HKEYS
            # emulation consumes).
            h = self._as_hash(self._key(a[0]))
            if h is None:
                return []
            flat = []
            for f, v in h.items():
                flat.append(f)
                flat.append(v)
            return flat
        if op == "HLEN":
            h = self._as_hash(self._key(a[0]))
            return 0 if h is None else len(h)
        if op == "HDEL":
            key = self._key(a[0])
            h = self._as_hash(key)
            if h is None:
                return 0
            n = 0
            for f in a[1:]:
                if h.pop(str(f), None) is not None:
                    n += 1
            if not h:
                self._data.pop(key, None)
            return n
        if op == "LPUSH":
            key = self._key(a[0])
            l = self._as_list(key, create=True)
            # Redis semantics: LPUSH k a b c prepends left-to-right,
            # yielding [c, b, a].
            for v in a[1:]:
                l.insert(0, self._s(v))
            return len(l)
        if op == "RPUSH":
            key = self._key(a[0])
            l = self._as_list(key, create=True)
            for v in a[1:]:
                l.append(self._s(v))
            return len(l)
        if op == "LRANGE":
            l = self._as_list(self._key(a[0]))
            if l is None:
                return []
            return self._slice(l, _int_arg(a[1], "start"), _int_arg(a[2], "stop"))
        if op == "LTRIM":
            key = self._key(a[0])
            l = self._as_list(key)
            if l is None:
                return "OK"
            l[:] = self._slice(l, _int_arg(a[1], "start"), _int_arg(a[2], "stop"))
            if not l:
                self._data.pop(key, None)
            return "OK"
        if op == "SADD":
            key = self._key(a[0])
            s = self._as_set(key, create=True)
            n = 0
            for m in a[1:]:
                m = self._s(m)
                if m not in s:
                    s.append(m)
                    n += 1
            return n
        if op == "SISMEMBER":
            s = self._as_set(self._key(a[0]))
            if s is None:
                return 0
            return 1 if self._s(a[1]) in s else 0
        raise SoulUnavailable(f"unknown command '{op}'")

    # -- value helpers --------------------------------------------------------

    @staticmethod
    def _key(k) -> str:
        if not isinstance(k, str):
            raise _WrongType("key must be a string")
        return k

    @staticmethod
    def _s(v) -> str:
        if isinstance(v, str):
            return v
        if isinstance(v, bool):
            return "1" if v else "0"
        if isinstance(v, (int, float)):
            return str(v)
        raise _WrongType(f"unsupported value type {type(v).__name__}")

    def _as_str(self, key):
        v = self._data.get(key)
        if v is None:
            return None
        if not isinstance(v, str):
            raise _WrongType("key holds a non-string value")
        return v

    def _as_hash(self, key, create=False):
        v = self._data.get(key)
        if v is None:
            if create:
                self._data[key] = {}
                return self._data[key]
            return None
        if not isinstance(v, dict):
            raise _WrongType("key holds a non-hash value")
        return v

    def _as_list(self, key, create=False):
        v = self._data.get(key)
        if v is None:
            if create:
                self._data[key] = []
                return self._data[key]
            return None
        if not isinstance(v, list):
            raise _WrongType("key holds a non-list value")
        return v

    def _as_set(self, key, create=False):
        # sets are stored as lists (dedup on SADD) so they persist to JSON
        return self._as_list(key, create=create)

    @staticmethod
    def _slice(l, start, stop):
        n = len(l)
        if start < 0:
            start = max(n + start, 0)
        if stop < 0:
            stop = n + stop
        if stop >= n:
            stop = n - 1
        if start > stop or start >= n:
            return []
        return l[start : stop + 1]

    # -- JSON persistence ------------------------------------------------------

    def _save(self) -> None:
        tmp = self.path.parent / (self.path.name + ".tmp")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"keys": self._data}, f, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def _load(self) -> None:
        try:
            obj = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError as e:
            raise ValueError(f"cannot read FakeRedis file {self.path}: {e}") from e
        except ValueError as e:
            raise ValueError(f"corrupt FakeRedis file {self.path}: {e}") from e
        keys = obj.get("keys") if isinstance(obj, dict) else None
        if not isinstance(keys, dict):
            raise ValueError(
                f"corrupt FakeRedis file {self.path}: expected {{'keys': {{...}}}}"
            )
        self._data = keys


def _hgetall_to_hkeys(result):
    """Field names from an HGETALL result: Upstash REST returns a flat
    ``[f1, v1, f2, v2, ...]`` list; a dict-shaped response is tolerated too."""
    if result is None:
        return []
    if isinstance(result, dict):
        return list(result.keys())
    if isinstance(result, list):
        return result[0::2]
    raise SoulUnavailable("unexpected HGETALL payload emulating HKEYS")


class UpstashRedis:
    """Upstash Redis REST client, meant to be pointed at a Sprites gateway URL.

    No Authorization header is ever sent -- the gateway identifies the
    calling Sprite and injects the real credentials. Two REST wires exist,
    selected by ``wire=`` (``"auto"`` by default):

    * ``"json"`` -- Upstash's classic JSON wire, spoken by Upstash itself:
      ``POST {base_url}/`` body ``["CMD", ...]`` -> ``{"result": ...}`` and
      ``POST {base_url}/pipeline`` body ``[[...], ...]`` ->
      ``[{"result": ...}, ...]``.
    * ``"path"`` -- the per-command path wire the **Fly Sprites Upstash
      connector** speaks. It rejects both JSON endpoints (HTTP 403
      ``endpoint is not supported by the Upstash Redis connector``) and
      only accepts ``POST {base_url}/{command}/{arg}/{arg}...`` with the
      command in lowercase, every argument except the last percent-encoded
      as a path segment, and (with 2+ arguments) the LAST argument sent
      as the raw request body (``Content-Type: text/plain; charset=utf-8``).
      Keys always stay in the path the connector routes on; big JSON
      values and free text never go in the URL. There is no batch
      endpoint: :meth:`pipeline` always sends one by one (the decided
      :attr:`pipeline_mode` is ``"off"``), and the connector's command
      allow-list is narrower -- HKEYS is rejected, so it is emulated via
      ``hgetall`` (see :data:`_PATH_TRANSLATIONS`).
    * ``"auto"`` -- deterministic, no network probe: ``"path"`` if the
      base URL's path contains ``/v1/gateway/`` (the Sprites gateway),
      else ``"json"``. The decided wire is exposed read-only as
      :attr:`wire_mode`; an explicit ``wire=`` always wins.

    On either wire a non-200 response includes the server's
    ``{"error": ...}`` text (when the body is JSON with an error field)
    in the :class:`SoulUnavailable` message.

    **Gateway note (json wire):** the Fly Sprites Upstash connector proxies
    *individual* commands; ``/pipeline`` may or may not be proxied by a given
    gateway. The ``pipeline=`` parameter decides how :meth:`pipeline` sends
    its batch (json wire only; the path wire has no batch endpoint):

    * ``"on"`` -- always ``POST {base_url}/pipeline`` (the classic wire).
    * ``"off"`` -- send each command one by one via :meth:`execute`
      (``POST {base_url}/``), in order. The first error raises
      :class:`SoulUnavailable` and the remaining commands are never sent.
      Upstash pipelines are *not* atomic, and nothing in spritesoul relies
      on pipeline atomicity, so this is semantically equivalent.
    * ``"auto"`` (default) -- probe once, on the first :meth:`pipeline`
      call, with a harmless read-only ``GET`` pipeline against
      ``/pipeline``:

      * a valid one-element ``{"result": ...}`` response decides ``"on"``;
      * HTTP 400/403/404/405 -- or a 200 payload that is not a valid
        pipeline response (e.g. not a list) -- means the gateway does not
        proxy ``/pipeline``, and decides ``"off"``;
      * a transport error, timeout, 5xx or unparseable JSON raises
        ``SoulUnavailable`` **without deciding** (the next call probes
        again): only the probe ever decides, and only from a definitive
        answer. A failing *real* pipeline is never replayed command by
        command -- earlier commands may already have applied.

    The decided mode is exposed read-only as :attr:`pipeline_mode`
    (``None`` until the probe runs in ``"auto"``). ``client`` can inject an
    ``httpx.Client`` (e.g. with ``MockTransport``) for offline tests. Errors:
    transport failure, non-200, malformed JSON, or any ``{"error": ...}`` in
    the response (including inside pipeline elements) raise
    ``SoulUnavailable``.
    """

    PIPELINE_MODES = ("auto", "on", "off")
    WIRE_MODES = ("auto", "json", "path")
    # Statuses that mean "the gateway does not proxy /pipeline" (not
    # "unreachable"): the connector page promises individual commands only.
    _PIPELINE_REJECTED = (400, 403, 404, 405)
    # GET: the most basic key/value read, explicitly within what Fly's Upstash
    # connector supports (key/value, hash, list, set commands).
    _PROBE_CMD = ("GET", "spritesoul:pipeline-probe")
    # Commands the Fly connector rejects on the path wire, emulated with an
    # allowed command plus a client-side result adapter: HKEYS -> HGETALL.
    _PATH_TRANSLATIONS = {"HKEYS": ("HGETALL", _hgetall_to_hkeys)}
    _BODY_CONTENT_TYPE = "text/plain; charset=utf-8"

    def __init__(self, base_url, timeout=5.0, client=None, pipeline="auto",
                 wire="auto"):
        if pipeline not in self.PIPELINE_MODES:
            raise ValueError(
                f"pipeline must be one of {self.PIPELINE_MODES}, not {pipeline!r}"
            )
        if wire not in self.WIRE_MODES:
            raise ValueError(
                f"wire must be one of {self.WIRE_MODES}, not {wire!r}"
            )
        self.base_url = str(base_url).rstrip("/")
        self._client = client if client is not None else httpx.Client(timeout=timeout)
        self._owns_client = client is None
        self._pipeline = pipeline
        if wire == "auto":
            # Deterministic, no network probe: Sprites gateway URLs carry
            # /v1/gateway/ in their path; direct Upstash REST URLs do not.
            wire = "path" if "/v1/gateway/" in urlparse(self.base_url).path \
                else "json"
        self._wire = wire
        # The decided pipeline mode: the explicit config for "on"/"off",
        # None until the probe decides for "auto" -- except on the path
        # wire, which has no batch endpoint at all: always one by one.
        if wire == "path":
            self._pipeline_mode = "off"
        else:
            self._pipeline_mode = None if pipeline == "auto" else pipeline
        self._probe_lock = threading.Lock()  # probe at most once across threads

    # -- store interface ------------------------------------------------------

    @property
    def pipeline_mode(self):
        """The pipeline mode in effect: "on" | "off", or None while the
        "auto" probe has not decided yet (diagnostics). Always "off" on the
        path wire."""
        return self._pipeline_mode

    @property
    def wire_mode(self):
        """The wire in effect: "json" | "path" ("auto" is resolved at
        construction; explicit values pass through)."""
        return self._wire

    def execute(self, cmd):
        if self._wire == "path":
            return self._execute_path(cmd)
        payload = self._post("/", list(cmd))
        return self._result(payload)

    def pipeline(self, cmds):
        body = [list(c) for c in cmds]
        if self._wire == "path":
            # No batch endpoint on the path wire: always one by one, same
            # semantics as pipeline="off" (first error raises, the rest
            # are never sent). Never probes, never touches /pipeline.
            return self._pipeline_singles(body)
        if self._pipeline == "auto" and self._pipeline_mode is None:
            with self._probe_lock:
                if self._pipeline_mode is None:  # another thread may have decided
                    self._probe_pipeline()  # may raise (undecided) or decide
        if self._pipeline_mode == "off":
            return self._pipeline_singles(body)
        return self._pipeline_via_endpoint(body)

    # -- internals --------------------------------------------------------------

    def _pipeline_via_endpoint(self, body):
        payload = self._post("/pipeline", body)
        if not isinstance(payload, list):
            raise SoulUnavailable("unexpected pipeline response: not a list")
        if len(payload) != len(body):
            raise SoulUnavailable("pipeline response length mismatch")
        return [self._result(el) for el in payload]

    def _pipeline_singles(self, body):
        """Send each command individually, in order. Semantically equivalent
        to /pipeline (Upstash pipelines are not atomic): the first error
        raises and the remaining commands are never sent."""
        return [self.execute(cmd) for cmd in body]

    def _execute_path(self, cmd):
        """One command over the Fly connector's path wire:
        ``POST {base}/{cmd.lower()}/{seg}/{seg}...``.

        Every argument except the last is a percent-encoded path segment
        (``quote(str(a), safe="")``); with 2+ arguments the LAST argument is
        the raw request body instead of a segment, so keys stay in the path
        (what the connector routes on) while big values stay out of the URL.
        With 0 or 1 arguments everything is in the path and no body is sent.
        """
        if not cmd or not isinstance(cmd[0], str):
            raise SoulUnavailable("invalid command")
        op = cmd[0].upper()
        args = [str(a) for a in cmd[1:]]
        adapt = None
        if op in self._PATH_TRANSLATIONS:
            # The Fly connector rejects this command; speak an allowed one.
            op, adapt = self._PATH_TRANSLATIONS[op]
        in_path = args[:-1] if len(args) >= 2 else args
        segments = []
        for a in in_path:
            if a == "":
                raise ValueError(
                    "empty-string argument cannot become a path segment"
                )
            segments.append(quote(a, safe=""))
        url = self.base_url + "/" + op.lower()
        for seg in segments:
            url += "/" + seg
        content = None
        headers = None
        if len(args) >= 2:
            content = args[-1].encode("utf-8")
            headers = {"Content-Type": self._BODY_CONTENT_TYPE}
        try:
            r = self._client.post(url, content=content, headers=headers)
        except httpx.HTTPError as e:
            raise SoulUnavailable(f"request to {url} failed: {e}") from e
        result = self._result(self._parse_response(r, url))
        return adapt(result) if adapt is not None else result

    def _probe_pipeline(self):
        """Decide pipeline support with ONE harmless read-only probe against
        ``/pipeline``. Never decides from anything that might equally mean
        "unreachable" (transport error, timeout, 5xx, bad JSON): those raise
        SoulUnavailable and leave the decision to the next call."""
        url = self.base_url + "/pipeline"
        try:
            r = self._client.post(url, json=[self._PROBE_CMD])
        except httpx.HTTPError as e:
            raise SoulUnavailable(
                f"pipeline probe to {url} failed: {e}"
            ) from e
        if r.status_code in self._PIPELINE_REJECTED:
            # The gateway rejects / does not route /pipeline: it speaks
            # individual commands only (Fly's Upstash connector page).
            self._pipeline_mode = "off"
            return
        if r.status_code != 200:
            # 5xx and anything else unexpected: unreachable-ish, no decision.
            raise SoulUnavailable(f"{url} returned HTTP {r.status_code}")
        try:
            payload = r.json()
        except ValueError as e:
            raise SoulUnavailable(f"{url} returned invalid JSON") from e
        if (isinstance(payload, list) and len(payload) == 1
                and isinstance(payload[0], dict) and "result" in payload[0]):
            self._pipeline_mode = "on"
            return
        # 200, but not a valid one-element pipeline response: the endpoint
        # is not speaking Upstash pipeline semantics -> single commands.
        self._pipeline_mode = "off"

    @staticmethod
    def _result(payload):
        if not isinstance(payload, dict):
            raise SoulUnavailable("unexpected response payload")
        if "error" in payload:
            raise SoulUnavailable(str(payload["error"]))
        if "result" not in payload:
            raise SoulUnavailable("response has neither result nor error")
        return payload["result"]

    def _post(self, suffix, body):
        url = self.base_url + suffix
        try:
            r = self._client.post(url, json=body)
        except httpx.HTTPError as e:
            raise SoulUnavailable(f"request to {url} failed: {e}") from e
        return self._parse_response(r, url)

    def _parse_response(self, r, url):
        """200 -> parsed JSON; anything else -> SoulUnavailable, including
        the server's ``{"error": ...}`` text when the body has one."""
        if r.status_code != 200:
            raise SoulUnavailable(self._http_error_message(r, url))
        try:
            return r.json()
        except ValueError as e:
            raise SoulUnavailable(f"{url} returned invalid JSON") from e

    @staticmethod
    def _http_error_message(r, url):
        # Short: URL + status + the server's own error text, never headers
        # or anything credential-like.
        msg = f"{url} returned HTTP {r.status_code}"
        try:
            body = r.json()
        except ValueError:
            return msg
        if isinstance(body, dict) and isinstance(body.get("error"), str):
            msg += f": {body['error'][:200]}"
        return msg

    # -- lifecycle ---------------------------------------------------------------

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "UpstashRedis":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
