"""UpstashRedis on the PATH wire: the Fly Sprites Upstash connector rejects
the classic JSON endpoints (POST {base}/ and {base}/pipeline, HTTP 403
"endpoint is not supported by the Upstash Redis connector") and only accepts
per-command paths: POST {base}/{cmd.lower()}/{arg}/{arg}... with the last
argument (2+ args) as the raw request body.

It also rejects HKEYS (emulated via hgetall) and HSETNX (emulated with the
atomic claim-key protocol tested here).

All offline, httpx.MockTransport, no network.
"""

import json
import shutil
import threading
from urllib.parse import quote

import httpx
import pytest

from spritesoul import FakeRedis, Soul, SoulUnavailable, UpstashRedis

from helpers import SteadyClock, assert_recovered, scenario_rollback

GATEWAY = "https://api.sprites.dev/v1/gateway/upstash/conn123"
GW_PATH = "/v1/gateway/upstash/conn123"
DIRECT = "https://cache-1.example.upstash.io"
REJECT_MSG = "endpoint is not supported by the Upstash Redis connector"
CT = "text/plain; charset=utf-8"
EVENTS = "soul:gus:events"
EVENTS_Q = "soul%3Agus%3Aevents"


def make_store(handler, pipeline="auto", wire="path"):
    return UpstashRedis(GATEWAY, client=httpx.Client(
        transport=httpx.MockTransport(handler)), pipeline=pipeline, wire=wire)


# -- exact request format for every command spritesoul uses --------------------
#
# (command, expected URL suffix, expected raw body bytes or None)

COMMAND_CASES = [
    (("GET", "soul:gus:seq"), "/get/soul%3Agus%3Aseq", None),
    (("SET", "soul:gus:seq", "7"), "/set/soul%3Agus%3Aseq", b"7"),
    (("DEL", "stale-a", "stale-b"), "/del/stale-a", b"stale-b"),
    (("INCR", "soul:gus:seq"), "/incr/soul%3Agus%3Aseq", None),
    (("HSET", EVENTS, "seq", "42"), "/hset/" + EVENTS_Q + "/seq", b"42"),
    # HSETNX is NOT one request on the path wire: the connector rejects it,
    # so it is emulated with the claim-key protocol (see the tests below).
    (("HGET", EVENTS, "4"), "/hget/" + EVENTS_Q, b"4"),
    (("HMGET", EVENTS, "1", "2", "3"), "/hmget/" + EVENTS_Q + "/1/2", b"3"),
    # HKEYS is rejected by the connector: translated to hgetall (see below)
    (("HKEYS", EVENTS), "/hgetall/" + EVENTS_Q, None),
    (("HLEN", EVENTS), "/hlen/" + EVENTS_Q, None),
    # HDEL is NOT one request on the path wire either: it deletes the
    # pruned fields' claim keys after the hdel (see the protocol tests)
    (("LPUSH", "soul:gus:lessons", "a", "b"), "/lpush/soul%3Agus%3Alessons/a", b"b"),
    (("RPUSH", "soul:gus:restores", "[1]"), "/rpush/soul%3Agus%3Arestores", b"[1]"),
    (("LRANGE", "soul:gus:restores", "0", "-1"),
     "/lrange/soul%3Agus%3Arestores/0", b"-1"),
    (("LTRIM", "soul:gus:lessons", "0", "9"),
     "/ltrim/soul%3Agus%3Alessons/0", b"9"),
    (("SADD", "soul:gus:restore_ids", "R1"), "/sadd/soul%3Agus%3Arestore_ids", b"R1"),
    (("SISMEMBER", "soul:gus:restore_ids", "R1"),
     "/sismember/soul%3Agus%3Arestore_ids", b"R1"),
    (("PING",), "/ping", None),  # 0 args: everything (nothing) in the path
]


@pytest.mark.parametrize("cmd,suffix,body", COMMAND_CASES)
def test_exact_request_format_per_command(cmd, suffix, body):
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["body"] = request.content
        seen["content_type"] = request.headers.get("content-type")
        # a flat EVEN-length list: valid for every command here, including
        # the HKEYS -> hgetall translation (the value is not under test)
        return httpx.Response(200, json={"result": ["OK", "OK"]})

    store = make_store(handler)
    store.execute(list(cmd))
    assert seen["method"] == "POST"
    assert seen["url"] == GATEWAY + suffix
    assert seen["body"] == (body if body is not None else b"")
    if body is None:  # 0/1 args: no body is sent at all
        assert seen["content_type"] is None
    else:  # 2+ args: the LAST argument is the raw body
        assert seen["body"] == body
        assert seen["content_type"] == CT


def test_percent_encoding_of_awkward_segments():
    """Space, '/', '%' and unicode in a path segment are percent-encoded;
    the (last) body argument is sent as raw UTF-8, never encoded."""
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = request.content
        return httpx.Response(200, json={"result": 1})

    store = make_store(handler)
    store.execute(["HSET", EVENTS, "field with space/and%ünï", "héllo wörld"])
    assert seen["url"] == GATEWAY + "/hset/" + EVENTS_Q \
        + "/field%20with%20space%2Fand%25%C3%BCn%C3%AF"
    assert seen["body"] == "héllo wörld".encode("utf-8")


def test_empty_arguments_raise_soul_unavailable():
    """A 0-byte body is indistinguishable from no body, so an empty LAST
    argument is rejected too (it would be the body); empty path segments
    always were. Everything raises SoulUnavailable, never ValueError --
    the soul turns SoulUnavailable into DEGRADED, a ValueError would
    escape reconcile()'s never-raise contract."""
    def ok(request):
        return httpx.Response(200, json={"result": "OK"})

    store = make_store(ok)
    with pytest.raises(SoulUnavailable):  # sole argument would be a segment
        store.execute(["GET", ""])
    with pytest.raises(SoulUnavailable):  # a middle argument would be a segment
        store.execute(["HSET", "h", "", "v"])
    with pytest.raises(SoulUnavailable):  # empty LAST argument = 0-byte body
        store.execute(["SET", "k", ""])
    with pytest.raises(SoulUnavailable):  # empty/blank command name
        store.execute(["", "k"])
    with pytest.raises(SoulUnavailable):  # blank command name
        store.execute(["   ", "k"])
    with pytest.raises(SoulUnavailable):  # non-iterable command
        store.execute(None)
    with pytest.raises(SoulUnavailable):  # non-string command name
        store.execute([1, 2])
    # the HSETNX/HDEL protocol methods validate their arity the same way
    with pytest.raises(SoulUnavailable):
        store.execute(["HSETNX", EVENTS, "4"])
    with pytest.raises(SoulUnavailable):
        store.execute(["HDEL", EVENTS])


# -- HSETNX on the path wire: the atomic claim-key protocol ----------------------
#
# The connector rejects hsetnx (HTTP 403, verified on the real connector),
# so the path wire emulates it:
#     SET {h}:claim:{f} v NX   <- the atomic write-once decision
#     won   -> HSET h f v, return 1
#     lost  -> GET claim, HGET h f; missing -> HSET h f {claimed} (repair
#              with the WINNER's value), return 0

V4 = '{"id":"%s","seq":4}' % ("a" * 32)
V5 = '{"id":"%s","seq":5}' % ("b" * 32)
WINNER = '{"id":"%s","seq":4}' % ("w" * 32)
LOSER = '{"id":"%s","seq":4}' % ("l" * 32)
CLAIM4 = EVENTS + ":claim:4"
CLAIM4_Q = quote(CLAIM4, safe="")


class ScriptedHandler:
    """MockTransport handler that records every (url, body) and replays
    canned results in order."""

    def __init__(self, results):
        self.seen = []
        self.results = list(results)

    def __call__(self, request):
        self.seen.append((str(request.url), request.content))
        return httpx.Response(200, json={"result": self.results.pop(0)})


def test_hsetnx_claim_win_exact_request_sequence():
    """Fresh field: SET NX (value as a path segment, body "NX") wins,
    then exactly one HSET; 1."""
    t = ScriptedHandler(["OK", 1])  # SET NX -> "OK", HSET -> 1 new field
    store = make_store(t)
    assert store.execute(["HSETNX", EVENTS, "4", V4]) == 1
    assert t.seen == [
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + quote(V4, safe=""), b"NX"),
        (GATEWAY + "/hset/" + EVENTS_Q + "/4", V4.encode()),
    ]


def test_hsetnx_claim_lost_field_present_no_hset():
    """Claimed and visible: SET NX, GET claim, HGET -- and NO HSET; 0."""
    t = ScriptedHandler([None, WINNER, WINNER])
    store = make_store(t)
    assert store.execute(["HSETNX", EVENTS, "4", LOSER]) == 0
    assert t.seen == [
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + quote(LOSER, safe=""), b"NX"),
        (GATEWAY + "/get/" + CLAIM4_Q, b""),
        (GATEWAY + "/hget/" + EVENTS_Q, b"4"),
    ]  # the loser's value never leaves the client except in that SET NX


def test_hsetnx_claim_lost_field_missing_repairs_winners_value():
    """The winner crashed between claim and HSET: the repair HSETs the
    WINNER's claimed value, never the caller's; 0."""
    t = ScriptedHandler([None, WINNER, None, 1])
    store = make_store(t)
    assert store.execute(["HSETNX", EVENTS, "4", LOSER]) == 0
    assert t.seen == [
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + quote(LOSER, safe=""), b"NX"),
        (GATEWAY + "/get/" + CLAIM4_Q, b""),
        (GATEWAY + "/hget/" + EVENTS_Q, b"4"),
        # the repair: the WINNER's value in the body, not LOSER
        (GATEWAY + "/hset/" + EVENTS_Q + "/4", WINNER.encode()),
    ]


def test_hsetnx_claim_vanished_retries_once_then_raises():
    """A claim key that existed for SET NX but not for GET: the whole
    protocol runs ONCE more (a fresh claim may legitimately win), then
    SoulUnavailable -- never an endless loop."""
    t = ScriptedHandler([None, None, None, None])
    store = make_store(t)
    with pytest.raises(SoulUnavailable, match="vanished"):
        store.execute(["HSETNX", EVENTS, "4", V4])
    assert len(t.seen) == 4  # two full attempts: SET NX, GET each


def test_hsetnx_claim_vanished_retry_wins_the_field():
    """The vanish-retry can legitimately win: the second attempt's SET NX
    claims, its HSET lands, return 1."""
    t = ScriptedHandler([None, None, "OK", 1])
    store = make_store(t)
    assert store.execute(["HSETNX", EVENTS, "4", V4]) == 1
    assert t.seen == [
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + quote(V4, safe=""), b"NX"),
        (GATEWAY + "/get/" + CLAIM4_Q, b""),
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + quote(V4, safe=""), b"NX"),
        (GATEWAY + "/hset/" + EVENTS_Q + "/4", V4.encode()),
    ]


def test_hdel_deletes_claim_keys_after_hdel():
    """HDEL goes out as itself; then ONE DEL carries every claim key
    (last-arg-in-body respected); the HDEL result is returned."""
    t = ScriptedHandler([2, 2])
    store = make_store(t)
    assert store.execute(["HDEL", EVENTS, "4", "5"]) == 2
    claim5 = quote(EVENTS + ":claim:5", safe="")
    assert t.seen == [
        (GATEWAY + "/hdel/" + EVENTS_Q + "/4", b"5"),
        (GATEWAY + "/del/" + CLAIM4_Q, (EVENTS + ":claim:5").encode()),
        # ^ 2+ args: the LAST claim key rides in the body
    ]
    assert claim5  # spelled the same way the store does


def test_json_wire_hsetnx_is_byte_identical_real_hsetnx():
    """wire="json" never emulates anything: one POST to / with the real
    HSETNX command as the JSON body."""
    t = ScriptedHandler([1])
    store = UpstashRedis(GATEWAY, wire="json", client=httpx.Client(
        transport=httpx.MockTransport(t)))
    assert store.execute(["HSETNX", EVENTS, "4", V4]) == 1
    assert t.seen == [(GATEWAY + "/",
                        json.dumps(["HSETNX", EVENTS, "4", V4],
                                    separators=(",", ":")).encode())]


def test_fakeredis_hsetnx_still_real():
    """FakeRedis keeps its own real (in-process) HSETNX -- no claims."""
    s = FakeRedis()
    assert s.execute(["HSETNX", "h", "f", "a"]) == 1
    assert s.execute(["HSETNX", "h", "f", "b"]) == 0
    assert s.execute(["HGET", "h", "f"]) == "a"
    assert sorted(s._data) == ["h"]  # no claim keys in the fake keyspace


# -- HKEYS -> hgetall translation (the Fly connector rejects HKEYS) ------------


def hkeys_handler(result):
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["body"] = request.content
        seen["content_type"] = request.headers.get("content-type")
        return httpx.Response(200, json={"result": result})

    return seen, handler


def test_hkeys_translated_to_hgetall_flat_list():
    seen, handler = hkeys_handler(["4", '{"id":"a"}', "5", '{"id":"b"}'])
    store = make_store(handler)
    assert store.execute(["HKEYS", EVENTS]) == ["4", "5"]  # even indices
    assert seen["method"] == "POST"
    assert seen["url"] == GATEWAY + "/hgetall/" + EVENTS_Q
    assert seen["body"] == b""  # 1 arg: no body
    assert seen["content_type"] is None


def test_hkeys_translation_tolerates_dict_response():
    seen, handler = hkeys_handler({"4": '{"id":"a"}', "5": '{"id":"b"}'})
    store = make_store(handler)
    assert store.execute(["HKEYS", EVENTS]) == ["4", "5"]


def test_hkeys_translation_empty_and_missing():
    store = make_store(hkeys_handler([])[1])
    assert store.execute(["HKEYS", EVENTS]) == []
    store = make_store(hkeys_handler(None)[1])
    assert store.execute(["HKEYS", EVENTS]) == []


def test_hkeys_translation_odd_length_payload_raises():
    """A flat HGETALL payload is [field, value, ...]: an odd-length list
    is not a valid answer and must raise, not be silently truncated."""
    store = make_store(hkeys_handler(["4", '{"id":"a"}', "5"])[1])
    with pytest.raises(SoulUnavailable, match="odd-length"):
        store.execute(["HKEYS", EVENTS])


def test_claims_never_leak_into_events_hgetall_or_hkeys():
    """Claim keys are plain STRING keys outside the events hash: they
    never appear in the hash's HGETALL/HKEYS/HLEN results (the walk and
    the write-once guarantees in soul.py read those)."""
    store = PathEmulatorStore()
    assert store.execute(["HSETNX", EVENTS, "4", V4]) == 1
    assert store.execute(["HSETNX", EVENTS, "5", V5]) == 1
    flat = store.execute(["HGETALL", EVENTS])  # raw, untranslated
    assert sorted(flat[0::2]) == ["4", "5"]
    assert store.execute(["HKEYS", EVENTS]) and \
        sorted(store.execute(["HKEYS", EVENTS])) == ["4", "5"]
    assert store.execute(["HLEN", EVENTS]) == 2
    # the claims exist, as separate keys, holding the exact field values
    assert store.execute(["GET", CLAIM4]) == V4
    assert store.execute(["GET", EVENTS + ":claim:5"]) == V5
    # and a pruned field can be written again once HDEL cleared its claim
    assert store.execute(["HDEL", EVENTS, "4"]) == 1
    assert store.execute(["GET", CLAIM4]) is None
    assert store.execute(["HSETNX", EVENTS, "4", "again"]) == 1
    assert store.execute(["HGET", EVENTS, "4"]) == "again"
    assert store.rejected == []


# -- wire selection: auto detection and explicit overrides ----------------------


def test_auto_detects_path_for_gateway_url_and_json_for_direct():
    for url, decided in ((GATEWAY, "path"), (DIRECT, "json"),
                         ("https://api.sprites.dev/v1/gateway/upstash/x/", "path")):
        store = UpstashRedis(url)
        assert store.wire_mode == decided
        store.close()


def test_explicit_wire_overrides_auto_detection():
    assert UpstashRedis(GATEWAY, wire="json").wire_mode == "json"
    assert UpstashRedis(DIRECT, wire="path").wire_mode == "path"


def test_invalid_wire_rejected():
    with pytest.raises(ValueError):
        UpstashRedis(GATEWAY, wire="tcp")


def test_path_wire_forces_pipeline_mode_off():
    for pipeline in ("auto", "on", "off"):
        store = UpstashRedis(GATEWAY, pipeline=pipeline, wire="path")
        assert store.pipeline_mode == "off"  # no batch endpoint exists
        store.close()


def test_json_wire_still_uses_json_endpoints():
    """Explicit wire='json' on a gateway URL keeps EXACTLY the classic
    behavior (root POST), independent of the auto detection."""
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = __import__("json").loads(request.content)
        return httpx.Response(200, json={"result": "OK"})

    store = UpstashRedis(GATEWAY, wire="json", client=httpx.Client(
        transport=httpx.MockTransport(handler)))
    assert store.execute(["GET", "x"]) == "OK"
    assert seen["url"] == GATEWAY + "/"
    assert seen["body"] == ["GET", "x"]


# -- path-wire pipelines: one by one, never /pipeline ---------------------------


def test_path_pipeline_sends_one_by_one_and_never_touches_pipeline():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"result": "OK"})

    store = make_store(handler, pipeline="auto")
    assert store.pipeline_mode == "off"
    out = store.pipeline([["HLEN", "h"], ["GET", "a"], ["SET", "a", "1"]])
    assert out == ["OK", "OK", "OK"]
    assert seen == [GATEWAY + "/hlen/h", GATEWAY + "/get/a",
                    GATEWAY + "/set/a"]
    assert all("/pipeline" not in u for u in seen)


def test_path_pipeline_ignores_pipeline_on_mode():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"result": 1})

    store = make_store(handler, pipeline="on")  # path wire wins
    assert store.pipeline([["GET", "a"], ["GET", "b"]]) == [1, 1]
    assert store.pipeline_mode == "off"
    assert seen == [GATEWAY + "/get/a", GATEWAY + "/get/b"]


def test_path_pipeline_stops_at_first_error():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if len(seen) == 2:
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json={"result": "OK"})

    store = make_store(handler)
    with pytest.raises(SoulUnavailable):
        store.pipeline([["SET", "a", "1"], ["GET", "a"], ["SET", "b", "2"]])
    assert seen == [GATEWAY + "/set/a", GATEWAY + "/get/a"]  # third never sent


# -- error mapping --------------------------------------------------------------


def test_403_error_text_propagates_into_soul_unavailable():
    store = make_store(lambda req: httpx.Response(403, json={"error": REJECT_MSG}))
    with pytest.raises(SoulUnavailable) as ei:
        store.execute(["HSETNX", EVENTS, "4", "{}"])
    assert "403" in str(ei.value)
    assert REJECT_MSG in str(ei.value)


def test_non_json_error_body_keeps_plain_message():
    store = make_store(lambda req: httpx.Response(500, text="boom"))
    with pytest.raises(SoulUnavailable) as ei:
        store.execute(["GET", "x"])
    assert "HTTP 500" in str(ei.value)
    assert "boom" not in str(ei.value)  # not JSON with {"error": ...}


def test_200_error_payload_still_raises():
    store = make_store(lambda req: httpx.Response(200, json={"error": "WRONGTYPE"}))
    with pytest.raises(SoulUnavailable, match="WRONGTYPE"):
        store.execute(["GET", "x"])


# -- FakeRedis HGETALL (the shape the path wire's HKEYS emulation consumes) ----


def test_fakeredis_hgetall_flat_shape():
    s = FakeRedis()
    assert s.execute(["HGETALL", "missing"]) == []  # Upstash: empty list
    s.execute(["HSET", "h", "a", "1", "b", "2"])
    assert s.execute(["HGETALL", "h"]) == ["a", "1", "b", "2"]
    s.execute(["SET", "h", "str"])  # WRONGTYPE, like the other hash commands
    with pytest.raises(SoulUnavailable):
        s.execute(["HGETALL", "h"])


# -- a connector EMULATOR: the observed rules, end to end ----------------------
#
# Enforces: root "/" and "/pipeline" -> 403; the command segment must be
# LOWERCASE and within the allow-list (HSETNX is NOT in it -- the real
# connector rejects it, so only the emulated claim protocol may pass here);
# a POST body is appended as the LAST argument; path segments are
# percent-DECODED exactly once (parsed from request.url.raw_path, the still-
# encoded bytes -- request.url.path is already decoded). Backed by FakeRedis,
# so a full spritesoul lifecycle can run through UpstashRedis(wire="path").
# A lock serializes command application (real Redis single-command
# atomicity), shared per backing fake across emulator instances.

ALLOWED = {
    # read-only probes observed on the real connector
    "get", "exists", "lrange", "hget", "hmget", "hlen", "hgetall", "hexists",
    "sismember", "smembers", "scard", "llen", "lindex", "mget", "ttl",
    "zrange", "ping",
    # assumed writes (Fly docs: "individual key/value, hash, list, set and
    # sorted-set commands"; no pipelines, scripts, transactions, admin).
    # Verified ALLOWED on the real connector: set, get, incr, hset, hget,
    # hmget, hgetall, hlen, hdel, del, exists, lpush, rpush, ltrim, lrange,
    # sadd, sismember.  VERIFIED REJECTED (2026-11-28): hsetnx.
    # "set ... NX" in the BODY works atomically -- the claim protocol's
    # foundation (verified: first SET NX -> "OK", second -> null).
    "set", "del", "incr", "hset", "hdel", "lpush", "rpush",
    "ltrim", "sadd",
}


def make_connector_emulator(fake, rejected, urls=None):
    """MockTransport handler emulating the Fly Sprites Upstash connector."""
    from urllib.parse import unquote

    lock = getattr(fake, "_emulator_lock", None)
    if lock is None:
        lock = fake._emulator_lock = threading.Lock()

    def handler(request):
        if urls is not None:
            urls.append(str(request.url))
        assert request.method == "POST"
        # raw_path: the still-percent-encoded bytes (path would already
        # be decoded; unquoting it again would decode "%" twice).
        raw = request.url.raw_path
        path = raw.split(b"?", 1)[0].decode("utf-8", "replace")
        if path in (GW_PATH, GW_PATH + "/", GW_PATH + "/pipeline"):
            rejected.append(("endpoint", path))
            return httpx.Response(403, json={"error": REJECT_MSG})
        parts = [unquote(p) for p in path[len(GW_PATH) + 1:].split("/")]
        cmd, args = parts[0], parts[1:]
        if cmd != cmd.lower() or cmd not in ALLOWED:
            rejected.append(("command", path))
            return httpx.Response(403, json={"error": REJECT_MSG})
        if request.content:
            args.append(request.content.decode("utf-8"))
        with lock:  # single-command atomicity, like real Redis
            try:
                result = fake.execute([cmd.upper(), *args])
            except SoulUnavailable as e:
                return httpx.Response(200, json={"error": str(e)})
        return httpx.Response(200, json={"result": result})

    return handler


class PathEmulatorStore(UpstashRedis):
    """UpstashRedis(wire="path") over the connector emulator, sharing the
    backing FakeRedis with other instances that pass the same fake.

    Exposes the backing store's fault injection (``fail_after``,
    ``fail_when``, ``calls``, ``clear_failures``) so existing soul tests
    can be parametrized over the path wire unchanged: an injected
    backing-store failure surfaces to the client as a 200
    ``{"error": ...}`` body -> SoulUnavailable, exactly like a real
    connector-side Redis error. ``rejected`` lists every request the
    connector refused (403), ``urls`` every request it saw.
    """

    def __init__(self, fake=None, *, rejected=None, urls=None):
        self.fake = fake if fake is not None else FakeRedis()
        self.rejected = rejected if rejected is not None else []
        self.urls = urls if urls is not None else []
        handler = make_connector_emulator(self.fake, self.rejected, self.urls)
        super().__init__(GATEWAY, client=httpx.Client(
            transport=httpx.MockTransport(handler)), wire="path")

    @property
    def calls(self):
        return self.fake.calls

    @property
    def fail_after(self):
        return self.fake.fail_after

    @fail_after.setter
    def fail_after(self, value):
        self.fake.fail_after = value

    @property
    def fail_when(self):
        return self.fake.fail_when

    @fail_when.setter
    def fail_when(self, value):
        self.fake.fail_when = value

    def clear_failures(self):
        self.fake.clear_failures()


def test_emulator_rejects_json_wire_and_uppercase():
    """Sanity: the emulator enforces the connector's observed rules, so the
    end-to-end test below proves the path wire really stays within them."""
    import json as _json

    fake = FakeRedis()
    rejected = []
    client = httpx.Client(transport=httpx.MockTransport(
        make_connector_emulator(fake, rejected)))

    # the classic JSON root endpoint -> 403
    json_store = UpstashRedis(GATEWAY, wire="json", client=client)
    with pytest.raises(SoulUnavailable, match=REJECT_MSG):
        json_store.execute(["GET", "x"])
    # an uppercase command segment -> 403
    r = client.post(GATEWAY + "/GET/x")
    assert r.status_code == 403 and _json.loads(r.text)["error"] == REJECT_MSG
    # hsetnx is REJECTED like on the real connector (2026-11-28): only the
    # emulated claim protocol may pass through this emulator
    r = client.post(GATEWAY + "/hsetnx/h/f/v")
    assert r.status_code == 403 and _json.loads(r.text)["error"] == REJECT_MSG
    # the path wire against the same emulator just works
    path_store = UpstashRedis(GATEWAY, wire="path", client=client)
    assert path_store.execute(["SET", "k", "v"]) == "OK"
    assert path_store.execute(["GET", "k"]) == "v"
    assert rejected == [("endpoint", GW_PATH + "/"),
                       ("command", GW_PATH + "/GET/x"),
                       ("command", GW_PATH + "/hsetnx/h/f/v")]


def test_soul_rollback_lifecycle_over_connector_emulator(tmp_path):
    """End to end through UpstashRedis(wire="path") against the emulator:
    NEWBORN boot, events recorded, a rolled-back local journal detected
    with the lost events identified, lessons and one restores record kept,
    the next restart a boring COLD_WAKE -- and the connector never saw a
    request it would reject."""
    from helpers import SteadyClock

    fake = FakeRedis()
    rejected, urls = [], []
    store = UpstashRedis(GATEWAY, client=httpx.Client(transport=httpx.MockTransport(
        make_connector_emulator(fake, rejected, urls))))
    assert store.wire_mode == "path"  # auto: /v1/gateway/ -> the connector
    assert store.pipeline_mode == "off"

    home = tmp_path / "home"
    clock = SteadyClock()
    soul = Soul(name="gus", local_dir=home, store=store, clock=clock)
    assert soul.reconcile().kind == "NEWBORN"
    for n in range(3):
        soul.record("note", {"i": n})
    cp = tmp_path / "checkpoint"
    shutil.copytree(home, cp)
    lisa = soul.record("invite", {"to": "lisa"})   # seq 4, after the checkpoint
    bob = soul.record("invite", {"to": "bob"})      # seq 5

    # restore the checkpoint: the journal rolls back, the store does not
    shutil.rmtree(home)
    shutil.copytree(cp, home)
    s2 = Soul(name="gus", local_dir=home, store=store, clock=clock)
    r2 = s2.reconcile()
    assert r2.kind == "ROLLED_BACK"
    assert r2.new_detection is True
    assert [(e.seq, e.kind, e.data) for e in r2.lost_events] == [
        (4, "invite", {"to": "lisa"}), (5, "invite", {"to": "bob"})]
    assert s2.add_lesson("Never re-invite without checking the ledger.")
    assert "Never re-invite" in " ".join(s2.lessons())
    recs = s2.restores()
    assert len(recs) == 1
    assert recs[0]["lost_kinds"] == ["invite", "invite"]

    # the next boot is a boring cold wake with no duplicate restore record
    s3 = Soul(name="gus", local_dir=home, store=store, clock=clock)
    r3 = s3.reconcile()
    assert r3.kind == "COLD_WAKE"
    assert r3.new_detection is False
    assert len(s3.restores()) == 1
    assert max(he.seq for he in s3.recent(100)) >= bob.seq

    # the store holds the lost events byte-identical (write once), the
    # rollback_detected marker, and nothing duplicated
    from helpers import hash_events
    he = hash_events(fake)
    assert he[4]["kind"] == "invite" and he[4]["data"] == {"to": "lisa"}
    assert he[5]["kind"] == "invite" and he[5]["data"] == {"to": "bob"}
    assert he[6]["kind"] == "rollback_detected"
    assert len(he) == 6  # 3 notes + 2 invites + the marker

    # every request was a per-command path; the connector saw ZERO rejects
    assert urls
    assert all(u.startswith(GATEWAY + "/") and "/pipeline" not in u
               and u != GATEWAY + "/" for u in urls)
    assert rejected == []


# -- crash recovery of the claim protocol, through the connector emulator -------
#
# The backing FakeRedis's fault injection stands in for "the winner's
# process died mid-protocol": an injected failure -> 200 {"error": ...}
# -> SoulUnavailable on the client.


def test_crash_recovery_winner_hset_fails_then_same_writer_retries():
    """(i) The winner's HSET fails right after its successful claim ->
    SoulUnavailable (the event may or may not be visible). The SAME writer
    retrying with the SAME value: the claim is lost, the field is missing,
    the repair HSETs the winner's (== its own) value, returns 0 -- and a
    _mirror_event-style id comparison holds on the stored event."""
    store = PathEmulatorStore()
    v = '{"id":"%s","seq":4,"kind":"note"}' % ("a" * 32)
    store.fail_after = 1  # fake command #1 = the HSET after the claim
    with pytest.raises(SoulUnavailable):
        store.execute(["HSETNX", EVENTS, "4", v])
    store.clear_failures()
    # the torn state: claim durable, field not yet visible
    assert store.execute(["GET", CLAIM4]) == v
    assert store.execute(["HGET", EVENTS, "4"]) is None

    # same writer, same value: repair with the WINNER's value, return 0
    assert store.execute(["HSETNX", EVENTS, "4", v]) == 0
    stored = json.loads(store.execute(["HGET", EVENTS, "4"]))
    assert stored == json.loads(v)  # byte-identical, so the id matches:
    assert stored["id"] == json.loads(v)["id"]  # _mirror_event's comparison
    assert store.rejected == []


def test_crash_recovery_different_writer_never_overwrites_the_winner():
    """(ii) After (i)'s torn claim, a DIFFERENT writer with a DIFFERENT
    value at the same seq: returns 0, and the field ends up with the
    WINNER's value -- the loser's bytes never reach the store."""
    fake = FakeRedis()
    # the torn state, built directly: a claim with no visible field
    fake.execute(["SET", CLAIM4, WINNER])
    store = PathEmulatorStore(fake)
    assert store.execute(["HSETNX", EVENTS, "4", LOSER]) == 0
    assert store.execute(["HGET", EVENTS, "4"]) == WINNER
    assert LOSER not in [v for v in fake._data.values()]  # never stored
    assert store.execute(["GET", CLAIM4]) == WINNER
    assert store.rejected == []


def test_concurrent_hsetnx_exactly_one_winner():
    """(iii) Two threads race HSETNX on one seq with different values,
    through the emulator: exactly one returns 1, and the final field and
    claim both hold THAT winner's value (per-command atomicity in the
    emulator = real Redis SET ... NX semantics)."""
    fake = FakeRedis()
    stores = [PathEmulatorStore(fake) for _ in range(2)]
    results = {}

    def run(tag, store, v):
        results[tag] = store.execute(["HSETNX", EVENTS, "4", v])

    threads = [threading.Thread(target=run, args=(tag, s, v))
               for tag, s, v in zip("ab", stores, (V4, LOSER))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    winners = [tag for tag, r in results.items() if r == 1]
    assert winners == ["a"] or winners == ["b"]
    assert sorted(results.values()) == [0, 1]
    winner_v = V4 if winners == ["a"] else LOSER
    assert fake.execute(["HGET", EVENTS, "4"]) == winner_v
    assert fake.execute(["GET", CLAIM4]) == winner_v


# -- soul-level scenarios through the emulator ----------------------------------


def test_soul_fork_divergence_over_connector_emulator(tmp_path):
    """The divergence scenario of test_divergence (local forked event vs a
    store two events ahead), end to end through the path wire against the
    hsetnx-REJECTING emulator: the fork is detected, the original copied
    above the store's max, write-once intact, zero rejected requests."""
    home = tmp_path / "home"
    clock = SteadyClock()
    store = PathEmulatorStore()
    soul = Soul(name="gus", local_dir=home, store=store, clock=clock)
    soul.reconcile()  # NEWBORN
    for i in range(3):
        soul.record("note", {"i": i})
    shutil.copytree(home, tmp_path / "cp")
    soul.record("invite", {"to": "lisa"})  # seq 4, healthy
    soul.record("invite", {"to": "bob"})  # seq 5

    # degrade the store, roll the disk back, record a forked event
    store.fail_after = store.calls
    shutil.rmtree(home)
    shutil.copytree(tmp_path / "cp", home)
    s = Soul(name="gus", local_dir=home, store=store, clock=clock)
    forked = s.record("forked", {"n": 9})  # local-only at seq 4'
    store.clear_failures()

    r = s.reconcile()
    assert r.kind == "ROLLED_BACK" and r.diverged is True
    assert [e.seq for e in r.lost_events] == [4, 5]
    assert [e.id for e in r.divergent_local_events] == [forked.id]

    # the forked event is re-recorded under a NEW seq with origin markers
    from helpers import hash_events
    he = hash_events(store)
    copies = [v for v in he.values() if v["data"].get("origin_id") == forked.id]
    assert len(copies) == 1
    assert copies[0]["seq"] > 6  # above the store's old max
    assert copies[0]["data"]["origin_seq"] == 4
    # write-once: the forked-over store events are untouched
    assert he[4]["data"] == {"to": "lisa"}
    assert he[5]["data"] == {"to": "bob"}
    assert max(he) == s.seq
    # healed: the next boot is a boring cold wake, and the connector
    # never saw a request it would reject
    s3 = Soul(name="gus", local_dir=home, store=store, clock=clock)
    assert s3.reconcile().kind == "COLD_WAKE"
    assert len(s3.restores()) == 1
    assert store.rejected == []


@pytest.mark.parametrize("k", range(36))
def test_soul_heals_after_store_failure_at_every_command_index(tmp_path, k):
    """Store-failure injection through the emulator (the property-healing
    pattern): fail after N commands of the rolled-back boot's critical
    phase -- including mid-claim-protocol windows that real HSETNX could
    never tear -- restart, and the soul heals to a consistent store:
    one restores record, every local event exactly once, no stored event
    overwritten, next boot COLD_WAKE, zero connector rejects."""
    root = tmp_path / f"k{k}"
    root.mkdir()
    home, store, forked, clock = scenario_rollback(
        root, store=PathEmulatorStore())
    clock.advance(11.0)  # rd gets a later ts than the old heartbeat
    base = store.calls
    store.fail_after = base + k
    s1 = Soul(name="gus", local_dir=home, store=store, clock=clock)
    r1 = s1.reconcile()
    assert r1.kind in ("ROLLED_BACK", "DEGRADED"), r1.kind
    store.clear_failures()
    s2 = Soul(name="gus", local_dir=home, store=store, clock=clock)
    r2 = s2.reconcile()
    assert r2.kind != "DEGRADED", r2.error
    trues = sum(1 for r in (r1, r2) if r.new_detection)
    assert trues <= 1  # the rollback reported at most once
    assert_recovered(home, store, clock, None)  # exactly one record,
    # write-once intact, next boot COLD_WAKE
    assert store.rejected == []
