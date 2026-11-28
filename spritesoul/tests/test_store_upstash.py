"""UpstashRedis: request/response format and error mapping, all offline via
httpx.MockTransport (no network, no sleeps)."""

import json

import httpx
import pytest

from spritesoul import SoulUnavailable, UpstashRedis

BASE = "https://api.sprites.dev/v1/gateway/upstash/conn123"


def make_store(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return UpstashRedis(BASE, client=client)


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
    store = UpstashRedis(BASE + "/", client=client)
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
        transport=httpx.MockTransport(handler)))
    soul = Soul(name="gus", local_dir=tmp_path / "home", store=store,
                clock=SteadyClock())
    r = soul.reconcile()
    assert r.kind == "NEWBORN"
    assert state["soul:gus:boot"] == soul.boot_id
