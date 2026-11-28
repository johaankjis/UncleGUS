"""Event dataclass and the on-disk local journal.

The local journal lives inside the checkpointed filesystem, so it travels
back in time on every restore. It is written strictly *before* any external
store write (see :mod:`spritesoul.soul`): a crash or store failure after the
local write must look like a RESYNC later, never like a rollback.

Files inside ``local_dir``:

* ``journal.jsonl`` -- one event JSON per line, append + flush + fsync.
* ``seq``           -- last local seq, written atomically (temp + fsync +
  ``os.replace``). The journal is the source of truth: a torn last line or a
  ``seq`` file that disagrees with the journal is tolerated, and the last
  *valid* journal event wins.
"""

from __future__ import annotations

import json
import os
import copy
from dataclasses import dataclass
from pathlib import Path

JOURNAL_NAME = "journal.jsonl"
SEQ_NAME = "seq"
SYNCED_NAME = "synced"  # highest local seq the store has confirmed (contiguous)


@dataclass
class Event:
    """One thing that happened.

    ``id`` is a fresh uuid4 hex per event and is the identity used for
    divergence checks: same seq + same id = same event.
    """

    seq: int
    id: str
    ts: str
    boot_id: str
    kind: str
    data: dict

    def to_dict(self) -> dict:
        return {
            "seq": int(self.seq),
            "id": str(self.id),
            "ts": str(self.ts),
            "boot_id": str(self.boot_id),
            "kind": str(self.kind),
            "data": dict(self.data),
        }

    @classmethod
    def from_dict(cls, d) -> "Event":
        if not isinstance(d, dict):
            raise TypeError("event must be a dict")
        return cls(
            seq=int(d["seq"]),
            id=str(d["id"]),
            ts=str(d["ts"]),
            boot_id=str(d["boot_id"]),
            kind=str(d["kind"]),
            data=copy.deepcopy(d.get("data") or {}),
        )


def parse_event(raw) -> Event | None:
    """Parse a stored/journaled event; None for missing or corrupt input."""
    if raw is None:
        return None
    try:
        return Event.from_dict(json.loads(raw))
    except Exception:
        return None


def dumps_event(ev: Event) -> str:
    return json.dumps(ev.to_dict(), separators=(",", ":"))


# --------------------------------------------------------------------------
# journal files
# --------------------------------------------------------------------------

def journal_path(local_dir) -> Path:
    return Path(local_dir) / JOURNAL_NAME


def seq_path(local_dir) -> Path:
    return Path(local_dir) / SEQ_NAME


def read_journal(local_dir) -> list[Event]:
    """All valid events, ascending. Torn/corrupt lines are skipped:
    the last valid journal event wins (invariant 6)."""
    try:
        text = journal_path(local_dir).read_text(encoding="utf-8")
    except OSError:
        return []  # missing or unreadable journal == empty history
    events = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        ev = parse_event(line)
        if ev is not None:
            events.append(ev)
    return events


def append_journal(local_dir, ev: Event) -> None:
    """Append one event, flush + fsync (durable before we talk to the store).

    If a previous crash left a torn line without its newline, terminate it
    first so this event lands on its own line instead of being glued to the
    fragment (the fragment itself stays in the file, invalid and skipped)."""
    p = journal_path(local_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    torn_tail = False
    try:
        if p.stat().st_size > 0:
            with open(p, "rb") as f:
                f.seek(-1, os.SEEK_END)
                torn_tail = f.read(1) != b"\n"
    except OSError:
        torn_tail = False
    with open(p, "a", encoding="utf-8") as f:
        if torn_tail:
            f.write("\n")
        f.write(dumps_event(ev) + "\n")
        f.flush()
        os.fsync(f.fileno())


def write_seq_file(local_dir, seq: int) -> None:
    """Write the seq file atomically: temp file + fsync + os.replace."""
    d = Path(local_dir)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (SEQ_NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(str(int(seq)))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, seq_path(d))
    _fsync_dir(d)


def write_synced_file(local_dir, seq: int) -> None:
    """Atomically record the sync watermark: every local event with
    seq <= this value was confirmed in the store. Lives in local_dir, so it
    rolls back with checkpoints -- exactly the knowledge the checkpoint had."""
    d = Path(local_dir)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (SYNCED_NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(str(int(seq)))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, d / SYNCED_NAME)
    _fsync_dir(d)


def read_synced_file(local_dir) -> int | None:
    """None when absent or unreadable (directories from before the watermark)."""
    try:
        return int((Path(local_dir) / SYNCED_NAME).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def read_seq_file(local_dir) -> int | None:
    try:
        return int(seq_path(local_dir).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _fsync_dir(d: Path) -> None:
    try:
        fd = os.open(d, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)
