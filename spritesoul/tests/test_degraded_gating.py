"""Degraded-mode gating (review finding 1): while degraded or not yet
reconciled, record() writes LOCALLY ONLY, reads and write-behind helpers
never clear ``degraded``, and a store that comes back mid-outage must not
mask the rollback the local disk already suffered. ``degraded`` clears
only through a successful reconcile()/retry()."""

import shutil

from spritesoul import Soul

from helpers import SteadyClock, hash_events, make_soul, raw_get


def _rolled_back_machine(root):
    """A machine whose journal was restored to seq 3 while the store
    holds seqs 1..5: the lost events are the invites at 4 and 5, so the
    next successful reconcile MUST report a rollback."""
    clock = SteadyClock()
    home = root / "home"
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    for i in range(3):
        soul.record("note", {"i": i})
    shutil.copytree(home, root / "cp")
    lisa = soul.record("invite", {"to": "lisa"})
    bob = soul.record("invite", {"to": "bob"})
    shutil.rmtree(home)
    shutil.copytree(root / "cp", home)
    return home, soul.store, clock, [lisa, bob]


def test_degraded_boot_records_then_retry_detects_rollback(tmp_path):
    """Finding 1a: boot DEGRADED on a rolled-back disk, the store recovers
    before retry(), three record()s happen, then retry(). The rollback
    (lost 4 and 5) must NOT be masked as a COLD_WAKE: the old record()
    mirrored during degraded mode, its HSETNX silently collided with the
    erased events at seqs 4/5, SET regressed the seq key, and the revive
    made retry() see matching heads at 6 -- reporting nothing."""
    home, store, clock, invites = _rolled_back_machine(tmp_path)
    store.fail_after = store.calls            # store down at boot
    s2 = make_soul(home, store, clock)
    assert s2.reconcile().kind == "DEGRADED" and s2.degraded

    store.clear_failures()                    # store recovers BEFORE retry()
    forked = [s2.record("forked", {"i": i}) for i in range(3)]  # local-only
    assert s2.degraded is True                # ...and must not revive
    he = hash_events(store)
    assert sorted(he) == [1, 2, 3, 4, 5]       # nothing leaked to the store
    assert he[4]["data"] == {"to": "lisa"}     # the erased events are intact

    r = s2.retry()
    assert r.kind == "ROLLED_BACK"             # NOT COLD_WAKE: not masked
    assert r.new_detection is True
    assert [e.to_dict() for e in r.lost_events] == [e.to_dict() for e in invites]
    assert r.diverged is True                  # the degraded records forked
    assert len(s2.restores()) == 1
    # the degraded-period records survive via divergent copies
    he = hash_events(store)
    origin_ids = {v["data"]["origin_id"] for v in he.values()
                  if v["data"].get("origin_id")}
    assert origin_ids == {e.id for e in forked}
    # heads level again; the next boot is boring
    s3 = make_soul(home, store, clock)
    assert s3.reconcile().kind == "COLD_WAKE"
    assert max(hash_events(store)) == s3.seq


def test_degraded_period_events_all_resynced(tmp_path):
    """Finding 1b: the store dies during record() of seq 4, recovers, and
    seq 5 is recorded before the restart. The RESYNC must push BOTH
    degraded-period events: the old _finish only pushed seqs above the
    store's hash max, so once seq 5 was stored the hole at seq 4 was
    below the max and event 4 was silently lost from the store forever
    (restart then saw L == N == 5 and reported COLD_WAKE)."""
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    soul.record("b", {})
    soul.record("c", {})
    store = soul.store
    store.fail_after = store.calls            # store dies during record of 4
    ev4 = soul.record("d", {})                # durable locally only
    assert ev4.seq == 4 and soul.degraded
    store.clear_failures()                    # store recovers
    ev5 = soul.record("e", {})                # still local-only (unreconciled)
    assert ev5.seq == 5
    assert sorted(hash_events(store)) == [1, 2, 3]   # nothing mirrored yet

    s2 = make_soul(home, store, clock)        # restart
    r = s2.reconcile()
    assert r.kind == "RESYNC"
    he = hash_events(store)
    assert sorted(he) == [1, 2, 3, 4, 5]       # BOTH events pushed, hole filled
    assert he[4]["id"] == ev4.id
    assert he[5]["id"] == ev5.id
    assert raw_get(store, "seq") == "5"
    assert s2.reconcile().kind == "COLD_WAKE"


def test_reads_and_write_behinds_never_revive_degraded(tmp_path):
    """Finding 1c: a successful read after an outage blip must NOT clear
    ``degraded``. Callers retry reconcile only while degraded (Gus's
    maintain loop does exactly that), so a revive-by-read stops the retry
    loop before the boot is ever re-classified and any pending rollback
    goes undetected until the next restart."""
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    soul.add_lesson("bones")
    store = soul.store
    store.fail_after = store.calls
    assert soul.reconcile().kind == "DEGRADED"
    assert soul.degraded is True

    store.clear_failures()                    # blip over: the store is back
    assert [e.seq for e in soul.recent()] == [1]   # reads succeed again...
    assert soul.degraded is True                   # ...but never revive
    assert soul.lessons() == ["bones"]
    assert soul.degraded is True
    assert soul.restores() == []
    assert soul.degraded is True
    assert soul.heartbeat() is True
    assert soul.degraded is True
    assert soul.add_lesson("more") is True
    assert soul.degraded is True
    assert soul.lessons() == ["more", "bones"]     # the write did land

    assert soul.retry().kind == "COLD_WAKE"        # only reconcile revives
    assert soul.degraded is False


def test_record_before_reconcile_is_local_only_and_never_regresses_seq(tmp_path):
    """Findings 1 + 6: recording on a rolled-back disk before reconcile()
    must not touch the store at all. The old record() HSETNX-collided
    with the stored event at seq 4 and then SET the seq key BACKWARDS
    (5 -> 4), corrupting the monotonic seq before the rollback was even
    detected."""
    home, store, clock, invites = _rolled_back_machine(tmp_path)
    assert raw_get(store, "seq") == "5"
    s2 = make_soul(home, store, clock)
    ev = s2.record("premature", {"n": 1})     # BEFORE reconcile()
    assert ev.seq == 4
    assert sorted(hash_events(store)) == [1, 2, 3, 4, 5]  # store untouched
    assert raw_get(store, "seq") == "5"       # the seq key never regressed

    r = s2.reconcile()
    assert r.kind == "ROLLED_BACK" and r.new_detection is True
    assert [e.seq for e in r.lost_events] == [4, 5]
    assert r.diverged is True
    # the premature event survives via a divergent copy
    he = hash_events(store)
    assert any(v["data"].get("origin_id") == ev.id for v in he.values())
    assert len(s2.restores()) == 1
    assert make_soul(home, store, clock).reconcile().kind == "COLD_WAKE"


def test_record_collision_marks_needs_reconcile(tmp_path):
    """Finding 6 (direct): when a record's HSETNX finds a different event
    at that seq, the seq key must not be written, and the Soul must drop
    to local-only recording until the next reconcile classifies the
    fork."""
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    e1 = soul.record("a", {})
    assert raw_get(soul.store, "seq") == "1"

    # synthesize a collision: the store is "ahead" with a foreign event
    # at the seq this Soul is about to hand out
    import json
    foreign = dict(e1.to_dict())
    foreign["seq"] = 2
    foreign["id"] = "f" * 32
    soul.store.execute(["HSETNX", "soul:gus:events", "2",
                        json.dumps(foreign)])
    soul.store.execute(["SET", "soul:gus:seq", "2"])
    soul._needs_reconcile = False            # pretend a healthy boot

    ev2 = soul.record("b", {})                # seq 2 collides with foreign
    assert ev2.seq == 2
    he = hash_events(soul.store)
    assert he[2]["id"] == "f" * 32            # write-once: never overwritten
    assert raw_get(soul.store, "seq") == "2"  # NOT regressed / not advanced
    # and the Soul went local-only until reconciled
    ev3 = soul.record("c", {})
    assert ev3.seq == 3
    assert hash_events(soul.store).get(3) is None   # ev3 stayed local
    r = soul.reconcile()
    assert r.kind == "ROLLED_BACK" and r.diverged is True
    assert any(v["data"].get("origin_id") == ev2.id
               for v in hash_events(soul.store).values())
    assert any(v["data"].get("origin_id") == ev3.id
               for v in hash_events(soul.store).values())
