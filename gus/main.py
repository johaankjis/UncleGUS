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
    ) -> None:
        self.config = config
        self.clock = clock or time.time
        self.sensor = sensor or BodySensor(config)
        self.brain = brain or Brain(config)
        self.engine = MoodEngine(config, self.clock())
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
            "seq": 0,
            "rollback": {"detected": False, "detected_at": None, "lost": []},
            "plan": {"guests": []},
            "lessons": [],
            "degraded": False,
            "family": [],
            "server_time": iso_utc(now),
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
        reply, source = await self.brain.reply(message, mood, self.vitals, prompt_history)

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
) -> FastAPI:
    cfg = config or Config.from_env()
    gus = GusState(cfg, brain=brain, clock=clock, sensor=sensor)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        gus.tick()  # first reading before serving traffic
        task = asyncio.create_task(_sensor_loop(gus))
        yield
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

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
