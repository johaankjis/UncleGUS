"""API contract tests against docs/M1_CONTRACT.md, using FastAPI TestClient.

All tests run offline with mock connectors; the LLM is never contacted.
"""

from __future__ import annotations

import re

import pytest

from gus.body import MOODS
from tests.conftest import TS_RE, make_client, make_config

STATE_KEYS = {
    "mood", "mood_reason", "vitals", "raw", "activity", "speech",
    "awake_since", "last_wake", "last_chat_at", "brain", "seq",
    "rollback", "rollback_history", "plan", "lessons", "degraded", "memory",
    "family", "server_time",
}
CHAT_KEYS = {"reply", "source", "mood", "tool_results", "state"}
HISTORY_MESSAGE_KEYS = {"role", "text", "ts", "mood", "source", "recovered", "restore_id"}
RESTORE_KEYS = {"restore_id", "detected_at", "from_seq", "to_seq",
                "lost_count", "lost_kinds", "diverged"}


def assert_state_shape(state):
    assert set(state) == STATE_KEYS
    assert state["mood"] in MOODS
    assert isinstance(state["mood_reason"], str) and state["mood_reason"]
    assert set(state["vitals"]) == {"stomach", "temper", "heartbeat"}
    for key, value in state["vitals"].items():
        assert isinstance(value, float)
        assert 0.0 <= value <= 1.0
    assert set(state["raw"]) == {
        "cpu_pct", "mem_pct", "disk_pct", "pantry_pct", "stomach_pct", "uptime_s"
    }
    for key, value in state["raw"].items():
        assert isinstance(value, float)
        if key == "uptime_s":
            assert value >= 0.0
        else:
            assert 0.0 <= value <= 100.0
    # activity follows the mood per contract
    if state["mood"] == "DROWSY":
        assert state["activity"] == "on_couch"
    elif state["mood"] == "GROGGY":
        assert state["activity"] == "waking"
    else:
        assert state["activity"] == "at_table"
    assert isinstance(state["speech"], str) and state["speech"]
    assert re.match(TS_RE, state["awake_since"])
    assert re.match(TS_RE, state["server_time"])
    assert set(state["last_wake"]) == {"kind", "slept_s"}
    assert state["last_wake"]["kind"] in ("cold", "warm")
    if state["last_wake"]["kind"] == "cold":
        assert state["last_wake"]["slept_s"] is None
    else:
        assert isinstance(state["last_wake"]["slept_s"], (int, float))
    assert state["last_chat_at"] is None or re.match(TS_RE, state["last_chat_at"])
    assert set(state["brain"]) == {"mode", "model"}
    assert state["brain"]["mode"] in ("llm", "canned")
    if state["brain"]["mode"] == "canned":
        assert state["brain"]["model"] is None
    # M2 memory fields (docs/M2_CONTRACT.md, State API additions)
    assert isinstance(state["seq"], int) and state["seq"] >= 0
    rb = state["rollback"]
    assert set(rb) == {"detected", "active", "detected_at", "lost", "restore_id", "diverged"}
    assert isinstance(rb["detected"], bool) and isinstance(rb["active"], bool)
    for item in rb["lost"]:
        assert set(item) == {"seq", "kind", "label"}
    assert all(isinstance(x, str) for x in state["lessons"])
    assert isinstance(state["degraded"], bool)
    assert set(state["memory"]) == {"soul", "backend", "external", "boot"}
    # M3B: permanent rollback history (independent of the new-rollback object)
    assert isinstance(state["rollback_history"], list)
    for rec in state["rollback_history"]:
        assert set(rec) == RESTORE_KEYS
        assert isinstance(rec["lost_kinds"], list)
        assert isinstance(rec["diverged"], bool)
    # M3B: the real plan view (masked emails, ledger invite status)
    plan = state["plan"]
    assert set(plan) == {"guests", "updated_at", "delivery", "event_year"}
    assert plan["delivery"] in ("mock", "resend")
    assert isinstance(plan["event_year"], int) and plan["event_year"] >= 2026
    assert plan["updated_at"] is None or re.match(TS_RE, plan["updated_at"])
    for guest in plan["guests"]:
        assert set(guest) == {"id", "name", "email", "dish", "invite"}
        assert guest["invite"] is None or set(guest["invite"]) == {"status", "at"}
        assert guest["invite"] is None or guest["invite"]["status"] in ("done", "started", "failed")
        assert guest["email"] is None or "***" in guest["email"]
    assert state["family"] == []


def test_health(api):
    response = api.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_state_shape(api):
    response = api.get("/api/state")
    assert response.status_code == 200
    assert_state_shape(response.json())


def test_state_mood_reason_and_speech_before_chat(api):
    state = api.get("/api/state").json()
    assert state["mood_reason"]
    assert state["speech"]
    assert state["last_chat_at"] is None


def test_state_canned_brain_mode(api):
    state = api.get("/api/state").json()
    assert state["brain"] == {"mode": "canned", "model": None}


def test_groggy_at_startup(tmp_path):
    cfg = make_config(tmp_path, groggy_s=45.0)
    with make_client(cfg) as client:
        state = client.get("/api/state").json()
        assert state["mood"] == "GROGGY"
        assert state["activity"] == "waking"
        assert state["last_wake"] == {"kind": "cold", "slept_s": None}
        assert re.match(TS_RE, state["awake_since"])


def test_chat_valid(api):
    response = api.post("/api/chat", json={"message": "Hi Gus, who's bringing the pie?"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == CHAT_KEYS
    assert isinstance(body["reply"], str) and body["reply"]
    assert body["source"] == "canned"
    assert body["mood"] in MOODS
    assert body["tool_results"] == []
    assert_state_shape(body["state"])
    # state taken after the reply: speech is the reply itself
    assert body["state"]["speech"] == body["reply"]


def test_chat_trims_message(api):
    response = api.post("/api/chat", json={"message": "  hello there  "})
    assert response.status_code == 200
    history = api.get("/api/history").json()["messages"]
    assert history[0]["text"] == "hello there"


def test_chat_message_trimmed_to_2000_is_accepted(api):
    response = api.post("/api/chat", json={"message": "a" * 1999 + " "})
    assert response.status_code == 200


def test_chat_empty_message_is_422(api):
    response = api.post("/api/chat", json={"message": ""})
    assert response.status_code == 422
    assert "detail" in response.json()


def test_chat_whitespace_message_is_422(api):
    response = api.post("/api/chat", json={"message": "   \n\t "})
    assert response.status_code == 422
    assert "detail" in response.json()


def test_chat_missing_field_is_422(api):
    response = api.post("/api/chat", json={})
    assert response.status_code == 422
    assert "detail" in response.json()


def test_chat_too_long_message_is_422(api):
    response = api.post("/api/chat", json={"message": "a" * 2001})
    assert response.status_code == 422
    assert "detail" in response.json()


def test_chat_invalid_json_is_422(api):
    response = api.post("/api/chat", content=b"{not json", headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert "detail" in response.json()


def test_chat_non_string_message_is_422(api):
    response = api.post("/api/chat", json={"message": 12345})
    assert response.status_code == 422


def test_chat_clears_drowsy(tmp_path):
    cfg = make_config(tmp_path, drowsy_after_s=0.3)
    with make_client(cfg) as client:
        import time as _time
        _time.sleep(0.6)  # idle past GUS_DROWSY_AFTER
        state = client.get("/api/state").json()
        assert state["mood"] == "DROWSY"
        assert state["activity"] == "on_couch"
        response = client.post("/api/chat", json={"message": "wake up!"})
        assert response.status_code == 200
        assert response.json()["state"]["mood"] != "DROWSY"
        assert response.json()["state"]["activity"] == "at_table"
        # and the state endpoint reflects it too
        state = client.get("/api/state").json()
        assert state["mood"] != "DROWSY"


def test_history_empty(api):
    response = api.get("/api/history")
    assert response.status_code == 200
    assert response.json() == {"messages": []}


def test_history_records_both_sides(api):
    api.post("/api/chat", json={"message": "first"})
    api.post("/api/chat", json={"message": "second"})
    response = api.get("/api/history")
    assert response.status_code == 200
    messages = response.json()["messages"]
    assert len(messages) == 4
    for entry in messages:
        assert set(entry) == HISTORY_MESSAGE_KEYS
        assert re.match(TS_RE, entry["ts"])
        assert entry["mood"] in MOODS
    assert messages[0]["role"] == "user"
    assert messages[0]["text"] == "first"
    assert messages[0]["source"] is None
    assert messages[1]["role"] == "gus"
    assert messages[1]["source"] == "canned"
    assert messages[1]["text"]  # a reply exists
    assert messages[2]["role"] == "user"
    assert messages[2]["text"] == "second"
    assert messages[3]["role"] == "gus"


def test_history_capped_at_50(api):
    for i in range(30):
        response = api.post("/api/chat", json={"message": f"msg {i}"})
        assert response.status_code == 200
    messages = api.get("/api/history").json()["messages"]
    assert len(messages) == 50
    # 60 messages total; the newest 50 start at index 10 = user message of chat 6
    assert messages[0]["role"] == "user"
    assert messages[0]["text"] == "msg 5"
    assert messages[-1]["role"] == "gus"
    texts = [m["text"] for m in messages if m["role"] == "user"]
    assert texts[0] == "msg 5"
    assert texts[-1] == "msg 29"


def test_chat_updates_state_last_chat_at_and_speech(api):
    before = api.get("/api/state").json()
    assert before["last_chat_at"] is None
    api.post("/api/chat", json={"message": "hello"})
    after = api.get("/api/state").json()
    assert re.match(TS_RE, after["last_chat_at"])
    assert after["speech"]


def test_state_updates_over_time(slow_api):
    first = slow_api.get("/api/state").json()
    import time as _time
    _time.sleep(0.5)
    second = slow_api.get("/api/state").json()
    assert second["server_time"] >= first["server_time"]
    assert second["raw"]["uptime_s"] >= 0.0


def test_static_web_mounted(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<html><body>Gus room</body></html>")
    cfg = make_config(tmp_path)
    with make_client(cfg, web_dir=web) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert b"Gus room" in response.content
        # API routes still win over the static mount
        assert client.get("/api/health").json() == {"ok": True}


def test_static_web_absent_still_serves_api(tmp_path):
    cfg = make_config(tmp_path)
    missing = tmp_path / "no-web"
    with make_client(cfg, web_dir=missing) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/").status_code == 404


def test_chat_never_5xx_when_llm_fails(tmp_path):
    """LLM configured but broken: chat still returns 200 with a canned reply."""
    import httpx

    from gus.brain import Brain

    cfg = make_config(
        tmp_path, ollama_gateway="http://gateway.test", mock_connectors=False,
        llm_timeout_s=0.01,
    )

    def boom(request):
        raise httpx.ConnectError("down")

    brain = Brain(cfg, transport=httpx.MockTransport(boom))
    with make_client(cfg, brain=brain) as client:
        response = client.post("/api/chat", json={"message": "you there?"})
        assert response.status_code == 200
        body = response.json()
        assert body["source"] == "canned"
        assert body["reply"]


def test_state_with_real_sensors(tmp_path):
    """The real BodySensor feeds /api/state with in-range numbers (mood not asserted)."""
    from gus.body import BodySensor

    cfg = make_config(tmp_path)
    with make_client(cfg, sensor=BodySensor(cfg)) as client:
        state = client.get("/api/state").json()
    for key in ("cpu_pct", "mem_pct", "disk_pct", "pantry_pct", "stomach_pct"):
        assert 0.0 <= state["raw"][key] <= 100.0
    assert state["raw"]["mem_pct"] > 0.0 and state["raw"]["uptime_s"] > 0.0
    for key in ("stomach", "temper", "heartbeat"):
        assert 0.0 <= state["vitals"][key] <= 1.0
