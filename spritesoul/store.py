"""External memory stores: an in-memory FakeRedis and an Upstash REST client.

Both implement the same two-call interface consumed by ``Soul``::

    execute(cmd: list) -> Any
    pipeline(cmds: list[list]) -> list[Any]

with Redis command semantics for at least: GET SET (incl. the
``SET key value NX`` option) INCR DEL HSET HSETNX HGET HGETALL HMGET HKEYS
HLEN HDEL LPUSH RPUSH LRANGE LTRIM SADD SISMEMBER.

Every failure mode -- network error, timeout, HTTP non-200, ``{"error": ...}``
-- raises :class:`SoulUnavailable`. Nothing here ever returns a half-success.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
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
            # Only the two forms spritesoul speaks are supported: SET k v
            # and SET k v NX (the path wire's claim protocol). Anything
            # else with trailing options must raise -- never silently
            # fall back to a plain SET.
            key = self._key(a[0])
            if len(a) == 3:
                if str(a[2]).upper() != "NX":
                    raise SoulUnavailable(
                        f"SET: unsupported trailing option {a[2]!r}")
                # SET key value NX: write only if the key does not exist
                # (atomic; single Redis command). This is the claim
                # protocol's write-once decision, run through the
                # connector emulator in the path-wire tests. Upstash REST
                # answers "OK" when set, null when the key exists.
                if key in self._data:
                    return None
                self._data[key] = self._s(a[1])
                return "OK"
            if len(a) != 2:
                raise SoulUnavailable("SET: wrong number of arguments")
            self._data[key] = self._s(a[1])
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
        if len(result) % 2 != 0:
            # A flat HGETALL payload is [field, value, ...]: an odd-length
            # list is not a valid HGETALL answer and must not be silently
            # truncated into one.
            raise SoulUnavailable(
                f"odd-length HGETALL payload emulating HKEYS: {result!r}")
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
      Keys always stay in the path the connector routes on; **values never
      go in the URL** -- by construction, not convention: a path-safety
      guard (see :meth:`_path_send`) rejects any request whose command
      name or non-last argument falls outside ``[A-Za-z0-9_.:-]+`` before
      a single byte is sent, so free text and JSON values can only ever
      travel as byte-exact request *bodies*. (Verified live on the real
      gateway: it percent-decodes ``%2F`` back to ``/`` *before* splitting
      the path, so a value in a path segment that contains ``/`` shifts
      the argument list and fails with HTTP 400 ``ERR syntax error``.)
      There is no batch
      endpoint: :meth:`pipeline` always sends one by one (the decided
      :attr:`pipeline_mode` is ``"off"``), and the connector's command
      allow-list is narrower: **HKEYS is rejected**, so it is emulated via
      ``hgetall`` (see :data:`_PATH_TRANSLATIONS`), and **HSETNX is
      rejected** too, so it is emulated with an atomic *content-hash
      claim* protocol (see :meth:`_path_hsetnx`): the value is staged
      under ``{hash}:val:{field}:{sha256(v)}``, then ``SET
      {hash}:claim:{field} {sha256(v)} NX`` -- a command the connector
      runs atomically -- becomes the write-once decision, and a lost
      claim repairs the winner's field with the WINNER's own staged
      bytes. :meth:`_path_hdel` deletes the claim and staged-value keys
      after the ``hdel`` itself, so a pruned field can be written
      again like on real Redis.

      Invalid input on this wire -- a non-list command, an empty/blank
      command name, an argument that cannot become a path segment (empty
      or outside ``[A-Za-z0-9_.:-]``), or an empty LAST argument (a
      0-byte body is indistinguishable from no body) --
      raises :class:`SoulUnavailable` before any request is sent.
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
    # Path-safety guard: the command name and every argument that would
    # become a URL path segment (all args except the last, which travels
    # as the byte-exact request body) must match this. Nothing outside
    # [A-Za-z0-9_.:-] can ever reach a URL of this wire, so the gateway's
    # decode-%2F-then-split behavior can never shift an argument list.
    # (\Z, not $: a trailing newline must not slip past the guard.)
    _PATH_SEGMENT_RE = re.compile(r"[A-Za-z0-9_.:\-]+\Z")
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
        if self._wire == "path":
            # No batch endpoint on the path wire: always one by one, same
            # semantics as pipeline="off" (first error raises, the rest
            # are never sent). Never probes, never touches /pipeline.
            # Bad input raises SoulUnavailable -- never TypeError -- so a
            # soul turns it into DEGRADED instead of crashing, exactly
            # like every other store failure.
            try:
                body = [list(c) for c in cmds]
            except TypeError:
                raise SoulUnavailable(
                    "pipeline must be an iterable of iterables of arguments"
                ) from None
            return self._pipeline_singles(body)
        body = [list(c) for c in cmds]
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

    # -- path wire: command dispatch + the HSETNX/HDEL claim protocol --------

    @staticmethod
    def _content_digest(v: str) -> str:
        """sha256 hex digest of a field value: the claim coin of the
        HSETNX emulation (see :meth:`_path_hsetnx`)."""
        return hashlib.sha256(v.encode("utf-8")).hexdigest()

    @staticmethod
    def _claim_key(h, f):
        """The write-once claim key emulating HSETNX on the path wire:
        ``{hash}:claim:{field}`` (e.g. ``soul:gus:events:claim:4``).

        A plain STRING key outside the events hash -- it never shows up
        in the hash's HGETALL/HKEYS results. Its value is the sha256 hex
        digest (see :meth:`_content_digest`) of the exact field value the
        claim winner STAGED before claiming, so a crashed winner's write
        can be repaired from :meth:`_val_key` -- the winner's own
        immutable bytes, never a later loser's."""
        return f"{h}:claim:{f}"

    @staticmethod
    def _val_key(h, f, digest):
        """The staged-value key of the HSETNX claim protocol:
        ``{hash}:val:{field}:{digest}`` (e.g.
        ``soul:gus:events:val:4:e3b0c442...``). Holds the exact bytes the
        writer of ``digest`` intended for the field -- staged (sent as
        the request body, never in the URL) BEFORE the claim that names
        it, so a claim can never point at a value that was never
        staged."""
        return f"{h}:val:{f}:{digest}"

    @staticmethod
    def _valid_path_cmd(cmd):
        """Coerce ``cmd`` to a list and reject invalid input with
        SoulUnavailable (never ValueError/TypeError): a non-iterable
        command, an empty command, a non-string or blank command name."""
        try:
            cmd = list(cmd)
        except TypeError:
            raise SoulUnavailable(
                "command must be an iterable of arguments") from None
        if not cmd or not isinstance(cmd[0], str) or not cmd[0].strip():
            raise SoulUnavailable("invalid command")
        return cmd

    def _execute_path(self, cmd):
        """One command over the Fly connector's path wire. HSETNX and
        HDEL are spoken through the claim protocol (the connector
        rejects ``hsetnx``); every other command goes straight out as
        ``POST {base}/{cmd.lower()}/{seg}/{seg}...`` (see
        :meth:`_path_send`). The path-safety guard lives in
        :meth:`_path_send` -- the single chokepoint every path-wire
        request (protocol internals included) passes through -- so it
        applies to everything dispatched here too: an unsafe path
        segment is never sent, whatever the entry point."""
        cmd = self._valid_path_cmd(cmd)
        op = cmd[0].upper()
        if op == "HSETNX":
            if len(cmd) != 4:
                raise SoulUnavailable("HSETNX: wrong number of arguments")
            return self._path_hsetnx(*(str(a) for a in cmd[1:]))
        if op == "HDEL":
            if len(cmd) < 3:  # the hash plus at least one field
                raise SoulUnavailable("HDEL: wrong number of arguments")
            return self._path_hdel(str(cmd[1]), [str(a) for a in cmd[2:]])
        return self._path_send(cmd)

    def _path_hsetnx(self, h, f, v):
        """Emulate ``HSETNX h f v`` on the path wire with a content-hash
        claim protocol (the Fly Sprites Upstash connector rejects
        ``hsetnx``, and a raw value in a URL path segment is unsafe: the
        observed gateway decodes ``%2F`` back to ``/`` *before* splitting
        the path, so a value containing ``/`` would shift the argument
        list and fail with HTTP 400; long values would hit URL limits).

        With ``d = sha256(v)`` (see :meth:`_content_digest`),
        ``claim = {h}:claim:{f}`` (:meth:`_claim_key`) and
        ``val(x) = {h}:val:{f}:{x}`` (:meth:`_val_key`):

        1. **Stage**: ``SET val(d) v`` -- the value is the LAST argument,
           so it travels as the byte-exact request *body*, never in the
           URL. Idempotent: identical content hashes to the same key and
           re-stages identical bytes.
        2. **Claim**: ``SET claim d NX`` -- only the hex digest rides in
           the path; ``NX`` is the body, so the connector runs the
           write-once decision atomically.

           * ``"OK"``: we own the field. ``HSET h f v`` (value again in
             the body) -> return 1. A failure on that HSET raises
             :class:`SoulUnavailable` with the claim and the staged value
             still in place as the repair anchor -- exactly like a torn
             real HSETNX; the next attempt takes the lost-claim lane below
             and finishes the write.
           * ``null``: lost -- a winner exists (step 3).
           * anything else: :class:`SoulUnavailable` -- never a silently
             misread decision.
        3. **Lost**: ``w = GET claim``.

           * ``w is None`` -- the claim vanished between our two commands
             (e.g. a concurrent prune deleted it): retry the whole
             protocol ONCE (after a vanish a fresh claim may legitimately
             win -- the field was nobody's), then raise
             :class:`SoulUnavailable`. Never loops.
           * ``w == d`` -- our OWN earlier claim, a crashed winner
             retrying its own value: if ``HGET h f`` is None, ``HSET h f
             v`` finishes OUR write (identical bytes, so byte-identical
             to what the crashed attempt staged). Return 0. ``val(d)`` is
             NOT deleted: it is the winner's value key.
           * ``w != d`` -- a different writer won. ``winner = GET
             val(w)``; if the field is missing (the winner crashed between
             its claim and its HSET), repair with ``HSET h f winner`` --
             the WINNER's staged bytes, never ours, so concurrent repairs
             write identical bytes. ``winner is None`` should never happen
             in a well-formed store -- values are staged (step 1) *before*
             the claim that names them -- but a store wiped underneath the
             protocol leaves no honest repair, so it raises
             :class:`SoulUnavailable`. Then ``DEL val(d)`` -- our own
             unused staged value -- and return 0. A crash before that DEL
             leaves an *orphan* val key: a harmless, documented leak -- val
             keys are only ever read at the digest the protocol itself
             stages, never guessed, and a later stage of the same content
             reuses the same key with the same bytes.

        The observable semantics are real HSETNX's: the crashed winner
        retrying its own value gets 0 and finds its event byte-identical
        (the id comparison spritesoul's ``_mirror_event`` does holds); a
        different writer gets 0, reads the winner's event, and reports a
        fork. A field value different from its claim (only possible
        through writes outside this protocol) is never overwritten: a
        lost claim repairs with the winner's bytes or nothing, never ours.
        """
        if not h or not f or not v:
            # Before ANY write: an empty hash/field can never be a path
            # segment, an empty value would be a 0-byte body
            # (indistinguishable from no body).
            raise SoulUnavailable(
                "HSETNX: hash, field and value must be non-empty")
        if not (self._PATH_SEGMENT_RE.match(h)
                and self._PATH_SEGMENT_RE.match(f)):
            # Also before any write: h and f become path segments of the
            # protocol's own HSET/HGET requests, so they must be
            # path-safe (a SOUL_NAME with characters outside this set
            # lands here with a clear message).
            raise SoulUnavailable(
                f"HSETNX: hash {h!r} / field {f!r} cannot become path "
                f"segments (only [A-Za-z0-9_.:-] is path-safe); "
                f"refusing to send")
        claim = self._claim_key(h, f)
        d = self._content_digest(v)
        val_d = self._val_key(h, f, d)
        for attempt in (0, 1):
            # 1. stage the value (idempotent: same content -> same key,
            #    same bytes); the value never leaves the body.
            self._path_send(["SET", val_d, v])
            # 2. claim the field; only hex rides in the path, NX in the body
            won = self._path_send(["SET", claim, d, "NX"])
            if won == "OK":
                # We own the field. Make it visible; may raise (see
                # above) -- the claim and the staged value stay behind as
                # the repair anchor.
                self._path_send(["HSET", h, f, v])
                return 1
            if won is not None:
                raise SoulUnavailable(
                    f"unexpected SET NX result emulating HSETNX: {won!r}")
            w = self._path_send(["GET", claim])
            if w is None:
                if attempt == 0:
                    continue  # bounded: exactly one retry of the protocol
                raise SoulUnavailable(
                    f"claim key {claim} vanished during HSETNX emulation")
            if w == d:
                # Our own earlier claim: a crashed winner retrying. Finish
                # OUR write if the field never became visible; keep val(d):
                # it is the winner's (our) value key.
                if self._path_send(["HGET", h, f]) is None:
                    self._path_send(["HSET", h, f, v])
                return 0
            # A different writer won. Repair its torn write with ITS staged
            # bytes -- never ours -- then drop our own unused stage.
            winner = self._path_send(["GET", self._val_key(h, f, w)])
            if self._path_send(["HGET", h, f]) is None:
                if winner is None:
                    # Should not happen (values are staged before the claim
                    # that names them) -- but a store wiped underneath the
                    # protocol leaves no honest repair.
                    raise SoulUnavailable(
                        f"claim {claim} names value key "
                        f"{self._val_key(h, f, w)} but it holds nothing; "
                        f"cannot repair the winner's HSETNX")
                self._path_send(["HSET", h, f, winner])
            self._path_send(["DEL", val_d])
            return 0

    def _path_hdel(self, h, fields):
        """Emulate ``HDEL h f...`` on the path wire, keeping real-Redis
        semantics that a pruned field can be written again: the connector
        supports ``hdel`` itself, and the per-field protocol bookkeeping
        keys are cleaned up right AFTER it, one field at a time (never a
        multi-key DEL): ``GET {claim}``, ``DEL {claim}`` and -- when the
        claim held a digest -- ``DEL {val(digest)}``.

        Order rationale: HDEL first, so a crash before any cleanup only
        leaves bookkeeping keys behind. Then, per field, the claim is
        deleted BEFORE its staged value: a crash after the ``DEL
        {claim}`` but before the ``DEL {val}`` leaves only an orphan val
        key, which is harmless (see :meth:`_path_hsetnx`). A crash between
        the HDEL and the cleanup leaves claims behind -- the conservative
        side: spritesoul never HSETNXes below the store's held window, so
        a stale claim is only ever observed on a field nothing legitimately
        re-writes, and a lost claim there merely repairs the old winner's
        value back in. A failure on the cleanup raises
        :class:`SoulUnavailable` -- the HDEL already applied, so a retried
        HDEL is a no-op returning 0 and the cleanup runs again.
        Returns the HDEL result.
        """
        result = self._path_send(["HDEL", h, *fields])
        for f in fields:
            w = self._path_send(["GET", self._claim_key(h, f)])
            self._path_send(["DEL", self._claim_key(h, f)])
            if w:
                self._path_send(["DEL", self._val_key(h, f, w)])
        return result

    def _path_send(self, cmd):
        """One plain command over the connector's path wire (no protocol
        emulation): ``POST {base}/{cmd.lower()}/{seg}/{seg}...``.

        Every argument except the last is a percent-encoded path segment
        (``quote(str(a), safe="")``); with 2+ arguments the LAST argument is
        the raw request body instead of a segment, so keys stay in the path
        (what the connector routes on) while values -- arbitrary free text,
        JSON, anything with ``/``, spaces or unicode -- stay out of the URL
        entirely and travel as byte-exact bodies.
        With 0 or 1 arguments everything is in the path and no body is sent.

        **Path-safety guard** (also covering :meth:`_execute_path` and the
        HSETNX/HDEL protocol internals, which all send through here): the
        command name and EVERY argument that would become a path segment
        (all arguments except the last, when there is a body; all of them
        when there is not) must match ``^[A-Za-z0-9_.:-]+$``. Anything else
        raises :class:`SoulUnavailable`, naming the command, BEFORE any
        request is sent -- so "arbitrary content in the URL" is impossible
        by construction, and the gateway's decode-``%2F``-then-split
        behavior can never shift an argument list. The (empty string is
        subsumed: the pattern needs at least one character.)

        Also rejected before any request is sent: an empty LAST argument
        (its 0-byte body would be indistinguishable from no body) and a
        URL httpx refuses to build (:class:`httpx.InvalidURL`).
        """
        cmd = self._valid_path_cmd(cmd)
        name = cmd[0].upper()  # the command the error messages name
        op = name
        args = [str(a) for a in cmd[1:]]
        adapt = None
        if op in self._PATH_TRANSLATIONS:
            # The Fly connector rejects this command; speak an allowed one.
            op, adapt = self._PATH_TRANSLATIONS[op]
        if not self._PATH_SEGMENT_RE.match(op):
            raise SoulUnavailable(
                f"{name}: command name {op!r} cannot become a path segment")
        in_path = args[:-1] if len(args) >= 2 else args
        segments = []
        for a in in_path:
            if not self._PATH_SEGMENT_RE.match(a):
                raise SoulUnavailable(
                    f"{name}: argument {a!r} cannot become a path segment "
                    f"(only [A-Za-z0-9_.:-] is path-safe); refusing to send")
            segments.append(quote(a, safe=""))
        if len(args) >= 2 and args[-1] == "":
            raise SoulUnavailable(
                "empty-string last argument would be a 0-byte body, "
                "indistinguishable from no body")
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
        except (httpx.InvalidURL, httpx.HTTPError) as e:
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
