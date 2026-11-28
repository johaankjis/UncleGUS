"""Shared helpers for spritesoul tests: offline, fast, no network.

Importable because pytest puts this directory on sys.path (no __init__.py,
prepend import mode), same as the top-level ``tests/`` directory.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from spritesoul import FakeRedis, Soul


class SteadyClock:
    """Injectable clock: deterministic timestamps, manual advance."""

    def __init__(self, start=1_700_000_000.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, dt):
        self.now += float(dt)


def make_soul(local_dir, store=None, clock=None, name="gus", **kw):
    return Soul(
        name=name,
        local_dir=local_dir,
        store=store if store is not None else FakeRedis(),
        clock=clock if clock is not None else SteadyClock(),
        **kw,
    )


def hash_events(store, name="gus"):
    """The store's events hash as {seq: event dict}."""
    key = f"soul:{name}:events"
    keys = sorted(store.execute(["HKEYS", key]), key=int)
    if not keys:
        return {}
    vals = store.execute(["HMGET", key, *keys])
    return {int(k): json.loads(v) for k, v in zip(keys, vals)}


def raw_get(store, suffix, name="gus"):
    return store.execute(["GET", f"soul:{name}:{suffix}"])


class Checkpointer:
    """Simulate a Sprite checkpoint (save) and a restore (put the copy back)."""

    def __init__(self, root):
        self.root = Path(root)
        self.n = 0

    def save(self, local_dir):
        self.n += 1
        dest = self.root / f"checkpoint-{self.n}"
        shutil.copytree(local_dir, dest)
        return dest

    def restore(self, local_dir, cp_dir):
        shutil.rmtree(local_dir)
        shutil.copytree(cp_dir, local_dir)


def scenario_rollback(root, *, fork=False, wipe=False, event_cap=1000,
                      store=None):
    """Build a machine whose next reconcile() must handle a rollback.

    ``store``: a store to use instead of a fresh FakeRedis (e.g. a
    PathEmulatorStore, to run the scenario over the path wire).

    * plain:  local [1,2,3] vs store [1..3, invite4, invite5]  -> ROLLED_BACK
    * fork:   local [1,2,3, forked4'] vs store [1..3, invite4, invite5]
              -> ROLLED_BACK diverged (the forked event was recorded while
              the store was degraded, on the rolled-back timeline)
    * wipe:   no local journal, store [1..5]                    -> REINCARNATED

    Returns (home, store, forked_event_or_None, clock).
    """
    clock = SteadyClock()
    home = Path(root) / "home"
    store = store if store is not None else FakeRedis()
    soul = Soul(name="gus", local_dir=home, store=store, clock=clock,
                event_cap=event_cap)
    soul.reconcile()  # NEWBORN
    for i in range(3):
        soul.record("note", {"i": i})
    cp_dir = Path(root) / "cp"
    shutil.copytree(home, cp_dir)
    lisa = soul.record("invite", {"to": "lisa"})   # seq 4
    bob = soul.record("invite", {"to": "bob"})      # seq 5
    if wipe:
        shutil.rmtree(home)
        return home, store, None, clock
    if fork:
        store.fail_after = store.calls  # degrade the store
        shutil.rmtree(home)
        shutil.copytree(cp_dir, home)
        s = Soul(name="gus", local_dir=home, store=store, clock=clock,
                 event_cap=event_cap)
        ev = s.record("forked", {"n": 9})  # local-only, on the forked timeline
        store.clear_failures()
        return home, store, ev, clock
    shutil.rmtree(home)
    shutil.copytree(cp_dir, home)
    return home, store, None, clock


def assert_recovered(home, store, clock, forked_ev, *, wipe=False,
                     event_cap=1000):
    """After a crash + recovery reconcile: exactly one restore record,
    write-once history intact, fork copies complete, next boot COLD_WAKE.
    Returns the recovery Soul (its reconcile already ran)."""
    soul = Soul(name="gus", local_dir=home, store=store, clock=clock,
                event_cap=event_cap)
    r = soul.reconcile()
    assert r.kind != "DEGRADED", r.error
    recs = soul.restores()
    assert len(recs) == 1, recs
    rec = recs[0]
    if wipe:
        assert rec["from_seq"] == 1 and rec["to_seq"] == 5
        assert rec["lost_kinds"] == ["note", "note", "note",
                                     "invite", "invite"]
    else:
        assert rec["from_seq"] == 4 and rec["to_seq"] == 5
        assert rec["lost_kinds"] == ["invite", "invite"]
    he = hash_events(store)
    # the store's copy of the erased events is byte-identical (write once)
    assert he[4]["data"] == {"to": "lisa"}
    assert he[5]["data"] == {"to": "bob"}
    if forked_ev is not None:
        assert rec["diverged"] is True
        origin_ids = {v["data"]["origin_id"] for v in he.values()
                      if v["data"].get("origin_id")}
        assert origin_ids == {forked_ev.id}, origin_ids
    else:
        assert rec["diverged"] is False
    # fully healed: the next boot is a boring cold wake
    s3 = Soul(name="gus", local_dir=home, store=store, clock=clock,
              event_cap=event_cap)
    r3 = s3.reconcile()
    assert r3.kind == "COLD_WAKE", (r3.kind, r3.error)
    he3 = hash_events(store)
    assert max(he3) == s3.seq
    assert set(he3) >= set(he)
    for s, v in he.items():
        assert he3[s] == v, f"store event at seq {s} was mutated"
    return soul
