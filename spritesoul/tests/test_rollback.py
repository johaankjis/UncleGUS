"""Rollback handling: detection, healing, exactly-one reporting across crash
windows at every store command, restarts, pruning, and write-once history
(invariants 1, 3, 4, 6, 7)."""

import shutil

import pytest

from spritesoul import FakeRedis, Soul

from helpers import (
    Checkpointer,
    SteadyClock,
    assert_recovered,
    hash_events,
    make_soul,
    raw_get,
    scenario_rollback,
)
from test_store_upstash_path import PathEmulatorStore

# every store spritesoul supports end to end: the in-process FakeRedis and
# the path wire over the Fly-connector emulator (UpstashRedis json-wire
# transport details are covered by test_store_upstash*.py).
STORES = [FakeRedis, PathEmulatorStore]


@pytest.mark.parametrize("store_cls", STORES)
def test_rollback_flow_full(tmp_path, store_cls):
    home, clock, cp = tmp_path / "home", SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, clock=clock, store=store_cls())
    soul.reconcile()
    for i in range(4):
        soul.record("note", {"i": i})
    cp_dir = cp.save(home)
    lisa = soul.record("invite", {"to": "lisa"})
    bob = soul.record("invite", {"to": "bob"})
    cp.restore(home, cp_dir)

    s2 = make_soul(home, soul.store, clock)
    clock.advance(5.0)
    r = s2.reconcile()

    assert r.kind == "ROLLED_BACK"
    assert [e.to_dict() for e in r.lost_events] == [lisa.to_dict(), bob.to_dict()]
    assert r.new_detection is True
    assert r.diverged is False

    # the local journal carries one rollback_detected event above the gap
    from spritesoul.events import read_journal
    journal = read_journal(home)
    rd = journal[-1]
    assert rd.kind == "rollback_detected"
    assert rd.seq == 7  # max(local=4, store=6) + 1
    assert rd.data == {
        "restore_id": r.restore_id,
        "lost_from": 5, "lost_to": 6, "lost_count": 2,
        "lost_kinds": ["invite", "invite"], "diverged": False,
    }
    assert rd.ts == r.detected_at
    assert [e.seq for e in journal] == [1, 2, 3, 4, 7]  # the 5..6 gap is the scar

    # one restores record, exactly once
    recs = s2.restores()
    assert len(recs) == 1
    rec = recs[0]
    assert rec == {
        "restore_id": r.restore_id,
        "detected_at": r.detected_at,
        "from_seq": 5, "to_seq": 6,
        "lost_kinds": ["invite", "invite"], "diverged": False,
    }
    # restore_ids set kept in sync
    assert s2.store.execute(["SISMEMBER", "soul:gus:restore_ids",
                             r.restore_id]) == 1

    # invariant 1: next local seq is above every seq the store has ever held
    he = hash_events(s2.store)
    ev = s2.record("after", {})
    assert ev.seq == 8 and ev.seq > max(he)
    assert max(hash_events(s2.store)) == 8


def test_rollback_idempotent_same_process(tmp_path):
    home, clock, cp = tmp_path / "home", SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    for i in range(3):
        soul.record("note", {"i": i})
    cp_dir = cp.save(home)
    soul.record("invite", {"to": "lisa"})
    cp.restore(home, cp_dir)
    s2 = make_soul(home, soul.store, clock)
    r1 = s2.reconcile()
    assert r1.kind == "ROLLED_BACK" and r1.new_detection is True
    for _ in range(3):
        r = s2.reconcile()
        assert r.kind == "COLD_WAKE"
        assert r.new_detection is False
    assert len(s2.restores()) == 1


def test_rollback_repeated_restarts_one_report(tmp_path):
    home, clock, cp = tmp_path / "home", SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    cp_dir = cp.save(home)
    soul.record("b", {})
    cp.restore(home, cp_dir)
    store = soul.store
    kinds = []
    for _ in range(4):
        s = make_soul(home, store, clock)
        kinds.append(s.reconcile().kind)
    assert kinds[0] == "ROLLED_BACK"
    assert kinds[1:] == ["COLD_WAKE", "COLD_WAKE", "COLD_WAKE"]
    assert len(Soul(name="gus", local_dir=home, store=store,
                   clock=clock).restores()) == 1


def test_two_sequential_rollbacks_distinct_restore_ids(tmp_path):
    home, clock, cp = tmp_path / "home", SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    cp1 = cp.save(home)
    soul.record("b", {})
    cp2 = cp.save(home)
    soul.record("c", {})
    store = soul.store

    cp.restore(home, cp2)  # rollback 1: lose event c
    r1 = make_soul(home, store, clock).reconcile()
    assert r1.kind == "ROLLED_BACK" and r1.new_detection is True
    assert [e.seq for e in r1.lost_events] == [3]

    cp.restore(home, cp1)  # rollback 2: lose b, c and rollback 1's marker
    r2 = make_soul(home, store, clock).reconcile()
    assert r2.kind == "ROLLED_BACK" and r2.new_detection is True
    assert [e.seq for e in r2.lost_events] == [2, 3, 4]
    assert r2.restore_id != r1.restore_id  # different rollbacks, different ids
    assert len(make_soul(home, store, clock).restores()) == 2
    assert make_soul(home, store, clock).reconcile().kind == "COLD_WAKE"


def test_store_events_write_once_across_rollback(tmp_path):
    """Invariant 3: reconcile/rollback handling never overwrites or deletes
    stored events (only event_cap pruning may)."""
    home, clock, cp = tmp_path / "home", SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    for i in range(3):
        soul.record("note", {"i": i})
    cp_dir = cp.save(home)
    soul.record("invite", {"to": "lisa"})
    cp.restore(home, cp_dir)
    store = soul.store
    snapshot = hash_events(store)
    make_soul(home, store, clock).reconcile()  # ROLLED_BACK
    after = hash_events(store)
    for s, v in snapshot.items():
        assert after[s] == v  # nothing mutated
    assert set(after) > set(snapshot)  # the rd event was ADDED, never replaced
    assert max(after) > max(snapshot)


@pytest.mark.parametrize("store_cls", STORES)
def test_rollback_crash_windows_at_every_command_index(tmp_path, store_cls):
    """Invariant 4: break the store at every command index of rollback
    handling; after recovery there is exactly one restores record and a
    consistent state. Parametrized over the path wire too: every crash
    index there also tears the emulated HSETNX claim protocol, and the
    recovery must still heal exactly like real HSETNX would."""
    for k in range(24):
        root = tmp_path / f"k{k}"
        root.mkdir()
        home, store, forked, clock = scenario_rollback(
            root, store=store_cls())
        clock.advance(11.0)  # rd gets a later ts than the old heartbeat
        base = store.calls
        store.fail_after = base + k
        s1 = Soul(name="gus", local_dir=home, store=store, clock=clock)
        r1 = s1.reconcile()
        assert r1.kind in ("ROLLED_BACK", "DEGRADED"), r1.kind
        store.clear_failures()
        s2 = Soul(name="gus", local_dir=home, store=store, clock=clock)
        r2 = s2.reconcile()
        assert r2.kind != "DEGRADED", r2.error
        trues = sum(1 for r in (r1, r2) if r.new_detection)
        assert trues <= 1  # never reported twice
        assert_recovered(home, store, clock, None)


def test_reincarnated_flow(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    events = [soul.record("note", {"i": i}) for i in range(3)]
    soul.add_lesson("bones")
    shutil.rmtree(home)
    s2 = make_soul(home, soul.store, clock)
    r = s2.reconcile()
    assert r.kind == "REINCARNATED"
    assert [e.to_dict() for e in r.lost_events] == [e.to_dict() for e in events]
    assert r.new_detection is True
    rec = s2.restores()
    assert len(rec) == 1 and rec[0]["from_seq"] == 1 and rec[0]["to_seq"] == 3
    assert s2.lessons() == ["bones"]
    # next boots are plain cold wakes with no extra reports
    for _ in range(2):
        s3 = make_soul(home, soul.store, clock)
        assert s3.reconcile().kind == "COLD_WAKE"
    assert len(make_soul(home, soul.store, clock).restores()) == 1


def test_reincarnated_crash_windows(tmp_path):
    for k in range(20):
        root = tmp_path / f"k{k}"
        root.mkdir()
        home, store, _, clock = scenario_rollback(root, wipe=True)
        clock.advance(11.0)
        base = store.calls
        store.fail_after = base + k
        s1 = Soul(name="gus", local_dir=home, store=store, clock=clock)
        r1 = s1.reconcile()
        assert r1.kind in ("REINCARNATED", "DEGRADED"), r1.kind
        store.clear_failures()
        assert_recovered(home, store, clock, None, wipe=True)


def test_lessons_and_restores_survive_rollback(tmp_path):
    home, clock, cp = tmp_path / "home", SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.add_lesson("never install fancy_gravy")
    soul.record("a", {})
    cp_dir = cp.save(home)
    soul.record("b", {})
    cp.restore(home, cp_dir)
    s2 = make_soul(home, soul.store, clock)
    r = s2.reconcile()
    assert r.kind == "ROLLED_BACK"
    assert s2.lessons() == ["never install fancy_gravy"]
    assert len(s2.restores()) == 1
    # and a lesson learned from the rollback is visible immediately
    assert s2.add_lesson("do not repeat the gravy incident")
    assert s2.lessons() == ["do not repeat the gravy incident",
                            "never install fancy_gravy"]


def test_event_cap_pruning(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock, event_cap=5)
    soul.reconcile()
    for i in range(10):
        soul.record("note", {"i": i})
    he = hash_events(soul.store)
    assert sorted(he) == list(range(1, 11))
    s2 = make_soul(home, soul.store, clock, event_cap=5)
    r = s2.reconcile()  # COLD_WAKE + prune to the newest 5
    assert r.kind == "COLD_WAKE"
    he = hash_events(soul.store)
    assert sorted(he) == [6, 7, 8, 9, 10]  # only event_cap pruning deletes
    assert [e.seq for e in s2.recent(3)] == [8, 9, 10]
    # lessons are not events and are never pruned by event_cap
    s2.add_lesson("kept")
    assert s2.lessons() == ["kept"]
    assert s2.store.execute(["HLEN", "soul:gus:events"]) == 5


def test_deep_rollback_across_pruned_window(tmp_path):
    """Rollback so deep that the local head was pruned from the store's
    window: still a plain ROLLED_BACK (assume-common history), never a
    false fork, and only the still-held events are reported lost."""
    home, clock, cp = tmp_path / "home", SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, clock=clock, event_cap=5)
    soul.reconcile()
    for i in range(3):
        soul.record("early", {"i": i})
    cp_dir = cp.save(home)
    for i in range(9):
        soul.record("late", {"i": i})
    s2 = make_soul(home, soul.store, clock, event_cap=5)
    assert s2.reconcile().kind == "COLD_WAKE"  # prunes to the newest 5
    cp.restore(home, cp_dir)  # local back at 3; store holds only 8..12
    s3 = make_soul(home, soul.store, clock, event_cap=5)
    r = s3.reconcile()
    assert r.kind == "ROLLED_BACK"
    assert r.diverged is False  # pruned != forked
    assert [e.seq for e in r.lost_events] == [8, 9, 10, 11, 12]  # still held
    assert s3.seq == 13
    assert len(s3.restores()) == 1


def test_second_rollback_after_rd_pruned_by_event_cap(tmp_path):
    """Finding 3a: rollback #1's rollback_detected event (seq 6) is pruned
    by event_cap=5 after events 7..12 are recorded. Restoring a
    checkpoint that ends at that marker (L=6, N=12) must detect rollback
    #2 with exact lost events and one new restores record. The old code
    treated the pruned marker as "not stored", re-inserted it at seq 6,
    SET the seq key BACKWARDS (12 -> 6), reported nothing (the id was
    already in restores), and pruned it again -- stuck forever."""
    import shutil
    cap = 5
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock, event_cap=cap)
    soul.reconcile()
    for i in range(3):
        soul.record("note", {"i": i})
    cp_a = tmp_path / "cp-a"
    shutil.copytree(home, cp_a)
    soul.record("invite", {"to": "lisa"})     # seq 4
    soul.record("invite", {"to": "bob"})      # seq 5
    store = soul.store

    shutil.rmtree(home)                        # rollback #1
    shutil.copytree(cp_a, home)
    s2 = make_soul(home, store, clock, event_cap=cap)
    r1 = s2.reconcile()
    assert r1.kind == "ROLLED_BACK" and r1.new_detection is True  # rd1 @ 6
    assert [e.seq for e in r1.lost_events] == [4, 5]

    cp_b = tmp_path / "cp-b"                  # checkpoint ending at rd1
    shutil.copytree(home, cp_b)
    for i in range(6):
        s2.record("late", {"i": i})           # seqs 7..12
    s3 = make_soul(home, store, clock, event_cap=cap)
    assert s3.reconcile().kind == "COLD_WAKE"  # prunes: rd1 @ 6 is gone
    assert store.execute(["HGET", "soul:gus:events", "6"]) is None
    assert raw_get(store, "seq") == "12"

    shutil.rmtree(home)                        # rollback #2, to cp_b
    shutil.copytree(cp_b, home)
    s4 = make_soul(home, store, clock, event_cap=cap)
    r2 = s4.reconcile()
    assert r2.kind == "ROLLED_BACK"            # detected, not resumed old news
    assert r2.new_detection is True
    assert [e.seq for e in r2.lost_events] == [8, 9, 10, 11, 12]  # still held
    assert raw_get(store, "seq") == "13"        # never regressed to 6
    recs = s4.restores()
    assert len(recs) == 2                       # one per rollback
    assert {rec["restore_id"] for rec in recs} == {r1.restore_id, r2.restore_id}
    assert recs[0]["restore_id"] == r1.restore_id   # oldest first
    # and the machine is not stuck: the next boot is a cold wake
    assert make_soul(home, store, clock, event_cap=cap).reconcile().kind \
        == "COLD_WAKE"
    assert len(make_soul(home, store, clock, event_cap=cap).restores()) == 2


def test_second_rollback_detected_despite_backward_clock_skew(tmp_path):
    """Finding 3b: after rollback #1 the clock steps BACK one second, so
    the post-handling heartbeat is written with an earlier timestamp than
    rd1's. Restoring a checkpoint that ends at rd1 must still detect
    rollback #2: the old code decided "the finish step is missing" by
    comparing timestamps, re-resumed the fully-handled rollback #1
    forever and swallowed the new one."""
    import shutil
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    cp_a = tmp_path / "cp-a"
    shutil.copytree(home, cp_a)
    soul.record("b", {})
    store = soul.store

    shutil.rmtree(home)                        # rollback #1
    shutil.copytree(cp_a, home)
    s2 = make_soul(home, store, clock)
    r1 = s2.reconcile()
    assert r1.kind == "ROLLED_BACK" and r1.new_detection is True  # rd1 @ 3

    clock.advance(-1.0)                        # the clock steps BACK
    assert s2.reconcile().kind == "COLD_WAKE"  # heartbeat now predates rd1.ts
    hb = raw_get(store, "heartbeat")
    from spritesoul.events import read_journal
    assert hb < read_journal(home)[-1].ts      # the skew is real

    cp_b = tmp_path / "cp-b"                   # checkpoint ending at rd1
    shutil.copytree(home, cp_b)
    s2.record("c", {})                          # seq 4, healthy
    shutil.rmtree(home)                         # rollback #2, to cp_b
    shutil.copytree(cp_b, home)
    s3 = make_soul(home, store, clock)
    r2 = s3.reconcile()
    assert r2.kind == "ROLLED_BACK"             # NOT a resume of rollback #1
    assert r2.new_detection is True
    assert [e.seq for e in r2.lost_events] == [4]
    assert r2.restore_id != r1.restore_id
    assert len(s3.restores()) == 2
    assert make_soul(home, store, clock).reconcile().kind == "COLD_WAKE"


def test_torn_rollback_detected_line_redetects_same_restore_id(tmp_path):
    """Crash *during* the local journal write of the rollback_detected
    event: the torn line is skipped, the rollback is re-detected fresh, and
    the deterministic restore_id is exactly the one derived from the
    pre-crash heads."""
    home, clock, cp = tmp_path / "home", SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    events = [soul.record("note", {"i": i}) for i in range(3)]
    cp_dir = cp.save(home)
    soul.record("invite", {"to": "lisa"})
    bob = soul.record("invite", {"to": "bob"})
    cp.restore(home, cp_dir)
    store = soul.store

    from spritesoul.soul import _restore_id
    expected_id = _restore_id("gus", events[-1].id, bob.id)

    # torn local write of the rd line (crash during step (a)); steps (b)/(c)
    # never ran, so nothing about the rollback is in the store yet
    from spritesoul.events import journal_path, write_seq_file
    with open(journal_path(home), "a", encoding="utf-8") as f:
        f.write('{"seq": 7, "id": "tor')  # torn rd line, no newline
    write_seq_file(home, 7)

    s2 = make_soul(home, store, clock)
    assert s2.seq == 3  # last valid journal event wins (invariant 6)
    r = s2.reconcile()
    assert r.kind == "ROLLED_BACK"
    assert r.restore_id == expected_id  # same rollback => same deterministic id
    assert r.new_detection is True  # nothing had been reported yet
    assert len(s2.restores()) == 1
    # state consistent from here on
    s3 = make_soul(home, store, clock)
    assert s3.reconcile().kind == "COLD_WAKE"
    assert len(s3.restores()) == 1
