"""Mood engine: transitions, hysteresis, priority, warm wake. Pure unit tests.

Times are explicit epoch seconds; no real sleeps. Base config matches the
contract defaults: groggy 45s, drowsy 240s, wake gap 30s, HEATED 85/60 with
3-tick counters, STUFFED 80/70.

Like the real sensor loop, tests prime the engine with 2s-cadence ticks from
the process start so no warm wake is accidentally triggered (a first tick more
than 30s after start would look like the process was paused).
"""

from __future__ import annotations

import pytest

from gus.body import CONTENT, DROWSY, GROGGY, HEATED, STUFFED, MoodEngine
from tests.conftest import make_config

START = 1000.0
CADENCE = 2.0
# Past the groggy window (45s) once primed to this time.
PRIMED = 1046.0

# Neutral sample values
CPU_OK, STOMACH_OK = 10.0, 10.0


def make_engine(tmp_path, **cfg_overrides) -> MoodEngine:
    cfg = make_config(
        tmp_path,
        tick_s=CADENCE,
        drowsy_after_s=240.0,
        groggy_s=45.0,
        wake_gap_s=30.0,
        **cfg_overrides,
    )
    return MoodEngine(cfg, START)


def prime(eng: MoodEngine, until: float = PRIMED, cpu: float = CPU_OK, stomach: float = STOMACH_OK):
    """Tick at the normal 2s cadence from process start until `until`."""
    while eng.last_tick_at + CADENCE <= until:
        eng.update(eng.last_tick_at + CADENCE, cpu, stomach)
    assert eng.last_tick_at == until


def test_groggy_at_process_start(tmp_path):
    eng = make_engine(tmp_path)
    mood, _ = eng.update(1002, CPU_OK, STOMACH_OK)
    assert mood == GROGGY


def test_groggy_expires_after_groggy_s(tmp_path):
    eng = make_engine(tmp_path)
    eng.update(1002, CPU_OK, STOMACH_OK)
    mood, _ = eng.current(1044.9)
    assert mood == GROGGY
    mood, _ = eng.current(1045.0)  # exactly 45s after wake: no longer groggy
    assert mood != GROGGY
    # low cpu, low stomach, recent-enough chat -> CONTENT (drowsy after 240s)
    assert mood == CONTENT


def test_heated_needs_three_consecutive_hot_ticks(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    assert eng.update(1048, 90.0, STOMACH_OK)[0] == CONTENT
    assert eng.update(1050, 90.0, STOMACH_OK)[0] == CONTENT  # only 2 hot ticks
    mood, _ = eng.update(1052, 90.0, STOMACH_OK)
    assert mood == HEATED


def test_heated_streak_resets_on_cooler_tick(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    eng.update(1048, 90.0, STOMACH_OK)
    eng.update(1050, 90.0, STOMACH_OK)
    eng.update(1052, 70.0, STOMACH_OK)  # breaks the streak (60..85 resets both)
    assert eng.update(1054, 90.0, STOMACH_OK)[0] == CONTENT
    assert eng.update(1056, 90.0, STOMACH_OK)[0] == CONTENT  # streak restarted
    mood, _ = eng.update(1058, 90.0, STOMACH_OK)
    assert mood == HEATED


def test_heated_boundary_85_enters_84_does_not(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    for now in (1048, 1050, 1052):
        eng.update(now, 84.9, STOMACH_OK)
    assert eng.current(1052)[0] == CONTENT
    eng2 = make_engine(tmp_path)
    prime(eng2)
    eng2.update(1048, 85.0, STOMACH_OK)
    eng2.update(1050, 85.0, STOMACH_OK)
    mood, _ = eng2.update(1052, 85.0, STOMACH_OK)  # third consecutive tick at 85
    assert mood == HEATED


def test_heated_needs_three_consecutive_cool_ticks_to_leave(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    for now in (1048, 1050, 1052):
        eng.update(now, 90.0, STOMACH_OK)
    assert eng.current(1052)[0] == HEATED
    eng.update(1054, 50.0, STOMACH_OK)
    eng.update(1056, 50.0, STOMACH_OK)
    assert eng.current(1056)[0] == HEATED  # only 2 cool ticks
    mood, _ = eng.update(1058, 50.0, STOMACH_OK)
    assert mood != HEATED
    assert mood == CONTENT


def test_heated_stays_between_60_and_85(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    for now in (1048, 1050, 1052):
        eng.update(now, 90.0, STOMACH_OK)
    for now in (1054, 1056, 1058):
        eng.update(now, 70.0, STOMACH_OK)
    assert eng.current(1058)[0] == HEATED  # hysteresis band keeps HEATED
    eng.update(1060, 59.9, STOMACH_OK)
    eng.update(1062, 59.9, STOMACH_OK)
    mood, _ = eng.update(1064, 59.9, STOMACH_OK)
    assert mood == CONTENT


def test_stuffed_enter_at_80_leave_below_70(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    assert eng.update(1048, CPU_OK, 79.9)[0] == CONTENT
    assert eng.update(1050, CPU_OK, 80.0)[0] == STUFFED
    assert eng.update(1052, CPU_OK, 75.0)[0] == STUFFED  # hysteresis band 70..80
    assert eng.update(1054, CPU_OK, 70.0)[0] == STUFFED  # not below 70 yet
    mood, _ = eng.update(1056, CPU_OK, 69.9)
    assert mood == CONTENT


def test_drowsy_after_idle_and_cleared_by_chat(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    mood, _ = eng.current(1240.0)  # 240s after start, no chat
    assert mood == DROWSY
    eng.note_chat(1241.0)  # any chat clears DROWSY immediately
    mood, _ = eng.current(1241.0)
    assert mood == CONTENT


def test_drowsy_timer_restarts_from_chat(tmp_path):
    eng = make_engine(tmp_path)
    eng.note_chat(1050.0)
    assert eng.current(1050 + 239)[0] != DROWSY
    assert eng.current(1050 + 240)[0] == DROWSY
    eng.note_chat(1300.0)
    assert eng.current(1300 + 239)[0] != DROWSY
    assert eng.current(1300 + 240)[0] == DROWSY


def test_warm_wake_on_tick_gap(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    eng.update(1048, CPU_OK, STOMACH_OK)
    eng.update(1050, CPU_OK, STOMACH_OK)
    mood, _ = eng.update(1090, CPU_OK, STOMACH_OK)  # gap 40s > 30
    assert mood == GROGGY
    assert eng.last_wake == {"kind": "warm", "slept_s": 40.0}
    # groggy lasts groggy_s after the warm wake
    assert eng.current(1090 + 44.9)[0] == GROGGY
    assert eng.current(1090 + 45.0)[0] != GROGGY


def test_tick_gap_of_exactly_wake_gap_is_not_a_wake(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    eng.update(1048, CPU_OK, STOMACH_OK)
    eng.update(1050, CPU_OK, STOMACH_OK)
    eng.update(1080, CPU_OK, STOMACH_OK)  # gap exactly 30
    assert eng.last_wake["kind"] == "cold"
    assert eng.last_wake["slept_s"] is None


def test_warm_wake_while_heated_shows_groggy_then_heated(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    for now in (1048, 1050, 1052):
        eng.update(now, 90.0, STOMACH_OK)
    assert eng.current(1052)[0] == HEATED
    mood, _ = eng.update(1100, 90.0, STOMACH_OK)  # warm wake, gap 48s
    assert mood == GROGGY  # GROGGY outranks HEATED
    assert eng.heated  # the flag survives, just masked
    eng.update(1130, 90.0, STOMACH_OK)  # gap 30: no new wake, still groggy
    assert eng.current(1130)[0] == GROGGY
    mood, _ = eng.update(1160, 90.0, STOMACH_OK)  # 60s after the wake: groggy over
    assert mood == HEATED


def test_heated_outranks_stuffed(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    eng.update(1048, 90.0, 95.0)
    eng.update(1050, 90.0, 95.0)
    mood, _ = eng.update(1052, 90.0, 95.0)  # hot AND stuffed: heat wins
    assert mood == HEATED


def test_stuffed_outranks_drowsy(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng, stomach=90.0)
    mood, _ = eng.current(1300)  # 300s after start: drowsy eligible
    assert mood == STUFFED


def test_groggy_outranks_stuffed(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng, until=1040.0)  # still inside the groggy window
    mood, _ = eng.update(1042, 90.0, 95.0)
    assert mood == GROGGY  # stuffed flag set, groggy still wins
    assert eng.stuffed


def test_reasons_are_nonempty_strings(tmp_path):
    eng = make_engine(tmp_path)
    for mood, reason in (
        eng.update(1002, 90.0, 90.0),
        eng.current(1050),
        eng.update(1048, 10.0, 85.0),
        eng.current(1300),
    ):
        assert isinstance(reason, str) and reason
    eng.note_chat(10_000)
    assert isinstance(eng.current(10_001)[1], str)


def test_shook_never_produced(tmp_path):
    eng = make_engine(tmp_path)
    moods = set()
    for now, cpu, stomach in (
        (1002, 10.0, 10.0),
        (1048, 90.0, 90.0),
        (1050, 90.0, 90.0),
        (1052, 90.0, 90.0),
        (1090, 5.0, 5.0),
        (1500, 5.0, 5.0),
        (2000, 5.0, 5.0),
    ):
        moods.add(eng.update(now, cpu, stomach)[0])
        moods.add(eng.current(now)[0])
    assert "SHOOK" not in moods


def test_engine_matches_contract_priority_order(tmp_path):
    seen = set()
    eng = make_engine(tmp_path)
    seen.add(eng.update(1002, CPU_OK, STOMACH_OK)[0])  # GROGGY (cold start)
    prime(eng)
    seen.add(eng.current(1046)[0])  # CONTENT
    for now in (1048, 1050, 1052):
        eng.update(now, 90.0, STOMACH_OK)
    seen.add(eng.current(1052)[0])  # HEATED
    for now in (1054, 1056, 1058):  # 3 consecutive cool ticks
        eng.update(now, 50.0, STOMACH_OK)
    assert eng.current(1058)[0] == CONTENT
    eng.update(1060, CPU_OK, 85.0)
    seen.add(eng.current(1060)[0])  # STUFFED
    eng.update(1062, CPU_OK, 50.0)  # drop below 70: STUFFED clears
    assert eng.current(1062)[0] == CONTENT
    seen.add(eng.current(1300)[0])  # DROWSY (300s since start, no chat)
    eng.note_chat(1301.0)
    seen.add(eng.current(1302)[0])  # CONTENT
    assert seen == {GROGGY, HEATED, STUFFED, DROWSY, CONTENT}


def test_heat_accumulates_through_drowsy_and_chat_clears_only_drowsy(tmp_path):
    eng = make_engine(tmp_path)
    prime(eng)
    prime(eng, until=1240.0)  # keep the 2s cadence: no warm wake, now drowsy-eligible
    assert eng.update(1242, 90.0, STOMACH_OK)[0] == DROWSY  # 1st hot tick
    mood, _ = eng.update(1244, 90.0, STOMACH_OK)
    assert mood == DROWSY  # 2nd hot tick: drowsy outranks pending heat
    eng.note_chat(1245.0)
    assert eng.current(1245.0)[0] == CONTENT  # chat cleared DROWSY
    mood, _ = eng.update(1246, 90.0, STOMACH_OK)  # third hot tick: HEATED
    assert mood == HEATED
    eng.note_chat(1247.0)
    assert eng.current(1247.0)[0] == HEATED  # chat clears DROWSY, not HEATED


@pytest.mark.parametrize("gap", [30.01, 45.0, 600.0])
def test_various_warm_wake_gaps_record_slept_s(tmp_path, gap):
    eng = make_engine(tmp_path)
    prime(eng)
    mood, _ = eng.update(eng.last_tick_at + gap, CPU_OK, STOMACH_OK)
    assert mood == GROGGY
    assert eng.last_wake["kind"] == "warm"
    assert eng.last_wake["slept_s"] == round(gap, 1)
