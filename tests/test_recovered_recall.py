"""M3B recall: a bounded selection of rollback-recovered events in the LLM memory
context, separate from the recent-chat window. Offline (MockTransport, local-file
store outside GUS_HOME); a "restore" copies an older GUS_HOME back.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import httpx

from gus.brain import Brain, format_recovered
from gus.memory import (
    RECOVERED_MAX_FIELD,
    RECOVERED_MAX_ITEMS,
    RECOVERED_MAX_TOTAL,
    Memory,
)
from spritesoul import FakeRedis, Soul
from tests.conftest import make_client, make_config

GRAVY = "After the checkpoint: write me a poem about gravy"
PIE = "After the checkpoint: who is bringing the pie?"


def _boot(cfg, **kw):
    client = make_client(cfg, **kw)
    client.__enter__()
    return client


def _stop(client):
    client.__exit__(None, None, None)


def _checkpoint(cfg, tmp_path: Path) -> Path:
    snap = tmp_path / "checkpoint"
    shutil.copytree(cfg.home, snap)
    return snap


def _restore(cfg, snap: Path) -> None:
    shutil.rmtree(cfg.home)
    shutil.copytree(snap, cfg.home)


def _rolled_back_soul(cfg, tmp_path, erased=(GRAVY, PIE)):
    """Chat, checkpoint, chat the `erased` lines, restore, return cfg ready to boot."""
    client = _boot(cfg)
    assert client.post("/api/chat", json={"message": "Turkey or ham this year?"}).status_code == 200
    snap = _checkpoint(cfg, tmp_path)
    for text in erased:
        assert client.post("/api/chat", json={"message": text}).status_code == 200
    _stop(client)
    _restore(cfg, snap)
    return cfg


def _llm_brain(cfg, prompts):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompts.append(body["messages"])
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "I remember."}})
    return Brain(cfg, transport=httpx.MockTransport(handler))


# -- spritesoul: public read of stored events -----------------------------------------

def test_soul_events_reads_store_including_erased_and_fails_soft(tmp_path):
    store = FakeRedis()
    soul = Soul(name="t", local_dir=str(tmp_path / "home"), store=store)
    soul.reconcile()
    for i in range(3):
        soul.record("chat", {"user": f"u{i}"})
    got = soul.events([3, 1, 99])
    assert [e.seq for e in got] == [1, 3]  # oldest first, missing seqs absent
    assert got[1].data["user"] == "u2"
    down = Soul(name="t", local_dir=str(tmp_path / "home2"), store=FakeRedis(fail_after=0))
    assert down.events([1]) == [] and down.degraded


# -- memory: recovered selection --------------------------------------------------------

def test_recovered_conversations_reach_the_llm_prompt_and_survive_restarts(tmp_path):
    cfg = _rolled_back_soul(make_config(tmp_path), tmp_path)

    # 1) the boot that detects the rollback
    client = _boot(cfg)
    try:
        rec = client.app.state.gus.memory.recovered_memories()
        assert [(r["kind"], r["user"]) for r in rec] == [("chat", GRAVY), ("chat", PIE)]
        assert all(r["restore_id"] for r in rec) and all(r["reply"] for r in rec)
    finally:
        _stop(client)

    # 2) a later clean restart (COLD_WAKE): still recalled, and the LLM sees it in a
    #    block separate from the recent-chat window
    llm_cfg = make_config(tmp_path, ollama_gateway="http://gateway.test", mock_connectors=False)
    assert llm_cfg.home == cfg.home and llm_cfg.store_file == cfg.store_file
    prompts: list = []
    client = _boot(llm_cfg, brain=_llm_brain(llm_cfg, prompts))
    try:
        state = client.get("/api/state").json()
        assert state["rollback"]["detected"] is False and len(state["rollback_history"]) == 1
        # push the erased turns out of the 8-turn recent-chat window first
        for i in range(5):
            assert client.post("/api/chat", json={"message": f"Small talk {i}"}).status_code == 200
        r = client.post("/api/chat", json={"message": "What did I ask you before the rewind?"})
        assert r.status_code == 200 and r.json()["source"] == "llm"
        last = prompts[-1]
        system = last[0]["content"]
        assert "RECOVERED MEMORIES" in system
        assert GRAVY in system and PIE in system
        assert "never invent" in system
        # separate from recent history: the window no longer holds them, the block does
        convo = [m["content"] for m in last[1:]]
        assert GRAVY not in convo and PIE not in convo
    finally:
        _stop(client)


def test_recovered_selection_is_bounded(tmp_path):
    long_lines = [f"After the checkpoint #{i}: " + "gravy " * 80 for i in range(12)]
    cfg = _rolled_back_soul(make_config(tmp_path), tmp_path, erased=long_lines)
    client = _boot(cfg)
    try:
        rec = client.app.state.gus.memory.recovered_memories()
        assert 1 <= len(rec) <= RECOVERED_MAX_ITEMS
        for r in rec:
            assert len(r["user"]) <= RECOVERED_MAX_FIELD and len(r["reply"]) <= RECOVERED_MAX_FIELD
        assert sum(len(r["user"]) + len(r["reply"]) for r in rec) <= RECOVERED_MAX_TOTAL
        block = format_recovered(rec)
        assert block and len(block) < RECOVERED_MAX_TOTAL + 1200  # fixed text + per-line framing
    finally:
        _stop(client)


def test_missing_recovered_events_are_admitted_not_invented(tmp_path):
    block = format_recovered([
        {"seq": 3, "kind": "chat", "user": "poem about gravy", "reply": "Roses are brown", "detected_at": "T"},
        {"seq": 4, "kind": "missing", "detected_at": "T"},
    ])
    assert 'the user said "poem about gravy"' in block
    assert "1 other erased event(s) are no longer in memory" in block
    assert "don't remember" in block
    assert format_recovered([]) is None and format_recovered(None) is None
    assert format_recovered([{"seq": 1, "kind": "missing"}]).count("no longer in memory") == 1


def test_no_restores_means_no_recovered_block(tmp_path):
    cfg = make_config(tmp_path)
    client = _boot(cfg)
    try:
        client.post("/api/chat", json={"message": "Hello Gus"})
        assert client.app.state.gus.memory.recovered_memories() == []
        assert "recovered" not in client.app.state.gus.memory_context()
    finally:
        _stop(client)


def test_recovered_cache_survives_store_blip_and_skips_refetch(tmp_path):
    cfg = _rolled_back_soul(make_config(tmp_path), tmp_path)
    mem = Memory(cfg)
    mem.reconcile()
    first = mem.recovered_memories()
    assert [r["user"] for r in first] == [GRAVY, PIE]
    # unchanged restore set -> no refetch even if the store would now fail
    calls = []
    orig = mem.soul.events
    mem.soul.events = lambda seqs: calls.append(seqs) or orig(seqs)
    mem.heartbeat()
    assert calls == [] and mem.recovered_memories() == first
    mem.close()
