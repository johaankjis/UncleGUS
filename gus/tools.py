"""Gus's dinner-planning tools for Ollama tool calling (M3B contract B4).

One registry: each tool has a `name`, a `description`, a JSON-schema
`parameters` and an async `handler(gus, **args) -> dict`. The brain runs
them in a loop when it is in LLM mode with tools enabled (GUS_TOOLS, default
`auto`). Real-world side effects (the invites) go through spritesoul.once()
inside the handler chain -- never directly.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("gus.tools")


class Tool:
    def __init__(self, name, description, parameters, handler):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.handler = handler


def _guest_result_error(exc) -> dict[str, Any]:
    from .plan import PlanError

    if isinstance(exc, PlanError):
        return {"ok": False, "error": str(exc), "status_code": exc.status_code}
    return {"ok": False, "error": str(exc)}


async def _add_guest(gus, name, email=None, dish=None):
    try:
        plan = await gus.add_plan_guest(name, email=email, dish=dish)
        return {"ok": True, "plan": plan}
    except Exception as e:  # noqa: BLE001 - tool results report failures
        return _guest_result_error(e)


async def _assign_dish(gus, guest_id=None, name=None, dish=None):
    ref = guest_id if guest_id else name
    if not ref:
        return {"ok": False, "error": "guest_id or name is required"}
    try:
        plan = await gus.assign_plan_dish(ref, dish)
        return {"ok": True, "plan": plan}
    except Exception as e:  # noqa: BLE001
        return _guest_result_error(e)


async def _remove_guest(gus, guest_id=None, name=None):
    ref = guest_id if guest_id else name
    if not ref:
        return {"ok": False, "error": "guest_id or name is required"}
    try:
        plan = await gus.remove_plan_guest(ref)
        return {"ok": True, "plan": plan}
    except Exception as e:  # noqa: BLE001
        return _guest_result_error(e)


async def _show_plan(gus):
    plan = await gus.plan_view()
    return {"ok": True, "plan": plan}


async def _send_invites(gus):
    result = await gus.send_invites_now()
    return {"ok": True, **result}


TOOLS: tuple[Tool, ...] = (
    Tool(
        name="add_guest",
        description=(
            "Add a guest to the Thanksgiving plan. Optionally set their "
            "email address (needed for invitations) and the dish they bring."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Guest name, 1-60 characters"},
                "email": {"type": "string", "description": "Optional email address"},
                "dish": {"type": "string", "description": "Optional dish they bring"},
            },
            "required": ["name"],
        },
        handler=_add_guest,
    ),
    Tool(
        name="assign_dish",
        description="Assign (or change, or clear) the dish a guest brings.",
        parameters={
            "type": "object",
            "properties": {
                "guest_id": {"type": "string", "description": "Guest id (preferred)"},
                "name": {"type": "string", "description": "Guest name, if no id"},
                "dish": {"type": "string", "description": "The dish; empty string clears it"},
            },
            "required": ["dish"],
        },
        handler=_assign_dish,
    ),
    Tool(
        name="remove_guest",
        description="Remove a guest from the plan. Already-sent invitations stay sent.",
        parameters={
            "type": "object",
            "properties": {
                "guest_id": {"type": "string", "description": "Guest id (preferred)"},
                "name": {"type": "string", "description": "Guest name, if no id"},
            },
        },
        handler=_remove_guest,
    ),
    Tool(
        name="show_plan",
        description="Show the current plan: guests, dishes and invite status.",
        parameters={"type": "object", "properties": {}},
        handler=_show_plan,
    ),
    Tool(
        name="send_invites",
        description=(
            "Send the dinner invitation to every guest with an email "
            "address. Idempotent and rollback-safe: a guest already invited "
            "comes back 'already_done' with the original date and is NEVER "
            "mailed twice."
        ),
        parameters={"type": "object", "properties": {}},
        handler=_send_invites,
    ),
)

TOOL_BY_NAME = {tool.name: tool for tool in TOOLS}


def tools_schema() -> list[dict[str, Any]]:
    """The Ollama/OpenAI `tools` list for the registry."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        }
        for tool in TOOLS
    ]


async def run_tool(gus, name: str, args: dict | None) -> dict[str, Any]:
    """Run one tool by name. Unknown tool or bad arguments return an honest
    error dict -- they never raise into the brain's loop."""
    tool = TOOL_BY_NAME.get(str(name))
    if tool is None:
        return {"ok": False, "error": f"unknown tool {name!r}"}
    kwargs = args if isinstance(args, dict) else {}
    try:
        result = await tool.handler(gus, **kwargs)
    except TypeError as e:
        return {"ok": False, "error": f"bad arguments for {tool.name}: {e}"}
    except Exception as e:  # noqa: BLE001 - tool failures are narrated, not raised
        logger.warning("tool %s failed: %s", tool.name, e)
        return _guest_result_error(e)
    return result if isinstance(result, dict) else {"ok": False, "error": "bad result"}
