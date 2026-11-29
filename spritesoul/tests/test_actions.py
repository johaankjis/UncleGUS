"""once(): the idempotent action guard, action docs and the ledger listing.

Parametrized over every store spritesoul supports end to end (the in-process
FakeRedis and the path wire over the Fly-connector emulator), like
test_rollback.py: the claim MUST hold on the connector wire too, where
HSETNX is the emulated content-hash claim protocol.
"""

import json
import shutil

import pytest

from spritesoul import Action, FakeRedis, Soul, SoulUnavailable

from helpers import Checkpointer, SteadyClock, make_soul
from test_store_upstash_path import PathEmulatorStore

STORES = [FakeRedis, PathEmulatorStore]


def ledger_raw(store, name="gus"):
    """The raw actions hash as {field: record dict} (claims included)."""
    key = f"soul:{name}:actions"
    fields = store.execute(["HKEYS", key])
    out = {}
    for f in fields:
        out[f] = json.loads(store.execute(["HGET", key, f]))
    return out


@pytest.mark.parametrize("store_cls", STORES)
def test_once_twice_second_does_not_run(tmp_path, store_cls):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, store=store_cls(), clock=clock)
    soul.reconcile()

    a1 = soul.once("invite:aunt-lisa:2026", meta={"guest": "lisa"})
    assert a1.should_run is True
    assert a1.status == "new"
    assert a1.needs_human is False
    assert a1.done(result={"message_id": "x1"}) is True
    clock.advance(10.0)

    a2 = soul.once("invite:aunt-lisa:2026")
    assert a2.should_run is False
    assert a2.status == "done"
    assert a2.needs_human is False
    assert a2.record["done_at"] == a1.record["done_at"]
    assert a2.record["result"] == {"message_id": "x1"}
    # a journal event names the action (appears in lost-event lists)
    assert any(e.kind == "action_done" and e.data["key"] == "invite:aunt-lisa:2026"
               for e in soul.recent(20))


@pytest.mark.parametrize("store_cls", STORES)
def test_once_survives_simulated_rollback(tmp_path, store_cls):
    """The ledger lives in the store: restoring an old journal copy must not
    make once() claim the key again."""
    home, clock, cp = tmp_path / "home", SteadyClock(), Checkpointer(tmp_path)
    soul = make_soul(home, store=store_cls(), clock=clock)
    soul.reconcile()
    soul.record("note", {"i": 1})
    cp_dir = cp.save(home)

    a = soul.once("invite:aunt-lisa:2026")
    assert a.should_run is True
    a.done({"message_id": "x"})
    cp2 = cp.save(home)  # checkpoint AFTER the send

    cp.restore(home, cp_dir)  # roll the disk back to before the send
    s2 = make_soul(home, soul.store, clock)
    assert s2.reconcile().kind == "ROLLED_BACK"
    a2 = s2.once("invite:aunt-lisa:2026")
    assert a2.should_run is False
    assert a2.status == "done"
    assert a2.record["done_at"] == a.record["done_at"]


@pytest.mark.parametrize("store_cls", STORES)
def test_crash_between_claim_and_done_needs_human(tmp_path, store_cls):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, store=store_cls(), clock=clock)
    soul.reconcile()

    a = soul.once("invite:aunt-lisa:2026")
    assert a.should_run is True
    # ... and then the process dies before act.done(). New process:
    s2 = make_soul(home, soul.store, clock)
    a2 = s2.once("invite:aunt-lisa:2026")
    assert a2.should_run is False
    assert a2.status == "started"
    assert a2.needs_human is True
    assert ledger_raw(s2.store)["invite:aunt-lisa:2026"]["status"] == "started"
    # done()/fail() on a guard that should not run change nothing
    assert a2.done({"x": 1}) is False
    assert a2.fail("nope") is False
    assert ledger_raw(s2.store)["invite:aunt-lisa:2026"]["status"] == "started"


@pytest.mark.parametrize("store_cls", STORES)
def test_failed_then_exactly_one_retrier_wins(tmp_path, store_cls):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, store=store_cls(), clock=clock)
    soul.reconcile()

    a = soul.once("invite:aunt-lisa:2026")
    assert a.should_run is True
    clock.advance(1.0)
    assert a.fail("smtp exploded") is True
    rec = ledger_raw(soul.store)["invite:aunt-lisa:2026"]
    assert rec["status"] == "failed" and rec["attempt"] == 1
    assert any(e.kind == "action_failed" for e in soul.recent(20))

    # two "concurrent" retriers (separate Souls, same store): exactly one wins
    clock.advance(1.0)
    r1 = make_soul(home, soul.store, clock).once("invite:aunt-lisa:2026")
    r2 = make_soul(home, soul.store, clock).once("invite:aunt-lisa:2026")
    winners = [r for r in (r1, r2) if r.should_run]
    assert len(winners) == 1
    assert winners[0].status == "retry"
    losers = [r for r in (r1, r2) if not r.should_run]
    assert all(r.needs_human is True for r in losers)

    # the winner's claim field exists; the main record is started, attempt 2
    raw = ledger_raw(soul.store)
    assert raw["invite:aunt-lisa:2026"]["status"] == "started"
    assert raw["invite:aunt-lisa:2026"]["attempt"] == 2
    assert raw["invite:aunt-lisa:2026.a2"]["claim"] is True

    # and the retry can complete
    assert winners[0].done({"message_id": "x2"}) is True
    a3 = make_soul(home, soul.store, clock).once("invite:aunt-lisa:2026")
    assert a3.should_run is False and a3.status == "done"


@pytest.mark.parametrize("store_cls", STORES)
def test_store_down_fails_closed(tmp_path, store_cls):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, store=store_cls(), clock=clock)
    soul.reconcile()
    soul.store.fail_after = soul.store.calls  # the store is down

    a = soul.once("invite:aunt-lisa:2026")
    assert a.should_run is False
    assert a.status == "unavailable"
    assert a.needs_human is False
    assert a.record is None
    assert soul.degraded is True
    # and a degraded soul keeps failing closed even when the store returns
    soul.store.clear_failures()
    a2 = soul.once("invite:aunt-lisa:2026")
    assert a2.should_run is False and a2.status == "unavailable"


@pytest.mark.parametrize("store_cls", STORES)
def test_invalid_key_raises_value_error(tmp_path, store_cls):
    soul = make_soul(tmp_path / "home", store=store_cls())
    soul.reconcile()
    for bad in ("", "with space", "slash/key", "a" * 129, "new\nline", "tab\tx"):
        with pytest.raises(ValueError):
            soul.once(bad)
    with pytest.raises(ValueError):
        soul.put_doc("bad name", {})


@pytest.mark.parametrize("store_cls", STORES)
def test_docs_roundtrip_byte_stable_and_rollback_safe(tmp_path, store_cls):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, store=store_cls(), clock=clock)
    soul.reconcile()

    doc = {
        "note": 'héllo "Gus" — gravy/friends \\ backslash',
        "path": "notes/ode-to-gravy.md",
        "n": 42,
        "nested": {"b": [1, 2], "a": True},
    }
    assert soul.put_doc("plan", doc) is True
    assert soul.get_doc("plan") == doc
    # byte-stable: the same content writes the same bytes
    raw1 = soul.store.execute(["HGET", "soul:gus:docs", "plan"])
    soul.put_doc("plan", dict(doc))
    raw2 = soul.store.execute(["HGET", "soul:gus:docs", "plan"])
    assert raw1 == raw2
    assert json.loads(raw1) == doc

    assert soul.get_doc("missing") is None

    # a rollback cannot erase the doc: it lives in the store only
    soul.record("note", {"i": 1})  # creates the local journal (the "disk")
    shutil.rmtree(home)
    s2 = make_soul(home, soul.store, clock)
    s2.reconcile()
    assert s2.get_doc("plan") == doc

    # store down: get -> None, put -> False (and the soul degrades)
    s2.store.fail_after = s2.store.calls
    assert s2.get_doc("plan") is None
    assert s2.put_doc("plan", {}) is False
    assert s2.degraded is True


@pytest.mark.parametrize("store_cls", STORES)
def test_actions_listing_skips_claims_and_sorts(tmp_path, store_cls):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, store=store_cls(), clock=clock)
    soul.reconcile()

    assert soul.actions() == []  # nothing yet

    a = soul.once("invite:b:2026", meta={"guest_id": "b", "name": "Bob"})
    clock.advance(5.0)
    a.done({"message_id": "m-b"})
    b = soul.once("invite:a:2026")
    clock.advance(5.0)
    b.fail("nope")
    c = soul.once("invite:c:2026")  # left started (crash window)

    listed = soul.actions()
    assert [r["key"] for r in listed] == ["invite:b:2026", "invite:a:2026",
                                          "invite:c:2026"]  # by started_at
    assert [r["status"] for r in listed] == ["done", "failed", "started"]
    assert all(r.get("claim") is not True for r in listed)
    # no retry claim fields pollute the listing (a.a2 never existed here)
    assert not any(str(r["key"]).endswith(".a2") for r in listed)

    soul.store.fail_after = soul.store.calls
    assert soul.actions() == []


@pytest.mark.parametrize("store_cls", STORES)
def test_context_manager_fails_and_propagates(tmp_path, store_cls):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, store=store_cls(), clock=clock)
    soul.reconcile()

    with pytest.raises(RuntimeError):
        with soul.once("invite:x:2026") as act:
            assert act.should_run is True
            raise RuntimeError("boom")

    rec = ledger_raw(soul.store)["invite:x:2026"]
    assert rec["status"] == "failed"
    assert "boom" in rec["error"]
    # the guard is reusable after the exception left the block
    assert act.done(None) is False  # already failed

    # normal completion inside the block
    with soul.once("invite:y:2026") as act2:
        act2.done({"message_id": "m"})
    assert ledger_raw(soul.store)["invite:y:2026"]["status"] == "done"


def test_action_exported_and_record_shape(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    a = soul.once("k:1")
    assert isinstance(a, Action)
    rec = a.record
    assert set(rec) == {"key", "status", "attempt", "started_at", "boot_id"}
    assert rec["key"] == "k:1" and rec["status"] == "started" and rec["attempt"] == 1
    a.done({"r": 1})
    assert set(a.record) == {"key", "status", "attempt", "started_at",
                             "boot_id", "done_at", "result"}
