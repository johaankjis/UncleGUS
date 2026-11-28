"""UpstashRedis: request/response format and error mapping, all offline via
httpx.MockTransport (no network, no sleeps).

These tests pin the CLASSIC JSON wire (``wire="json"``): BASE is a
gateway-shaped URL, which the ``wire="auto"`` default resolves to the
connector's path wire -- that wire has its own test file,
test_store_upstash_path.py."""

import json

import httpx
import pytest

from spritesoul import SoulUnavailable, UpstashRedis

BASE = "https://api.sprites.dev/v1/gateway/upstash/conn123"


def make_store(handler, pipeline="on"):
    """Explicit pipeline="on": these tests exercise the /pipeline endpoint's
    wire format and error mapping; the auto/gateway probe behavior has its
    own tests below."""
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return UpstashRedis(BASE, client=client, pipeline=pipeline, wire="json")


def capture_handler(seen, response):
    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["authorization"] = request.headers.get("authorization")
        return response
    return handler


def test_execute_request_format_and_result():
    seen = {}
    store = make_store(capture_handler(seen, httpx.Response(200, json={"result": "OK"})))
    assert store.execute(["SET", "soul:gus:seq", "42"]) == "OK"
    assert seen["method"] == "POST"
    assert seen["url"] == BASE + "/"
    assert seen["body"] == ["SET", "soul:gus:seq", "42"]
    assert seen["authorization"] is None  # gateway injects credentials, never us


def test_execute_maps_null_and_values():
    store = make_store(lambda req: httpx.Response(200, json={"result": None}))
    assert store.execute(["GET", "missing"]) is None
    store = make_store(lambda req: httpx.Response(200, json={"result": "5"}))
    assert store.execute(["GET", "seq"]) == "5"
    store = make_store(lambda req: httpx.Response(200, json={"result": ["a", "b"]}))
    assert store.execute(["LRANGE", "l", "0", "-1"]) == ["a", "b"]


def test_pipeline_request_format_and_results():
    seen = {}
    resp = httpx.Response(200, json=[{"result": 1}, {"result": 0}])
    store = make_store(capture_handler(seen, resp))
    out = store.pipeline([
        ["HSETNX", "soul:gus:events", "7", "{}"],
        ["SET", "soul:gus:seq", "7"],
    ])
    assert out == [1, 0]
    assert seen["method"] == "POST"
    assert seen["url"] == BASE + "/pipeline"
    assert seen["body"] == [["HSETNX", "soul:gus:events", "7", "{}"],
                            ["SET", "soul:gus:seq", "7"]]
    assert seen["authorization"] is None


def test_base_url_trailing_slash_not_doubled():
    seen = {}
    client = httpx.Client(transport=httpx.MockTransport(
        capture_handler(seen, httpx.Response(200, json={"result": "OK"}))))
    store = UpstashRedis(BASE + "/", client=client, wire="json")
    store.execute(["GET", "x"])
    assert seen["url"] == BASE + "/"


def test_http_non_200_raises():
    store = make_store(lambda req: httpx.Response(500, text="boom"))
    with pytest.raises(SoulUnavailable):
        store.execute(["GET", "x"])
    with pytest.raises(SoulUnavailable):
        store.pipeline([["GET", "x"]])


def test_error_payload_raises():
    store = make_store(lambda req: httpx.Response(200, json={"error": "WRONGTYPE"}))
    with pytest.raises(SoulUnavailable, match="WRONGTYPE"):
        store.execute(["GET", "x"])


def test_pipeline_element_error_raises():
    # a mid-pipeline command error must fail the whole call, never half-succeed
    store = make_store(lambda req: httpx.Response(
        200, json=[{"result": 1}, {"error": "nope"}]))
    with pytest.raises(SoulUnavailable, match="nope"):
        store.pipeline([["SET", "a", "1"], ["SET", "b", "2"]])


def test_network_error_raises():
    def handler(request):
        raise httpx.ConnectError("no route to host")
    store = make_store(handler)
    with pytest.raises(SoulUnavailable):
        store.execute(["GET", "x"])


def test_timeout_raises():
    def handler(request):
        raise httpx.ReadTimeout("timed out")
    store = make_store(handler)
    with pytest.raises(SoulUnavailable):
        store.execute(["GET", "x"])


def test_invalid_json_raises():
    store = make_store(lambda req: httpx.Response(200, text="<html>not json"))
    with pytest.raises(SoulUnavailable):
        store.execute(["GET", "x"])


def test_unexpected_shapes_raise():
    store = make_store(lambda req: httpx.Response(200, json=[1, 2]))
    with pytest.raises(SoulUnavailable):
        store.execute(["GET", "x"])  # expected a dict with result/error
    store = make_store(lambda req: httpx.Response(200, json={"result": 1}))
    with pytest.raises(SoulUnavailable):
        store.pipeline([["GET", "x"]])  # expected a list
    store = make_store(lambda req: httpx.Response(200, json=[{"result": 1}]))
    with pytest.raises(SoulUnavailable):
        store.pipeline([["GET", "x"], ["GET", "y"]])  # length mismatch


def test_upstash_store_works_with_soul(tmp_path):
    # small end-to-end: a Soul over a MockTransport Upstash store
    state = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        cmds = [body] if not isinstance(body[0], list) else body
        results = []
        for cmd in cmds:
            op, args = cmd[0].upper(), cmd[1:]
            if op == "SET":
                state[args[0]] = args[1]
                results.append({"result": "OK"})
            elif op == "GET":
                results.append({"result": state.get(args[0])})
            elif op == "HKEYS":
                keys = sorted(k for k in state if k.startswith(args[0]))
                results.append({"result": keys})
            else:
                results.append({"result": 1})
        payload = results[0]["result"] if not isinstance(body[0], list) else results
        return httpx.Response(200, json=payload)

    from helpers import SteadyClock
    from spritesoul import Soul
    store = UpstashRedis(BASE, client=httpx.Client(
        transport=httpx.MockTransport(handler)), wire="json")
    soul = Soul(name="gus", local_dir=tmp_path / "home", store=store,
                clock=SteadyClock())
    r = soul.reconcile()
    assert r.kind == "NEWBORN"
    assert state["soul:gus:boot"] == soul.boot_id


# -- pipeline modes (M3A): the gateway may not proxy /pipeline ------------------
#
# The Fly Sprites Upstash connector page promises individual commands only,
# so a Soul routed through it must survive /pipeline being rejected. All
# offline, httpx.MockTransport, no network.


PROBE = [["GET", "spritesoul:pipeline-probe"]]


def make_auto_store(handler):
    """UpstashRedis in default pipeline "auto" mode (json wire) over a
    MockTransport."""
    return UpstashRedis(BASE, client=httpx.Client(
        transport=httpx.MockTransport(handler)), wire="json")


def test_invalid_pipeline_mode_rejected():
    with pytest.raises(ValueError):
        UpstashRedis(BASE, pipeline="sometimes")


def test_pipeline_mode_property_before_and_after_decision():
    assert make_auto_store(lambda r: httpx.Response(200, json=[])).pipeline_mode \
        is None  # auto: undecided until the first pipeline call
    assert UpstashRedis(BASE, pipeline="on", wire="json").pipeline_mode == "on"
    assert UpstashRedis(BASE, pipeline="off", wire="json").pipeline_mode == "off"


def test_pipeline_on_mode_never_probes():
    urls = []

    def handler(request):
        urls.append(str(request.url))
        return httpx.Response(200, json=[{"result": 1}])

    store = UpstashRedis(BASE, pipeline="on", client=httpx.Client(
        transport=httpx.MockTransport(handler)), wire="json")
    assert store.pipeline([["GET", "x"]]) == [1]
    assert urls == [BASE + "/pipeline"]  # exactly one request: no probe


def test_pipeline_off_mode_sends_each_command_individually():
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url), json.loads(request.content),
                     request.headers.get("authorization")))
        return httpx.Response(200, json={"result": "OK"})

    store = UpstashRedis(BASE, pipeline="off", client=httpx.Client(
        transport=httpx.MockTransport(handler)), wire="json")
    assert store.pipeline_mode == "off"
    out = store.pipeline([["SET", "a", "1"], ["GET", "a"], ["HLEN", "h"]])
    assert out == ["OK", "OK", "OK"]
    # exact request format: POST {base}/ with a single command, no auth header
    assert seen == [
        ("POST", BASE + "/", ["SET", "a", "1"], None),
        ("POST", BASE + "/", ["GET", "a"], None),
        ("POST", BASE + "/", ["HLEN", "h"], None),
    ]


def test_pipeline_off_mode_first_error_stops_the_batch():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 2:
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json={"result": 1})

    store = UpstashRedis(BASE, pipeline="off", client=httpx.Client(
        transport=httpx.MockTransport(handler)), wire="json")
    with pytest.raises(SoulUnavailable):
        store.pipeline([["SET", "a", "1"], ["GET", "a"], ["SET", "b", "2"]])
    assert bodies == [["SET", "a", "1"], ["GET", "a"]]  # third never sent


def test_auto_mode_pipeline_supported_decides_on():
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append((str(request.url), body))
        if body == PROBE:
            return httpx.Response(200, json=[{"result": 0}])
        assert isinstance(body[0], list)
        return httpx.Response(200, json=[{"result": "OK"} for _ in body])

    store = make_auto_store(handler)
    assert store.pipeline_mode is None
    out = store.pipeline([["GET", "x"], ["GET", "y"]])
    assert out == ["OK", "OK"]
    assert store.pipeline_mode == "on"
    # the probe ran first (to /pipeline), then the real call, then no more probes
    assert seen[:2] == [(BASE + "/pipeline", PROBE),
                       (BASE + "/pipeline", [["GET", "x"], ["GET", "y"]])]
    store.pipeline([["SET", "a", "1"]])
    assert len(seen) == 3  # no re-probe on later calls


@pytest.mark.parametrize("status", [400, 403, 404, 405])
def test_auto_mode_gateway_rejects_pipeline_decides_off(status):
    state, seen = {}, []

    def handler(request):
        if str(request.url) == BASE + "/pipeline":
            return httpx.Response(status, text="gateway proxies individual "
                                                "commands only")
        cmd = json.loads(request.content)
        seen.append((str(request.url), cmd, request.headers.get("authorization")))
        if cmd[0] == "SET":
            state[cmd[1]] = cmd[2]
            return httpx.Response(200, json={"result": "OK"})
        if cmd[0] == "GET":
            return httpx.Response(200, json={"result": state.get(cmd[1])})
        return httpx.Response(200, json={"result": 0})

    store = make_auto_store(handler)
    out = store.pipeline([["SET", "k", "v"], ["GET", "k"]])
    assert out == ["OK", "v"]  # correct results, command by command
    assert store.pipeline_mode == "off"
    # every real request was a single POST {base}/, no Authorization header
    assert seen == [(BASE + "/", ["SET", "k", "v"], None),
                    (BASE + "/", ["GET", "k"], None)]


def test_auto_mode_200_non_list_payload_decides_off():
    def handler(request):
        return httpx.Response(200, json={"error": "use single commands"})

    store = make_auto_store(handler)
    with pytest.raises(SoulUnavailable):
        store.pipeline([["GET", "x"]])  # probe -> off; then the single fails
    assert store.pipeline_mode == "off"  # but the decision was made


@pytest.mark.parametrize("boom", [
    "transport",      # ConnectError from the transport
    500, 502, 503,     # upstream/gateway errors
    "badjson",        # 200 with an unparseable body
])
def test_auto_mode_probe_undecidable_raises_and_decides_nothing(boom):
    def handler(request):
        if boom == "transport":
            raise httpx.ConnectError("no route to host")
        if boom == "badjson":
            return httpx.Response(200, text="<html>not json")
        return httpx.Response(boom, text="unreachable-ish")

    store = make_auto_store(handler)
    with pytest.raises(SoulUnavailable):
        store.pipeline([["GET", "x"]])
    assert store.pipeline_mode is None  # undecided: probe again next call


def test_auto_mode_probe_transport_error_then_later_probe_decides():
    fail = [True]

    def handler(request):
        if fail[0]:
            raise httpx.ConnectError("no route to host")
        body = json.loads(request.content)
        if body == PROBE:
            return httpx.Response(200, json=[{"result": 0}])
        assert isinstance(body[0], list)
        return httpx.Response(200, json=[{"result": "OK"} for _ in body])

    store = make_auto_store(handler)
    with pytest.raises(SoulUnavailable):
        store.pipeline([["GET", "x"]])  # the store is unreachable
    assert store.pipeline_mode is None
    fail[0] = False  # the store comes back
    assert store.pipeline([["GET", "x"], ["GET", "y"]]) == ["OK", "OK"]
    assert store.pipeline_mode == "on"  # decided by the second probe only


# -- a Soul end to end over a gateway WITHOUT /pipeline -----------------------


def _tiny_emulator(fake, requests_log=None):
    """A MockTransport handler that emulates the Upstash REST surface the
    Sprites gateway exposes when it proxies INDIVIDUAL commands only:
    POST {base}/ -> fake.execute(cmd); POST {base}/pipeline -> 404."""

    def handler(request):
        if requests_log is not None:
            requests_log.append(
                (request.method, str(request.url), json.loads(request.content),
                 request.headers.get("authorization")))
        if str(request.url) == BASE + "/pipeline":
            return httpx.Response(
                404, text="the gateway proxies individual commands only")
        cmd = json.loads(request.content)
        assert isinstance(cmd, list) and isinstance(cmd[0], str), cmd
        try:
            return httpx.Response(200, json={"result": fake.execute(cmd)})
        except SoulUnavailable as e:
            return httpx.Response(200, json={"error": str(e)})

    return handler


def test_soul_over_gateway_without_pipeline_matches_fakeredis(tmp_path):
    """The whole reconcile/record/rollback lifecycle through UpstashRedis in
    auto mode against a gateway with NO /pipeline (backed by a FakeRedis)
    yields exactly the same outcomes as the same run over FakeRedis direct."""
    import shutil

    from helpers import SteadyClock, hash_events
    from spritesoul import FakeRedis, Soul

    def run(root, store):
        home = root / "home"
        clock = SteadyClock()
        soul = Soul(name="gus", local_dir=home, store=store, clock=clock)
        r0 = soul.reconcile()
        for n in range(3):
            soul.record("note", {"i": n})
        snap = root / "cp"
        shutil.copytree(home, snap)
        invites = [soul.record("invite", {"to": x}) for x in ("lisa", "bob")]
        shutil.rmtree(home)
        shutil.copytree(snap, home)
        s2 = Soul(name="gus", local_dir=home, store=store, clock=clock)
        r = s2.reconcile()
        lost = [(e.seq, e.kind, e.data) for e in r.lost_events]
        after = s2.record("after", {})
        s3 = Soul(name="gus", local_dir=home, store=store, clock=clock)
        r3 = s3.reconcile()
        return dict(newborn=r0.kind, boot=r.kind, lost=lost, r3=r3.kind,
                    after=after.seq, store=store)

    fake_direct = FakeRedis()
    direct = run(tmp_path / "direct", fake_direct)

    fake_via_gateway = FakeRedis()
    requests_log = []
    store = UpstashRedis(BASE, client=httpx.Client(
        transport=httpx.MockTransport(_tiny_emulator(fake_via_gateway,
                                                     requests_log))),
                         wire="json")
    via = run(tmp_path / "via-gateway", store)
    assert store.pipeline_mode == "off"  # the 404 probe decided single mode

    assert via["newborn"] == direct["newborn"] == "NEWBORN"
    assert via["boot"] == direct["boot"] == "ROLLED_BACK"
    assert via["r3"] == direct["r3"] == "COLD_WAKE"
    assert via["after"] == direct["after"]
    assert via["lost"] == direct["lost"]
    assert [seq for seq, *_ in via["lost"]] == [4, 5]
    assert via["lost"][0][2] == {"to": "lisa"} and via["lost"][1][2] == {"to": "bob"}
    # the two stores hold the same history (ids/boot_ids/restore_ids are
    # per-run uuids; restore_id is derived from them)
    def shape(fake):
        out = {}
        for s, v in hash_events(fake).items():
            data = {k: val for k, val in v["data"].items() if k != "restore_id"}
            out[s] = (v["kind"], data)
        return out
    assert shape(fake_via_gateway) == shape(fake_direct)
    # and the gateway saw only well-formed single POSTs (no Authorization):
    # the single /pipeline POST is the auto-mode probe itself
    assert requests_log
    probes = [r for r in requests_log if r[1] == BASE + "/pipeline"]
    singles = [r for r in requests_log if r[1] != BASE + "/pipeline"]
    assert len(probes) == 1 and probes[0][2] == PROBE
    assert singles
    for method, url, body, auth in singles:
        assert method == "POST" and url == BASE + "/" and auth is None
        assert isinstance(body, list) and isinstance(body[0], str)


def test_auto_probe_runs_once_across_threads():
    """M3A review: concurrent first calls share one probe (double-checked lock)."""
    import threading
    import time as _time

    probes = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/pipeline") and body == PROBE:
            probes.append(1)
            _time.sleep(0.05)  # widen the race window
            return httpx.Response(200, json=[{"result": None}])
        return httpx.Response(200, json=[{"result": "OK"} for _ in body])

    store = UpstashRedis("https://gw.test/upstash", client=httpx.Client(transport=httpx.MockTransport(handler)))
    threads = [threading.Thread(target=store.pipeline, args=([["SET", "k", "v"]],)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(probes) == 1 and store.pipeline_mode == "on"
