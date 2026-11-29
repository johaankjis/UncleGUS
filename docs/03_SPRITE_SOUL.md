# 03 : spritesoul (the library)

> Roll back the machine, not the memory.

`spritesoul` is a small, dependency-light Python library (stdlib + httpx only) that any checkpointed agent can use. It keeps a seq-numbered event journal on disk **and** in an external store that never rolls back, detects rollbacks on boot, and makes real-world side effects idempotent across restores. It contains nothing agent-specific; Gus imports it, never the reverse.

## Install / import

Pure Python: copy the `spritesoul/` package into your project or add the repo directory to `sys.path`.

```python
from spritesoul import Soul, Action, FakeRedis, UpstashRedis, SoulUnavailable
```

## Public API

```python
Soul(name, local_dir, store, *, clock=time.time, event_cap=1000, boot_id=None)
```

| Member | What it does |
|---|---|
| `reconcile() -> ReconcileResult` | Call once at startup. Classifies the boot: `NEWBORN`, `COLD_WAKE`, `ROLLED_BACK`, `REINCARNATED`, `RESYNC`, `DEGRADED`. Never raises. |
| `retry()` | Re-run reconcile after an outage (idempotent). |
| `record(kind, data=None) -> Event` | Append an event: local journal first, then mirrored to the store. While degraded/unreconciled it writes **locally only** (a store mirror could silently collide with erased store history). |
| `events(seqs)` | Fetch specific events by seq from the store. |
| `restores()` | The rollback history list. |
| `lessons(limit=10)` / `add_lesson(text)` | Short text facts that survive everything (capped at 50, newest first). |
| `once(key, meta=None) -> Action` | Idempotent action guard (below). |
| `actions()` | The whole ledger, oldest first; `[]` when the store is unavailable. |
| `get_doc(name)` / `put_doc(name, value)` | Small named JSON documents that survive every rollback (`soul:<name>:docs` hash). |
| `heartbeat()` | Refresh `soul:<name>:heartbeat` (call every ~10 s). |
| `degraded` | True while the store is unreachable; cleared only by a successful reconcile. |
| `seq`, `boot_id`, `recent(limit=20)` | Current local seq, boot id, recent events. |

`ReconcileResult`: `kind`, `local_seq`, `soul_seq`, `lost_events` (ROLLED_BACK / REINCARNATED), `diverged`, `asleep_for` (COLD_WAKE), `restore_id`, `detected_at`, `new_detection`, `error`.

### `once()` / `Action`

```python
with soul.once("invite:marigold-pemberton:2026") as act:
    if act.should_run:
        send_email(...)          # the real-world side effect
        act.done(result={"message_id": "..."})   # or act.fail("smtp down")
    elif act.status == "done":
        print("already done at", act.record.get("done_at"))
```

* `once()` claims the key with an atomic `HSETNX` into the `soul:<name>:actions` hash (claim emulation on the connector path wire).
* `Action.status` ∈ `new` (fresh claim, run it), `retry` (won a retry claim after a `failed` record), `done` (never run again), `started` (someone may have crashed mid-action → `needs_human=True`, never guess), `unavailable` (store down → **fail closed**, `should_run=False`).
* `done()`/`fail()` write the ledger record first, then journal the outcome (`action_done`/`action_failed` events).
* Keys are deterministic from intent, not time. The one shipped example is `invite:<guest_id>:<year>` (`gus/invites.py`).

## Stores

* **`FakeRedis`** — in-memory for tests/offline; `path=` persists the keyspace to a JSON file (keep it *outside* `local_dir`); `fail_after`/`fail_when` inject store failures at an exact command index.
* **`UpstashRedis(gateway_url, timeout=..., pipeline=..., wire=...)`** — REST client for Upstash through the Sprites gateway; `wire`: `auto` (path wire for `/v1/gateway/` URLs, JSON otherwise), `path` (URL-segment commands) or `json` (JSON body); every failure raises `SoulUnavailable`.

Both implement `execute(cmd)` / `pipeline(cmds)` for: `GET SET (incl. SET k v NX) INCR DEL HSET HSETNX HGET HGETALL HMGET HKEYS HLEN HDEL LPUSH RPUSH LRANGE LTRIM SADD SISMEMBER`.

## Store key layout

```
soul:<name>:seq          STR    last seq
soul:<name>:events       HASH   field: seq -> event JSON (write-once per seq, HSETNX)
soul:<name>:heartbeat    STR    ISO timestamp
soul:<name>:boot         STR    last boot id
soul:<name>:lessons      LIST   newest first, capped
soul:<name>:actions      HASH   action key -> ledger record (the only copy, never rolls back)
soul:<name>:docs         HASH   document name -> JSON
soul:<name>:restores     LIST   rollback records; soul:<name>:restore_ids SET dedupes
```

## Invariants

1. **Local journal first, soul second.** A crash between the two leaves local ahead of the store → `RESYNC` pushes the missing events. The reverse order would fake a rollback.
2. **The ledger lives only in the store.** A restore can never erase the record of a sent email.
3. **Fail closed.** Store unreachable ⇒ `once()` returns `unavailable`, `should_run=False`; a store action may never run on a guess.

## Minimal runnable example

```python
import tempfile
from spritesoul import FakeRedis, Soul

with tempfile.TemporaryDirectory() as d:
    soul = Soul("demo", d, FakeRedis())
    r = soul.reconcile()
    print(r.kind)                        # NEWBORN
    soul.record("note", {"title": "Ode to Gravy"})
    with soul.once("email:welcome:alice") as act:
        if act.should_run:
            print("sending...")          # the side effect happens exactly once
            act.done({"id": "msg-1"})
    with soul.once("email:welcome:alice") as act:
        print(act.status)                # done; should_run is False
```

## Testing guidance

* Use `FakeRedis` + a temp dir; simulate a rollback by copying `local_dir` aside, recording more events, then restoring the copy. Assert `ROLLED_BACK` and the lost list.
* Crash windows: `fail_after`/`fail_when` inject a failure between any two commands; assert `RESYNC` (never a false alarm) and fail-closed `once()`.
* Assert `once()` twice ⇒ second `should_run` False; `once()` after a simulated rollback of the *ledger* would still be False because the ledger never rolled back.
