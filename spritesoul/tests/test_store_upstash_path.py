"""UpstashRedis on the PATH wire: the Fly Sprites Upstash connector rejects
the classic JSON endpoints (POST {base}/ and {base}/pipeline, HTTP 403
"endpoint is not supported by the Upstash Redis connector") and only accepts
per-command paths: POST {base}/{cmd.lower()}/{arg}/{arg}... with the last
argument (2+ args) as the raw request body.

All offline, httpx.MockTransport, no network.
"""

import shutil

import httpx
import pytest

from spritesoul import FakeRedis, Soul, SoulUnavailable, UpstashRedis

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
    (("HSETNX", EVENTS, "4", '{"id":"e4"}'),
     "/hsetnx/" + EVENTS_Q + "/4", b'{"id":"e4"}'),
    (("HGET", EVENTS, "4"), "/hget/" + EVENTS_Q, b"4"),
    (("HMGET", EVENTS, "1", "2", "3"), "/hmget/" + EVENTS_Q + "/1/2", b"3"),
    # HKEYS is rejected by the connector: translated to hgetall (see below)
    (("HKEYS", EVENTS), "/hgetall/" + EVENTS_Q, None),
    (("HLEN", EVENTS), "/hlen/" + EVENTS_Q, None),
    (("HDEL", EVENTS, "1", "2"), "/hdel/" + EVENTS_Q + "/1", b"2"),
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
        # a flat list: valid for every command here, including the HKEYS
        # -> hgetall translation (the value is not under test)
        return httpx.Response(200, json={"result": ["OK"]})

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


def test_empty_segment_argument_raises_value_error():
    def ok(request):
        return httpx.Response(200, json={"result": "OK"})

    store = make_store(ok)
    with pytest.raises(ValueError):  # sole argument would be a segment
        store.execute(["GET", ""])
    with pytest.raises(ValueError):  # a middle argument would be a segment
        store.execute(["HSET", "h", "", "v"])
    # an empty LAST argument goes in the body, not a segment: allowed
    assert store.execute(["SET", "k", ""]) == "OK"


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
# LOWERCASE and within the allow-list; a POST body is appended as the LAST
# argument; path segments are percent-decoded. Backed by FakeRedis, so a
# full spritesoul lifecycle can run through UpstashRedis(wire="path").

ALLOWED = {
    # read-only probes observed on the real connector
    "get", "exists", "lrange", "hget", "hmget", "hlen", "hgetall", "hexists",
    "sismember", "smembers", "scard", "llen", "lindex", "mget", "ttl",
    "zrange", "ping",
    # assumed writes (Fly docs: "individual key/value, hash, list, set and
    # sorted-set commands"; no pipelines, scripts, transactions, admin)
    "set", "del", "incr", "hset", "hsetnx", "hdel", "lpush", "rpush",
    "ltrim", "sadd",
}


def make_connector_emulator(fake, rejected, urls=None):
    """MockTransport handler emulating the Fly Sprites Upstash connector."""
    from urllib.parse import unquote

    def handler(request):
        if urls is not None:
            urls.append(str(request.url))
        assert request.method == "POST"
        path = request.url.path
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
        try:
            result = fake.execute([cmd.upper(), *args])
        except SoulUnavailable as e:
            return httpx.Response(200, json={"error": str(e)})
        return httpx.Response(200, json={"result": result})

    return handler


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
    # the path wire against the same emulator just works
    path_store = UpstashRedis(GATEWAY, wire="path", client=client)
    assert path_store.execute(["SET", "k", "v"]) == "OK"
    assert path_store.execute(["GET", "k"]) == "v"
    assert rejected == [("endpoint", GW_PATH + "/"), ("command", GW_PATH + "/GET/x")]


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
