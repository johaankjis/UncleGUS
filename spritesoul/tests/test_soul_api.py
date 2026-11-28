"""The rest of the public API: heartbeat, lessons, recent, restores,
degraded lifecycle, and reuse by a second, non-Gus agent."""

from helpers import SteadyClock, hash_events, make_soul, raw_get


def test_seq_file_disagreement_journal_wins(tmp_path):
    """Invariant 6: a `seq` file that disagrees with the journal (either
    direction) must not crash; the last valid journal event wins."""
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    for i in range(3):
        soul.record("note", {"i": i})

    from spritesoul.events import write_seq_file
    # seq file AHEAD of the journal (torn write after the seq write)
    write_seq_file(home, 99)
    assert make_soul(home, soul.store, clock).seq == 3
    # seq file BEHIND the journal
    write_seq_file(home, 1)
    assert make_soul(home, soul.store, clock).seq == 3
    # and a restart with the disagreeing file is a healthy cold wake
    write_seq_file(home, 99)
    r = make_soul(home, soul.store, clock).reconcile()
    assert r.kind == "COLD_WAKE" and not r.lost_events
    assert len(make_soul(home, soul.store, clock).restores()) == 0


def test_torn_last_line_append_does_not_glue(tmp_path):
    """After a torn (newline-less) last line, the next append must land on
    its own line, not be glued to the fragment."""
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    from spritesoul.events import journal_path
    with open(journal_path(home), "a", encoding="utf-8") as f:
        f.write('{"seq": 2, "id": "to')  # torn, no newline
    ev = soul.record("b", {})  # appends after the torn line
    assert ev.seq == 2  # the torn event never existed, so seq 2 is free
    from spritesoul.events import read_journal
    events = read_journal(home)
    assert [e.seq for e in events] == [1, 2]
    assert events[1].id == ev.id


def test_initial_state(tmp_path):
    soul = make_soul(tmp_path / "home")
    assert soul.seq == 0
    assert soul.degraded is False
    assert soul.lessons() == []
    assert soul.restores() == []
    assert soul.recent() == []


def test_heartbeat(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    assert soul.heartbeat() is True
    assert raw_get(soul.store, "heartbeat") is not None
    soul.store.fail_after = soul.store.calls
    assert soul.heartbeat() is False
    assert soul.degraded is True
    soul.store.clear_failures()
    # Heartbeat succeeds again but must NOT clear degraded: only a
    # successful reconcile()/retry() does, so callers that retry "while
    # degraded" keep retrying until the timelines are really re-confirmed.
    assert soul.heartbeat() is True
    assert soul.degraded is True
    assert soul.retry().kind == "COLD_WAKE"
    assert soul.degraded is False


def test_lessons_newest_first_limit_and_cap(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    for i in range(60):
        assert soul.add_lesson(f"lesson {i}") is True
    all_lessons = soul.store.execute(["LRANGE", "soul:gus:lessons", "0", "-1"])
    assert len(all_lessons) == 50  # capped
    assert soul.lessons() == [f"lesson {i}" for i in range(59, 49, -1)]
    assert soul.lessons(limit=3) == ["lesson 59", "lesson 58", "lesson 57"]
    assert soul.lessons(limit=0) == []


def test_recent_from_store_ascending(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    for i in range(5):
        soul.record("note", {"i": i})
    rec = soul.recent(limit=3)
    assert [e.seq for e in rec] == [3, 4, 5]  # oldest..newest of the newest 3
    assert all(e.kind == "note" for e in rec)


def test_recent_falls_back_to_local_journal(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    store = soul.store
    store.fail_after = store.calls
    soul.record("b", {})  # local only
    soul.record("c", {})  # local only
    rec = soul.recent(limit=10)
    assert [e.seq for e in rec] == [1, 2, 3]
    store.clear_failures()
    # with the store back, recent() serves the store copy (b and c resynced
    # only on reconcile, so for now the store still only holds event 1)
    assert [e.seq for e in soul.recent(limit=10)] == [1]
    soul.reconcile()
    assert [e.seq for e in soul.recent(limit=10)] == [1, 2, 3]


def test_restores_reading(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    assert soul.restores() == []
    soul.store.fail_after = soul.store.calls
    assert soul.restores() == []  # unavailable, never raises
    assert soul.degraded is True


def test_degraded_lifecycle_and_error(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    soul.record("a", {})
    assert soul.degraded is False
    soul.store.fail_after = soul.store.calls
    assert soul.reconcile().kind == "DEGRADED"
    assert soul.degraded is True
    assert soul.degraded_error and "injected" in soul.degraded_error
    soul.store.clear_failures()
    r = soul.retry()
    assert soul.degraded is False
    assert r.kind == "COLD_WAKE"


def test_event_data_is_copied_not_aliased(tmp_path):
    home, clock = tmp_path / "home", SteadyClock()
    soul = make_soul(home, clock=clock)
    soul.reconcile()
    payload = {"k": [1]}
    ev = soul.record("note", payload)
    payload["k"].append(2)
    assert ev.data == {"k": [1]}
    ev.data["k"].append(3)
    assert hash_events(soul.store)[1]["data"] == {"k": [1]}


def test_second_agent_reuses_library_with_own_namespace(tmp_path):
    """spritesoul is a library for any agent: two Souls share one store,
    and a rollback of one never touches the other."""
    import shutil
    from spritesoul import FakeRedis, Soul
    store = FakeRedis()
    clock = SteadyClock()
    gus = Soul(name="gus", local_dir=tmp_path / "gus-home", store=store,
               clock=clock)
    granny = Soul(name="granny", local_dir=tmp_path / "granny-home",
                  store=store, clock=clock)
    gus.reconcile()
    granny.reconcile()
    gus.record("gus-1", {})
    granny.record("granny-1", {})
    assert sorted(hash_events(store, "gus")) == [1]
    assert sorted(hash_events(store, "granny")) == [1]

    # roll back only gus
    shutil.copytree(tmp_path / "gus-home", tmp_path / "gus-cp")
    gus.record("gus-2", {})
    shutil.rmtree(tmp_path / "gus-home")
    shutil.copytree(tmp_path / "gus-cp", tmp_path / "gus-home")
    s2 = Soul(name="gus", local_dir=tmp_path / "gus-home", store=store,
              clock=clock)
    r = s2.reconcile()
    assert r.kind == "ROLLED_BACK" and [e.seq for e in r.lost_events] == [2]
    # granny's memory is untouched
    assert sorted(hash_events(store, "granny")) == [1]
    g2 = Soul(name="granny", local_dir=tmp_path / "granny-home", store=store,
              clock=clock)
    assert g2.reconcile().kind == "COLD_WAKE"
    assert len(g2.restores()) == 0
