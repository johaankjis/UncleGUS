"""Property-style healing sweep (review finding: general end-state
invariants). For a set of scripted scenarios -- single rollback, double
rollback to an older checkpoint, rollback after event_cap pruning (caps 2
and 5), forks on both sides, a degraded boot after a rollback with records
before retry, and a store blip during record -- a store failure is
injected at EVERY command index of the scenario's critical phase; then the
machine is restarted (new Soul + reconcile) up to 3 times with a healthy
store, and the end state must satisfy:

  (i)   every rollback is reported with new_detection=True at most once,
        and it is reported at least once overall (exactly one restores
        record per distinct rollback, distinct deterministic restore_ids);
  (ii)  the restores list carries exactly one record per distinct
        rollback;
  (iii) every event ever written locally (script events, journal events at
        the critical point, the final journal -- including forked
        originals and degraded-period events) is present in the store hash
        by id, or preserved via an origin_id copy, or legitimately pruned
        below the store's held window;
  (iv)  the store's seq key equals the highest stored seq and never
        decreased during the run (a FakeRedis subclass records every
        applied SET of the seq key);
  (v)   the final reconcile is a COLD_WAKE and local seq == store seq;
  (vi)  no exception escapes -- reconcile()/record() never raise.
"""

import shutil

import pytest

from spritesoul import FakeRedis, Soul
from spritesoul.events import read_journal

from helpers import SteadyClock, hash_events, raw_get

K_RANGE = range(26)  # covers every command of the critical phases below


class SeqWatchStore(FakeRedis):
    """FakeRedis that records every applied SET of a *:seq key, so the
    sweep can assert the seq key never moved backwards."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.seq_sets = []

    def _run(self, cmd):
        out = super()._run(cmd)
        if (len(cmd) >= 3 and isinstance(cmd[0], str)
                and cmd[0].upper() == "SET"
                and isinstance(cmd[1], str) and cmd[1].endswith(":seq")):
            self.seq_sets.append(int(cmd[2]))
        return out


def _check_end_state(name, k, home, store, clock, tracked, cap,
                    expected_records, expected_new_detections, results,
                    critical):
    """The shared invariant block, run after the healthy restarts."""
    tag = f"{name} k={k}"

    # (i)/(ii): one restores record per distinct rollback
    final = Soul(name="gus", local_dir=home, store=store, clock=clock,
                 event_cap=cap)
    recs = final.restores()
    ids = [rec.get("restore_id") for rec in recs]
    assert len(recs) == expected_records, f"{tag}: restores {recs}"
    assert len(set(ids)) == expected_records, f"{tag}: dup restore_ids {ids}"

    # (v): final reconcile is a COLD_WAKE with level heads
    rf = final.reconcile()
    assert rf.kind == "COLD_WAKE", f"{tag}: final reconcile {rf.kind}"
    he = hash_events(store)
    assert he, f"{tag}: store hash empty at the end"
    assert final.seq == max(he), f"{tag}: local seq {final.seq} vs store {max(he)}"

    # (i): new_detection=True at most once per rollback; when the injected
    # critical phase completed without a store failure it must have been
    # reported to its caller exactly then.
    trues = sum(1 for r in [critical] + list(results) + [rf]
                if r is not None and r.new_detection)
    assert trues <= expected_new_detections, f"{tag}: {trues} re-announcements"
    if critical is not None and critical.kind != "DEGRADED":
        assert trues == expected_new_detections, f"{tag}: never announced"

    # (iii): every tracked event is in the store by id, via a copy, or
    # legitimately pruned below the held window
    store_ids = {v["id"] for v in he.values()}
    origin_copies = {v["data"].get("origin_id") for v in he.values()}
    origin_copies.discard(None)
    min_held = min(he)
    for ev in tracked:
        if ev.id in store_ids or ev.id in origin_copies:
            continue
        assert ev.seq < min_held, (
            f"{tag}: event seq={ev.seq} kind={ev.kind} lost from the store")

    # (iv): the seq key equals the highest stored seq, and never decreased
    assert store.seq_sets == sorted(store.seq_sets), \
        f"{tag}: seq key regressed: {store.seq_sets}"
    assert int(raw_get(store, "seq")) == max(he), \
        f"{tag}: seq key {raw_get(store, 'seq')} vs hash max {max(he)}"


def _run_sweep(tmp_path, name, build, k_range, expected_records,
               expected_new_detections):
    """Inject a store failure at every command index of the critical
    phase, restart up to 3 times with a healthy store, check the world."""
    for k in k_range:
        root = tmp_path / f"{name}-{k}"
        root.mkdir()
        try:
            state = build(root, k)
            store = state["store"]
            store.clear_failures()
            results = []
            for _ in range(3):  # up to three healthy restarts
                s = Soul(name="gus", local_dir=state["home"], store=store,
                         clock=state["clock"], event_cap=state["cap"])
                results.append(s.reconcile())
            _check_end_state(
                name, k, state["home"], store, state["clock"],
                state["tracked"], state["cap"], expected_records,
                expected_new_detections, results, state.get("critical"))
            # (iii-strict): events that were NEVER confirmed in the store must
            # be present by id or as a copy -- "below the held window" is no
            # excuse for them (they were recorded on a rolled-back body).
            he = hash_events(store)
            present = {v["id"] for v in he.values()} | {
                v["data"].get("origin_id") for v in he.values()}
            for ev in state.get("must_keep", []):
                assert ev.id in present, (
                    f"{name} k={k}: unconfirmed event seq={ev.seq} lost")
        except AssertionError:
            raise
        except Exception as e:  # (vi): nothing may ever escape
            pytest.fail(f"{name} k={k}: exception escaped: {e!r}")
        finally:
            shutil.rmtree(root, ignore_errors=True)


# -- scenario builders ---------------------------------------------------------


def _notes_invites_rollback(root, k, *, cap=1000, forked=0):
    """Records 1..3, checkpoint, invites 4..5, restore: the machine sits on
    a rolled-back disk with the store 2 events ahead. `forked` extra
    events are recorded locally while the store is down (a fork)."""
    clock = SteadyClock()
    home = root / "home"
    store = SeqWatchStore()
    soul = Soul(name="gus", local_dir=home, store=store, clock=clock,
                event_cap=cap)
    soul.reconcile()
    tracked = [soul.record("note", {"i": i}) for i in range(3)]
    shutil.copytree(home, root / "cp")
    tracked += [soul.record("invite", {"to": x}) for x in ("lisa", "bob")]
    shutil.rmtree(home)
    shutil.copytree(root / "cp", home)
    if forked:
        store.fail_after = store.calls
        s = Soul(name="gus", local_dir=home, store=store, clock=clock,
                 event_cap=cap)
        tracked += [s.record("forked", {"n": i}) for i in range(forked)]
        store.clear_failures()
    tracked += read_journal(home)
    return home, store, clock, tracked


def scenario_single_rollback(root, k):
    home, store, clock, tracked = _notes_invites_rollback(root, k)
    store.fail_after = store.calls + k
    s1 = Soul(name="gus", local_dir=home, store=store, clock=clock)
    return dict(home=home, store=store, clock=clock, tracked=tracked,
                cap=1000, critical=s1.reconcile())


def scenario_double_rollback_to_older_checkpoint(root, k):
    """Rollback #1 (to cp2, losing c) is handled healthily; then rollback
    #2 restores the even older cp1 (losing b, c and rd1)."""
    clock = SteadyClock()
    home = root / "home"
    store = SeqWatchStore()
    soul = Soul(name="gus", local_dir=home, store=store, clock=clock)
    soul.reconcile()
    tracked = [soul.record("a", {})]
    shutil.copytree(home, root / "cp1")
    tracked += [soul.record("b", {})]
    shutil.copytree(home, root / "cp2")
    tracked += [soul.record("c", {})]

    shutil.rmtree(home)                       # rollback #1: to cp2
    shutil.copytree(root / "cp2", home)
    s = Soul(name="gus", local_dir=home, store=store, clock=clock)
    r1 = s.reconcile()
    assert r1.kind == "ROLLED_BACK" and r1.new_detection is True
    tracked += read_journal(home)

    shutil.rmtree(home)                       # rollback #2: to cp1
    shutil.copytree(root / "cp1", home)
    tracked += read_journal(home)
    store.fail_after = store.calls + k
    s2 = Soul(name="gus", local_dir=home, store=store, clock=clock)
    return dict(home=home, store=store, clock=clock, tracked=tracked,
                cap=1000, critical=s2.reconcile())


def _pruned_rd_scenario(root, k, cap):
    """Rollback #1 is handled, its rd event is pruned by event_cap, then
    the machine restores the checkpoint ending at that pruned rd."""
    clock = SteadyClock()
    home = root / "home"
    store = SeqWatchStore()
    soul = Soul(name="gus", local_dir=home, store=store, clock=clock,
                event_cap=cap)
    soul.reconcile()
    tracked = [soul.record("note", {"i": i}) for i in range(3)]
    shutil.copytree(home, root / "cpa")
    tracked += [soul.record("invite", {"to": x}) for x in ("lisa", "bob")]

    shutil.rmtree(home)                       # rollback #1
    shutil.copytree(root / "cpa", home)
    s2 = Soul(name="gus", local_dir=home, store=store, clock=clock,
              event_cap=cap)
    r1 = s2.reconcile()
    assert r1.kind == "ROLLED_BACK" and r1.new_detection is True
    shutil.copytree(home, root / "cpb")        # ends at rd1
    tracked += [s2.record("late", {"i": i}) for i in range(6)]  # seqs 7..12
    s3 = Soul(name="gus", local_dir=home, store=store, clock=clock,
              event_cap=cap)
    assert s3.reconcile().kind == "COLD_WAKE"  # prunes rd1 away
    assert store.execute(["HGET", "soul:gus:events", "6"]) is None

    shutil.rmtree(home)                       # rollback #2, to the rd1 checkpoint
    shutil.copytree(root / "cpb", home)
    tracked += read_journal(home)
    store.fail_after = store.calls + k
    s4 = Soul(name="gus", local_dir=home, store=store, clock=clock,
              event_cap=cap)
    return dict(home=home, store=store, clock=clock, tracked=tracked,
                cap=cap, critical=s4.reconcile())


def scenario_rollback_after_pruning_cap5(root, k):
    return _pruned_rd_scenario(root, k, cap=5)


def scenario_rollback_after_pruning_cap2(root, k):
    return _pruned_rd_scenario(root, k, cap=2)


def scenario_fork_local_behind(root, k):
    home, store, clock, tracked = _notes_invites_rollback(root, k, forked=1)
    store.fail_after = store.calls + k
    s1 = Soul(name="gus", local_dir=home, store=store, clock=clock)
    return dict(home=home, store=store, clock=clock, tracked=tracked,
                cap=1000, critical=s1.reconcile())


def scenario_fork_local_ahead(root, k):
    """Store [1,2,3] vs local [1, 2', 3', 4']: the forked timeline is
    AHEAD of the store (recorded while degraded on the restored disk)."""
    clock = SteadyClock()
    home = root / "home"
    store = SeqWatchStore()
    soul = Soul(name="gus", local_dir=home, store=store, clock=clock)
    soul.reconcile()
    tracked = [soul.record("one", {})]
    shutil.copytree(home, root / "cp")
    tracked += [soul.record("two", {}), soul.record("three", {})]

    store.fail_after = store.calls             # degrade
    shutil.rmtree(home)
    shutil.copytree(root / "cp", home)          # roll back to seq 1
    s = Soul(name="gus", local_dir=home, store=store, clock=clock)
    tracked += [s.record(f"forked-{i}", {"n": i}) for i in range(3)]
    store.clear_failures()
    tracked += read_journal(home)

    store.fail_after = store.calls + k
    s1 = Soul(name="gus", local_dir=home, store=store, clock=clock)
    return dict(home=home, store=store, clock=clock, tracked=tracked,
                cap=1000, critical=s1.reconcile())


def scenario_degraded_boot_after_rollback_with_records(root, k):
    """Boot DEGRADED on a rolled-back disk, records happen before retry()
    (they must stay local-only), then retry() is the critical phase."""
    home, store, clock, tracked = _notes_invites_rollback(root, k)
    store.fail_after = store.calls              # store down at boot
    s = Soul(name="gus", local_dir=home, store=store, clock=clock)
    r0 = s.reconcile()
    assert r0.kind == "DEGRADED" and s.degraded
    store.clear_failures()                      # store recovers
    tracked += [s.record("forked", {"i": i}) for i in range(3)]
    assert s.degraded                           # local-only, not revived
    tracked += read_journal(home)
    store.fail_after = store.calls + k           # retry() is critical
    return dict(home=home, store=store, clock=clock, tracked=tracked,
                cap=1000, critical=s.retry())


def scenario_store_blip_during_record(root, k):
    """A blip strikes during record() of seq 4; seq 5 is recorded before
    any reconcile. The heal (a restart) must push BOTH events and never
    read as a rollback (invariant 2)."""
    clock = SteadyClock()
    home = root / "home"
    store = SeqWatchStore()
    soul = Soul(name="gus", local_dir=home, store=store, clock=clock)
    soul.reconcile()
    tracked = [soul.record("note", {"i": i}) for i in range(3)]
    store.fail_after = store.calls + k           # the blip, at command k
    tracked += [soul.record("note", {"i": 3}), soul.record("note", {"i": 4})]
    tracked += read_journal(home)
    return dict(home=home, store=store, clock=clock, tracked=tracked,
                cap=1000, critical=None)


def scenario_degraded_records_behind_pruned_store(root, k):
    """Third review NEW-2: cap=5, checkpoint at seq 2, store runs on to 10 and
    prunes to [6..10]; restore, boot DEGRADED, record 5 events (seqs 3..7,
    partly BELOW the held window); retry() is the critical phase."""
    clock = SteadyClock()
    home = root / "home"
    store = SeqWatchStore()
    cap = 5
    soul = Soul(name="gus", local_dir=home, store=store, clock=clock, event_cap=cap)
    soul.reconcile()
    tracked = [soul.record("e", {"i": i}) for i in range(2)]
    snap = root / "cp"
    shutil.copytree(home, snap)
    tracked += [soul.record("e", {"i": i}) for i in range(2, 10)]
    Soul(name="gus", local_dir=home, store=store, clock=clock, event_cap=cap).reconcile()
    shutil.rmtree(home)
    shutil.copytree(snap, home)
    store.fail_after = store.calls              # store down at boot
    s = Soul(name="gus", local_dir=home, store=store, clock=clock, event_cap=cap)
    assert s.reconcile().kind == "DEGRADED"
    store.clear_failures()
    degraded = [s.record("deg", {"i": i}) for i in range(5)]
    store.fail_after = store.calls + k           # retry() is critical
    return dict(home=home, store=store, clock=clock, tracked=tracked + degraded,
                cap=cap, critical=s.retry(), must_keep=degraded)


# -- the sweep -----------------------------------------------------------------


def test_sweep_single_rollback(tmp_path):
    _run_sweep(tmp_path, "single", scenario_single_rollback, K_RANGE, 1, 1)


def test_sweep_double_rollback_to_older_checkpoint(tmp_path):
    _run_sweep(tmp_path, "double", scenario_double_rollback_to_older_checkpoint,
               K_RANGE, 2, 1)


def test_sweep_rollback_after_pruning_cap5(tmp_path):
    _run_sweep(tmp_path, "prune5", scenario_rollback_after_pruning_cap5,
               K_RANGE, 2, 1)


def test_sweep_rollback_after_pruning_cap2(tmp_path):
    _run_sweep(tmp_path, "prune2", scenario_rollback_after_pruning_cap2,
               K_RANGE, 2, 1)


def test_sweep_fork_local_behind(tmp_path):
    _run_sweep(tmp_path, "fork-behind", scenario_fork_local_behind,
               range(28), 1, 1)


def test_sweep_fork_local_ahead(tmp_path):
    _run_sweep(tmp_path, "fork-ahead", scenario_fork_local_ahead,
               range(30), 1, 1)


def test_sweep_degraded_boot_after_rollback(tmp_path):
    _run_sweep(tmp_path, "degraded-boot",
               scenario_degraded_boot_after_rollback_with_records,
               range(28), 1, 1)


def test_sweep_store_blip_during_record(tmp_path):
    def build(root, k):
        state = scenario_store_blip_during_record(root, k)
        # the rollback-free scenario must never report a rollback
        return state

    _run_sweep(tmp_path, "record-blip", build, range(4), 0, 0)


def test_sweep_degraded_records_behind_pruned_store(tmp_path):
    _run_sweep(tmp_path, "deg-behind-pruned",
               scenario_degraded_records_behind_pruned_store, range(30), 1, 1)
