"""record(): local-first ordering, partial store failures at every command
index, degraded recording, and recovery (invariants 1, 2, 7)."""

import re
import shutil

import pytest

from spritesoul import FakeRedis

from helpers import SteadyClock, hash_events, make_soul, raw_get
from test_store_upstash_path import PathEmulatorStore

# the path wire (UpstashRedis + the Fly-connector emulator) speaks the
# same write-once HSETNX semantics as FakeRedis, so the record guarantees
# must hold identically over both stores.
STORES = [FakeRedis, PathEmulatorStore]

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


@pytest.mark.parametrize("store_cls", STORES)
def test_record_mirrors_local_and_store(tmp_path, store_cls):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock, store=store_cls())
    soul.reconcile()
    ev = soul.record("wrote_note", {"title": "Ode to Gravy"})
    assert ev.seq == 1 and ev.kind == "wrote_note"
    assert ev.data == {"title": "Ode to Gravy"}
    assert TS_RE.match(ev.ts)
    assert ev.boot_id.startswith("b_")
    assert re.match(r"^[0-9a-f]{32}$", ev.id)
    assert soul.seq == 1
    he = hash_events(soul.store)
    assert he[1]["id"] == ev.id and he[1]["kind"] == "wrote_note"
    assert soul.store.execute(["GET", "soul:gus:seq"]) == "1"


def test_record_seq_strictly_monotonic(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    seqs = [soul.record("note", {"i": i}).seq for i in range(10)]
    assert seqs == list(range(1, 11))
    ids = [e.id for e in soul.recent(10)]
    assert len(set(ids)) == 10


@pytest.mark.parametrize("store_cls", STORES)
def test_record_store_failure_at_every_command_index(tmp_path, store_cls):
    """Crash the store at each command of record()'s store write; recovery
    never looks like a rollback and the event lands exactly once. Over the
    path wire the injected failures also tear the emulated HSETNX claim
    protocol at every one of its own command boundaries."""
    for k in range(4):
        home = tmp_path / f"k{k}"
        clock = SteadyClock()
        soul = make_soul(home, clock=clock, store=store_cls())
        soul.reconcile()  # NEWBORN
        soul.record("a", {})
        soul.record("b", {})
        store = soul.store
        base = store.calls
        store.fail_after = base + k  # fail at command index k of record()
        ev = soul.record("c", {})
        assert ev.seq == 3
        store.clear_failures()
        s2 = make_soul(home, store, clock)
        r = s2.reconcile()
        assert r.kind in ("RESYNC", "COLD_WAKE"), r.kind  # never ROLLED_BACK
        assert r.lost_events == []
        he = hash_events(store)
        assert sorted(he) == [1, 2, 3]
        assert he[3]["id"] == ev.id  # the event, exactly once, byte-identical
        assert max(he) == s2.seq == 3
        assert len(s2.restores()) == 0
        # and a further restart is a plain cold wake
        s3 = make_soul(home, store, clock)
        assert s3.reconcile().kind == "COLD_WAKE"


def test_record_partial_hsetnx_effective_max(tmp_path):
    """Specific window: HSETNX applied but `SET seq` failed. The store's
    effective max seq must come from the stored event, not the stale key."""
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    store = soul.store
    # record(seq 2) runs: HLEN (wiped-store guard), HSETNX, GET seq, SET seq
    store.fail_after = store.calls + 3  # HSETNX applies, SET seq fails
    soul.record("b", {})
    store.clear_failures()
    assert store.execute(["GET", "soul:gus:seq"]) == "1"  # stale key
    s2 = make_soul(home, store, clock)
    r = s2.reconcile()
    assert r.kind == "COLD_WAKE"  # effective max = hash max = 2 = local head
    assert r.soul_seq == 2
    assert sorted(hash_events(store)) == [1, 2]
    # the stale seq key self-heals on the next successful reconcile
    assert store.execute(["GET", "soul:gus:seq"]) == "2"


def test_missing_seq_key_self_heals(tmp_path):
    """Finding 7: HSETNX of event 1 applied but its `SET seq` never did
    (torn write). The seq key is missing entirely; the old _finish only
    self-healed a *stale* (present but behind) key, so the key stayed
    None forever. A missing key must count as stale too."""
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    store = soul.store
    store.fail_after = store.calls + 1  # HSETNX applies, the seq write fails
    soul.record("a", {})
    store.clear_failures()
    assert sorted(hash_events(store)) == [1]
    assert raw_get(store, "seq") is None      # torn write left no seq key

    s2 = make_soul(home, store, clock)
    assert s2.reconcile().kind == "COLD_WAKE"
    assert raw_get(store, "seq") == "1"        # self-healed on reconcile
    assert s2.reconcile().kind == "COLD_WAKE"


def test_record_while_degraded_then_retry_recovers(tmp_path):
    """Store down at boot and during recording; retry() resyncs everything,
    including the events recorded while degraded (invariant 7)."""
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    soul.record("b", {})
    store = soul.store
    store.fail_after = store.calls  # everything from here fails
    s2 = make_soul(home, store, clock)
    r = s2.reconcile()
    assert r.kind == "DEGRADED" and s2.degraded
    ev = s2.record("c", {})  # never raises; stays local
    assert ev.seq == 3 and s2.degraded
    assert s2.lessons() == [] and s2.restores() == []
    assert [e.seq for e in s2.recent()] == [1, 2, 3]  # local journal fallback
    assert s2.heartbeat() is False
    assert s2.add_lesson("nope") is False
    store.clear_failures()
    r2 = s2.retry()
    assert r2.kind == "RESYNC"
    assert s2.degraded is False
    assert [e.seq for e in s2.recent()] == [1, 2, 3]  # now from the store
    he = hash_events(store)
    assert he[3]["id"] == ev.id
    assert s2.reconcile().kind == "COLD_WAKE"


def test_record_degraded_first_boot_then_retry(tmp_path):
    """Never talked to the store at all: local history exists, store empty."""
    home, clock = tmp_path / "home", SteadyClock()
    store = FakeRedis()
    store.fail_after = 0
    soul = make_soul(home, store, clock)
    assert soul.reconcile().kind == "DEGRADED"
    soul.record("a", {})
    soul.record("b", {})
    store.clear_failures()
    r = soul.retry()
    assert r.kind == "RESYNC"
    assert sorted(hash_events(store)) == [1, 2]
    assert soul.reconcile().kind == "COLD_WAKE"


def test_record_before_reconcile_never_overwrites_store(tmp_path):
    """Recording on a rolled-back disk before reconcile() must not clobber
    store history (HSETNX no-op). This is also how a fork gets built."""
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    for i in range(3):
        soul.record("note", {"i": i})
    store = soul.store
    shutil.copytree(home, tmp_path / "cp")
    soul.record("invite", {"to": "lisa"})  # seq 4, healthy
    # roll the disk back, then record BEFORE reconciling
    shutil.rmtree(home)
    shutil.copytree(tmp_path / "cp", home)
    s2 = make_soul(home, store, clock)
    ev = s2.record("note", {"i": 99})  # local seq 4 collides with stored 4
    he = hash_events(store)
    assert he[4]["data"] == {"to": "lisa"}  # store event untouched
    assert ev.seq == 4
    # the next reconcile sees the fork (handled in test_divergence)
