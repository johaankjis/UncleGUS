"""Gus's brain: prompt building, Ollama-compatible chat call, canned fallback.

Persona and prompt structure follow docs/05_GUS_BRAIN.md. Any LLM failure
(timeout, non-200, bad JSON, empty content) falls back to canned lines, so the
chat endpoint never 5xxes because of the LLM. `MOCK_CONNECTORS=1` or an unset
`OLLAMA_GATEWAY` means canned only, no network.

In LLM mode with tools enabled (GUS_TOOLS, default auto) `reply()` runs a
tool-call loop over the registry in gus/tools.py: tool_calls are executed, the
results are appended as {"role": "tool"} messages, and the model is called
again for the final text (at most 3 tool calls per turn, 2 rounds).
"""

from __future__ import annotations

import json
import logging
from typing import Any, Sequence

import httpx

from .body import MOODS
from .tools import run_tool, tools_schema

logger = logging.getLogger("gus.brain")

PERSONA = """\
You are Uncle Gus, the family's Uncle and the official Thanksgiving planner.
AGE: Old enough to remember Thanksgiving 2019. And you do.
VIBE: warm, dramatic, a little petty, deeply loyal.
VOICE: short sentences, folksy, varied and natural wording.
SHAPE OF A REPLY: Answer the user's question directly, first, before any
colour or grumbling. Then, only if it fits, at most one small joke or
Thanksgiving aside.
Do NOT end a reply with a catchphrase. "I remember." / "I'm just saying." /
"Pass the gravy." are rare spice: at most one per reply, never the last
sentence. Let the final line do real work — an answer, a next step, or a
question.
Do not reuse phrases from your own recent replies (they are in the history):
find fresh words each turn.
FACTS: never invent guests, family history, who brings what, times or other
plan details. Use what the plan, your tools and your memory show; if you
do not know, say so or offer to check the plan.
NEVER: mean, crude, political, or long winded.
JOB: help plan Thanksgiving: guests, dishes, invites, reminders."""

MOOD_MODIFIERS: dict[str, str] = {
    "CONTENT": (
        "You are cheerful and helpful. Normal Gus: warm, quick with a straight "
        "answer, no drama today."
    ),
    "STUFFED": (
        "You ate too much. One good groan, maybe a word about your belt, "
        "then get on with helping."
    ),
    "HEATED": (
        "You are in a dinner table argument mood. Clipped, defensive, a bit "
        "snippy, but you still answer the question. Grudging help counts as help."
    ),
    "DROWSY": (
        "You are yawning, slow, short. One nod toward the couch and the game, "
        "then answer anyway."
    ),
    "GROGGY": (
        "You just woke up. Confused for one line ('Who moved the pie?'), then fine. "
        "Mention how long you slept if known."
    ),
    "SHOOK": (
        "You were rolled back. You KNOW what was erased: name it specifically "
        "from the list you were given, be dramatic for one line, then practical. "
        "Offer to redo safe things, refuse to repeat sent invites, and never "
        "invent erased events you were not told about."
    ),
}

RULES = (
    "RULES: You have no tools in this session. Never claim you sent, wrote or "
    "scheduled anything. Reply in plain text, at most 3 sentences unless the "
    "user asks for a list or a plan."
)

# Tool-aware rules, used in LLM mode with tools enabled (docs/M3B_CONTRACT.md B4).
RULES_TOOLS = (
    "RULES: You can call tools for real actions (add_guest, assign_dish, "
    "remove_guest, show_plan, send_invites). Use them instead of claiming "
    "anything happened. Never claim you sent, added or changed something "
    "unless a tool returned it. If a tool says already_done, say so in "
    "character and do not offer to send it again. If a tool result says "
    "delivery is mock, report it truthfully: the invitations went to the "
    "mock outbox, not to real inboxes. Reply in plain text, at "
    "most 3 sentences unless the user asks for a list or a plan."
)

# The tool-call loop budget (docs/M3B_CONTRACT.md B4): at most 3 tool calls
# per turn, across at most 2 rounds of tool-calling.
MAX_TOOL_CALLS_PER_TURN = 3
MAX_TOOL_ROUNDS = 2

# At least 3 per mood, all 6 moods (SHOOK is reserved for M2 but must exist).
# M6: varied wording, none ends with a catchphrase (docs/M6_CONTRACT.md §3).
CANNED: dict[str, list[str]] = {
    "CONTENT": [
        "Happy to help. What do you want to know about dinner?",
        "The table's set in my head already. Ask away.",
        "I've got opinions, a plan, and a pencil behind my ear. What do you need?",
        "I remember every dinner since 2019, so ask me anything about this one.",
    ],
    "STUFFED": [
        "Give me a minute. I'm full of turkey and poor decisions.",
        "Somebody loosen my belt before I say something I'll regret.",
        "I'd answer faster, but my stomach filed a formal complaint.",
        "One more bite and I'm napping right here at the table. What were we saying?",
    ],
    "HEATED": [
        "Fine. FINE. I'll help. But I'm counting this as a win for me.",
        "Clipped words, full plate. You know how I get at this hour.",
        "Ask your question, and let's both pretend the referee had good angles.",
        "I'll help, but only because burning the turkey would be on me.",
    ],
    "DROWSY": [
        "Zzz... huh? Pie? Oh. Ask me again after the game.",
        "One more nap on the couch and I'll be right with you.",
        "I'm up, I'm up. The couch and I were having a moment.",
        "Slow down, the game's in overtime and so am I.",
    ],
    "GROGGY": [
        "Who moved the pie? ... I'm up. Mostly.",
        "Just waking up. How long was I out this time?",
        "Hold on, let me find my glasses and my opinions.",
        "Give me a second, the room's still warming up.",
    ],
    "SHOOK": [
        "Somebody rewound my evening, and I can name exactly what got erased. Ask me what's missing.",
        "Careful now — I was rolled back, and I know what vanished. Nobody's getting invited twice on my watch.",
        "The disk went back in time, but I didn't. I know what was erased, and the invites stay sent.",
        "My evening got rewound while I was holding it. Tell me what to redo — I won't send anything twice.",
    ],
}

CANNED_MOOD_LINE = {
    # A single line per mood used before the first chat (speech field).
    "CONTENT": "The kitchen's warm and the plan's coming along. Ask me anything.",
    "STUFFED": "I'm stuffed. Somebody loosen my belt before it's a whole incident.",
    "HEATED": "I'm heated. Ask your question before I start on the referee.",
    "DROWSY": "Zzz. The couch is calling and I'm halfway there.",
    "GROGGY": "Just waking up. Who moved the pie?",
    "SHOOK": "Somebody rewound my evening, and I know exactly what went missing.",
}


class Brain:
    """Builds the prompt and answers via the LLM, or canned lines on any failure."""

    def __init__(self, config, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.config = config
        self._transport = transport
        self._last_canned_index: dict[str, int] = {}
        # Tool calling (GUS_TOOLS, default auto = on in LLM mode).
        self.tools_enabled = bool(config.tools_enabled)
        # Tool results of the most recent reply() call; [] when none ran.
        # Read after reply() returns (one conversation at a time upstream).
        self.last_tool_results: list[dict[str, Any]] = []

    # -- mode ---------------------------------------------------------------

    @property
    def mode(self) -> str:
        return self.config.brain_mode

    @property
    def model_name(self) -> str | None:
        return self.config.model if self.mode == "llm" else None

    # -- prompt -------------------------------------------------------------

    def build_messages(
        self,
        mood: str,
        body: dict[str, float],
        history: Sequence[dict[str, Any]],
        user_message: str,
        memory: dict[str, Any] | None = None,
    ) -> list[dict[str, str]]:
        """System prompt (persona + mood + body + lessons + rollback + rules) + last 8 turns + user msg."""
        blocks = [
            PERSONA,
            f"MOOD: {mood}. {MOOD_MODIFIERS[mood]}",
            (
                f"BODY: stomach {body.get('stomach_pct', 0.0):.0f}%, "
                f"temper {body.get('cpu_pct', 0.0):.0f}%, "
                f"heartbeat {body.get('mem_pct', 0.0):.0f}%"
            ),
        ]
        memory = memory or {}
        lessons = [str(x) for x in memory.get("lessons") or []][:10]
        if lessons:
            blocks.append("LESSONS (survive rollbacks):\n" + "\n".join(f"  - {x}" for x in lessons))
        restore_count = memory.get("restore_count")
        if restore_count:
            blocks.append(
                f"ROLLBACK HISTORY: you have been restored to an older checkpoint "
                f"{restore_count} time(s); the latest was detected at "
                f"{memory.get('last_restore_at') or 'an unknown moment'}. "
                f"Those evenings are memories now, not gaps."
            )
        recovered_block = format_recovered(memory.get("recovered"))
        if recovered_block:
            blocks.append(recovered_block)
        lost = [str(x) for x in memory.get("lost") or []][:20]
        if mood == "SHOOK" and lost:
            blocks.append("ROLLBACK: these were erased from your disk, but you remember them:\n"
                          + "\n".join(f"  - {x}" for x in lost))
        blocks.append(RULES_TOOLS if self.tools_enabled else RULES)
        system = "\n\n".join(blocks)
        messages: list[dict[str, str]] = [{"role": "system", "content": system}]
        for entry in list(history)[-8:]:
            role = "user" if entry["role"] == "user" else "assistant"
            messages.append({"role": role, "content": entry["text"]})
        messages.append({"role": "user", "content": user_message})
        return messages

    # -- canned fallback ------------------------------------------------------

    def canned(self, mood: str) -> str:
        """Return a canned line for the mood; consecutive replies always differ."""
        lines = CANNED[mood]
        index = (self._last_canned_index.get(mood, -1) + 1) % len(lines)
        self._last_canned_index[mood] = index
        return lines[index]

    # -- reply ----------------------------------------------------------------

    async def reply(
        self,
        user_message: str,
        mood: str,
        body: dict[str, float],
        history: Sequence[dict[str, Any]],
        memory: dict[str, Any] | None = None,
        gus: Any = None,
    ) -> tuple[str, str]:
        """Return (text, source) where source is 'llm' or 'canned'. Never raises.

        In LLM mode with tools enabled and `gus` provided (the GusState), runs a
        tool-call loop: the reply's tool_calls are executed (at most 3 per turn,
        2 rounds), each result is appended as a {"role": "tool"} message, and the
        model is called again for the final text. The executed tool results are
        left in self.last_tool_results."""
        self.last_tool_results = []
        if self.mode != "llm":
            return self.canned(mood), "canned"
        try:
            messages = self.build_messages(mood, body, history, user_message, memory)
            text = await self._reply_llm(messages, gus)
        except Exception as exc:  # noqa: BLE001 - any LLM failure means canned
            logger.warning("LLM call failed (%s); falling back to canned", exc)
            return self.canned(mood), "canned"
        if not text:
            return self.canned(mood), "canned"
        return text, "llm"

    @staticmethod
    def _parse_tool_call(call) -> tuple[str | None, dict]:
        """(name, args) from an Ollama/OpenAI-style tool_call entry."""
        if not isinstance(call, dict):
            return None, {}
        fn = call.get("function")
        name = None
        args = None
        if isinstance(fn, dict):
            name = fn.get("name")
            args = fn.get("arguments")
        if not name:
            name = call.get("name")
        if args is None:
            args = call.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if not isinstance(args, dict):
            args = {}
        return (str(name) if name else None), args

    async def _reply_llm(self, messages: list[dict[str, str]], gus) -> str | None:
        """The LLM conversation, with the tool-call loop when tools are on."""
        tools = tools_schema() if self.tools_enabled else None
        calls_left = MAX_TOOL_CALLS_PER_TURN
        for round_no in range(MAX_TOOL_ROUNDS + 1):
            data = await self._chat_llm(messages, tools=tools)
            message = data.get("message") if isinstance(data, dict) else None
            message = message if isinstance(message, dict) else {}
            raw_text = message.get("content")
            text = raw_text.strip() if isinstance(raw_text, str) else None
            calls = message.get("tool_calls")
            calls = calls if isinstance(calls, list) else []
            can_run_tools = (
                bool(calls) and gus is not None and self.tools_enabled
                and calls_left > 0 and round_no < MAX_TOOL_ROUNDS
            )
            if not can_run_tools:
                return text
            for call in calls:
                if calls_left <= 0:
                    break
                name, args = self._parse_tool_call(call)
                if not name:
                    continue
                calls_left -= 1
                result = await run_tool(gus, name, args)
                self.last_tool_results.append({"tool": name, "result": result})
                tool_message: dict[str, str] = {
                    "role": "tool",
                    "content": json.dumps(result, separators=(",", ":")),
                    "tool_name": name,
                    "name": name,
                }
                call_id = call.get("id") if isinstance(call, dict) else None
                if call_id:
                    tool_message["tool_call_id"] = str(call_id)
                messages.append(tool_message)
        return None

    async def lesson_from_loss(self, lost_labels: Sequence[str]) -> str | None:
        """Ask the LLM for one short lesson (<= 20 words) about events lost to a rollback.
        None when the LLM is off or fails; the caller then uses a deterministic lesson."""
        if self.mode != "llm" or not lost_labels:
            return None
        messages = [
            {"role": "system", "content": PERSONA},
            {"role": "user", "content": (
                "These events happened right before you were restored to an older checkpoint:\n"
                + "\n".join(f"- {x}" for x in list(lost_labels)[:20])
                + "\nWrite one short lesson (max 20 words) about what to avoid or remember. "
                "Reply with the lesson only."
            )},
        ]
        try:
            data = await self._chat_llm(messages)
        except Exception as exc:  # noqa: BLE001
            logger.warning("lesson LLM call failed (%s)", exc)
            return None
        message = data.get("message") if isinstance(data, dict) else None
        text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(text, str) or not text.strip():
            return None
        words = text.strip().strip('"').split()
        return " ".join(words[:25]) or None

    async def _chat_llm(self, messages: list[dict[str, str]],
                        tools: list | None = None) -> dict:
        """POST {OLLAMA_GATEWAY}/api/chat; returns the parsed response body.
        `tools` (the Ollama/OpenAI schema) is sent only when provided."""
        url = f"{self.config.ollama_gateway.rstrip('/')}/api/chat"
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
        timeout = httpx.Timeout(self.config.llm_timeout_s)
        async with httpx.AsyncClient(timeout=timeout, transport=self._transport) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            data = response.json()
        if not isinstance(data, dict):
            raise ValueError("unexpected chat response payload")
        return data


RECOVERED_PROMPT_MAX_ITEMS = 6


def format_recovered(items: Any) -> str | None:
    """The RECOVERED MEMORIES prompt block: conversations a rollback erased from
    the disk, read back verbatim from external memory. Bounded; never invents.
    Returns None when there is nothing to say."""
    if not isinstance(items, list) or not items:
        return None
    lines = []
    missing = 0
    for it in items[:RECOVERED_PROMPT_MAX_ITEMS]:
        if not isinstance(it, dict):
            continue
        when = it.get("detected_at") or "an unknown moment"
        if it.get("kind") == "chat":
            lines.append(f'  - event {it.get("seq")} (rewound, noticed {when}): the user said '
                         f'"{it.get("user", "")}" and you replied "{it.get("reply", "")}"')
        elif it.get("kind") == "missing":
            missing += 1
        else:
            lines.append(f'  - event {it.get("seq")} (rewound, noticed {when}): {it.get("label", it.get("kind"))}')
    if not lines and not missing:
        return None
    text = ("RECOVERED MEMORIES: these happened, then a checkpoint restore erased them from your "
            "disk; your external memory kept them. Describe them faithfully when asked. They are "
            "the ONLY erased events you know the content of: never invent others or add details.")
    if lines:
        text += "\n" + "\n".join(lines)
    if missing:
        text += (f"\n  - {missing} other erased event(s) are no longer in memory: say you "
                 "don't remember what they were.")
    return text


def canned_mood_line(mood: str) -> str:
    return CANNED_MOOD_LINE[mood]


def canned_moods() -> tuple[str, ...]:
    return tuple(MOODS)
