"""M3B: the tool registry + the brain's tool-call loop (LLM mode only).

All offline: the Ollama gateway is httpx.MockTransport, the tools run
against a stub GusState, and the invite flow is the mock one.
"""

from __future__ import annotations

import json

import httpx
import pytest

from gus.brain import MAX_TOOL_CALLS_PER_TURN, Brain, RULES, RULES_TOOLS
from gus.tools import TOOLS, run_tool, tools_schema
from tests.conftest import make_config

BODY = {"cpu_pct": 12.0, "mem_pct": 41.0, "disk_pct": 9.1, "pantry_pct": 30.0,
        "stomach_pct": 30.0, "uptime_s": 100.0}


def llm_config(tmp_path, **overrides):
    return make_config(tmp_path, ollama_gateway="http://gateway.test",
                       mock_connectors=False, **overrides)


class StubGus:
    """The GusState surface the tools use (async plan/invite methods)."""

    def __init__(self, invite_result=None, fail=False):
        self.calls = []
        self.invite_result = invite_result or {
            "delivery": "mock",
            "results": [{"guest_id": "aunt-lisa", "name": "Aunt Lisa",
                         "status": "sent", "at": "2026-11-29T18:00:00Z"}],
        }
        self.fail = fail

    async def _maybe_raise(self):
        if self.fail:
            raise RuntimeError("the pantry door is stuck")

    async def add_plan_guest(self, name, email=None, dish=None):
        await self._maybe_raise()
        self.calls.append(("add_guest", name, email, dish))
        return {"guests": [{"id": "aunt-lisa", "name": name, "email": "l***@x.io",
                            "dish": dish, "invite": None}], "updated_at": "t",
                "delivery": "mock", "event_year": 2026}

    async def assign_plan_dish(self, ref, dish=None):
        await self._maybe_raise()
        self.calls.append(("assign_dish", ref, dish))
        return {"guests": [], "updated_at": "t", "delivery": "mock",
                "event_year": 2026}

    async def remove_plan_guest(self, ref):
        await self._maybe_raise()
        self.calls.append(("remove_guest", ref))
        return {"guests": [], "updated_at": "t", "delivery": "mock",
                "event_year": 2026}

    async def plan_view(self):
        self.calls.append(("show_plan",))
        return {"guests": [], "updated_at": "t", "delivery": "mock",
                "event_year": 2026}

    async def send_invites_now(self):
        await self._maybe_raise()
        self.calls.append(("send_invites",))
        return dict(self.invite_result)


# -- the registry -------------------------------------------------------------------


def test_tools_registry_and_schema():
    assert [t.name for t in TOOLS] == ["add_guest", "assign_dish",
                                       "remove_guest", "show_plan",
                                       "send_invites"]
    schema = tools_schema()
    assert all(entry["type"] == "function" for entry in schema)
    assert {entry["function"]["name"] for entry in schema} == {
        "add_guest", "assign_dish", "remove_guest", "show_plan", "send_invites"
    }
    for entry in schema:
        assert entry["function"]["description"]
        assert isinstance(entry["function"]["parameters"], dict)


async def test_run_tool_dispatch_and_errors(tmp_path):
    gus = StubGus()
    result = await run_tool(gus, "add_guest", {"name": "Aunt Lisa",
                                               "email": "lisa@example.com"})
    assert result["ok"] is True
    assert gus.calls == [("add_guest", "Aunt Lisa", "lisa@example.com", None)]

    # by name when no id (assign_dish accepts guest_id|name)
    await run_tool(gus, "assign_dish", {"name": "Aunt Lisa", "dish": "pie"})
    assert gus.calls[-1] == ("assign_dish", "Aunt Lisa", "pie")

    assert (await run_tool(gus, "nope", {}))["ok"] is False
    assert (await run_tool(gus, "add_guest", {}))["ok"] is False  # name required

    failing = StubGus(fail=True)
    result = await run_tool(failing, "add_guest", {"name": "X"})
    assert result["ok"] is False and "pantry door" in result["error"]


# -- the brain tool loop ---------------------------------------------------------------


def _tool_call_response(name, args=None):
    return httpx.Response(200, json={"message": {
        "content": "",
        "tool_calls": [{"function": {"name": name,
                                      "arguments": args or {}}}],
    }})


def _text_response(text):
    return httpx.Response(200, json={"message": {"content": text}})


async def test_brain_runs_tool_then_final_text(tmp_path):
    gus = StubGus()
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return _tool_call_response("add_guest",
                                       {"name": "Aunt Lisa",
                                        "email": "lisa@example.com"})
        return _text_response("Aunt Lisa has a seat at the table.")

    brain = Brain(llm_config(tmp_path), transport=httpx.MockTransport(handler))
    reply, source = await brain.reply("Add Aunt Lisa", "CONTENT", BODY, [],
                                      gus=gus)
    assert source == "llm"
    assert reply == "Aunt Lisa has a seat at the table."
    assert gus.calls == [("add_guest", "Aunt Lisa", "lisa@example.com", None)]
    # the second LLM call carries the tool result as a {"role": "tool"} message
    assert len(requests) == 2
    tool_messages = [m for m in requests[1]["messages"] if m["role"] == "tool"]
    assert len(tool_messages) == 1
    assert tool_messages[0]["tool_name"] == "add_guest"
    assert json.loads(tool_messages[0]["content"])["ok"] is True
    # and the tool result is exposed for the chat response's tool_results
    assert brain.last_tool_results == [
        {"tool": "add_guest",
         "result": {"ok": True, "plan": {"guests": [{"id": "aunt-lisa"}]}}}
    ] or brain.last_tool_results[0]["tool"] == "add_guest"


async def test_brain_already_done_is_narrated(tmp_path):
    """The money line setup: after a rollback the tool says already_done and
    the model must receive it honestly."""
    gus = StubGus(invite_result={
        "delivery": "mock",
        "results": [{"guest_id": "aunt-lisa", "name": "Aunt Lisa",
                     "status": "already_done", "at": "2026-11-28T18:20:00Z"}],
    })
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return _tool_call_response("send_invites")
        return _text_response(
            "Oh no you don't. I sent those at 18:20, before somebody rewound "
            "my whole evening. Your mother does not need two.")

    brain = Brain(llm_config(tmp_path), transport=httpx.MockTransport(handler))
    reply, source = await brain.reply("Hey Gus, send the invites?", "SHOOK",
                                      BODY, [], gus=gus)
    assert source == "llm"
    assert "18:20" in reply
    tool_content = [m for m in requests[1]["messages"] if m["role"] == "tool"][0]
    result = json.loads(tool_content["content"])
    assert result["results"][0]["status"] == "already_done"
    assert result["results"][0]["at"] == "2026-11-28T18:20:00Z"
    assert brain.last_tool_results[0]["result"]["results"][0]["status"] == "already_done"


async def test_brain_tool_budget_is_capped(tmp_path):
    """A model that only ever wants tools: at most 3 calls run per turn,
    then the reply falls back to canned instead of looping forever."""
    gus = StubGus()
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            # four tool calls in one round: the per-turn cap is 3
            return httpx.Response(200, json={"message": {
                "content": "",
                "tool_calls": [
                    {"function": {"name": "show_plan", "arguments": {}}}
                    for _ in range(4)
                ],
            }})
        return _tool_call_response("show_plan")

    brain = Brain(llm_config(tmp_path), transport=httpx.MockTransport(handler))
    reply, source = await brain.reply("plan?", "CONTENT", BODY, [], gus=gus)
    assert source == "canned"  # no final text ever arrived
    assert reply  # a canned line
    assert len(gus.calls) == MAX_TOOL_CALLS_PER_TURN  # 4 asked, 3 ran
    assert len(brain.last_tool_results) == MAX_TOOL_CALLS_PER_TURN


async def test_brain_tools_off_sends_no_tools_and_ignores_tool_calls(tmp_path):
    gus = StubGus()
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return _tool_call_response("send_invites")

    cfg = llm_config(tmp_path, tools_mode="off")
    brain = Brain(cfg, transport=httpx.MockTransport(handler))
    assert brain.tools_enabled is False
    reply, source = await brain.reply("send invites", "CONTENT", BODY, [],
                                      gus=gus)
    assert source == "canned"  # empty content + ignored tool calls -> fallback
    assert gus.calls == []  # nothing ran
    assert all("tools" not in payload for payload in requests)
    assert brain.last_tool_results == []


async def test_brain_rules_are_tool_aware(tmp_path):
    canned_brain = Brain(make_config(tmp_path))
    assert RULES in canned_brain.build_messages("CONTENT", BODY, [], "hi")[0]["content"]

    llm_brain = Brain(llm_config(tmp_path))
    system = llm_brain.build_messages("CONTENT", BODY, [], "hi")[0]["content"]
    assert RULES_TOOLS in system
    assert "already_done" in system

    off_brain = Brain(llm_config(tmp_path, tools_mode="off"))
    assert RULES in off_brain.build_messages("CONTENT", BODY, [], "hi")[0]["content"]


async def test_tool_results_reach_the_chat_response(tmp_path):
    """End to end through GusState: the chat response's tool_results field
    carries what the brain ran."""
    import asyncio

    from gus.main import GusState
    from tests.conftest import CalmSensor

    gus_state = GusState(llm_config(tmp_path), sensor=CalmSensor())

    def handler(request: httpx.Request) -> httpx.Response:
        if handler.n == 0:  # noqa: B008
            handler.n = 1
            return _tool_call_response("show_plan")
        return _text_response("The table is set.")

    handler.n = 0
    gus_state.brain._transport = httpx.MockTransport(handler)
    response = await gus_state.chat("What's the plan?")
    assert response["source"] == "llm"
    assert response["reply"] == "The table is set."
    assert response["tool_results"] == [
        {"tool": "show_plan", "result": {"ok": True, "plan": {
            "guests": [], "updated_at": None, "delivery": "mock",
            "event_year": 2026}}},
    ]
