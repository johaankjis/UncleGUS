"""spritesoul: roll back the machine, not the memory.

A small library for agents that live on Fly.io Sprites (or anywhere the
filesystem can be checkpointed and restored). It keeps a seq-numbered event
journal on disk -- inside the checkpoint -- and mirrors it to an external
store (Upstash Redis via a Sprites gateway, or any Redis-like backend)
that never rolls back. On boot, ``Soul.reconcile()`` compares the two and
tells you whether the machine was restored, exactly which events were
erased, and whether the timeline forked -- then heals both sides without
ever overwriting or dropping history.

Gus is the demo; this library is the product. It contains nothing
Gus-specific: stdlib + httpx only.
"""

from .actions import Action
from .events import Event
from .store import FakeRedis, SoulUnavailable, UpstashRedis
from .soul import ReconcileResult, Soul

__all__ = [
    "Soul",
    "Action",
    "FakeRedis",
    "UpstashRedis",
    "Event",
    "ReconcileResult",
    "SoulUnavailable",
]

__version__ = "0.1.0"
