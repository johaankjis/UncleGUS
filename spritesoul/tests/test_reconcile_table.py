"""Every row of the contract's reconcile outcome table, plus the
normal-restart-without-false-alarm flow."""

from helpers import Checkpointer, SteadyClock, hash_events, make_soul, raw_get


def test_row_newborn_writes_nothing_destructive(tmp_path):
    store, home, clock = None, tmp_path / "home", SteadyClock()
    soul = make_soul(home, store, clock)
    r = soul.reconcile()
    assert r.kind == "NEWBORN"
    assert r.local_seq is None and r.soul_seq is None
    assert r.lost_events == [] and r.error is None
    # nothing destructive: no seq key, no events
    assert raw_get(soul.store, "seq") is None
    assert soul.store.execute(["HKEYS", "soul:gus:events"]) == []
    # but boot + heartbeat are maintained on every successful reconcile
    assert raw_get(soul.store, "boot") == soul.boot_id
    assert raw_get(soul.store, "heartbeat") is not None


def test_row_cold_wake(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()  # NEWBORN, heartbeat at t0
    soul.record("note", {"i": 1})
    soul.record("note", {"i": 2})
    clock.advance(37.0)
    s2 = make_soul(home, soul.store, clock)
    r = s2.reconcile()
    assert r.kind == "COLD_WAKE"
    assert r.local_seq == 2 and r.soul_seq == 2
    assert r.lost_events == [] and r.diverged is False
    assert r.new_detection is False and r.restore_id is None
    assert r.asleep_for == 37.0
    assert len(s2.restores()) == 0


def test_cold_wake_without_heartbeat_has_no_asleep_for(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    soul.store.execute(["DEL", "soul:gus:heartbeat"])
    s2 = make_soul(home, soul.store, clock)
    r = s2.reconcile()
    assert r.kind == "COLD_WAKE"
    assert r.asleep_for is None


def test_row_rolled_back_lost_is_exact(tmp_path):
    home, clock, cp = tmp_path / "home", SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    for i in range(4):
        soul.record("note", {"i": i})
    cp_dir = cp.save(home)
    e5 = soul.record("invite", {"to": "lisa"})
    e6 = soul.record("invite", {"to": "bob"})
    cp.restore(home, cp_dir)
    s2 = make_soul(home, soul.store, clock)
    r = s2.reconcile()
    assert r.kind == "ROLLED_BACK"
    assert (r.local_seq, r.soul_seq) == (4, 6)
    assert [e.seq for e in r.lost_events] == [5, 6]
    assert [e.to_dict() for e in r.lost_events] == [e5.to_dict(), e6.to_dict()]
    assert r.diverged is False and r.divergent_local_events == []
    assert r.new_detection is True
    assert r.restore_id and r.detected_at


def test_row_resync_local_ahead_same_event_at_head(tmp_path):
    # crash between the local write and the store write of a record
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    soul.record("b", {})
    store = soul.store
    store.fail_after = store.calls
    soul.record("c", {})  # local only; store write fails
    store.clear_failures()
    s2 = make_soul(home, store, clock)
    r = s2.reconcile()
    assert r.kind == "RESYNC"  # never a false rollback alarm (invariant 2)
    assert (r.local_seq, r.soul_seq) == (3, 2)
    assert r.lost_events == [] and r.diverged is False
    assert r.new_detection is False and r.restore_id is None
    he = hash_events(store)
    assert sorted(he) == [1, 2, 3]
    assert max(he) == s2.seq == 3
    assert len(s2.restores()) == 0


def test_row_reincarnated_lost_all_still_held(tmp_path):
    import shutil
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    events = [soul.record("note", {"i": i}) for i in range(3)]
    soul.add_lesson("bones")
    shutil.rmtree(home)  # body wiped, journal gone
    s2 = make_soul(home, soul.store, clock)
    r = s2.reconcile()
    assert r.kind == "REINCARNATED"
    assert r.local_seq is None and r.soul_seq == 3
    assert [e.to_dict() for e in r.lost_events] == [e.to_dict() for e in events]
    assert r.new_detection is True
    assert r.diverged is False
    assert s2.lessons() == ["bones"]  # lessons live outside the body
    assert s2.seq == 4               # the rollback_detected event
    assert len(s2.restores()) == 1


def test_row_degraded(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    soul.record("b", {})
    store = soul.store
    store.fail_after = store.calls
    s2 = make_soul(home, store, clock)
    r = s2.reconcile()
    assert r.kind == "DEGRADED"
    assert r.error and "injected" in r.error
    assert r.local_seq == 2
    assert r.lost_events == [] and r.new_detection is False
    assert s2.degraded is True


def test_normal_restart_no_false_alarm(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    soul.record("b", {})
    for _ in range(3):
        s = make_soul(home, soul.store, clock)
        r = s.reconcile()
        assert r.kind == "COLD_WAKE"
        assert r.lost_events == []
        assert len(s.restores()) == 0
