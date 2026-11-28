"""Uncle Gus FastAPI app: one HTTP service serving /api/* and the web/ folder.

Endpoints exactly per docs/M1_CONTRACT.md:
  GET  /api/state    - body + mood snapshot
  POST /api/chat     - talk to Gus (LLM with canned fallback, never 5xx from LLM)
  GET  /api/history  - last 50 in-memory messages, oldest first
  GET  /api/health   - {"ok": true}

A background sensor loop (started via the FastAPI lifespan) ticks every
GUS_TICK_S seconds. Static web/ is mounted at "/" (html=True) after the API
routes, only when the directory exists; the path is resolved relative to this
package file, not the working directory.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator

from .body import BodySensor, MoodEngine, activity_for
from .brain import Brain
from .config import Config
from .memory import Memory, describe_loss, fallback_lesson

logger = logging.getLogger("gus.main")

HISTORY_LIMIT = 50
PROMPT_HISTORY_TURNS = 8
MESSAGE_MAX_CHARS = 2000


def iso_utc(ts: float) -> str:
    """Epoch seconds -> ISO 8601 UTC with Z, second precision."""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ChatRequest(BaseModel):
    message: str

    @field_validator("message")
    @classmethod
    def _validated_message(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("message must contain at least one non-whitespace character")
        if len(trimmed) > MESSAGE_MAX_CHARS:
            raise ValueError(f"message must be at most {MESSAGE_MAX_CHARS} characters after trimming")
        return trimmed


class GusState:
    """In-memory app state: latest vitals, mood engine, history, speech."""

    def __init__(
        self,
        config: Config,
        *,
        brain: Brain | None = None,
        clock=None,
        sensor: BodySensor | None = None,
        memory: Memory | None = None,
    ) -> None:
        self.config = config
        self.clock = clock or time.time
        self.sensor = sensor or BodySensor(config)
        self.brain = brain or Brain(config)
        self.engine = MoodEngine(config, self.clock())
        self.memory = memory if memory is not None else Memory(config, clock=self.clock)
        self._background: set[asyncio.Task] = set()
        self._last_beat = 0.0
        self.vitals: dict[str, float] = {
            "cpu_pct": 0.0,
            "mem_pct": 0.0,
            "disk_pct": 0.0,
            "pantry_pct": 0.0,
            "stomach_pct": 0.0,
            "uptime_s": 0.0,
        }
        self.history: deque[dict[str, Any]] = deque(maxlen=HISTORY_LIMIT)
        self.speech: str | None = None
        self.last_chat_at: float | None = None
        # One conversation at a time: keeps history, speech and last_chat_at in order.
        self._chat_lock = asyncio.Lock()

    # -- sensor ------------------------------------------------------------

    def tick(self) -> None:
        """One sensor reading + mood engine update."""
        now = self.clock()
        self.vitals = self.sensor.read()
        self.engine.update(now, self.vitals["cpu_pct"], self.vitals["stomach_pct"])

    # -- memory (spritesoul) ---------------------------------------------------

    async def startup(self) -> None:
        """Reconcile body (local journal) against soul (external memory) before serving."""
        result = await asyncio.to_thread(self.memory.reconcile)
        self._last_beat = self.clock()
        await self._after_reconcile(result, startup=True)
        await self._load_history()

    async def _load_history(self) -> None:
        # Under the chat lock: a turn in flight finishes (and is recorded) first,
        # so the reload can neither interleave with it nor drop it.
        async with self._chat_lock:
            try:
                remembered = await asyncio.to_thread(self.memory.chat_history, HISTORY_LIMIT)
            except Exception:  # noqa: BLE001 - history is cosmetic; never block startup
                logger.exception("could not load chat history from memory")
                return
            self.history.clear()
            self.history.extend(remembered)

    async def _after_reconcile(self, result, *, startup: bool = False) -> None:
        now = self.clock()
        # Only a process start is a wake: a retry after a store blip finds
        # COLD_WAKE too, but Gus was awake all along (no GROGGY).
        if startup and result.kind == "COLD_WAKE" and result.asleep_for is not None:
            self.engine.observe_wake(now, "cold", slept_s=round(float(result.asleep_for), 1))
        if not self.memory.is_new_rollback(result):
            return
        lost = self.memory.rollback["lost"]
        reason = f"Somebody rewound my evening. I lost {describe_loss(lost)}. I remember."
        self.engine.enter_shook(now, self.config.shook_s, reason)
        self.speech = None  # speak the SHOOK line until the next reply
        task = asyncio.create_task(self._learn_from_rollback(lost))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _learn_from_rollback(self, lost: list[dict[str, Any]]) -> None:
        """One lesson per detected rollback (reconcile reports each rollback once)."""
        try:
            labels = [item["label"] for item in lost]
            lesson = await self.brain.lesson_from_loss(labels)
            if not lesson:
                seqs = [item["seq"] for item in lost] or [None]
                lesson = fallback_lesson(lost, min(seqs, default=None), max(seqs, default=None))
            await asyncio.to_thread(self.memory.add_lesson, lesson)
        except Exception:  # noqa: BLE001
            logger.exception("could not store rollback lesson")

    async def maintain_memory(self) -> None:
        """Heartbeat every GUS_HEARTBEAT_S; while degraded, retry the store instead."""
        now = self.clock()
        if now - self._last_beat < self.config.heartbeat_s:
            return
        self._last_beat = now
        if self.memory.degraded:
            result = await asyncio.to_thread(self.memory.reconcile, retry=True)
            if result.kind != "DEGRADED":
                logger.info("memory back: %s", result.kind)
                await self._after_reconcile(result)
                # External memory is authoritative again: reload so turns erased by a
                # rollback (found only now) and turns from before the outage show up.
                await self._load_history()
        else:
            await asyncio.to_thread(self.memory.heartbeat)

    async def shutdown(self) -> None:
        """Let a pending rollback lesson finish (bounded), then release the store client."""
        if self._background:
            await asyncio.wait(set(self._background), timeout=5.0)
        for task in list(self._background):
            task.cancel()
        await asyncio.to_thread(self.memory.close)

    def memory_context(self) -> dict[str, Any]:
        return {
            "lessons": list(self.memory.lessons_cache),
            "lost": [item["label"] for item in self.memory.rollback.get("lost", [])],
        }

    # -- state snapshot ------------------------------------------------------

    def build_state(self) -> dict[str, Any]:
        now = self.clock()
        mood, mood_reason = self.engine.current(now)
        raw = self.vitals
        return {
            "mood": mood,
            "mood_reason": mood_reason,
            "vitals": {
                "stomach": round(raw["stomach_pct"] / 100.0, 2),
                "temper": round(raw["cpu_pct"] / 100.0, 2),
                "heartbeat": round(raw["mem_pct"] / 100.0, 2),
            },
            "raw": {
                "cpu_pct": round(raw["cpu_pct"], 1),
                "mem_pct": round(raw["mem_pct"], 1),
                "disk_pct": round(raw["disk_pct"], 1),
                "pantry_pct": round(raw["pantry_pct"], 1),
                "stomach_pct": round(raw["stomach_pct"], 1),
                "uptime_s": round(raw["uptime_s"], 1),
            },
            "activity": activity_for(mood),
            "speech": self.speech or mood_reason,
            "awake_since": iso_utc(self.engine.wake_at),
            "last_wake": dict(self.engine.last_wake),
            "last_chat_at": iso_utc(self.last_chat_at) if self.last_chat_at is not None else None,
            "brain": {"mode": self.brain.mode, "model": self.brain.model_name},
            "seq": self.memory.seq,
            "rollback": self._rollback_view(now),
            "plan": {"guests": []},
            "lessons": list(self.memory.lessons_cache),
            "degraded": self.memory.degraded,
            "memory": self.memory.info(),
            "family": [],
            "server_time": iso_utc(now),
        }

    def _rollback_view(self, now: float) -> dict[str, Any]:
        rb = self.memory.rollback
        return {
            "detected": bool(rb.get("detected")),
            "active": self.engine.is_shook(now),
            "detected_at": rb.get("detected_at"),
            "lost": list(rb.get("lost", [])),
            "restore_id": rb.get("restore_id"),
            "diverged": bool(rb.get("diverged", False)),
        }

    # -- chat ----------------------------------------------------------------

    async def chat(self, message: str) -> dict[str, Any]:
        async with self._chat_lock:
            return await self._chat(message)

    async def _chat(self, message: str) -> dict[str, Any]:
        now = self.clock()
        # Any chat clears DROWSY immediately; the returned state reflects it.
        self.engine.note_chat(now)
        mood, _reason = self.engine.current(now)

        prompt_history = list(self.history)[-PROMPT_HISTORY_TURNS:]
        reply, source = await self.brain.reply(
            message, mood, self.vitals, prompt_history, memory=self.memory_context()
        )
        self.engine.note_reply()
        # Local journal first, then external memory (spritesoul enforces the order).
        await asyncio.to_thread(self.memory.record_chat, message, reply, mood, source)

        self.history.append(
            {"role": "user", "text": message, "ts": iso_utc(now), "mood": mood, "source": None}
        )
        # Update speech/last_chat_at BEFORE the snapshot: the returned state is
        # "taken after the reply" (speech is the reply, last_chat_at is set).
        self.speech = reply
        self.last_chat_at = now
        state = self.build_state()
        self.history.append(
            {
                "role": "gus",
                "text": reply,
                "ts": state["server_time"],
                "mood": state["mood"],
                "source": source,
            }
        )
        return {
            "reply": reply,
            "source": source,
            "mood": state["mood"],
            "tool_results": [],
            "state": state,
        }


async def _sensor_loop(gus: GusState) -> None:
    while True:
        await asyncio.sleep(gus.config.tick_s)
        try:
            gus.tick()
        except Exception:  # noqa: BLE001 - the loop must survive sensor failures
            logger.exception("sensor tick failed")
        try:
            await gus.maintain_memory()
        except Exception:  # noqa: BLE001 - memory trouble must not stop the body
            logger.exception("memory maintenance failed")


def default_web_dir() -> Path:
    """<repo>/web resolved from this package file, not the working directory."""
    return Path(__file__).resolve().parent.parent / "web"


def create_app(
    config: Config | None = None,
    *,
    brain: Brain | None = None,
    clock=None,
    sensor: BodySensor | None = None,
    web_dir: Path | str | None = None,
    memory: Memory | None = None,
) -> FastAPI:
    cfg = config or Config.from_env()
    gus = GusState(cfg, brain=brain, clock=clock, sensor=sensor, memory=memory)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await gus.startup()  # reconcile body vs soul before serving traffic
        gus.tick()  # first reading before serving traffic
        task = asyncio.create_task(_sensor_loop(gus))
        yield
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await gus.shutdown()

    app = FastAPI(title="Uncle Gus", version="0.1.0", lifespan=lifespan)
    app.state.gus = gus

    @app.get("/api/state")
    async def get_state() -> dict[str, Any]:
        return gus.build_state()

    @app.post("/api/chat")
    async def post_chat(payload: ChatRequest) -> dict[str, Any]:
        return await gus.chat(payload.message)

    @app.get("/api/history")
    async def get_history() -> dict[str, Any]:
        return {"messages": list(gus.history)}

    @app.get("/api/health")
    async def get_health() -> dict[str, Any]:
        return {"ok": True}

    web = Path(web_dir) if web_dir is not None else default_web_dir()
    if web.is_dir():
        # Mounted AFTER the API routes so /api/* wins.
        app.mount("/", StaticFiles(directory=web, html=True), name="web")
    return app


app = create_app()
