"""M2: Gus + spritesoul, simulated checkpoint/restore (no Sprite, no network).

A "checkpoint" copies GUS_HOME (the local disk, which rolls back); a "restore"
puts that copy back; a "restart" builds a new app on the same config. External
memory is the local-file store, which lives OUTSIDE GUS_HOME and so survives.
This validates the logic only; a real `sprite restore` is a separate check.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import time
from pathlib import Path

import httpx

from gus.brain import Brain
from gus.main import GusState
from gus.memory import Memory
from spritesoul import SoulUnavailable
from tests.conftest import make_client, make_config


def _cfg(tmp_path: Path, **kw):
    return make_config(tmp_path, **kw)


def _boot(cfg, **kw):
    """Start a fresh 'process' and return (client, first state)."""
    client = make_client(cfg, **kw)
    client.__enter__()
    return client, client.get("/api/state").json()


def _stop(client):
    client.__exit__(None, None, None)


def _chat(client, text):
    r = client.post("/api/chat", json={"message": text})
    assert r.status_code == 200, r.text
    return r.json()


def _checkpoint(cfg, tmp_path: Path) -> Path:
    snap = tmp_path / "checkpoint"
    shutil.copytree(cfg.home, snap)
    return snap


def _restore(cfg, snap: Path) -> None:
    shutil.rmtree(cfg.home)
    shutil.copytree(snap, cfg.home)


def _wait_for_lessons(client, n=1, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = client.get("/api/state").json()
        if len(state["lessons"]) >= n:
            return state
        time.sleep(0.05)
    return client.get("/api/state").json()


def test_import_and_create_app_touch_no_disk(tmp_path):
    cfg = _cfg(tmp_path)
    from gus.main import create_app

    create_app(cfg)
    assert not cfg.home.exists()
    assert not cfg.store_file.exists()


def test_fresh_install_is_newborn(tmp_path):
    cfg = _cfg(tmp_path)
    client, state = _boot(cfg)
    try:
        assert state["memory"]["boot"] == "NEWBORN"
        assert state["memory"]["backend"] == "local-file"
        assert state["rollback"]["detected"] is False
        assert state["mood"] != "SHOOK"
        assert state["degraded"] is False
        # External memory must live outside the directory a restore rewinds.
        assert cfg.home not in cfg.store_file.parents
    finally:
        _stop(client)


def test_normal_restart_is_not_a_rollback_and_history_survives(tmp_path):
    cfg = _cfg(tmp_path)
    client, _ = _boot(cfg)
    _chat(client, "Who's bringing the pie?")
    seq_before = client.get("/api/state").json()["seq"]
    _stop(client)

    for _ in range(3):  # several clean restarts
        client, state = _boot(cfg)
        try:
            assert state["memory"]["boot"] == "COLD_WAKE"
            assert state["rollback"]["detected"] is False
            assert state["mood"] != "SHOOK"
            assert state["seq"] >= seq_before
            history = client.get("/api/history").json()["messages"]
            assert [m["text"] for m in history if m["role"] == "user"] == ["Who's bringing the pie?"]
            assert not any(m.get("lost") for m in history)
        finally:
            _stop(client)


def test_simulated_restore_detects_rollback_names_lost_events_and_keeps_memory(tmp_path):
    cfg = _cfg(tmp_path)
    client, _ = _boot(cfg)
    _chat(client, "Turkey or ham?")
    _stop(client)

    snap = _checkpoint(cfg, tmp_path)  # sprite checkpoint create

    client, _ = _boot(cfg)
    first = _chat(client, "Write me a poem about gravy")
    second = _chat(client, "Who's bringing the pie?")
    erased_seqs = {first["state"]["seq"], second["state"]["seq"]}
    _stop(client)

    _restore(cfg, snap)  # sprite restore <checkpoint>

    client, state = _boot(cfg)
    try:
        assert state["memory"]["boot"] == "ROLLED_BACK"
        assert state["mood"] == "SHOOK"
        rb = state["rollback"]
        assert rb["detected"] is True and rb["active"] is True and rb["restore_id"]
        chat_lost = [item for item in rb["lost"] if item["kind"] == "chat"]
        assert {item["seq"] for item in chat_lost} == erased_seqs
        labels = " ".join(item["label"] for item in chat_lost)
        assert "Write me a poem about gravy" in labels and "pie" in labels
        assert "I lost 2 chats" in state["speech"]

        # Gus remembers the erased conversation from external memory.
        history = client.get("/api/history").json()["messages"]
        users = [(m["text"], m["lost"]) for m in history if m["role"] == "user"]
        assert users == [
            ("Turkey or ham?", False),
            ("Write me a poem about gravy", True),
            ("Who's bringing the pie?", True),
        ]

        state = _wait_for_lessons(client)
        assert len(state["lessons"]) == 1
        lo, hi = min(erased_seqs), max(erased_seqs)
        assert "2 chats" in state["lessons"][0] and f"events {lo}-{hi}" in state["lessons"][0]
        # Sequencing: the local seq moved past everything the store ever held.
        assert state["seq"] > max(erased_seqs)
    finally:
        _stop(client)


def test_repeated_restarts_after_rollback_report_it_once(tmp_path):
    cfg = _cfg(tmp_path)
    client, _ = _boot(cfg)
    _stop(client)
    snap = _checkpoint(cfg, tmp_path)
    client, _ = _boot(cfg)
    _chat(client, "Erase me")
    _stop(client)
    _restore(cfg, snap)

    client, state = _boot(cfg)
    assert state["rollback"]["detected"] is True
    _wait_for_lessons(client)
    _stop(client)

    for _ in range(3):
        client, state = _boot(cfg)
        try:
            assert state["rollback"]["detected"] is False
            assert state["mood"] != "SHOOK"
            assert state["memory"]["boot"] == "COLD_WAKE"
            assert len(state["lessons"]) == 1  # lesson kept, not duplicated
            history = client.get("/api/history").json()["messages"]
            assert "Erase me" in [m["text"] for m in history]  # still remembered
        finally:
            _stop(client)

    restores = Memory(cfg).soul.restores()
    assert len(restores) == 1


def test_shook_ends_after_two_replies(tmp_path):
    cfg = _cfg(tmp_path)
    client, _ = _boot(cfg)
    _stop(client)
    snap = _checkpoint(cfg, tmp_path)
    client, _ = _boot(cfg)
    _chat(client, "Erase me")
    _stop(client)
    _restore(cfg, snap)

    client, state = _boot(cfg)
    try:
        assert state["mood"] == "SHOOK"
        assert _chat(client, "What happened?")["mood"] == "SHOOK"
        after_second = _chat(client, "Are you ok?")
        assert after_second["state"]["mood"] != "SHOOK"
        assert after_second["state"]["rollback"]["active"] is False
        assert after_second["state"]["rollback"]["detected"] is True
    finally:
        _stop(client)


def test_llm_prompt_includes_lessons_and_lost_events(tmp_path):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(200, json={"message": {"content": "I remember the gravy poem."}})

    cfg = _cfg(tmp_path, ollama_gateway="http://ollama.test", mock_connectors=False)
    brain = lambda: Brain(cfg, transport=httpx.MockTransport(handler))  # noqa: E731
    client, _ = _boot(cfg, brain=brain())
    _stop(client)
    snap = _checkpoint(cfg, tmp_path)
    client, _ = _boot(cfg, brain=brain())
    _chat(client, "Write me a poem about gravy")
    _stop(client)
    _restore(cfg, snap)

    client, _ = _boot(cfg, brain=brain())
    try:
        _wait_for_lessons(client)
        reply = _chat(client, "What did I ask you?")
        assert reply["source"] == "llm"
        system = seen[-1]["messages"][0]["content"]
        assert "ROLLBACK" in system and "Write me a poem about gravy" in system
        assert "LESSONS" in system
    finally:
        _stop(client)


class FlakyStore:
    """Wraps a real store; while `down`, every command raises SoulUnavailable."""

    def __init__(self, inner):
        self.inner = inner
        self.down = False

    def execute(self, cmd):
        if self.down:
            raise SoulUnavailable("store down (test)")
        return self.inner.execute(cmd)

    def pipeline(self, cmds):
        if self.down:
            raise SoulUnavailable("store down (test)")
        return self.inner.pipeline(cmds)


def test_store_outage_is_graceful_and_recovers(tmp_path):
    from spritesoul import FakeRedis

    cfg = _cfg(tmp_path, heartbeat_s=0.0)
    store = FlakyStore(FakeRedis())

    async def scenario():
        gus = GusState(cfg, memory=Memory(cfg, store=store))
        await gus.startup()
        await gus.chat("before the outage")
        assert gus.build_state()["degraded"] is False

        store.down = True
        reply = await gus.chat("during the outage")  # never raises, local journal keeps it
        assert reply["reply"]
        await gus.maintain_memory()
        state = gus.build_state()
        assert state["degraded"] is True
        local_seq = state["seq"]

        store.down = False
        await gus.maintain_memory()  # retry -> resync what was written while degraded
        state = gus.build_state()
        assert state["degraded"] is False
        assert state["rollback"]["detected"] is False
        assert state["seq"] >= local_seq
        return gus

    gus = asyncio.run(scenario())
    # The chat recorded during the outage reached external memory after recovery.
    texts = [ev.data.get("user") for ev in gus.memory.soul.recent(limit=20) if ev.kind == "chat"]
    assert texts == ["before the outage", "during the outage"]


def test_store_down_at_boot_is_degraded_not_fatal(tmp_path):
    from spritesoul import FakeRedis

    cfg = _cfg(tmp_path)
    store = FlakyStore(FakeRedis())
    store.down = True
    with make_client(cfg, memory=Memory(cfg, store=store)) as client:
        state = client.get("/api/state").json()
        assert state["degraded"] is True
        assert state["memory"]["boot"] == "DEGRADED"
        assert state["mood"] != "SHOOK"
        assert _chat(client, "still there?")["reply"]


def test_history_load_runs_off_the_event_loop(tmp_path):
    """Review M2 #4: store reads during startup/recovery must not block the loop."""
    cfg = _cfg(tmp_path)
    memory = Memory(cfg)
    on_loop = []
    real = memory.chat_history

    def spy(limit=50):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)  # called synchronously inside the event loop thread
        except RuntimeError:
            on_loop.append(False)  # worker thread (asyncio.to_thread)
        return real(limit)

    memory.chat_history = spy
    with make_client(cfg, memory=memory) as client:
        client.get("/api/state")
    assert on_loop and not any(on_loop)


def test_rollback_found_after_degraded_boot_reloads_history(tmp_path):
    """Review M2 #5: boot DEGRADED on a restored disk; when the store returns, the
    rollback is detected and the erased turns appear in history (flagged lost)."""
    from spritesoul import FakeRedis

    cfg = _cfg(tmp_path, heartbeat_s=0.0)
    store = FlakyStore(FakeRedis())

    async def run():
        gus = GusState(cfg, memory=Memory(cfg, store=store))
        await gus.startup()
        await gus.chat("Before checkpoint")
        return gus

    asyncio.run(run())
    snap = _checkpoint(cfg, tmp_path)

    async def more():
        gus = GusState(cfg, memory=Memory(cfg, store=store))
        await gus.startup()
        await gus.chat("Erased by the restore")

    asyncio.run(more())
    _restore(cfg, snap)

    async def after_restore():
        store.down = True
        gus = GusState(cfg, memory=Memory(cfg, store=store))
        await gus.startup()
        assert gus.build_state()["degraded"] is True
        assert gus.build_state()["mood"] != "SHOOK"
        store.down = False
        await gus.maintain_memory()
        state = gus.build_state()
        assert state["degraded"] is False
        assert state["mood"] == "SHOOK" and state["rollback"]["detected"] is True
        users = [(m["text"], m["lost"]) for m in gus.history if m["role"] == "user"]
        assert ("Erased by the restore", True) in users
        assert ("Before checkpoint", False) in users

    asyncio.run(after_restore())


def test_history_reload_does_not_drop_a_concurrent_chat(tmp_path):
    """Review M2 #4 (second pass): a recovery-time history reload racing a chat
    must not lose or interleave the in-flight turn."""
    from spritesoul import FakeRedis

    cfg = _cfg(tmp_path, heartbeat_s=0.0)

    class SlowBrain:
        mode, model_name = "canned", None

        async def reply(self, message, mood, body, history, memory=None, gus=None):
            await asyncio.sleep(0.05)
            return f"re: {message}", "canned"

        async def lesson_from_loss(self, labels):
            return None

    class SlowReadMemory(Memory):
        def chat_history(self, limit=50):
            snapshot = super().chat_history(limit)  # read first ...
            time.sleep(0.15)  # ... then stall, so a chat can finish meanwhile
            return snapshot

    async def run():
        gus = GusState(cfg, brain=SlowBrain(), memory=SlowReadMemory(cfg, store=FakeRedis()))
        await gus.startup()
        reload = asyncio.create_task(gus._load_history())
        await asyncio.sleep(0)  # the reload starts reading before the chat lands
        await gus.chat("in flight")
        await reload
        return [m["text"] for m in gus.history]

    assert asyncio.run(run()) == ["in flight", "re: in flight"]


def test_recovery_after_a_store_blip_does_not_make_gus_groggy(tmp_path):
    """Third review NEW-4: a heartbeat blip + retry reported COLD_WAKE and reset
    the wake clock, putting an awake Gus into GROGGY."""
    from spritesoul import FakeRedis

    cfg = _cfg(tmp_path, heartbeat_s=0.0, groggy_s=45.0)
    store = FlakyStore(FakeRedis())
    clock = [1_000_000.0]

    async def run():
        gus = GusState(cfg, clock=lambda: clock[0], memory=Memory(cfg, store=store))
        await gus.startup()
        await gus.chat("hello")  # history exists, so a retry finds COLD_WAKE
        clock[0] += 120  # long past the startup GROGGY window
        assert gus.build_state()["mood"] != "GROGGY"
        store.down = True
        await gus.maintain_memory()  # heartbeat fails -> degraded
        store.down = False
        await gus.maintain_memory()  # retry -> COLD_WAKE
        state = gus.build_state()
        assert state["degraded"] is False
        assert state["mood"] != "GROGGY"

    asyncio.run(run())


def test_redis_pipeline_setting_reaches_the_upstash_client(tmp_path):
    """M3A: REDIS_PIPELINE (auto|on|off) configures how UpstashRedis talks to the
    Sprites gateway, which may not proxy /pipeline."""
    from gus.memory import make_store
    from spritesoul import UpstashRedis

    for mode, decided in (("off", "off"), ("on", "on"), ("auto", None)):
        cfg = _cfg(tmp_path, redis_gateway="https://gw.example/upstash", mock_connectors=False,
                   redis_pipeline=mode)
        store = make_store(cfg)
        assert isinstance(store, UpstashRedis)
        assert store.pipeline_mode == decided  # auto decides on first use, via a probe
        store.close()


def test_redis_wire_setting_reaches_the_upstash_client(tmp_path):
    """REDIS_WIRE (auto|json|path) selects which Upstash REST wire
    UpstashRedis speaks: the Sprites gateway connector only accepts the
    path wire; direct Upstash URLs speak the classic JSON wire."""
    from gus.memory import make_store
    from spritesoul import UpstashRedis

    gateway = "https://api.sprites.dev/v1/gateway/upstash/conn1"
    for url, wire, decided in (
        (gateway, "auto", "path"),   # /v1/gateway/ in the path -> connector
        (gateway, "json", "json"),   # explicit override wins
        ("https://cache-1.example.upstash.io", "auto", "json"),  # direct Upstash
        ("https://cache-1.example.upstash.io", "path", "path"),  # explicit override
    ):
        cfg = _cfg(tmp_path, redis_gateway=url, mock_connectors=False,
                   redis_wire=wire)
        store = make_store(cfg)
        assert isinstance(store, UpstashRedis)
        assert store.wire_mode == decided  # auto resolves at construction, no probe
        store.close()
