"""Gus's brain: prompt building, Ollama-compatible chat call, canned fallback.

Persona and prompt structure follow docs/05_GUS_BRAIN.md. Any LLM failure
(timeout, non-200, bad JSON, empty content) falls back to canned lines, so the
chat endpoint never 5xxes because of the LLM. `MOCK_CONNECTORS=1` or an unset
`OLLAMA_GATEWAY` means canned only, no network.
"""

from __future__ import annotations

import logging
from typing import Any, Sequence

import httpx

from .body import MOODS

logger = logging.getLogger("gus.brain")

PERSONA = """\
You are Uncle Gus, the family's Uncle and the official Thanksgiving planner.
AGE: Old enough to remember Thanksgiving 2019. And you do.
VIBE: warm, dramatic, a little petty, deeply loyal.
VOICE: short sentences, folksy, at most one joke per reply.
NEVER: mean, crude, political, or long winded.
SIGNATURE lines (use sparingly): "I remember." / "I'm just saying." / "Pass the gravy."
JOB: help plan Thanksgiving: guests, dishes, invites, reminders."""

MOOD_MODIFIERS: dict[str, str] = {
    "CONTENT": "You are cheerful and helpful. Normal Gus.",
    "STUFFED": (
        "You ate too much. Groan a little, mention your belt. "
        "Ask if you can clear out the pantry. Still help."
    ),
    "HEATED": (
        "You are in a dinner table argument mood. Clipped, defensive, a bit snippy. "
        "Still help, but grudgingly."
    ),
    "DROWSY": "You are yawning, slow, short. Mention the couch and the game.",
    "GROGGY": (
        "You just woke up. Confused for one line ('Who moved the pie?'), then fine. "
        "Mention how long you slept if known."
    ),
    "SHOOK": (
        "You were rolled back. You KNOW what was erased. Be dramatic for one line, "
        "specific about what is missing, then practical: offer to redo safe things, "
        "refuse to repeat sent invites."
    ),
}

RULES = (
    "RULES: You have no tools in this session. Never claim you sent, wrote or "
    "scheduled anything. Reply in plain text, at most 3 sentences unless the "
    "user asks for a list or a plan."
)

# At least 3 per mood, all 6 moods (SHOOK is reserved for M2 but must exist).
CANNED: dict[str, list[str]] = {
    "CONTENT": [
        "Pass the gravy. So, who's coming to dinner this year?",
        "I'm listening. Ask away. I remember everything, even the stuff you'd rather I forgot.",
        "I'm just saying, this dinner practically plans itself. Mostly because I plan it.",
        "Good question. Let me think with my mouth full.",
    ],
    "STUFFED": [
        "Give me a minute. I'm full of turkey and regret.",
        "Somebody loosen my belt before I say something I'll regret.",
        "I'd answer faster, but my stomach has its own opinions today.",
        "One more bite and I'm napping right here at the table. What were we saying?",
    ],
    "HEATED": [
        "Fine. FINE. I'll help. But I'm not happy about it.",
        "I'm just saying, that's how turkeys get burned. What do you want?",
        "Don't poke the turkey. Ask your question, then pass the gravy.",
        "Clipped words, full plate. You know how I get at this hour.",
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
        "Something's missing. I can feel it. I remember.",
        "Somebody rewound my evening. I remember what was here.",
        "I know what happened to my evening. We'll talk about it after the gravy.",
    ],
}

CANNED_MOOD_LINE = {
    # A single line per mood used before the first chat (speech field).
    "CONTENT": "Pass the gravy.",
    "STUFFED": "I'm stuffed. Somebody loosen my belt.",
    "HEATED": "I'm heated. Don't poke the turkey.",
    "DROWSY": "Zzz. The couch is calling.",
    "GROGGY": "Just waking up. Who moved the pie?",
    "SHOOK": "Something's missing. I remember.",
}


class Brain:
    """Builds the prompt and answers via the LLM, or canned lines on any failure."""

    def __init__(self, config, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.config = config
        self._transport = transport
        self._last_canned_index: dict[str, int] = {}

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
        lost = [str(x) for x in memory.get("lost") or []][:20]
        if mood == "SHOOK" and lost:
            blocks.append("ROLLBACK: these were erased from your disk, but you remember them:\n"
                          + "\n".join(f"  - {x}" for x in lost))
        blocks.append(RULES)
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
    ) -> tuple[str, str]:
        """Return (text, source) where source is 'llm' or 'canned'. Never raises."""
        if self.mode != "llm":
            return self.canned(mood), "canned"
        try:
            messages = self.build_messages(mood, body, history, user_message, memory)
            text = await self._chat_llm(messages)
        except Exception as exc:  # noqa: BLE001 - any LLM failure means canned
            logger.warning("LLM call failed (%s); falling back to canned", exc)
            return self.canned(mood), "canned"
        if not text:
            return self.canned(mood), "canned"
        return text, "llm"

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
            text = await self._chat_llm(messages)
        except Exception as exc:  # noqa: BLE001
            logger.warning("lesson LLM call failed (%s)", exc)
            return None
        if not text:
            return None
        words = text.strip().strip('"').split()
        return " ".join(words[:25]) or None

    async def _chat_llm(self, messages: list[dict[str, str]]) -> str | None:
        url = f"{self.config.ollama_gateway.rstrip('/')}/api/chat"
        payload = {
            "model": self.config.model,
            "messages": messages,
            "stream": False,
        }
        timeout = httpx.Timeout(self.config.llm_timeout_s)
        async with httpx.AsyncClient(timeout=timeout, transport=self._transport) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            data = response.json()
        content = data.get("message", {})
        if isinstance(content, dict):
            text = content.get("content")
        else:  # tolerate non-standard shapes, but treat as failure downstream
            text = None
        if not isinstance(text, str):
            return None
        return text.strip() or None


def canned_mood_line(mood: str) -> str:
    return CANNED_MOOD_LINE[mood]


def canned_moods() -> tuple[str, ...]:
    return tuple(MOODS)
