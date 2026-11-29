"""Brain tests: canned fallback, LLM call via httpx MockTransport (no real
network), prompt structure, canned line table."""

from __future__ import annotations

import json

import httpx
import pytest

from gus.brain import Brain, CANNED, MOOD_MODIFIERS
from tests.conftest import make_config

BODY = {"cpu_pct": 12.0, "mem_pct": 41.0, "disk_pct": 9.1, "pantry_pct": 86.0,
        "stomach_pct": 86.0, "uptime_s": 100.0}
HISTORY = [
    {"role": "user", "text": "hi"},
    {"role": "gus", "text": "hello"},
]


def llm_config(tmp_path, gateway="http://gateway.test", **overrides):
    return make_config(tmp_path, ollama_gateway=gateway, mock_connectors=False, **overrides)


def ok_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"message": {"content": " Turkey's in the oven. "}})


async def test_canned_mode_when_gateway_unset(tmp_path):
    cfg = make_config(tmp_path)  # gateway None
    brain = Brain(cfg)
    assert brain.mode == "canned"
    assert brain.model_name is None
    reply, source = await brain.reply("hello", "CONTENT", BODY, HISTORY)
    assert source == "canned"
    assert reply


async def test_canned_mode_when_mock_connectors(tmp_path):
    cfg = make_config(tmp_path, ollama_gateway="http://gateway.test", mock_connectors=True)
    brain = Brain(cfg)
    assert brain.mode == "canned"
    reply, source = await brain.reply("hello", "CONTENT", BODY, HISTORY)
    assert source == "canned"


async def test_llm_mode_properties(tmp_path):
    cfg = llm_config(tmp_path)
    brain = Brain(cfg)
    assert brain.mode == "llm"
    assert brain.model_name == "llama3.2"


async def test_llm_success(tmp_path):
    cfg = llm_config(tmp_path)
    brain = Brain(cfg, transport=httpx.MockTransport(ok_handler))
    reply, source = await brain.reply("who's bringing pie?", "CONTENT", BODY, HISTORY)
    assert source == "llm"
    assert reply == "Turkey's in the oven."


async def test_llm_request_shape(tmp_path):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["payload"] = json.loads(request.content)
        return ok_handler(request)

    cfg = llm_config(tmp_path)
    brain = Brain(cfg, transport=httpx.MockTransport(handler))
    await brain.reply("hello", "STUFFED", BODY, HISTORY)
    assert seen["url"] == "http://gateway.test/api/chat"
    payload = seen["payload"]
    assert payload["model"] == "llama3.2"
    assert payload["stream"] is False
    # tools default ON in LLM mode (GUS_TOOLS=auto): the registry is sent
    from gus.tools import tools_schema
    assert payload["tools"] == tools_schema()
    assert [t["function"]["name"] for t in payload["tools"]] == [
        "add_guest", "assign_dish", "remove_guest", "show_plan", "send_invites",
    ]
    messages = payload["messages"]
    assert messages[0]["role"] == "system"
    assert messages[-1] == {"role": "user", "content": "hello"}
    # history mapped: user -> user, gus -> assistant
    assert {"role": "user", "content": "hi"} in messages
    assert {"role": "assistant", "content": "hello"} in messages


async def test_llm_500_falls_back_to_canned(tmp_path):
    def handler(request):
        return httpx.Response(500, text="boom")
    cfg = llm_config(tmp_path)
    brain = Brain(cfg, transport=httpx.MockTransport(handler))
    reply, source = await brain.reply("hello", "CONTENT", BODY, HISTORY)
    assert source == "canned"
    assert reply in CANNED["CONTENT"]


async def test_llm_bad_json_falls_back_to_canned(tmp_path):
    def handler(request):
        return httpx.Response(200, text="<html>not json</html>")
    cfg = llm_config(tmp_path)
    brain = Brain(cfg, transport=httpx.MockTransport(handler))
    reply, source = await brain.reply("hello", "CONTENT", BODY, HISTORY)
    assert source == "canned"


async def test_llm_empty_content_falls_back_to_canned(tmp_path):
    def handler(request):
        return httpx.Response(200, json={"message": {"content": "   "}})
    cfg = llm_config(tmp_path)
    brain = Brain(cfg, transport=httpx.MockTransport(handler))
    reply, source = await brain.reply("hello", "CONTENT", BODY, HISTORY)
    assert source == "canned"


async def test_llm_missing_message_key_falls_back_to_canned(tmp_path):
    def handler(request):
        return httpx.Response(200, json={"result": "weird"})
    cfg = llm_config(tmp_path)
    brain = Brain(cfg, transport=httpx.MockTransport(handler))
    reply, source = await brain.reply("hello", "CONTENT", BODY, HISTORY)
    assert source == "canned"


async def test_llm_timeout_falls_back_to_canned(tmp_path):
    def handler(request):
        raise httpx.ReadTimeout("timed out")
    cfg = llm_config(tmp_path, llm_timeout_s=0.001)
    brain = Brain(cfg, transport=httpx.MockTransport(handler))
    reply, source = await brain.reply("hello", "HEATED", BODY, HISTORY)
    assert source == "canned"
    assert reply in CANNED["HEATED"]


async def test_llm_connect_error_falls_back_to_canned(tmp_path):
    def handler(request):
        raise httpx.ConnectError("refused")
    cfg = llm_config(tmp_path)
    brain = Brain(cfg, transport=httpx.MockTransport(handler))
    reply, source = await brain.reply("hello", "GROGGY", BODY, HISTORY)
    assert source == "canned"
    assert reply in CANNED["GROGGY"]


async def test_consecutive_canned_replies_differ(tmp_path):
    brain = Brain(make_config(tmp_path))
    for mood in CANNED:
        first = await brain.reply("hi", mood, BODY, [])
        second = await brain.reply("hi again", mood, BODY, [])
        assert first[0] != second[0]


async def test_canned_lines_table_complete():
    assert set(CANNED) == set(MOOD_MODIFIERS)
    for mood, lines in CANNED.items():
        assert len(lines) >= 3, f"mood {mood} needs >= 3 canned lines"
        assert all(isinstance(line, str) and line for line in lines)


def test_build_messages_structure(tmp_path):
    brain = Brain(make_config(tmp_path))
    history = [
        {"role": "user", "text": f"u{i}"} if i % 2 == 0 else {"role": "gus", "text": f"g{i}"}
        for i in range(20)
    ]
    messages = brain.build_messages("STUFFED", BODY, history, "feed me")
    assert messages[0]["role"] == "system"
    system = messages[0]["content"]
    assert "Uncle Gus" in system
    assert "stomach 86%" in system
    assert "temper 12%" in system
    assert "heartbeat 41%" in system
    assert MOOD_MODIFIERS["STUFFED"] in system
    assert "3 sentences" in system
    # only the last 8 history entries make it into the prompt
    history_roles = [m for m in messages[1:-1]]
    assert len(history_roles) == 8
    assert history_roles[0]["content"] == "u12"
    assert history_roles[-1]["content"] == "g19"
    assert messages[-1] == {"role": "user", "content": "feed me"}
    # gus messages map to assistant role
    assert history_roles[1]["role"] == "assistant"


def test_build_messages_empty_history(tmp_path):
    brain = Brain(make_config(tmp_path))
    messages = brain.build_messages("CONTENT", BODY, [], "hello")
    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert messages[1] == {"role": "user", "content": "hello"}
