"""Body sensors and the mood engine.

Reads machine numbers (CPU from /proc/stat deltas, memory from /proc/meminfo,
disk via statvfs, pantry bytes under $GUS_HOME/pantry, uptime) and turns them
into feelings. No AI here, just reads and if statements.

The mood engine is pure: it takes numbers plus an explicit `now` (epoch
seconds) and can be unit tested without real sleeps or a real /proc.
Mood priority, first match wins:

    1 SHOOK   rollback detected (M2); until Gus answers 2 messages or GUS_SHOOK_S
    2 GROGGY  process start, or tick gap > GUS_WAKE_GAP_S; lasts GUS_GROGGY_S
    3 HEATED  cpu_pct >= 85 for 3 consecutive ticks; leaves < 60 for 3 ticks
    4 STUFFED stomach_pct >= 80; leaves < 70
    5 DROWSY  no chat for GUS_DROWSY_AFTER s (timer starts at process start)
    6 CONTENT otherwise
"""

from __future__ import annotations

import os
import time
from collections import deque
from pathlib import Path
from typing import Callable, Sequence

CONTENT = "CONTENT"
STUFFED = "STUFFED"
HEATED = "HEATED"
DROWSY = "DROWSY"
GROGGY = "GROGGY"
SHOOK = "SHOOK"  # rollback detected (M2)
SHOOK_REPLIES = 2  # "until user replies twice" (docs/04_BODY_SENSOR.md)

MOODS = (CONTENT, STUFFED, HEATED, DROWSY, GROGGY, SHOOK)

HEATED_ENTER_PCT = 85.0
HEATED_LEAVE_PCT = 60.0
HEATED_TICKS = 3
STUFFED_ENTER_PCT = 80.0
STUFFED_LEAVE_PCT = 70.0


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


# --------------------------------------------------------------------------
# /proc parsing (pure functions so tests can feed fake text)
# --------------------------------------------------------------------------

def parse_proc_stat(text: str) -> list[int]:
    """Return the time fields of the aggregate `cpu` line from /proc/stat."""
    for line in text.splitlines():
        if line.startswith("cpu ") or line.startswith("cpu\t"):
            return [int(part) for part in line.split()[1:]]
    raise ValueError("no aggregate 'cpu' line found")


def cpu_busy_total(times: Sequence[int]) -> tuple[float, float]:
    """Return (busy, total) jiffies. Idle = idle + iowait."""
    total = float(sum(times))
    idle = float(times[3])
    if len(times) > 4:
        idle += float(times[4])
    return total - idle, total


class CpuSampler:
    """Averages CPU load over the last 3 tick deltas of /proc/stat."""

    def __init__(self, window: int = 4) -> None:
        # 4 samples -> at most 3 deltas
        self._samples: deque[tuple[float, float]] = deque(maxlen=window)

    def add(self, times: Sequence[int]) -> float | None:
        """Record one /proc/stat cpu reading; return mean pct or None if unknown yet."""
        busy, total = cpu_busy_total(times)
        if total <= 0:
            return None
        self._samples.append((busy, total))
        deltas: list[float] = []
        samples = list(self._samples)
        for prev, cur in zip(samples, samples[1:]):
            dtotal = cur[1] - prev[1]
            dbusy = cur[0] - prev[0]
            if dtotal > 0:
                deltas.append(_clamp(dbusy / dtotal * 100.0, 0.0, 100.0))
        if not deltas:
            return None
        return sum(deltas) / len(deltas)


def parse_meminfo(text: str) -> tuple[int, int]:
    """Return (MemTotal, MemAvailable) in kB from /proc/meminfo text."""
    total: int | None = None
    available: int | None = None
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if key == "MemTotal":
            total = int(rest.split()[0])
        elif key == "MemAvailable":
            available = int(rest.split()[0])
    if total is None or available is None or total <= 0:
        raise ValueError("meminfo missing MemTotal or MemAvailable")
    return total, available


def mem_pct(total_kb: int, available_kb: int) -> float:
    return _clamp((1.0 - available_kb / total_kb) * 100.0, 0.0, 100.0)


def parse_uptime(text: str) -> float:
    return float(text.split()[0])


def disk_pct(statv: object) -> float:
    """Usage percent from an os.statvfs result (or anything with the fields)."""
    total = getattr(statv, "f_blocks", 0) * getattr(statv, "f_frsize", 0)
    free = getattr(statv, "f_bfree", 0) * getattr(statv, "f_frsize", 0)
    if total <= 0:
        return 0.0
    return _clamp((total - free) / total * 100.0, 0.0, 100.0)


def pantry_bytes(path: Path) -> int:
    """Sum of regular file sizes under the pantry dir (0 if missing)."""
    if not path.is_dir():
        return 0
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def pantry_pct(num_bytes: int, stomach_bytes: int) -> float:
    if stomach_bytes <= 0:
        return 0.0
    return _clamp(num_bytes / stomach_bytes * 100.0, 0.0, 100.0)


# --------------------------------------------------------------------------
# Sensor
# --------------------------------------------------------------------------

class BodySensor:
    """Reads the body once per tick; falls back to last known values on failure.

    Every input is injectable so tests can feed fake /proc text and a fake
    statvfs without touching the real machine.
    """

    def __init__(
        self,
        config,
        *,
        read_stat: Callable[[], str] | None = None,
        read_meminfo: Callable[[], str] | None = None,
        read_uptime: Callable[[], str] | None = None,
        statvfs: Callable[[str], object] | None = None,
        pantry_bytes_fn: Callable[[], int] | None = None,
    ) -> None:
        self.config = config
        self._cpu = CpuSampler()
        self._read_stat = read_stat or (lambda: Path("/proc/stat").read_text())
        self._read_meminfo = read_meminfo or (lambda: Path("/proc/meminfo").read_text())
        self._read_uptime = read_uptime or (lambda: Path("/proc/uptime").read_text())
        self._statvfs = statvfs or os.statvfs
        self._pantry_bytes_fn = pantry_bytes_fn or (
            lambda: pantry_bytes(config.pantry_dir)
        )
        self._proc_started = time.monotonic()
        self.last: dict[str, float] = {}

    def read(self) -> dict[str, float]:
        """One sensor reading. Keys: cpu/mem/disk/pantry/stomach pct + uptime_s."""
        raw = dict(self.last)
        try:
            cpu = self._cpu.add(parse_proc_stat(self._read_stat()))
            if cpu is not None:
                raw["cpu_pct"] = cpu
        except (OSError, ValueError, IndexError):
            pass
        try:
            total_kb, available_kb = parse_meminfo(self._read_meminfo())
            raw["mem_pct"] = mem_pct(total_kb, available_kb)
        except (OSError, ValueError, IndexError):
            pass
        try:
            raw["disk_pct"] = disk_pct(self._statvfs(self.config.disk_path))
        except OSError:
            pass
        try:
            raw["pantry_pct"] = pantry_pct(self._pantry_bytes_fn(), self.config.stomach_bytes)
        except OSError:
            pass
        try:
            raw["uptime_s"] = parse_uptime(self._read_uptime())
        except (OSError, ValueError, IndexError):
            raw["uptime_s"] = time.monotonic() - self._proc_started
        raw.setdefault("cpu_pct", 0.0)
        raw.setdefault("mem_pct", 0.0)
        raw.setdefault("disk_pct", 0.0)
        raw.setdefault("pantry_pct", 0.0)
        raw.setdefault("uptime_s", 0.0)
        raw["stomach_pct"] = max(raw["disk_pct"], raw["pantry_pct"])
        self.last = raw
        return raw


# --------------------------------------------------------------------------
# Mood engine (pure, clock injected via the `now` argument)
# --------------------------------------------------------------------------

class MoodEngine:
    """Priority + hysteresis mood state machine. Pure: pass `now` explicitly."""

    def __init__(self, config, start_time: float) -> None:
        self.config = config
        self.wake_at = float(start_time)
        self.last_wake_kind = "cold"
        self.last_wake_slept: float | None = None
        self.last_tick_at = float(start_time)
        self.last_chat_at = float(start_time)  # DROWSY timer starts at process start
        self.heated = False
        self.stuffed = False
        self._hot_ticks = 0
        self._cool_ticks = 0
        self.cpu_pct = 0.0
        self.stomach_pct = 0.0
        self.shook_until: float | None = None
        self.shook_replies_left = 0
        self.shook_reason = ""

    # -- rollback (SHOOK) -----------------------------------------------------

    def enter_shook(self, now: float, duration_s: float, reason: str) -> None:
        self.shook_until = float(now) + float(duration_s)
        self.shook_replies_left = SHOOK_REPLIES
        self.shook_reason = reason

    def note_reply(self) -> None:
        """Gus answered a message; SHOOK ends after he has answered two."""
        if self.shook_replies_left > 0:
            self.shook_replies_left -= 1

    def is_shook(self, now: float) -> bool:
        return (
            self.shook_until is not None
            and float(now) < self.shook_until
            and self.shook_replies_left > 0
        )

    # -- wake bookkeeping ---------------------------------------------------

    @property
    def last_wake(self) -> dict:
        return {"kind": self.last_wake_kind, "slept_s": self.last_wake_slept}

    def observe_wake(self, now: float, kind: str, slept_s: float | None = None) -> None:
        self.wake_at = float(now)
        self.last_wake_kind = kind
        self.last_wake_slept = slept_s

    # -- chat ---------------------------------------------------------------

    def note_chat(self, now: float) -> None:
        """Any chat clears DROWSY and restarts the idle timer."""
        self.last_chat_at = float(now)

    # -- ticking ------------------------------------------------------------

    def update(self, now: float, cpu_pct: float, stomach_pct: float) -> tuple[str, str]:
        """One sensor tick: wake detection, counters, hysteresis transitions.

        Returns (mood, reason) for the current priority rules.
        """
        now = float(now)
        self.cpu_pct = float(cpu_pct)
        self.stomach_pct = float(stomach_pct)

        gap = now - self.last_tick_at
        self.last_tick_at = now
        if gap > self.config.wake_gap_s:
            # process was paused (Sprite paused): this is a warm wake
            self.observe_wake(now, "warm", slept_s=round(gap, 1))

        # HEATED: enter at >= 85 for 3 consecutive ticks, leave at < 60 for 3.
        if cpu_pct >= HEATED_ENTER_PCT:
            self._hot_ticks += 1
            self._cool_ticks = 0
        elif cpu_pct < HEATED_LEAVE_PCT:
            self._cool_ticks += 1
            self._hot_ticks = 0
        else:  # between 60 and 85: neither streak grows, both break
            self._hot_ticks = 0
            self._cool_ticks = 0
        if not self.heated and self._hot_ticks >= HEATED_TICKS:
            self.heated = True
            self._hot_ticks = 0
            self._cool_ticks = 0
        elif self.heated and self._cool_ticks >= HEATED_TICKS:
            self.heated = False
            self._hot_ticks = 0
            self._cool_ticks = 0

        # STUFFED: enter at >= 80, leave below 70.
        if not self.stuffed and stomach_pct >= STUFFED_ENTER_PCT:
            self.stuffed = True
        elif self.stuffed and stomach_pct < STUFFED_LEAVE_PCT:
            self.stuffed = False

        return self.current(now)

    def current(self, now: float) -> tuple[str, str]:
        """Evaluate the priority rules without mutating counters.

        Used between ticks (e.g. right after a chat clears DROWSY).
        """
        now = float(now)
        if self.is_shook(now):
            return SHOOK, self.shook_reason or "Somebody rewound my evening. I remember."
        if now - self.wake_at < self.config.groggy_s:
            return GROGGY, "Just woke up. Who moved the pie?"
        if self.heated:
            return HEATED, f"Temper's at {self.cpu_pct:.0f}%. Don't poke the turkey."
        if self.stuffed:
            return STUFFED, f"Belly's at {self.stomach_pct:.0f}%. Somebody loosen my belt."
        if now - self.last_chat_at >= self.config.drowsy_after_s:
            return DROWSY, "No chat in a while. The couch is calling."
        return CONTENT, "Belly's fine, temper's fine. Pass the gravy."


def activity_for(mood: str) -> str:
    """Activity value the 3D room understands (docs/M1_CONTRACT.md)."""
    if mood == DROWSY:
        return "on_couch"
    if mood == GROGGY:
        return "waking"
    return "at_table"
