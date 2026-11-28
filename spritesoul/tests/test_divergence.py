"""Divergence: timelines that forked in either direction (invariant 5).
Both scenarios are built the realistic way: restore an old checkpoint, then
record new events while the store is degraded, then let the store come back."""

import pytest

from spritesoul import FakeRedis, Soul

from helpers import (
    SteadyClock,
    assert_recovered,
    hash_events,
    make_soul,
    scenario_rollback,
)
from test_store_upstash_path import PathEmulatorStore

# the path wire (UpstashRedis + the Fly-connector emulator) speaks the
# same write-once HSETNX semantics as FakeRedis, so the fork scenarios must
# hold identically over both stores.
STORES = [FakeRedis, PathEmulatorStore]


@pytest.mark.parametrize("store_cls", STORES)
def test_fork_local_behind_store(tmp_path, store_cls):
    """local [1,2,3, forked4'] vs store [1,2,3, invite4, invite5]"""
    home, store, forked, clock = scenario_rollback(
        tmp_path, fork=True, store=store_cls())
    soul = make_soul(home, store, clock)
    r = soul.reconcile()

    assert r.kind == "ROLLED_BACK"  # NOT a plain rollback alarm shape:
    assert r.diverged is True        # it carries the fork
    assert [e.seq for e in r.lost_events] == [4, 5]
    assert [e.data for e in r.lost_events] == [{"to": "lisa"}, {"to": "bob"}]
    assert [e.id for e in r.divergent_local_events] == [forked.id]

    # the forked event is re-recorded under a NEW seq with origin markers
    he = hash_events(store)
    copies = [v for v in he.values() if v["data"].get("origin_id") == forked.id]
    assert len(copies) == 1
    cp = copies[0]
    assert cp["kind"] == "forked"
    assert cp["seq"] > 6  # above the store's old max
    assert cp["data"]["origin_seq"] == 4
    assert cp["data"]["n"] == 9  # original data preserved

    # write-once: the store's forked-over events are untouched
    assert he[4]["data"] == {"to": "lisa"}
    assert he[5]["data"] == {"to": "bob"}

    # heads are level again; the next boot is a boring cold wake
    assert max(he) == soul.seq
    assert make_soul(home, store, clock).reconcile().kind == "COLD_WAKE"
    assert len(soul.restores()) == 1


def test_fork_local_ahead_of_store(tmp_path):
    """local [1, 2c, 3c, 4c] vs store [1, 2, 3]: must NOT be a plain RESYNC."""
    import shutil
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("one", {})
    shutil.copytree(home, tmp_path / "cp1")
    e2 = soul.record("two", {})
    e3 = soul.record("three", {})
    store = soul.store

    store.fail_after = store.calls  # degrade the store
    shutil.rmtree(home)
    shutil.copytree(tmp_path / "cp1", home)  # roll the disk back to seq 1
    s2 = make_soul(home, store, clock)
    ev2 = s2.record("two-prime", {})   # local-only, on the forked timeline
    ev3 = s2.record("three-prime", {})
    ev4 = s2.record("four-prime", {})
    store.clear_failures()

    r = s2.reconcile()
    assert r.kind == "ROLLED_BACK"  # not RESYNC despite local being ahead
    assert r.diverged is True
    assert [e.id for e in r.lost_events] == [e2.id, e3.id]
    assert [e.id for e in r.divergent_local_events] == [ev2.id, ev3.id, ev4.id]

    he = hash_events(store)
    origin_ids = {v["data"]["origin_id"] for v in he.values()
                  if v["data"].get("origin_id")}
    assert origin_ids == {ev2.id, ev3.id, ev4.id}
    assert he[2]["kind"] == "two" and he[3]["kind"] == "three"  # untouched
    assert max(he) == s2.seq
    assert make_soul(home, store, clock).reconcile().kind == "COLD_WAKE"


def test_fork_crash_windows_at_every_command_index(tmp_path):
    """Break the store at every command of DIVERGED rollback handling
    (including mid-copy re-recording); recovery completes every copy."""
    for k in range(26):
        root = tmp_path / f"k{k}"
        root.mkdir()
        home, store, forked, clock = scenario_rollback(root, fork=True)
        clock.advance(11.0)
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
        assert trues <= 1
        assert_recovered(home, store, clock, forked)


def test_fork_copy_crash_keeps_every_copy(tmp_path):
    """Finding 2: a crash between a divergent copy's LOCAL write and its
    STORE write must not lose that copy from the store. With 3 forked
    originals and the store broken at EVERY command index of the handling,
    every original must end up with exactly one copy: the old loop saw
    the existing local copy and `continue`d without storing it, so at one
    crash index the store ended with 2 copies instead of 3 (the first
    copy's seq then sat below the hash max and _finish skipped it)."""
    import shutil
    for k in range(30):
        root = tmp_path / f"k{k}"
        root.mkdir()
        clock = SteadyClock()
        home = root / "home"
        soul = make_soul(home, clock=clock)
        soul.reconcile()
        for i in range(3):
            soul.record("note", {"i": i})
        shutil.copytree(home, root / "cp")
        store = soul.store
        soul.record("invite", {"to": "lisa"})
        soul.record("invite", {"to": "bob"})
        store.fail_after = store.calls        # degrade the store
        shutil.rmtree(home)
        shutil.copytree(root / "cp", home)
        s = make_soul(home, store, clock)
        originals = [s.record("forked", {"n": i}) for i in range(3)]
        store.clear_failures()

        base = store.calls
        store.fail_after = base + k           # crash at command index k
        s1 = Soul(name="gus", local_dir=home, store=store, clock=clock)
        r1 = s1.reconcile()
        assert r1.kind in ("ROLLED_BACK", "DEGRADED"), r1.kind
        store.clear_failures()

        s2 = Soul(name="gus", local_dir=home, store=store, clock=clock)
        r2 = s2.reconcile()
        assert r2.kind != "DEGRADED", r2.error
        he = hash_events(store)
        copies = [v for v in he.values() if v["data"].get("origin_id")]
        assert {c["data"]["origin_id"] for c in copies} == \
            {e.id for e in originals}          # every original copied
        assert len(copies) == 3                # exactly one copy each
        assert he[4]["data"] == {"to": "lisa"}  # write-once intact
        assert he[5]["data"] == {"to": "bob"}
        # fully healed: the next boot is a boring cold wake
        s3 = Soul(name="gus", local_dir=home, store=store, clock=clock)
        assert s3.reconcile().kind == "COLD_WAKE"
        assert max(hash_events(store)) == s3.seq
        assert len(s3.restores()) == 1


def test_fork_resume_completes_missing_copies(tmp_path):
    """A crash in the middle of copy re-recording (first copy stored, its
    SET seq and the remaining copies lost): recovery creates every missing
    copy; each original survives exactly once."""
    import shutil
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    for i in range(3):
        soul.record("note", {"i": i})
    shutil.copytree(home, tmp_path / "cp")
    store = soul.store
    soul.record("invite", {"to": "lisa"})
    soul.record("invite", {"to": "bob"})
    store.fail_after = store.calls  # degrade
    shutil.rmtree(home)
    shutil.copytree(tmp_path / "cp", home)
    s = make_soul(home, store, clock)
    originals = [s.record("forked", {"n": i}) for i in range(3)]  # local-only
    store.clear_failures()

    # crash the handling right AFTER the first copy lands in the store hash
    def once_a_copy_is_stored(n):
        h = store._data.get("soul:gus:events", {})
        return any(isinstance(v, str) and '"origin_id"' in v
                   for v in h.values())
    store.fail_when = once_a_copy_is_stored
    r1 = s.reconcile()
    store.clear_failures()
    assert r1.kind in ("ROLLED_BACK", "DEGRADED")

    soul2 = make_soul(home, store, clock)
    r2 = soul2.reconcile()
    assert r2.kind != "DEGRADED", r2.error
    he = hash_events(store)
    origin_ids = {v["data"]["origin_id"] for v in he.values()
                  if v["data"].get("origin_id")}
    assert origin_ids == {e.id for e in originals}  # every original copied
    copies = [v for v in he.values() if v["data"].get("origin_id")]
    assert len(copies) == 3  # exactly one copy each
    # write-once: the erased store events are untouched
    assert he[4]["data"] == {"to": "lisa"}
    assert he[5]["data"] == {"to": "bob"}
    assert max(he) == soul2.seq
    assert make_soul(home, store, clock).reconcile().kind == "COLD_WAKE"
    assert len(soul2.restores()) == 1
