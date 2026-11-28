"""M3A library review: four non-blocking edge cases around the sync
watermark, the _finish fork skip, and the _mirror_event wiped-store guard.

Each test here FAILS on d0ed329 (the pre-M3A spritesoul): the regression is
named in the docstring of the test that pins it.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from helpers import SteadyClock, hash_events, make_soul, raw_get
from spritesoul import FakeRedis
from spritesoul.events import read_journal, read_synced_file, write_synced_file


def _pruned_store_machine(root, cap=5):
    """event_cap=cap: record 1..3, checkpoint, record 4..10, reconcile
    prunes the store to the newest cap events ([6..10] for cap=5)."""
    home = root / "home"
    clock = SteadyClock()
    store = FakeRedis()
    soul = make_soul(home, store, clock, event_cap=cap)
    soul.reconcile()
    for n in range(1, 4):
        soul.record("e", {"n": n})
    snap = root / "cp"
    shutil.copytree(home, snap)
    for n in range(4, 11):
        soul.record("e", {"n": n})
    r = make_soul(home, store, clock, event_cap=cap).reconcile()
    assert r.kind == "COLD_WAKE"
    assert sorted(hash_events(store)) == [6, 7, 8, 9, 10]
    return str(home), store, clock, snap


# -- edge 1: legacy local_dir (no `synced` file) booting DEGRADED behind a
# -- pruned store dropped newly recorded events ---------------------------------


def test_legacy_dir_degraded_boot_behind_pruned_store_keeps_new_events(tmp_path):
    """d0ed329 regression: with `_synced is None` read as "everything
    confirmed", the degraded events recorded on a legacy directory were
    taken for pruned common history on retry -- plain ROLLED_BACK instead
    of a fork, and the events silently dropped from external memory."""
    home, store, clock, snap = _pruned_store_machine(tmp_path)

    shutil.rmtree(home)
    shutil.copytree(snap, home)
    (Path(home) / "synced").unlink()  # a legacy, pre-watermark directory
    store.fail_after = store.calls
    s = make_soul(home, store, clock, event_cap=5)
    assert s.reconcile().kind == "DEGRADED"
    degraded = [s.record("deg", {"n": n}) for n in range(2)]  # local-only: 4, 5
    store.clear_failures()

    r = s.retry()
    # a fork, not a plain rollback: seqs 4/5 were never confirmed
    assert r.kind == "ROLLED_BACK" and r.diverged is True
    assert [e.seq for e in r.lost_events] == [6, 7, 8, 9, 10]
    assert {e.id for e in r.divergent_local_events} == {e.id for e in degraded}
    # ...and the degraded events survive -- re-recorded as copies
    he = hash_events(store)
    copies = {ev["data"]["origin_id"] for ev in he.values()
              if ev["data"].get("origin_id")}
    assert {e.id for e in degraded} <= copies
    assert all(ev["id"] not in {e.id for e in degraded} for ev in he.values())
    assert make_soul(home, store, clock, event_cap=5).reconcile().kind \
        == "COLD_WAKE"


# -- edge 2: a `synced` watermark ahead of a torn/truncated journal --------------


def test_torn_journal_clamps_stale_watermark_before_the_next_append(tmp_path):
    """d0ed329 regression: the watermark file survived a torn journal that
    invalidated the events it counted, so every future append inherited a
    confirmation it never had -- and a degraded event below the stale
    watermark was dropped as "pruned" on retry."""
    home, store, clock, snap = _pruned_store_machine(tmp_path)

    shutil.rmtree(home)
    shutil.copytree(snap, home)         # journal back at 3, synced = 3
    write_synced_file(home, 10)         # ...but the watermark says 10
    with open(Path(home) / "journal.jsonl", "a", encoding="utf-8") as f:
        f.write('{"seq": 4, "id": "to')  # torn tail: events 4..10 are gone

    store.fail_after = store.calls
    s = make_soul(home, store, clock, event_cap=5)
    assert s.reconcile().kind == "DEGRADED"
    # clamped to the journal's real head AND persisted before any append
    assert read_synced_file(home) == 3
    degraded = [s.record("deg", {"n": n}) for n in range(2)]  # local-only: 4, 5
    store.clear_failures()

    r = s.retry()
    assert r.kind == "ROLLED_BACK" and r.diverged is True
    assert [e.seq for e in r.lost_events] == [6, 7, 8, 9, 10]
    he = hash_events(store)
    copies = {ev["data"]["origin_id"] for ev in he.values()
              if ev["data"].get("origin_id")}
    assert {e.id for e in degraded} <= copies
    assert make_soul(home, store, clock, event_cap=5).reconcile().kind \
        == "COLD_WAKE"


# -- edge 3: crash after the local rollback_detected, before the copies ----------
# -- (followed by a store wipe) dropped the uncopied fork ------------------------


def _wipe(store, name="gus"):
    for key in list(store._data):
        if key.startswith(f"soul:{name}:"):
            del store._data[key]


def test_crash_before_copies_then_store_wipe_keeps_the_fork(tmp_path):
    """d0ed329 regression: _finish skipped fork originals by POSITION
    (`seq >= lost_from` of any diverged rd before them), so a crash after
    the local rollback_detected write but before the copies were created,
    followed by a store wipe (-> RESYNC, no resume), dropped the uncopied
    fork events from external memory forever. The skip must require an
    actual local copy to exist."""
    home = str(tmp_path / "home")
    store, clock = FakeRedis(), SteadyClock()
    soul = make_soul(home, store, clock)
    soul.reconcile()
    for n in range(1, 4):
        soul.record("e", {"n": n})
    snap = tmp_path / "cp"
    shutil.copytree(home, snap)
    soul.record("invite", {"to": "lisa"})   # seq 4 -> store
    soul.record("invite", {"to": "bob"})    # seq 5 -> store

    # roll back and record a forked event while the store is down
    shutil.rmtree(home)
    shutil.copytree(snap, home)
    store.fail_after = store.calls
    s = make_soul(home, store, clock)
    assert s.reconcile().kind == "DEGRADED"
    fork = s.record("fork", {"n": 9})       # local-only at seq 4
    store.clear_failures()

    # crash exactly after the LOCAL rollback_detected write (step (a)) and
    # before anything else: the store dies at the first command of step (b)
    base = store.calls
    store.fail_after = base + 7  # 3 reads, HGET cmp, HMGET walk, HMGET lost,
                                  # HGET store head -- then (b) HSETNX fails
    s1 = make_soul(home, store, clock)
    assert s1.reconcile().kind == "DEGRADED"
    store.clear_failures()
    journal = read_journal(home)
    assert journal[-1].kind == "rollback_detected"      # (a) landed locally
    assert not any(e.data.get("origin_id") for e in journal)  # no copies yet

    # the store is wiped externally before the next boot
    _wipe(store)

    s2 = make_soul(home, store, clock)
    r2 = s2.reconcile()
    assert r2.kind == "RESYNC" and not r2.lost_events
    he = hash_events(store)
    assert he[4]["id"] == fork.id  # the fork original was pushed, not dropped
    assert he[6]["kind"] == "rollback_detected"  # the marker too
    assert s2.restores() == []     # nothing stale re-appended into the wipe

    # the interrupted reporting resumes once the store is back: exactly one
    # restores record for this rollback, then a calm next boot
    s3 = make_soul(home, store, clock)
    r3 = s3.reconcile()
    assert r3.kind == "ROLLED_BACK"
    recs = s3.restores()
    assert len(recs) == 1
    assert recs[0]["restore_id"] == read_journal(home)[-1].data["restore_id"]
    assert make_soul(home, store, clock).reconcile().kind == "COLD_WAKE"
    assert hash_events(store)[4]["id"] == fork.id  # write-once: still there


# -- edge 4: a partial wipe (events hash deleted, seq key kept) bypassed ----------
# -- the _mirror_event wiped-store guard ------------------------------------------


def test_partial_wipe_events_gone_seq_kept_degrades_instead_of_stranding(tmp_path):
    """d0ed329 regression: the guard required the seq key to be gone too
    (`cur0 is None and not held`), so a partial wipe -- hash flushed, seq
    key alive -- let record() write a lone event into an empty store; the
    hash then looked pruned below it and the earlier history was stranded
    forever (every later reconcile read COLD_WAKE and skipped the holes)."""
    home = str(tmp_path / "home")
    store, clock = FakeRedis(), SteadyClock()
    soul = make_soul(home, store, clock)
    soul.reconcile()
    events = [soul.record("e", {"n": n}) for n in range(1, 6)]
    assert sorted(hash_events(store)) == [1, 2, 3, 4, 5]

    store.execute(["DEL", "soul:gus:events"])  # partial wipe: hash only
    assert raw_get(store, "seq") == "5"         # ...the seq key survives

    ev6 = soul.record("e", {"n": 6})
    assert soul.degraded is True          # refused like a collision -> RESYNC
    assert hash_events(store) == {}       # nothing written into the wound
    assert raw_get(store, "seq") == "5"   # the seq key never moved

    r = soul.retry()
    assert r.kind == "RESYNC" and r.lost_events == [] and not r.diverged
    he = hash_events(store)
    assert sorted(he) == [1, 2, 3, 4, 5, 6]  # the whole history is back
    assert he[6]["id"] == ev6.id
    for e in events:
        assert he[e.seq]["id"] == e.id
    assert raw_get(store, "seq") == "6"
    assert make_soul(home, store, clock).reconcile().kind == "COLD_WAKE"


def test_guard_still_allows_first_record_missing_seq_key_and_cap_one(tmp_path):
    """The stricter guard (`not held`, for seq > 1) must not refuse the
    legitimate empty-hash cases: the first record after NEWBORN (seq 1,
    no guard at all), a torn `SET seq` write (key missing, hash alive),
    and event_cap=1 (pruning keeps the newest event, never empties)."""
    # (a) first record after NEWBORN: seq 1, the guard does not apply
    home_a = str(tmp_path / "a")
    store_a = FakeRedis()
    soul = make_soul(home_a, store_a)
    soul.reconcile()
    ev1 = soul.record("e", {"n": 1})
    assert soul.degraded is False
    assert sorted(hash_events(store_a)) == [1]
    assert hash_events(store_a)[1]["id"] == ev1.id

    # (b) missing seq key with events present: the hash is alive -> write
    home_b = str(tmp_path / "b")
    store_b = FakeRedis()
    s = make_soul(home_b, store_b)
    s.reconcile()
    s.record("e", {"n": 1})
    store_b.execute(["DEL", "soul:gus:seq"])  # torn seq write
    s2 = make_soul(home_b, store_b)
    assert s2.reconcile().kind == "COLD_WAKE"   # seq key self-heals
    ev2 = s2.record("e", {"n": 2})
    assert s2.degraded is False
    assert hash_events(store_b)[2]["id"] == ev2.id

    # (c) event_cap=1: pruning always keeps the newest, hash never empty
    home_c = str(tmp_path / "c")
    store_c = FakeRedis()
    s = make_soul(home_c, store_c, event_cap=1)
    s.reconcile()
    s.record("e", {"n": 1})
    s.record("e", {"n": 2})
    s3 = make_soul(home_c, store_c, event_cap=1)
    assert s3.reconcile().kind == "COLD_WAKE"
    assert sorted(hash_events(store_c)) == [2]  # pruned to the newest
    ev3 = s3.record("e", {"n": 3})
    assert s3.degraded is False
    assert hash_events(store_c)[3]["id"] == ev3.id
    assert make_soul(home_c, store_c).reconcile().kind == "COLD_WAKE"