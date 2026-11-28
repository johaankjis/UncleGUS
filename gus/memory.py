"""Gus's memory: a thin adapter over spritesoul (docs/M2_CONTRACT.md).

spritesoul stays generic; everything Gus specific (labels, chat events, how a
rollback is shown in /api/state) lives here. All methods are synchronous and
may block on the store, so the async app calls them via asyncio.to_thread.
Nothing here raises to the caller: spritesoul degrades instead.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from typing import Any, Callable

from spritesoul import FakeRedis, ReconcileResult, Soul, UpstashRedis

logger = logging.getLogger("gus.memory")

ROLLBACK_KINDS = ("ROLLED_BACK", "REINCARNATED")
CHAT_KIND = "chat"


def make_store(config):
    """Upstash through the Sprites gateway, or a JSON file outside GUS_HOME locally."""
    if config.memory_backend == "upstash":
        return UpstashRedis(config.redis_gateway, timeout=config.redis_timeout_s,
                            pipeline=config.redis_pipeline, wire=config.redis_wire)
    config.store_file.parent.mkdir(parents=True, exist_ok=True)
    return FakeRedis(path=str(config.store_file))


def _clip(text: str, n: int = 48) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def label_for(kind: str, data: dict[str, Any]) -> str:
    """One human line per event for the notebook / rollback panel."""
    if kind == CHAT_KIND:
        return f'You said "{_clip(data.get("user", ""))}"'
    if kind == "rollback_detected":
        return f"Noticed a rollback ({data.get('lost_count', '?')} events erased)"
    if isinstance(data, dict) and data.get("title"):
        return f"{kind.replace('_', ' ').capitalize()}: {_clip(data['title'])}"
    return kind.replace("_", " ").capitalize()


def describe_loss(lost: list[dict[str, Any]]) -> str:
    """'2 chats and 1 note' style summary of lost events."""
    counts = Counter(item["kind"] for item in lost)
    parts = []
    for kind, n in counts.most_common():
        noun = "chat" if kind == CHAT_KIND else kind.replace("_", " ")
        parts.append(f"{n} {noun}{'' if n == 1 else 's'}")
    if not parts:
        return "nothing I can name"
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def fallback_lesson(lost: list[dict[str, Any]], from_seq: int | None, to_seq: int | None) -> str:
    return (
        f"Someone rolled my body back and erased {describe_loss(lost)}"
        f" (events {from_seq}-{to_seq}). Save what matters somewhere safer."
    )


class Memory:
    def __init__(self, config, store=None, clock: Callable[[], float] = time.time) -> None:
        self.config = config
        self.backend = config.memory_backend if store is None else "custom"
        self._store = store
        self._clock = clock
        self._soul: Soul | None = None  # opened lazily: importing gus.main must not touch disk
        self._lock = threading.Lock()  # one soul write at a time (to_thread runs in a pool)
        self.boot_kind: str | None = None
        self.last_result: ReconcileResult | None = None
        self.rollback: dict[str, Any] = {"detected": False, "detected_at": None, "lost": []}
        self.lessons_cache: list[str] = []

    @property
    def soul(self) -> Soul:
        if self._soul is None:
            if self._store is None:
                self._store = make_store(self.config)
            self.config.home.mkdir(parents=True, exist_ok=True)
            self._soul = Soul(name=self.config.soul_name, local_dir=str(self.config.home),
                              store=self._store, clock=self._clock)
        return self._soul

    # -- reconcile -------------------------------------------------------------

    def reconcile(self, *, retry: bool = False) -> ReconcileResult:
        """Startup (or post-outage) reconcile. Returns the result; a NEW rollback is
        reflected in self.rollback. Repeated calls never re-announce a rollback."""
        with self._lock:
            result = self.soul.retry() if retry else self.soul.reconcile()
        self.last_result = result
        if not retry or (self.boot_kind == "DEGRADED" and result.kind != "DEGRADED"):
            self.boot_kind = result.kind
        if result.kind in ROLLBACK_KINDS and result.new_detection:
            lost = [
                {"seq": ev.seq, "kind": ev.kind, "label": label_for(ev.kind, ev.data or {})}
                for ev in result.lost_events
            ]
            self.rollback = {
                "detected": True,
                "detected_at": result.detected_at,
                "lost": lost,
                "restore_id": result.restore_id,
                "diverged": bool(result.diverged),
                "from_seq": result.local_seq,
                "to_seq": result.soul_seq,
            }
        self.refresh_lessons()
        return result

    def is_new_rollback(self, result: ReconcileResult) -> bool:
        return result.kind in ROLLBACK_KINDS and bool(result.new_detection)

    # -- writes ----------------------------------------------------------------

    def record_chat(self, user: str, reply: str, mood: str, source: str) -> None:
        with self._lock:
            self.soul.record(CHAT_KIND, {"user": user, "reply": reply, "mood": mood, "source": source})

    def heartbeat(self) -> bool:
        with self._lock:
            return self.soul.heartbeat()

    def add_lesson(self, text: str) -> bool:
        with self._lock:
            ok = self.soul.add_lesson(text)
        self.refresh_lessons()
        return ok

    def refresh_lessons(self) -> None:
        with self._lock:
            if self.soul.degraded:
                return  # keep the last known lessons on screen
            lessons = self.soul.lessons(limit=10)
            if not self.soul.degraded:  # a failed read degrades the soul and returns []
                self.lessons_cache = list(lessons)

    def close(self) -> None:
        close = getattr(self._store, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001
                logger.exception("closing the memory store failed")

    # -- reads -----------------------------------------------------------------

    def chat_history(self, limit: int = 50) -> list[dict[str, Any]]:
        """Chat turns from external memory (survives rollback), as /api/history entries.
        Turns erased from the local disk by a detected rollback are flagged `lost`."""
        lost_seqs = {item["seq"] for item in self.rollback.get("lost", [])}
        with self._lock:
            events = self.soul.recent(limit=max(limit, 1) * 2)
        out: list[dict[str, Any]] = []
        for ev in events:
            if ev.kind != CHAT_KIND or not isinstance(ev.data, dict):
                continue
            lost = ev.seq in lost_seqs
            mood = ev.data.get("mood")
            out.append({"role": "user", "text": str(ev.data.get("user", "")), "ts": ev.ts,
                        "mood": mood, "source": None, "seq": ev.seq, "lost": lost})
            out.append({"role": "gus", "text": str(ev.data.get("reply", "")), "ts": ev.ts,
                        "mood": mood, "source": ev.data.get("source"), "seq": ev.seq, "lost": lost})
        return out[-limit:]

    @property
    def seq(self) -> int:
        return int(self._soul.seq or 0) if self._soul is not None else 0

    @property
    def degraded(self) -> bool:
        return bool(self._soul.degraded) if self._soul is not None else False

    def info(self) -> dict[str, Any]:
        return {
            "soul": self.config.soul_name,
            "backend": self.backend,
            "external": self.backend == "upstash",
            "boot": self.boot_kind,
        }
