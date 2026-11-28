"""UpstashRedis on the PATH wire: the Fly Sprites Upstash connector rejects
the classic JSON endpoints (POST {base}/ and {base}/pipeline, HTTP 403
"endpoint is not supported by the Upstash Redis connector") and only accepts
per-command paths: POST {base}/{cmd.lower()}/{arg}/{arg}... with the last
argument (2+ args) as the raw request body.

It also rejects HKEYS (emulated via hgetall) and HSETNX (emulated with the
atomic claim-key protocol tested here).

All offline, httpx.MockTransport, no network.
"""

import hashlib
import hashlib
import json
import shutil
import threading
from urllib.parse import quote, unquote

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
    """With the path-safety guard nothing awkward can ever BE a segment;
    what remains of percent-encoding is the benign kind (`:` -> `%3A`).
    Space, '/', '%' and unicode in a would-be SEGMENT are rejected
    before any request; in the (last-argument) BODY they travel as raw
    UTF-8, byte-exact, never encoded."""
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = request.content
        return httpx.Response(200, json={"result": 1})

    store = make_store(handler)
    # ':' in keys still percent-encodes; the VALUE is the body
    store.execute(["HSET", EVENTS, "field.with_underscore-dash", "héllo wörld"])
    assert seen["url"] == GATEWAY + "/hset/" + EVENTS_Q \
        + "/field.with_underscore-dash"
    assert seen["body"] == "héllo wörld".encode("utf-8")
    # awkward characters in a segment: refused, nothing sent
    with pytest.raises(SoulUnavailable):
        store.execute(["HSET", EVENTS, "field with space/and%ünï", "v"])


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
    # ...and their own inputs BEFORE any write: an empty value would be a
    # 0-byte body, an empty hash/field can never be a path segment
    with pytest.raises(SoulUnavailable):
        store.execute(["HSETNX", EVENTS, "4", ""])
    with pytest.raises(SoulUnavailable):
        store.execute(["HSETNX", "", "4", "v"])
    with pytest.raises(SoulUnavailable):
        store.execute(["HSETNX", EVENTS, "", "v"])


# -- the path-safety guard: arbitrary content can never reach a URL -------------


def test_path_guard_rejects_unsafe_segment_without_sending():
    """Any argument that would become a PATH segment -- the command name
    and every non-last argument -- must match [A-Za-z0-9_.:-]+, else
    SoulUnavailable naming the command, BEFORE any request is sent."""
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"result": "OK"})

    store = make_store(handler)
    with pytest.raises(SoulUnavailable, match="bad/key"):  # '/' in a key
        store.execute(["SET", "bad/key", "v"])
    with pytest.raises(SoulUnavailable, match="space"):  # space in a field
        store.execute(["HSET", EVENTS, "field with space", "v"])
    with pytest.raises(SoulUnavailable, match="GET"):  # empty segment
        store.execute(["GET", ""])
    with pytest.raises(SoulUnavailable, match="SET"):  # trailing newline
        store.execute(["SET", "k\n", "v"])
    with pytest.raises(SoulUnavailable, match="HSETNX"):  # protocol entry
        store.execute(["HSETNX", "bad/hash", "4", V4])
    # a last argument (the BODY) may be anything but empty
    store.execute(["SET", "k", "v/with slash and ünï"])
    assert seen == [GATEWAY + "/set/k"]  # only the last one was sent


def test_path_pipeline_bad_input_raises_soul_unavailable():
    """pipeline() with bad input on the path wire raises SoulUnavailable
    (never TypeError -- the soul maps it to DEGRADED), and nothing is
    sent: the body list is built before the first request."""
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"result": "OK"})

    store = make_store(handler)
    with pytest.raises(SoulUnavailable):
        store.pipeline(None)  # not iterable
    with pytest.raises(SoulUnavailable):
        store.pipeline([["GET", "a"], 42])  # a non-iterable command
    assert seen == []


# -- HSETNX on the path wire: the content-hash claim protocol --------------------
#
# The connector rejects hsetnx (HTTP 403, verified on the real connector),
# and a raw VALUE in a URL path segment is unsafe (the observed gateway
# decodes %2F back to '/' before splitting the path -> argument shift ->
# HTTP 400 ERR syntax error; long values -> URL limits). So the path wire
# emulates HSETNX with a content-hash claim:
#     d     = sha256(v)
#     val   = {h}:val:{f}:{d}      <- the staged exact bytes (v in BODY)
#     claim = {h}:claim:{f}         <- SET claim d NX (hex in path, NX in body)
#     won  ("OK") -> HSET h f v (v in body)                        -> 1
#     lost (null) -> GET claim -> w
#        w is None  -> retry the WHOLE protocol once, then raise
#        w == d     -> own crashed claim: HSET h f v if field missing -> 0
#                       (val(d) kept: it is the winner's value key)
#        w != d     -> winner = GET val(w); HSET h f {winner} if field
#                       missing (the WINNER's bytes, never ours) ->
#                       DEL val(d)                                   -> 0

V4 = '{"id":"%s","seq":4}' % ("a" * 32)
V5 = '{"id":"%s","seq":5}' % ("b" * 32)
WINNER = '{"id":"%s","seq":4}' % ("w" * 32)
LOSER = '{"id":"%s","seq":4}' % ("l" * 32)
CLAIM4 = EVENTS + ":claim:4"
CLAIM4_Q = quote(CLAIM4, safe="")


def dg(v):
    """The claim coin: the sha256 hex digest of a field value."""
    return hashlib.sha256(v.encode("utf-8")).hexdigest()


def val4(digest):
    """The staged-value key of field 4, percent-encoded for a URL."""
    return quote(EVENTS + ":val:4:" + digest, safe="")


class ScriptedHandler:
    """MockTransport handler that records every (url, body) and replays
    canned results in order."""

    def __init__(self, results):
        self.seen = []
        self.results = list(results)

    def __call__(self, request):
        self.seen.append((str(request.url), request.content))
        return httpx.Response(200, json={"result": self.results.pop(0)})


def test_hsetnx_uncontended_win_exact_request_sequence():
    """Fresh field: stage SET val(d) v (value in BODY), claim SET claim d
    NX (hex in path, NX in body) wins, then exactly one HSET (value in
    body); 1."""
    t = ScriptedHandler(["OK", "OK", 1])
    store = make_store(t)
    assert store.execute(["HSETNX", EVENTS, "4", V4]) == 1
    assert t.seen == [
        (GATEWAY + "/set/" + val4(dg(V4)), V4.encode()),
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + dg(V4), b"NX"),
        (GATEWAY + "/hset/" + EVENTS_Q + "/4", V4.encode()),
    ]


def test_hsetnx_lost_to_own_claim_field_present_no_hset_no_del():
    """Our own earlier claim (a crashed winner retrying its value) with
    the field already visible: no HSET, no DEL -- and val(d) is kept (it
    is the winner's own value key); 0."""
    t = ScriptedHandler(["OK", None, dg(V4), V4])
    store = make_store(t)
    assert store.execute(["HSETNX", EVENTS, "4", V4]) == 0
    assert t.seen == [
        (GATEWAY + "/set/" + val4(dg(V4)), V4.encode()),
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + dg(V4), b"NX"),
        (GATEWAY + "/get/" + CLAIM4_Q, b""),
        (GATEWAY + "/hget/" + EVENTS_Q, b"4"),
    ]


def test_hsetnx_lost_to_own_claim_field_missing_repairs_own_value():
    """The winner (us, in an earlier crashed attempt) never finished its
    HSET: the retry finishes OUR write with OUR bytes; 0. val(d) stays."""
    t = ScriptedHandler(["OK", None, dg(V4), None, 1])
    store = make_store(t)
    assert store.execute(["HSETNX", EVENTS, "4", V4]) == 0
    assert t.seen == [
        (GATEWAY + "/set/" + val4(dg(V4)), V4.encode()),
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + dg(V4), b"NX"),
        (GATEWAY + "/get/" + CLAIM4_Q, b""),
        (GATEWAY + "/hget/" + EVENTS_Q, b"4"),
        (GATEWAY + "/hset/" + EVENTS_Q + "/4", V4.encode()),
    ]


def test_hsetnx_lost_to_other_writer_field_present_no_hset():
    """A different writer won and finished its write: we read ITS staged
    bytes, do not touch the field, and only clean up our own unused
    staged value; 0."""
    t = ScriptedHandler(["OK", None, dg(WINNER), WINNER, WINNER, 1])
    store = make_store(t)
    assert store.execute(["HSETNX", EVENTS, "4", LOSER]) == 0
    assert t.seen == [
        (GATEWAY + "/set/" + val4(dg(LOSER)), LOSER.encode()),
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + dg(LOSER), b"NX"),
        (GATEWAY + "/get/" + CLAIM4_Q, b""),
        # GET val(w): only the hex digest rides in the path, no body
        (GATEWAY + "/get/" + val4(dg(WINNER)), b""),
        (GATEWAY + "/hget/" + EVENTS_Q, b"4"),
        # our unused staged value is deleted, the winner's is not
        (GATEWAY + "/del/" + val4(dg(LOSER)), b""),
    ]


def test_hsetnx_lost_to_other_writer_field_missing_repairs_winners_bytes():
    """The winner crashed between its claim and its HSET: the repair HSETs
    the WINNER's staged bytes -- never the caller's -- then deletes our
    own unused staged value; 0."""
    t = ScriptedHandler(["OK", None, dg(WINNER), WINNER, None, 1, 1])
    store = make_store(t)
    assert store.execute(["HSETNX", EVENTS, "4", LOSER]) == 0
    assert t.seen == [
        (GATEWAY + "/set/" + val4(dg(LOSER)), LOSER.encode()),
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + dg(LOSER), b"NX"),
        (GATEWAY + "/get/" + CLAIM4_Q, b""),
        (GATEWAY + "/get/" + val4(dg(WINNER)), b""),
        (GATEWAY + "/hget/" + EVENTS_Q, b"4"),
        # the repair: the WINNER's value in the body, never LOSER's
        (GATEWAY + "/hset/" + EVENTS_Q + "/4", WINNER.encode()),
        (GATEWAY + "/del/" + val4(dg(LOSER)), b""),
    ]


def test_hsetnx_won_claim_then_hset_failure_leaves_repair_anchor():
    """The HSET after a WON claim fails (torn write): SoulUnavailable,
    and the claim plus the staged value stay behind as the repair
    anchor -- the same writer's retry then finishes the write through
    the lost-to-own-claim lane."""
    fake = FakeRedis()
    store = PathEmulatorStore(fake)
    store.fail_after = store.calls + 2  # stage + claim applied, HSET fails
    with pytest.raises(SoulUnavailable):
        store.execute(["HSETNX", EVENTS, "4", V4])
    store.clear_failures()
    # the torn state: claim + staged value durable, field not yet visible
    assert fake.execute(["GET", CLAIM4]) == dg(V4)
    assert fake.execute(["GET", EVENTS + ":val:4:" + dg(V4)]) == V4
    assert fake.execute(["HGET", EVENTS, "4"]) is None
    # same writer, same value: own-claim lane, repair with its own bytes
    assert store.execute(["HSETNX", EVENTS, "4", V4]) == 0
    assert fake.execute(["HGET", EVENTS, "4"]) == V4
    assert store.rejected == []


def test_hsetnx_claim_vanished_retries_once_then_raises():
    """A claim key that existed for the SET NX but not for the GET: the
    whole protocol (stage included) runs ONCE more -- after a vanish a
    fresh claim may legitimately win -- then SoulUnavailable. Never
    loops."""
    t = ScriptedHandler(["OK", None, None, "OK", None, None])
    store = make_store(t)
    with pytest.raises(SoulUnavailable, match="vanished"):
        store.execute(["HSETNX", EVENTS, "4", V4])
    assert len(t.seen) == 6  # two full attempts: stage, claim, GET each


def test_hsetnx_claim_vanished_retry_wins_the_field():
    """The vanish-retry can legitimately win: the second attempt's SET NX
    claims, its HSET lands, return 1."""
    t = ScriptedHandler(["OK", None, None, "OK", "OK", 1])
    store = make_store(t)
    assert store.execute(["HSETNX", EVENTS, "4", V4]) == 1
    assert t.seen == [
        (GATEWAY + "/set/" + val4(dg(V4)), V4.encode()),
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + dg(V4), b"NX"),
        (GATEWAY + "/get/" + CLAIM4_Q, b""),
        (GATEWAY + "/set/" + val4(dg(V4)), V4.encode()),
        (GATEWAY + "/set/" + CLAIM4_Q + "/" + dg(V4), b"NX"),
        (GATEWAY + "/hset/" + EVENTS_Q + "/4", V4.encode()),
    ]


def test_hsetnx_winners_staged_value_missing_cannot_repair():
    """A torn claim naming a value key that holds nothing (only possible
    if the store was wiped underneath the protocol): no honest repair
    exists, so SoulUnavailable -- never a write with OUR bytes."""
    t = ScriptedHandler(["OK", None, dg(WINNER), None, None])
    store = make_store(t)
    with pytest.raises(SoulUnavailable, match="cannot repair"):
        store.execute(["HSETNX", EVENTS, "4", LOSER])
    assert len(t.seen) == 5  # stage, claim, GET claim, GET val, HGET


def test_hdel_deletes_per_field_claims_and_vals_one_by_one():
    """HDEL goes out as itself; then per field ONE BY ONE: GET claim,
    DEL claim, DEL val -- never a multi-key DEL (a 1-arg DEL sends
    everything in the path, no body). The HDEL result is returned."""
    t = ScriptedHandler([2, "d4", 1, 1, None, 0])
    store = make_store(t)
    assert store.execute(["HDEL", EVENTS, "4", "5"]) == 2
    claim5_q = quote(EVENTS + ":claim:5", safe="")
    assert t.seen == [
        (GATEWAY + "/hdel/" + EVENTS_Q + "/4", b"5"),
        (GATEWAY + "/get/" + CLAIM4_Q, b""),   # GET claim 4 -> its digest
        (GATEWAY + "/del/" + CLAIM4_Q, b""),   # DEL claim 4
        (GATEWAY + "/del/" + val4("d4"), b""),  # DEL val 4 (its digest)
        (GATEWAY + "/get/" + claim5_q, b""),   # GET claim 5 (never claimed)
        (GATEWAY + "/del/" + claim5_q, b""),   # DEL claim 5 anyway
    ]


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


def test_claims_and_vals_never_leak_into_events_hash_reads():
    """Claim and staged-value keys are plain STRING keys outside the
    events hash: they never appear in the hash's HGETALL/HKEYS/HLEN
    results (the walk and the write-once guarantees in soul.py read
    those)."""
    store = PathEmulatorStore()
    assert store.execute(["HSETNX", EVENTS, "4", V4]) == 1
    assert store.execute(["HSETNX", EVENTS, "5", V5]) == 1
    flat = store.execute(["HGETALL", EVENTS])  # raw, untranslated
    assert sorted(flat[0::2]) == ["4", "5"]
    assert store.execute(["HKEYS", EVENTS]) and \
        sorted(store.execute(["HKEYS", EVENTS])) == ["4", "5"]
    assert store.execute(["HLEN", EVENTS]) == 2
    # the claims exist, as separate keys, holding the WINNERS' digests,
    # and the value keys hold the exact staged field bytes
    assert store.execute(["GET", CLAIM4]) == dg(V4)
    assert store.execute(["GET", EVENTS + ":val:4:" + dg(V4)]) == V4
    assert store.execute(["GET", EVENTS + ":val:5:" + dg(V5)]) == V5
    # and a pruned field can be written again once HDEL cleared its
    # claim AND its staged value
    assert store.execute(["HDEL", EVENTS, "4"]) == 1
    assert store.execute(["GET", CLAIM4]) is None
    assert store.execute(["GET", EVENTS + ":val:4:" + dg(V4)]) is None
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
# a POST body is appended as the LAST argument. Fidelity with the observed
# gateway: the RAW path (before any "?") is percent-DECODED ONCE AS A WHOLE
# and THEN split on "/" -- so an encoded "%2F" inside a path segment
# becomes a real separator and shifts the argument list, exactly like the
# live gateway does (verified: "SET k 'a/b' NX" with the value in a path
# segment -> HTTP 400 "ERR syntax error"). Bodies are byte-exact and never
# decoded. Backed by FakeRedis, so a full spritesoul lifecycle can run
# through UpstashRedis(wire="path"). A lock serializes command application
# (real Redis single-command atomicity), shared per backing fake across
# emulator instances.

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

    lock = getattr(fake, "_emulator_lock", None)
    if lock is None:
        lock = fake._emulator_lock = threading.Lock()

    def handler(request):
        if urls is not None:
            urls.append(str(request.url))
        assert request.method == "POST"
        # raw_path: the still-percent-encoded bytes (path would already
        # be decoded; unquoting it again would decode "%" twice). Decode
        # ONCE AS A WHOLE, THEN split on "/" -- reproducing the observed
        # gateway, which turns an encoded %2F inside a segment back into
        # a real separator (argument shift -> HTTP 400 ERR syntax error
        # on the real connector; here the shifted SET lands in FakeRedis,
        # whose strict SET rejects it and maps to a 200 {"error"}).
        raw = request.url.raw_path
        path = raw.split(b"?", 1)[0].decode("utf-8", "replace")
        if path in (GW_PATH, GW_PATH + "/", GW_PATH + "/pipeline"):
            rejected.append(("endpoint", path))
            return httpx.Response(403, json={"error": REJECT_MSG})
        parts = unquote(path[len(GW_PATH) + 1:]).split("/")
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


def test_old_value_in_path_protocol_fails_new_protocol_passes():
    """Regression, against the gateway-faithful emulator: the OLD claim
    protocol sent the VALUE as a URL path segment (``SET {claim}
    {value} NX``). The observed gateway percent-decodes ``%2F`` back to
    ``/`` BEFORE splitting the path, so a slash-containing value shifted
    the argument list (verified live: HTTP 400 ``ERR syntax error``; here
    the shifted ``SET k a b NX`` hits FakeRedis's strict SET and comes
    back as an error). The content-hash protocol sends only hex digests
    in the path -- the value travels as the byte-exact body and lands."""
    fake = FakeRedis()
    rejected = []
    client = httpx.Client(transport=httpx.MockTransport(
        make_connector_emulator(fake, rejected)))
    v = json.dumps({"id": "a" * 32, "seq": 4,
                    "text": 'turkey/grav%y "ünï" — extra'})
    # OLD protocol, by hand: the value percent-encoded into a path segment
    r = client.post(GATEWAY + "/set/" + CLAIM4_Q + "/" + quote(v, safe=""),
                    content=b"NX")
    assert r.status_code == 200 and "error" in json.loads(r.text)
    assert fake.execute(["HGET", EVENTS, "4"]) is None  # nothing landed
    # NEW protocol: the value only ever travels in the body
    store = UpstashRedis(GATEWAY, client=client, wire="path")
    assert store.execute(["HSETNX", EVENTS, "4", v]) == 1
    assert fake.execute(["HGET", EVENTS, "4"]) == v
    assert fake.execute(["GET", CLAIM4]) == dg(v)
    assert fake.execute(["GET", EVENTS + ":val:4:" + dg(v)]) == v
    assert rejected == []


def test_soul_rollback_lifecycle_over_connector_emulator(tmp_path):
    """End to end through UpstashRedis(wire="path") against the emulator:
    NEWBORN boot, events recorded -- with slashes, quotes, spaces and
    unicode in the event text, the bytes that must never touch a URL --
    a rolled-back local journal detected with the lost events identified,
    lessons and one restores record kept, the next restart a boring
    COLD_WAKE -- and the connector never saw a request it would reject,
    nor an awkward byte in any URL."""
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
        soul.record("chat", {"text": f"turkey/grav%y {n} — \"extra\" ünï"})
    cp = tmp_path / "checkpoint"
    shutil.copytree(home, cp)
    lisa = soul.record("invite", {"to": 'Lïsa/Gràce "Tía" Mário'})  # seq 4
    bob = soul.record("invite", {"to": "Böb/b's \"Aunt\""})          # seq 5

    # restore the checkpoint: the journal rolls back, the store does not
    shutil.rmtree(home)
    shutil.copytree(cp, home)
    s2 = Soul(name="gus", local_dir=home, store=store, clock=clock)
    r2 = s2.reconcile()
    assert r2.kind == "ROLLED_BACK"
    assert r2.new_detection is True
    assert [(e.seq, e.kind, e.data) for e in r2.lost_events] == [
        (4, "invite", {"to": 'Lïsa/Gràce "Tía" Mário'}),
        (5, "invite", {"to": "Böb/b's \"Aunt\""})]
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
    assert he[4]["kind"] == "invite" \
        and he[4]["data"] == {"to": 'Lïsa/Gràce "Tía" Mário'}
    assert he[5]["kind"] == "invite" \
        and he[5]["data"] == {"to": "Böb/b's \"Aunt\""}
    assert he[6]["kind"] == "rollback_detected"
    assert len(he) == 6  # 3 chats + 2 invites + the marker

    # every request was a per-command path; the connector saw ZERO
    # rejects; and the awkward bytes only ever traveled in BODIES: no
    # encoded slash or space ever appears in any URL
    assert urls
    assert all(u.startswith(GATEWAY + "/") and "/pipeline" not in u
               and u != GATEWAY + "/" for u in urls)
    assert all("%2F" not in u and "%20" not in u for u in urls)
    assert rejected == []


def test_soul_rollback_with_event_cap_prunes_claims_and_vals(tmp_path):
    """The prune path, end to end over the connector emulator: with a
    small event_cap, reconcile's HDEL prunes the oldest store events --
    and the path wire's per-field claim/val cleanup runs with it, so no
    claim or staged-value key survives for a pruned seq (a pruned field
    can be written again, like on real Redis). Zero rejects."""
    from helpers import SteadyClock

    fake = FakeRedis()
    rejected, urls = [], []
    store = UpstashRedis(GATEWAY, client=httpx.Client(transport=httpx.MockTransport(
        make_connector_emulator(fake, rejected, urls))))
    home = tmp_path / "home"
    clock = SteadyClock()
    cap = 4
    soul = Soul(name="gus", local_dir=home, store=store, clock=clock,
                event_cap=cap)
    assert soul.reconcile().kind == "NEWBORN"
    for n in range(3):
        soul.record("chat", {"text": f"turkey/grav%y {n} — \"extra\" ünï"})
    cp = tmp_path / "checkpoint"
    shutil.copytree(home, cp)
    soul.record("invite", {"to": 'Lïsa/Gràce "Tía" Mário'})  # seq 4
    soul.record("invite", {"to": "Böb/b's \"Aunt\""})         # seq 5

    # restore: the journal rolls back to 3 chats, the store is ahead at 5
    shutil.rmtree(home)
    shutil.copytree(cp, home)
    s2 = Soul(name="gus", local_dir=home, store=store, clock=clock,
              event_cap=cap)
    r2 = s2.reconcile()
    assert r2.kind == "ROLLED_BACK"
    assert len(s2.restores()) == 1

    # the store now holds 1..6 (3 chats + 2 invites + the rd @ 6); cap 4
    # prunes seqs 1 and 2 -- HDEL plus the per-field claim/val cleanup
    from helpers import hash_events
    he = hash_events(fake)
    assert sorted(he) == [3, 4, 5, 6]
    assert fake.execute(["HGET", EVENTS, "1"]) is None
    assert fake.execute(["HGET", EVENTS, "2"]) is None
    # no claim or staged-value key survives for a PRUNED seq
    leftovers = sorted(k for k in fake._data
                        if ":claim:" in k or ":val:" in k)
    assert all(k.startswith(EVENTS + ":") for k in leftovers), leftovers
    assert not any(k.startswith((EVENTS + ":claim:1", EVENTS + ":val:1",
                                 EVENTS + ":claim:2", EVENTS + ":val:2"))
                   for k in leftovers), leftovers
    # the LIVE seqs keep their bookkeeping, naming their fields' bytes
    for seq in ("3", "4", "5", "6"):
        digest = fake.execute(["GET", EVENTS + ":claim:" + seq])
        field = fake.execute(["HGET", EVENTS, seq])
        assert digest == dg(field)
        assert fake.execute(["GET", EVENTS + ":val:" + seq + ":" + digest]) \
            == field
    # and the pruned seq can be written again: a fresh claim wins
    s3 = Soul(name="gus", local_dir=home, store=store, clock=clock,
              event_cap=cap)
    assert s3.reconcile().kind == "COLD_WAKE"
    s3.record("chat", {"text": "again/please"})  # seq 7
    field7 = fake.execute(["HGET", EVENTS, "7"])
    assert field7 is not None
    assert fake.execute(["GET", EVENTS + ":claim:7"]) == dg(field7)
    assert fake.execute(["GET", EVENTS + ":val:7:" + dg(field7)]) == field7
    assert all("%2F" not in u and "%20" not in u for u in urls)
    assert rejected == []


# -- crash windows: fault injection at EVERY command index of the protocol -------
#
# The backing FakeRedis's fault injection stands in for "a process died
# mid-protocol": an injected failure -> 200 {"error": ...} ->
# SoulUnavailable on the client. The emulated HSETNX has command windows
# real HSETNX could never tear (stage / claim / lost-claim repair), so
# every index is exercised, followed by (a) the same writer retrying and
# (b) a different writer.

VA = json.dumps({"id": "a" * 32, "seq": 4, "kind": "note",
                 "text": 'turkey & "gravy"/råva — ünï'})
VB = json.dumps({"id": "b" * 32, "seq": 4, "kind": "note",
                 "text": 'cräanberry "sauce"/75% — ünï'})
VW = json.dumps({"id": "w" * 32, "seq": 4, "kind": "note",
                 "text": 'stûffing "extra"/helping — ünï'})
VX = json.dumps({"id": "x" * 32, "seq": 4, "kind": "note",
                 "text": 'mâshed "potatoes"/peel — ünï'})
VL4 = json.dumps({"id": "l" * 32, "seq": 4, "kind": "note",
                  "text": 'green "bean"/casserole — ünï'})


def _surviving_vals(fake, genuine):
    """Every surviving val key must hold the exact bytes of some
    genuinely staged (or written) value, at its own digest -- at most
    ORPHAN val keys are ever left behind, never corruption. And a
    surviving claim always names the digest of what the field ended up
    holding (its winner's bytes)."""
    for k, val in fake._data.items():
        if ":val:" in k:
            assert val in genuine, (k, val)
            assert k.endswith(dg(val)), (k, val)
    claim = fake._data.get(CLAIM4)
    if claim is not None:
        field = fake._data.get(EVENTS, {}).get("4")
        assert field is not None  # a claim implies a written/repaired field
        assert claim == dg(field)


@pytest.mark.parametrize("crash", range(4))  # 0=before stage .. 3=full win
@pytest.mark.parametrize("retrier", ["same", "different"])
def test_hsetnx_winner_crash_at_every_command_index(crash, retrier):
    """Crash the FIRST writer `crash` commands deep into the emulated
    HSETNX (stage / claim / HSET), then let (a) the SAME writer or (b) a
    DIFFERENT writer retry: the final field always equals the CLAIM
    WINNER's bytes -- the original writer's if its claim survived the
    crash, the retrier's if nothing was claimed yet -- never the
    loser's."""
    fake = FakeRedis()
    first = PathEmulatorStore(fake)
    first.fail_after = first.calls + crash
    if crash == 3:  # stage + claim + HSET all applied: clean win
        assert first.execute(["HSETNX", EVENTS, "4", VA]) == 1
    else:
        with pytest.raises(SoulUnavailable):
            first.execute(["HSETNX", EVENTS, "4", VA])
    first.clear_failures()

    retry_value = VA if retrier == "same" else VB
    store = PathEmulatorStore(fake)
    out = store.execute(["HSETNX", EVENTS, "4", retry_value])
    assert out in (0, 1)
    expected = VA if crash >= 2 else retry_value  # claim survived?
    assert fake.execute(["HGET", EVENTS, "4"]) == expected
    assert fake.execute(["GET", CLAIM4]) == dg(expected)
    assert fake.execute(["GET", EVENTS + ":val:4:" + dg(expected)]) \
        == expected
    # at most orphan val keys: each holds its own staged bytes
    _surviving_vals(fake, (VA, VB))
    assert store.rejected == []


@pytest.mark.parametrize("crash", range(8))  # every index of the LOST path
@pytest.mark.parametrize("retrier", ["same", "third"])
def test_hsetnx_loser_crash_at_every_command_index(crash, retrier):
    """A torn winner (claim + staged value durable, field NOT yet
    visible -- a crash between claim and HSET), then a DIFFERENT writer
    loses the claim and itself crashes `crash` commands deep into its
    lost-claim protocol (stage / lose claim / GET claim / GET val /
    HGET / repair HSET / DEL own val). Retried by (a) the same loser or
    (b) a third writer: the final field is ALWAYS the claim winner's
    bytes, repaired byte-identically, never overwritten."""
    fake = FakeRedis()
    fake.execute(["SET", CLAIM4, dg(VW)])
    fake.execute(["SET", EVENTS + ":val:4:" + dg(VW), VW])

    loser = PathEmulatorStore(fake)
    loser.fail_after = loser.calls + crash
    if crash == 7:  # the whole lost-claim protocol applied
        assert loser.execute(["HSETNX", EVENTS, "4", VL4]) == 0
    else:
        with pytest.raises(SoulUnavailable):
            loser.execute(["HSETNX", EVENTS, "4", VL4])
    loser.clear_failures()

    retry_value = VL4 if retrier == "same" else VX
    store = PathEmulatorStore(fake)
    assert store.execute(["HSETNX", EVENTS, "4", retry_value]) == 0
    # ALWAYS the claim winner's bytes, however the crashes tore it
    assert fake.execute(["HGET", EVENTS, "4"]) == VW
    assert fake.execute(["GET", CLAIM4]) == dg(VW)
    assert fake.execute(["GET", EVENTS + ":val:4:" + dg(VW)]) == VW
    # at most orphan val keys: each holds its own staged bytes
    _surviving_vals(fake, (VW, VL4, VX))
    assert store.rejected == []


def test_concurrent_hsetnx_exactly_one_winner():
    """N threads race HSETNX on one seq with different JSON values --
    slashes, quotes, spaces and unicode inside -- through the emulator
    (per-command atomicity = real Redis SET ... NX semantics): exactly
    one returns 1, the final field equals THAT winner's value, the claim
    holds its digest, and val(claim digest) holds its bytes. Every
    loser repairs with the winner's bytes and cleans its own staged
    value up."""
    fake = FakeRedis()
    n = 8
    stores = [PathEmulatorStore(fake) for _ in range(n)]
    values = [json.dumps({"id": chr(ord("a") + i) * 32, "seq": 4,
                           "text": f'turkey & "gravy"/råva {i} — ünï'})
              for i in range(n)]
    results = {}

    def run(i):
        results[i] = stores[i].execute(["HSETNX", EVENTS, "4", values[i]])

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    winners = [i for i, r in results.items() if r == 1]
    assert len(winners) == 1
    assert sorted(results.values()) == [0] * (n - 1) + [1]
    w = winners[0]
    digest = fake.execute(["GET", CLAIM4])
    assert digest == dg(values[w])
    assert fake.execute(["HGET", EVENTS, "4"]) == values[w]
    assert fake.execute(["GET", EVENTS + ":val:4:" + digest]) == values[w]
    # every loser deleted its own staged value: only the winner's
    # value key survives
    val_keys = sorted(k for k in fake._data if ":val:" in k)
    assert val_keys == [EVENTS + ":val:4:" + digest]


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
