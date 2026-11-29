"""Regression tests for the M1 independent review findings."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from gus.brain import Brain
from gus.config import DEFAULT_LLM_TIMEOUT_S, DEFAULT_STOMACH_BYTES, DEFAULT_TICK_S, Config
from gus.main import GusState
from tests.conftest import make_client, make_config


@pytest.mark.parametrize("value", ["0", "-2", "abc"])
def test_non_positive_or_bad_config_falls_back(monkeypatch, value):
    for name in ("GUS_TICK_S", "GUS_LLM_TIMEOUT", "GUS_STOMACH_BYTES"):
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GUS_GROGGY_S", "-5")
    cfg = Config.from_env()
    assert cfg.tick_s == DEFAULT_TICK_S
    assert cfg.llm_timeout_s == DEFAULT_LLM_TIMEOUT_S
    assert cfg.stomach_bytes == DEFAULT_STOMACH_BYTES
    assert cfg.groggy_s == 0.0


def test_config_reads_env(monkeypatch):
    monkeypatch.setenv("OLLAMA_GATEWAY", "http://gw.example")
    monkeypatch.setenv("GUS_MODEL", "gus-model")
    monkeypatch.setenv("MOCK_CONNECTORS", "0")
    monkeypatch.setenv("GUS_TICK_S", "0.5")
    cfg = Config.from_env()
    assert cfg.brain_mode == "llm" and cfg.model == "gus-model" and cfg.tick_s == 0.5


def _ollama_transport(seen):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "Pass the gravy, kiddo."}})
    return httpx.MockTransport(handler)


def test_chat_llm_success_through_api(tmp_path):
    seen = []
    cfg = make_config(tmp_path, ollama_gateway="http://ollama.test", mock_connectors=False, model="m1")
    with make_client(cfg, brain=Brain(cfg, transport=_ollama_transport(seen))) as client:
        body = client.post("/api/chat", json={"message": "Who's bringing pie?"}).json()
        state = client.get("/api/state").json()
    assert body["source"] == "llm" and body["reply"] == "Pass the gravy, kiddo."
    assert state["brain"] == {"mode": "llm", "model": "m1"}
    assert seen[0]["model"] == "m1" and seen[0]["stream"] is False
    # M3B: tools are on by default in LLM mode (GUS_TOOLS=auto)
    assert [t["function"]["name"] for t in seen[0]["tools"]][0] == "add_guest"
    assert seen[0]["messages"][-1] == {"role": "user", "content": "Who's bringing pie?"}


class _SlowFirstBrain:
    """First reply is slow, second is fast: without serialization they would interleave."""

    mode, model_name = "canned", None

    def __init__(self):
        self.calls = 0

    async def reply(self, message, mood, body, history, memory=None, gus=None):
        self.calls += 1
        await asyncio.sleep(0.05 if self.calls == 1 else 0)
        return f"re: {message}", "canned"


def test_concurrent_chats_keep_history_ordered(tmp_path):
    gus = GusState(make_config(tmp_path), brain=_SlowFirstBrain())

    async def run():
        await asyncio.gather(gus.chat("first"), gus.chat("second"))

    asyncio.run(run())
    texts = [m["text"] for m in gus.history]
    assert texts == ["first", "re: first", "second", "re: second"]
    assert gus.speech == "re: second"
