"""Regression tests for the second M2 review (12e486f): _finish hole-fill rules.

Each scenario here corrupted external history before the fix.
"""

from __future__ import annotations

import json

import pytest

from helpers import Checkpointer, SteadyClock, hash_events, make_soul
from spritesoul import FakeRedis


class LoggingStore(FakeRedis):
    """FakeRedis that remembers every command it applied."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.log = []

    def _apply(self, cmd):
        self.log.append(list(cmd))
        return super()._apply(cmd)


def _down(store):
    store.fail_when = lambda _n: True


def test_abandoned_fork_not_resurrected_by_a_later_plain_rollback(tmp_path):
    """ADV 1: fork rollback #1 (local > store) then non-fork rollback #2.

    _finish only looked at the LATEST rollback_detected; once a plain rd2
    followed the diverged rd1, it pushed the abandoned fork originals into
    the store at their old seqs, next to their origin_id copies.
    """
    home = str(tmp_path / "home")
    store, clock, cp = FakeRedis(), SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, store, clock)
    soul.reconcile()
    soul.record("chat", {"n": 1})
    soul.record("chat", {"n": 2})
    cp1 = cp.save(home)
    soul.record("chat", {"n": 3})  # store gets 3

    cp.restore(home, cp1)
    _down(store)
    soul = make_soul(home, store, clock)
    assert soul.reconcile().kind == "DEGRADED"
    forks = [soul.record("fork", {"n": n}) for n in (3, 4, 5)]  # local-only: 3',4',5'
    store.clear_failures()
    soul = make_soul(home, store, clock)
    r1 = soul.reconcile()
    assert r1.kind == "ROLLED_BACK" and r1.diverged
    after_r1 = hash_events(store)

    cp2 = cp.save(home)
    soul.record("chat", {"n": 10})
    cp.restore(home, cp2)
    soul = make_soul(home, store, clock)
    r2 = soul.reconcile()
    assert r2.kind == "ROLLED_BACK" and not r2.diverged and r2.new_detection

    held = hash_events(store)
    fork_ids = {f.id for f in forks}
    raw_fork_seqs = sorted(s for s, ev in held.items() if ev["id"] in fork_ids)
    assert raw_fork_seqs == [], f"abandoned fork originals resurrected at {raw_fork_seqs}"
    copies = sorted(ev["data"]["origin_id"] for ev in held.values()
                    if ev["data"].get("origin_id"))
    assert copies == sorted(fork_ids)  # each fork event kept exactly once, as a copy
    for seq, ev in after_r1.items():  # write once: nothing rewritten
        assert held[seq]["id"] == ev["id"]
    assert make_soul(home, store, clock).reconcile().kind == "COLD_WAKE"


def _pruned_machine(tmp_path, store):
    """event_cap=5: record 1..3, checkpoint, record 4..10, reconcile prunes to 6..10."""
    home = str(tmp_path / "home")
    clock, cp = SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, store, clock, event_cap=5)
    soul.reconcile()
    for n in range(1, 4):
        soul.record("e", {"n": n})
    snap = cp.save(home)
    for n in range(4, 11):
        soul.record("e", {"n": n})
    assert make_soul(home, store, clock, event_cap=5).reconcile().kind == "COLD_WAKE"
    assert sorted(hash_events(store)) == [6, 7, 8, 9, 10]
    return home, clock, cp, snap


def test_cold_wake_after_pruning_writes_no_events(tmp_path):
    """ADV 2 / ADV 11: every COLD_WAKE re-pushed (HSETNX) and re-deleted the
    pruned events, because the min_held guard only covered pre-rd history."""
    store = LoggingStore()
    home, clock, _, _ = _pruned_machine(tmp_path, store)
    store.log.clear()
    assert make_soul(home, store, clock, event_cap=5).reconcile().kind == "COLD_WAKE"
    writes = [c for c in store.log if c[0] in ("HSETNX", "HDEL")]
    assert writes == []
    assert sorted(hash_events(store)) == [6, 7, 8, 9, 10]


@pytest.mark.parametrize("k", range(0, 14))
def test_crash_during_cold_wake_then_plain_rollback_is_not_a_fork(tmp_path, k):
    """ADV 2b: a crash mid-COLD_WAKE used to leave re-pushed pruned seqs in the
    store, lowering min_held, so restoring a plain checkpoint read the pruned
    range as holes and was misclassified as a DIVERGED fork."""
    store = FakeRedis()
    home, clock, cp, snap = _pruned_machine(tmp_path, store)
    store.fail_after = store.calls + k
    make_soul(home, store, clock, event_cap=5).reconcile()  # may crash part way
    store.clear_failures()
    assert min(hash_events(store)) == 6  # nothing pruned came back

    cp.restore(home, snap)  # plain restore to seq 3: no fork
    r = make_soul(home, store, clock, event_cap=5).reconcile()
    assert r.kind == "ROLLED_BACK" and r.new_detection
    assert r.diverged is False and r.divergent_local_events == []
    assert [e.seq for e in r.lost_events] == [6, 7, 8, 9, 10]
    assert not any(ev["data"].get("origin_id") for ev in hash_events(store).values())


def test_record_collision_degrades_so_the_retry_loop_reconciles(tmp_path):
    """ADV 17: a seq collision made record() local-only but left degraded=False,
    so a caller that retries only while degraded never reconciled."""
    home = str(tmp_path / "home")
    store, clock = FakeRedis(), SteadyClock()
    soul = make_soul(home, store, clock)
    soul.reconcile()
    soul.record("chat", {"n": 1})
    foreign = {"seq": 2, "id": "f" * 32, "ts": "2026-11-28T00:00:00Z", "boot_id": "other",
               "kind": "chat", "data": {"n": "foreign"}}
    store.execute(["HSETNX", "soul:gus:events", "2", json.dumps(foreign)])
    mine = soul.record("chat", {"n": 2})  # collides with the foreign seq 2
    assert soul.degraded is True
    assert hash_events(store)[2]["id"] == "f" * 32  # write once: not overwritten

    r = soul.retry()
    assert r.kind == "ROLLED_BACK" and r.diverged
    assert soul.degraded is False
    ids = {ev["data"].get("origin_id") for ev in hash_events(store).values()}
    assert mine.id in ids  # our colliding event survives as a copy
    after = soul.record("chat", {"n": 3})
    assert hash_events(store)[after.seq]["id"] == after.id


# ---- third review (09c9dc8) ---------------------------------------------------


def _wipe(store, name="gus"):
    for key in list(store._data):
        if key.startswith(f"soul:{name}:"):
            del store._data[key]


@pytest.mark.parametrize("diverged", [False, True])
def test_wiped_store_after_a_rollback_is_resync_not_a_false_rollback(tmp_path, diverged):
    """NEW-1: after any earlier rollback, a flushed store made reconcile resume
    the old rollback (false ROLLED_BACK, new_detection=True) and drop the common
    history before it from external memory."""
    home = str(tmp_path / "home")
    store, clock, cp = FakeRedis(), SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, store, clock)
    soul.reconcile()
    soul.record("chat", {"n": 1})
    soul.record("chat", {"n": 2})
    snap = cp.save(home)
    soul.record("chat", {"n": 3})
    cp.restore(home, snap)
    if diverged:
        _down(store)
        soul = make_soul(home, store, clock)
        soul.reconcile()
        soul.record("fork", {"n": 3})
        store.clear_failures()
    soul = make_soul(home, store, clock)
    r1 = soul.reconcile()
    assert r1.kind == "ROLLED_BACK" and r1.diverged is diverged
    soul.record("chat", {"n": "after"})
    local = [(e.seq, e.id, e.kind, e.data) for e in soul._events]

    _wipe(store)
    soul = make_soul(home, store, clock)
    r2 = soul.reconcile()
    assert r2.kind == "RESYNC" and not r2.new_detection
    assert soul.restores() == []  # no stale restore record re-appended
    held = hash_events(store)
    abandoned = {e[1] for e in local if e[2] == "fork" and not e[3].get("origin_id")}
    assert len(abandoned) == int(diverged)
    for seq, eid, kind, data in local:
        if eid in abandoned:
            assert all(ev["id"] != eid for ev in held.values())  # only via its copy
        else:
            assert held[seq]["id"] == eid  # common history pushed back, incl. 1 and 2
    assert make_soul(home, store, clock).reconcile().kind == "COLD_WAKE"


@pytest.mark.parametrize("extra", [2, 5])
def test_degraded_events_behind_a_pruned_store_are_preserved(tmp_path, extra):
    """NEW-2: degraded recording on a rolled-back body far behind a pruned store
    produced seqs BELOW the store's held window; they were taken for pruned
    common history and silently dropped (not stored, not copied, not reported)."""
    home = str(tmp_path / "home")
    store, clock, cp = FakeRedis(), SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, store, clock, event_cap=5)
    soul.reconcile()
    soul.record("e", {"n": 1})
    soul.record("e", {"n": 2})
    snap = cp.save(home)
    for n in range(3, 11):
        soul.record("e", {"n": n})
    assert make_soul(home, store, clock, event_cap=5).reconcile().kind == "COLD_WAKE"
    assert sorted(hash_events(store)) == [6, 7, 8, 9, 10]

    cp.restore(home, snap)
    _down(store)
    soul = make_soul(home, store, clock, event_cap=5)
    assert soul.reconcile().kind == "DEGRADED"
    degraded = [soul.record("deg", {"n": n}) for n in range(extra)]
    store.clear_failures()
    r = soul.retry()
    assert r.kind == "ROLLED_BACK" and r.diverged and r.new_detection
    assert {e.id for e in r.divergent_local_events} >= {e.id for e in degraded}
    assert [e.seq for e in r.lost_events] == [6, 7, 8, 9, 10]
    copies = {ev["data"].get("origin_id") for ev in hash_events(store).values()}
    for e in degraded:
        assert e.id in copies or e.id in {ev["id"] for ev in hash_events(store).values()}
    assert make_soul(home, store, clock, event_cap=5).reconcile().kind == "COLD_WAKE"


def test_plain_rollback_behind_a_pruned_store_is_still_not_a_fork(tmp_path):
    """Counterpart of NEW-2: events confirmed before the checkpoint and since
    pruned must still read as common history (no false fork)."""
    home = str(tmp_path / "home")
    store, clock, cp = FakeRedis(), SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, store, clock, event_cap=5)
    soul.reconcile()
    for n in range(1, 4):
        soul.record("e", {"n": n})
    snap = cp.save(home)
    for n in range(4, 11):
        soul.record("e", {"n": n})
    make_soul(home, store, clock, event_cap=5).reconcile()
    cp.restore(home, snap)
    r = make_soul(home, store, clock, event_cap=5).reconcile()
    assert r.kind == "ROLLED_BACK" and r.diverged is False and r.divergent_local_events == []


def test_store_wiped_mid_run_does_not_strand_earlier_history(tmp_path):
    """NEW-3: a flush while running, then record(), left a one-event store that
    looked pruned below it; the earlier history was never pushed back."""
    home = str(tmp_path / "home")
    store, clock = FakeRedis(), SteadyClock()
    soul = make_soul(home, store, clock)
    soul.reconcile()
    for n in range(1, 6):
        soul.record("e", {"n": n})
    _wipe(store)
    soul.record("e", {"n": 6})
    assert soul.degraded is True  # caller's retry loop will reconcile
    assert hash_events(store) == {}  # nothing written into the wiped store
    assert soul.retry().kind == "RESYNC"
    assert sorted(hash_events(store)) == [1, 2, 3, 4, 5, 6]
    assert make_soul(home, store, clock).reconcile().kind == "COLD_WAKE"
