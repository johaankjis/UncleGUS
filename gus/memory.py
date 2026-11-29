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

# Recovered memories in the LLM prompt (M3B recall): bounded to keep inference cheap.
RECOVERED_MAX_ITEMS = 6        # newest restores first
RECOVERED_MAX_FIELD = 160      # chars per user line / per reply
RECOVERED_MAX_TOTAL = 1500     # chars for the whole block's content
RECOVERED_MAX_SPAN = 50        # never fetch more than this many seqs per refresh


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
        # M3B: permanent rollback history (stored restore records), oldest first.
        # Refreshed on reconcile and every heartbeat; a normal restart never
        # replays the rewind (that stays driven by self.rollback).
        self.rollback_history: list[dict[str, Any]] = []
        self._restore_ranges: list[tuple[int, int, str | None]] = []  # (from, to, restore_id)
        # Bounded selection of events erased from disk by stored restores, read
        # back from external memory for the LLM prompt (never invented).
        self.recovered_cache: list[dict[str, Any]] = []
        self._recovered_key: tuple | None = None

    @property
    def soul(self) -> Soul:
        if self._soul is None:
            if self._store is None:
                self._store = make_store(self.config)
            self.config.home.mkdir(parents=True, exist_ok=True)
            self._soul = Soul(name=self.config.soul_name, local_dir=str(self.config.home),
                              store=self._store, clock=self._clock)
        return self._soul

    def with_soul(self, fn: Callable[[Soul], Any]) -> Any:
        """Run fn(soul) under the memory lock (serializes all soul access)."""
        with self._lock:
            return fn(self.soul)

    # -- restore history --------------------------------------------------------

    def _refresh_restore_history_locked(self) -> None:
        """soul.restores() -> the /api/state rollback_history shape. Lock held.
        A store failure keeps the last known list (never wipes it to [])."""
        recs = self.soul.restores()
        if self.soul.degraded:
            return
        out = []
        for rec in recs:
            from_seq = rec.get("from_seq")
            to_seq = rec.get("to_seq")
            lost_count = rec.get("lost_count")
            if lost_count is None and isinstance(from_seq, int) and isinstance(to_seq, int):
                lost_count = to_seq - from_seq + 1
            out.append({
                "restore_id": rec.get("restore_id"),
                "detected_at": rec.get("detected_at"),
                "from_seq": from_seq,
                "to_seq": to_seq,
                "lost_count": lost_count,
                "lost_kinds": list(rec.get("lost_kinds") or []),
                "diverged": bool(rec.get("diverged")),
            })
        self.rollback_history = out
        self._restore_ranges = [
            (r["from_seq"], r["to_seq"], r["restore_id"])
            for r in out
            if isinstance(r["from_seq"], int) and isinstance(r["to_seq"], int)
        ]
        self._refresh_recovered_locked()

    def _refresh_recovered_locked(self) -> None:
        """Rebuild recovered_cache from the stored events inside the restore
        ranges, only when the set of restores changed. Lock held. A store
        failure keeps the last known list. Bounded by RECOVERED_* limits."""
        key = tuple(self._restore_ranges)
        if key == self._recovered_key:
            return
        wanted: list[tuple[int, str | None, str | None]] = []  # (seq, restore_id, detected_at)
        detected = {r["restore_id"]: r.get("detected_at") for r in self.rollback_history}
        for from_seq, to_seq, restore_id in reversed(self._restore_ranges):  # newest first
            for seq in range(from_seq, to_seq + 1):
                if len(wanted) >= RECOVERED_MAX_SPAN:
                    break
                wanted.append((seq, restore_id, detected.get(restore_id)))
        if not wanted:
            self.recovered_cache, self._recovered_key = [], key
            return
        events = self.soul.events([seq for seq, _, _ in wanted])
        if self.soul.degraded:
            return  # keep the last known list; retry on the next refresh
        by_seq = {ev.seq: ev for ev in events}
        items: list[dict[str, Any]] = []
        total = 0
        for seq, restore_id, detected_at in wanted:  # newest restore first
            if len(items) >= RECOVERED_MAX_ITEMS:
                break
            ev = by_seq.get(seq)
            if ev is None:
                item = {"seq": seq, "restore_id": restore_id, "detected_at": detected_at,
                        "kind": "missing"}
                size = 40
            elif ev.kind == CHAT_KIND and isinstance(ev.data, dict):
                item = {"seq": seq, "restore_id": restore_id, "detected_at": detected_at,
                        "kind": "chat",
                        "user": _clip(ev.data.get("user", ""), RECOVERED_MAX_FIELD),
                        "reply": _clip(ev.data.get("reply", ""), RECOVERED_MAX_FIELD)}
                size = len(item["user"]) + len(item["reply"])
            else:
                item = {"seq": seq, "restore_id": restore_id, "detected_at": detected_at,
                        "kind": ev.kind, "label": label_for(ev.kind, ev.data or {})}
                size = len(item["label"])
            if total + size > RECOVERED_MAX_TOTAL:
                break
            items.append(item)
            total += size
        items.sort(key=lambda it: it["seq"])
        self.recovered_cache, self._recovered_key = items, key

    def recovered_memories(self) -> list[dict[str, Any]]:
        """The cached bounded recovered-memory selection (never hits the store)."""
        return [dict(it) for it in self.recovered_cache]

    def _restore_id_for_seq(self, seq: int) -> str | None:
        """The most recent restore whose [from_seq, to_seq] contains seq."""
        for from_seq, to_seq, restore_id in reversed(self._restore_ranges):
            if from_seq <= seq <= to_seq:
                return restore_id
        return None

    def restore_history(self) -> list[dict[str, Any]]:
        """The cached permanent rollback history (never hits the store)."""
        return list(self.rollback_history)

    # -- reconcile -------------------------------------------------------------

    def reconcile(self, *, retry: bool = False) -> ReconcileResult:
        """Startup (or post-outage) reconcile. Returns the result; a NEW rollback is
        reflected in self.rollback. Repeated calls never re-announce a rollback."""
        with self._lock:
            result = self.soul.retry() if retry else self.soul.reconcile()
            self._refresh_restore_history_locked()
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
            ok = self.soul.heartbeat()
            # every heartbeat also refreshes the permanent rollback history
            # (the refresh itself keeps the last known list on a store blip)
            self._refresh_restore_history_locked()
            return ok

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
        Turns erased from the local disk by a rollback detected in this process are
        flagged `lost`; turns inside any stored restore's range are flagged
        `recovered` (permanent, with the restore_id) -- two separate markers."""
        lost_seqs = {item["seq"] for item in self.rollback.get("lost", [])}
        with self._lock:
            events = self.soul.recent(limit=max(limit, 1) * 2)
        out: list[dict[str, Any]] = []
        for ev in events:
            if ev.kind != CHAT_KIND or not isinstance(ev.data, dict):
                continue
            lost = ev.seq in lost_seqs
            restore_id = self._restore_id_for_seq(ev.seq)
            mood = ev.data.get("mood")
            out.append({"role": "user", "text": str(ev.data.get("user", "")), "ts": ev.ts,
                        "mood": mood, "source": None, "seq": ev.seq, "lost": lost,
                        "recovered": restore_id is not None, "restore_id": restore_id})
            out.append({"role": "gus", "text": str(ev.data.get("reply", "")), "ts": ev.ts,
                        "mood": mood, "source": ev.data.get("source"), "seq": ev.seq,
                        "lost": lost, "recovered": restore_id is not None,
                        "restore_id": restore_id})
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
