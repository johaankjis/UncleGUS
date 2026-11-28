"""FakeRedis: command semantics, failure injection, JSON persistence."""

import pytest

from spritesoul import FakeRedis, SoulUnavailable
from helpers import SteadyClock, make_soul


def test_string_commands():
    s = FakeRedis()
    assert s.execute(["SET", "k", "v"]) == "OK"
    assert s.execute(["GET", "k"]) == "v"
    assert s.execute(["GET", "missing"]) is None
    assert s.execute(["SET", "k", "v2"]) == "OK"
    assert s.execute(["GET", "k"]) == "v2"
    assert s.execute(["DEL", "k", "missing"]) == 1
    assert s.execute(["GET", "k"]) is None


def test_incr():
    s = FakeRedis()
    assert s.execute(["INCR", "n"]) == 1
    assert s.execute(["INCR", "n"]) == 2
    assert s.execute(["GET", "n"]) == "2"
    s.execute(["SET", "bad", "x"])
    with pytest.raises(SoulUnavailable):
        s.execute(["INCR", "bad"])


def test_hash_commands():
    s = FakeRedis()
    assert s.execute(["HSET", "h", "a", "1", "b", "2"]) == 2
    assert s.execute(["HSET", "h", "a", "9"]) == 0  # updated, not new
    assert s.execute(["HGET", "h", "a"]) == "9"
    assert s.execute(["HGET", "h", "zz"]) is None
    assert s.execute(["HGET", "missing", "a"]) is None
    assert s.execute(["HMGET", "h", "a", "zz", "b"]) == ["9", None, "2"]
    assert sorted(s.execute(["HKEYS", "h"])) == ["a", "b"]
    assert s.execute(["HLEN", "h"]) == 2
    assert s.execute(["HDEL", "h", "a", "zz"]) == 1
    assert s.execute(["HLEN", "h"]) == 1
    # empty hash removes the key, like Redis
    s.execute(["HDEL", "h", "b"])
    assert s.execute(["HKEYS", "h"]) == []


def test_hsetnx_write_once():
    s = FakeRedis()
    assert s.execute(["HSETNX", "h", "f", "first"]) == 1
    assert s.execute(["HSETNX", "h", "f", "second"]) == 0
    assert s.execute(["HGET", "h", "f"]) == "first"


def test_set_supports_only_plain_and_nx():
    """SET k v and SET k v NX are the only supported forms (the path
    wire's claim protocol speaks exactly these). Any other trailing
    option raises -- never a silent plain SET that ignores the option
    (the emulator maps the error to a 200 {"error"} -> SoulUnavailable,
    like a real connector-side syntax error)."""
    s = FakeRedis()
    assert s.execute(["SET", "k", "v"]) == "OK"
    assert s.execute(["SET", "k2", "v", "NX"]) == "OK"
    assert s.execute(["SET", "k2", "other", "NX"]) is None  # exists -> null
    assert s.execute(["GET", "k2"]) == "v"  # untouched by the lost NX
    with pytest.raises(SoulUnavailable):
        s.execute(["SET", "k", "v", "EX", "10"])  # unsupported option
    with pytest.raises(SoulUnavailable):
        s.execute(["SET", "k", "v", "XX"])  # not NX
    with pytest.raises(SoulUnavailable):
        s.execute(["SET", "k"])  # wrong arg count
    assert s.execute(["GET", "k"]) == "v"  # nothing above changed it


def test_list_commands():
    s = FakeRedis()
    assert s.execute(["RPUSH", "l", "a", "b"]) == 2
    assert s.execute(["LPUSH", "l", "first"]) == 3
    assert s.execute(["LRANGE", "l", "0", "-1"]) == ["first", "a", "b"]
    assert s.execute(["LRANGE", "l", "0", "0"]) == ["first"]
    assert s.execute(["LRANGE", "l", "-2", "-1"]) == ["a", "b"]
    assert s.execute(["LRANGE", "l", "5", "9"]) == []
    assert s.execute(["LRANGE", "missing", "0", "-1"]) == []
    assert s.execute(["LTRIM", "l", "1", "-1"]) == "OK"
    assert s.execute(["LRANGE", "l", "0", "-1"]) == ["a", "b"]


def test_set_commands():
    s = FakeRedis()
    assert s.execute(["SADD", "s", "a", "b", "a"]) == 2
    assert s.execute(["SISMEMBER", "s", "a"]) == 1
    assert s.execute(["SISMEMBER", "s", "zz"]) == 0
    assert s.execute(["SISMEMBER", "missing", "a"]) == 0
    assert s.execute(["SADD", "s", "a"]) == 0  # dedupe


def test_lpush_multi_args_match_redis_order():
    """Finding 8: LPUSH k a b c prepends left-to-right, so the list must
    read [c, b, a] like real Redis; the old FakeRedis produced [a, b, c]."""
    s = FakeRedis()
    assert s.execute(["LPUSH", "l", "a", "b", "c"]) == 3
    assert s.execute(["LRANGE", "l", "0", "-1"]) == ["c", "b", "a"]
    s.execute(["LPUSH", "l", "x"])
    assert s.execute(["LRANGE", "l", "0", "-1"]) == ["x", "c", "b", "a"]
    # and a pipeline of single-arg LPUSHes still behaves as before
    s2 = FakeRedis()
    s2.pipeline([["LPUSH", "l", "a"], ["LPUSH", "l", "b"]])
    assert s2.execute(["LRANGE", "l", "0", "-1"]) == ["b", "a"]


def test_pipeline_returns_each_result():
    s = FakeRedis()
    out = s.pipeline([["SET", "a", "1"], ["INCR", "n"], ["GET", "a"]])
    assert out == ["OK", 1, "1"]


def test_wrongtype_and_unknown_command():
    s = FakeRedis()
    s.execute(["LPUSH", "list", "v"])
    with pytest.raises(SoulUnavailable):
        s.execute(["GET", "list"])
    with pytest.raises(SoulUnavailable):
        s.execute(["HSET", "list", "f", "v"])
    s2 = FakeRedis()
    s2.execute(["SET", "str", "x"])
    with pytest.raises(SoulUnavailable):
        s2.execute(["LPUSH", "str", "v"])
    with pytest.raises(SoulUnavailable):
        s.execute(["NOSUCH", "cmd"])
    with pytest.raises(SoulUnavailable):
        s.execute(["SET", "only-key"])  # wrong arg count


def test_fail_after_blocks_everything():
    s = FakeRedis(fail_after=0)
    with pytest.raises(SoulUnavailable):
        s.execute(["GET", "x"])
    with pytest.raises(SoulUnavailable):
        s.pipeline([["SET", "x", "1"]])
    s.clear_failures()
    assert s.execute(["SET", "x", "1"]) == "OK"


def test_fail_after_breaks_between_any_two_commands():
    # pipeline [SET a, SET b] with fail_after=1: a applied, b rejected
    s = FakeRedis(fail_after=1)
    with pytest.raises(SoulUnavailable):
        s.pipeline([["SET", "a", "1"], ["SET", "b", "2"]])
    s.clear_failures()
    assert s.execute(["GET", "a"]) == "1"   # first command DID apply
    assert s.execute(["GET", "b"]) is None  # second did not


def test_fail_when_predicate():
    s = FakeRedis(fail_when=lambda n: n == 2)
    s.execute(["SET", "a", "1"])          # call 0 -> ok
    s.execute(["SET", "b", "2"])          # call 1 -> ok
    with pytest.raises(SoulUnavailable):   # call 2 -> fail
        s.execute(["SET", "c", "3"])
    s.clear_failures()
    s.execute(["SET", "c", "3"])


def test_calls_counter_enables_aimed_injection():
    s = FakeRedis()
    s.execute(["SET", "a", "1"])
    assert s.calls == 1
    s.fail_after = s.calls  # fail everything from here
    with pytest.raises(SoulUnavailable):
        s.execute(["GET", "a"])
    s.clear_failures()
    assert s.execute(["GET", "a"]) == "1"


def test_file_persistence_roundtrip(tmp_path):
    p = tmp_path / "ext.json"
    s1 = FakeRedis(path=p)
    s1.execute(["SET", "k", "v"])
    s1.execute(["RPUSH", "l", "a", "b"])
    s1.execute(["HSET", "h", "f", "1"])
    s1.execute(["SADD", "s", "m"])
    s2 = FakeRedis(path=p)
    assert s2.execute(["GET", "k"]) == "v"
    assert s2.execute(["LRANGE", "l", "0", "-1"]) == ["a", "b"]
    assert s2.execute(["HGET", "h", "f"]) == "1"
    assert s2.execute(["SISMEMBER", "s", "m"]) == 1


def test_file_persistence_rejects_corrupt_file(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    with pytest.raises(ValueError):
        FakeRedis(path=bad)


def test_file_persistence_survives_soul_restart(tmp_path):
    p = tmp_path / "ext.json"
    home = tmp_path / "home"
    clock = SteadyClock()
    soul = make_soul(home, FakeRedis(path=p), clock)
    soul.reconcile()
    soul.record("a", {"x": 1})
    soul.record("b", {"x": 2})
    # process dies; store comes back from the file, journal from disk
    soul2 = make_soul(home, FakeRedis(path=p), clock)
    r = soul2.reconcile()
    assert r.kind == "COLD_WAKE"
    assert len(soul2.recent()) == 2
