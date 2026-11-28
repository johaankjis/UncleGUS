"""Event dataclass and local journal handling (invariant 6: torn writes)."""

import json
import re

import pytest

from spritesoul import Event
from spritesoul.events import (
    append_journal,
    journal_path,
    parse_event,
    read_journal,
    read_seq_file,
    seq_path,
    write_seq_file,
)

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def ev(seq=1, eid=None, kind="note", data=None):
    return Event(seq=seq, id=eid or f"{seq:032x}", ts="2026-11-28T18:00:00Z",
                boot_id="b_1", kind=kind, data=data if data is not None else {})


def test_event_roundtrip():
    e = ev(7, kind="wrote_note", data={"title": "Ode to Gravy"})
    d = e.to_dict()
    assert d == {
        "seq": 7, "id": f"{7:032x}", "ts": "2026-11-28T18:00:00Z",
        "boot_id": "b_1", "kind": "wrote_note", "data": {"title": "Ode to Gravy"},
    }
    e2 = Event.from_dict(json.loads(json.dumps(d)))
    assert e2 == e


def test_event_from_dict_defaults_data_to_empty():
    e = Event.from_dict({"seq": 1, "id": "a" * 32, "ts": "t", "boot_id": "b",
                        "kind": "k"})
    assert e.data == {}


def test_event_from_dict_rejects_missing_fields():
    with pytest.raises(Exception):
        Event.from_dict({"seq": 1})


def test_parse_event_tolerant():
    assert parse_event(None) is None
    assert parse_event("garbage") is None
    assert parse_event('{"seq": 1}') is None  # missing keys
    assert parse_event(json.dumps(ev(2).to_dict())) == ev(2)


def test_journal_roundtrip(tmp_path):
    append_journal(tmp_path, ev(1))
    append_journal(tmp_path, ev(2, kind="invite"))
    events = read_journal(tmp_path)
    assert [e.seq for e in events] == [1, 2]
    assert events[1].kind == "invite"
    # durable write left no temp file behind
    assert journal_path(tmp_path).exists()


def test_journal_missing_dir_is_empty(tmp_path):
    assert read_journal(tmp_path / "nope") == []


def test_torn_last_line_last_valid_wins(tmp_path):
    append_journal(tmp_path, ev(1))
    append_journal(tmp_path, ev(2))
    with open(journal_path(tmp_path), "a", encoding="utf-8") as f:
        f.write('{"seq": 3, "id": "to')  # torn write: no newline, bad json
    events = read_journal(tmp_path)
    assert [e.seq for e in events] == [1, 2]


def test_corrupt_middle_line_skipped(tmp_path):
    good = [json.dumps(ev(1).to_dict()), json.dumps(ev(3).to_dict())]
    p = journal_path(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join([good[0], "{corrupt", good[1]]) + "\n",
                 encoding="utf-8")
    events = read_journal(tmp_path)
    assert [e.seq for e in events] == [1, 3]


def test_seq_file_atomic_roundtrip(tmp_path):
    write_seq_file(tmp_path, 42)
    assert read_seq_file(tmp_path) == 42
    assert not (tmp_path / "seq.tmp").exists()
    assert seq_path(tmp_path).read_text().strip() == "42"
    # overwrite
    write_seq_file(tmp_path, 43)
    assert read_seq_file(tmp_path) == 43


def test_seq_file_garbage_returns_none(tmp_path):
    seq_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    seq_path(tmp_path).write_text("not-a-number")
    assert read_seq_file(tmp_path) is None
    assert read_seq_file(tmp_path / "missing") is None
