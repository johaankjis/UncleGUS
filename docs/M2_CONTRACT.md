# M2 : spritesoul, memory that survives rollback (FROZEN contract)

Builds on `03_SPRITE_SOUL.md` (design) and `02_ARCHITECTURE.md` (lifecycle). Where they disagree
with this file, this file wins. Change only with the manager's sign off.

Scope: journal, external store, sequencing, reconcile, rollback + divergence detection, lost events,
lessons, heartbeat, degraded mode, in-memory store. **Deferred:** `once()` / action ledger and email
(M3), 3D room (M4), production deployment. Do not implement `once()` yet, but keep key naming
(`soul:<name>:once:*`) free for it.

## Ownership

| Path | Owner |
|---|---|
| `spritesoul/` (library, its `README.md`, its tests in `spritesoul/tests/`) | Library worker |
| `gus/`, `tests/`, `web/`, `docs/`, `scripts/`, `README.md`, `pytest.ini`, `requirements*.txt` | Manager |

`spritesoul` must not import `gus` or anything Gus specific. Dependencies: stdlib + `httpx` only.

## Public API

```python
from spritesoul import Soul, FakeRedis, UpstashRedis, ReconcileResult, Event, SoulUnavailable

store = FakeRedis()                       # in memory
store = FakeRedis(path="/tmp/ext.json")   # same, persisted to a JSON file (local demos across
                                          #   restarts; the file must live OUTSIDE local_dir)
store = UpstashRedis(base_url, timeout=5.0)   # Upstash REST via the Sprites gateway, no auth header

soul = Soul(name="gus", local_dir="/home/sprite/.gus", store=store,
            clock=time.time, event_cap=1000)   # clock injectable for tests

r = soul.reconcile()       # call once at startup; NEVER raises (store errors => DEGRADED)
soul.record(kind, data)    # -> Event. Local first, then store. Never raises on store errors.
soul.heartbeat()           # -> bool (False if store unavailable). Never raises.
soul.add_lesson(text)      # -> bool. Never raises.
soul.lessons(limit=10)     # -> list[str], newest first; [] if unavailable
soul.recent(limit=20)      # -> list[Event] oldest..newest, from the store; falls back to local journal
soul.restores()            # -> list[dict] rollback records, oldest first; [] if unavailable
soul.seq                   # -> int, current local seq (0 when nothing recorded)
soul.degraded              # -> bool, True while the store is unreachable
soul.retry()               # -> ReconcileResult; re-reconcile after an outage (idempotent)
```

`Event`: dataclass `{seq: int, id: str (uuid4 hex), ts: "YYYY-MM-DDTHH:MM:SSZ", boot_id: str, kind: str,
data: dict}` with `to_dict()` / `from_dict()`. `id` is unique per event and is the identity used for
divergence checks.

`ReconcileResult`: dataclass with
`kind` in `NEWBORN | COLD_WAKE | ROLLED_BACK | REINCARNATED | RESYNC | DEGRADED`,
`local_seq: int|None`, `soul_seq: int|None` (values seen before reconcile wrote anything),
`lost_events: list[Event]` (ROLLED_BACK / REINCARNATED only, ascending seq),
`diverged: bool` (timelines forked), `divergent_local_events: list[Event]` (local events the store never
had, from a fork), `asleep_for: float|None` (COLD_WAKE, from heartbeat), `restore_id: str|None`,
`detected_at: str|None`, `new_detection: bool` (True only the first time this rollback is reported),
`error: str|None` (DEGRADED reason).

## Storage

Local (`local_dir`, rolls back with checkpoints): `journal.jsonl` (one event JSON per line, append +
flush + fsync), `seq` (written atomically: temp file + fsync + `os.replace`).

Store keys (`soul:<name>:` prefix, never rolls back):
`seq` (INT, highest seq stored), `events` (HASH seq -> event JSON, **write once per seq via HSETNX**),
`heartbeat` (ISO ts), `boot` (last boot_id), `lessons` (LIST, newest first via LPUSH, LTRIM to 50),
`restores` (LIST of restore record JSON), `restore_ids` (SET, dedupe of restore records).
Events older than `seq - event_cap` may be pruned (HDEL); nothing else is ever deleted.

The store interface both `FakeRedis` and `UpstashRedis` implement:
`execute(cmd: list) -> Any` and `pipeline(cmds: list[list]) -> list[Any]`, Redis command semantics
for at least: GET SET INCR DEL HSET HSETNX HGET HMGET HKEYS HLEN HDEL LPUSH RPUSH LRANGE LTRIM SADD
SISMEMBER. Errors (network, timeout, HTTP non-200, `{"error": ...}`) raise `SoulUnavailable`.
Upstash REST: `POST base_url/` body `["CMD", ...]` -> `{"result": ...}`; `POST base_url/pipeline`
body `[[...], ...]` -> `[{"result": ...}, ...]`. `FakeRedis` takes a failure injection hook
(e.g. `fail_after=n` or a predicate) so tests can break the store between any two commands.

## Invariants (each one needs tests)

1. **Monotonic sequencing.** Local seq strictly increases, never reused, even across rollbacks:
   after a rollback is handled, the next local seq is above every seq the store has ever held.
2. **Local first, then store.** `record()` makes the event durable locally before any store write.
   A crash or store failure after the local write must never look like a rollback later.
3. **Write once externally.** A seq stored in `events` is never overwritten or deleted by
   reconcile, rollback handling or resync (only `event_cap` pruning). If HSETNX finds a different
   event id at that seq, that is divergence, never an overwrite.
4. **Reconcile is idempotent.** Running `reconcile()` repeatedly (same process or across restarts)
   after a rollback reports that rollback with `new_detection=True` exactly once and appends exactly
   one `restores` record (dedupe via deterministic `restore_id` + `restore_ids` set). A crash at any
   step of rollback handling, followed by another reconcile, still yields exactly one record and a
   consistent state.
5. **Divergence detection by event id.** Compare the local and stored event at the highest seq both
   should share. If ids differ, find the last common seq; lost = stored events after it; local-only
   events after it are `divergent_local_events`, re-recorded to the store under new seqs (above the
   store's max) with `data.origin_seq` / `data.origin_id` so nothing local is silently dropped.
   This also covers `local > store` with a fork (must NOT be treated as a plain RESYNC).
6. **Torn writes tolerated.** A truncated or corrupt last line in `journal.jsonl`, or a `seq` file
   that disagrees with the journal, must not crash; the journal's last valid event wins.
7. **Degraded mode.** Any store failure => `degraded=True`, reconcile returns `DEGRADED` with
   `error`, `record()` still writes locally (and later RESYNC pushes it up), lessons/restores return
   `[]`, nothing raises to the caller. `retry()` or the next `reconcile()` recovers, including when
   events were recorded locally while degraded.

## Reconcile outcomes

| local | store | kind |
|---|---|---|
| none | none | NEWBORN (writes nothing destructive) |
| none | N | REINCARNATED, lost = all stored events still held |
| L | N, same event at L, L == N | COLD_WAKE, `asleep_for = now - heartbeat` |
| L | N, same event at L, L < N | ROLLED_BACK, lost = L+1..N |
| L | N, same event at N, L > N | RESYNC, push N+1..L up (write once) |
| L | N, ids differ at min(L,N) | ROLLED_BACK, `diverged=True` (invariant 5) |
| any | store error | DEGRADED |

On ROLLED_BACK / REINCARNATED: write a `rollback_detected` event locally first (seq = store max + 1,
`data = {restore_id, lost_from, lost_to, lost_count, lost_kinds, diverged}`), then the store, then the
`restores` record `{restore_id, detected_at, from_seq, to_seq, lost_kinds, diverged}`.
`restore_id` is deterministic from the rollback (e.g. derived from the local head id + store head id),
so a retry after a partial failure produces the same id. Update `boot` and `heartbeat` on every
successful reconcile.

## Tests (pytest, offline, in `spritesoul/tests/`)

Use FakeRedis + temp dirs; simulate a checkpoint by copying `local_dir` and a restore by putting the
copy back, then constructing a new `Soul` (= restart). Required coverage: every row of the table;
each invariant; normal restart (no false alarm); repeated restarts after rollback (one report);
crash between local and store write; store failing at every command index during record and during
rollback handling (loop `fail_after` over 0..k), then recovery; divergence with local < store and with
local > store; lost events exactly right (seq, kind, data); lessons and restores survive rollback;
event_cap pruning; torn journal line; FakeRedis file persistence; UpstashRedis request/response format
and error mapping via `httpx.MockTransport` (no network).

## State API additions (Gus integration, manager owned)

`GET /api/state` (and `state` inside `POST /api/chat`) now carries live memory instead of M1 placeholders:

```json
{
  "mood": "SHOOK",
  "seq": 45,
  "rollback": {"detected": true, "active": true, "detected_at": "2026-11-28T18:31:02Z",
               "lost": [{"seq": 43, "kind": "chat", "label": "You said \"who's bringing pie?\""}],
               "restore_id": "rb_...", "diverged": false},
  "lessons": ["Someone rolled my body back and erased 2 chats (events 42-44). ..."],
  "degraded": false,
  "memory": {"soul": "gus", "backend": "local-file", "external": false, "boot": "ROLLED_BACK"}
}
```

* `seq`: current local event seq (`Soul.seq`).
* `rollback.detected`: a rollback was newly detected by this process (reported once; a later restart
  shows `false`). `active`: Gus is still SHOOK about it. `lost`: events erased from the local disk.
* `lessons`: newest first, max 10, from external memory; last known values kept while degraded.
* `degraded`: external memory unreachable. Gus keeps working; the loop retries every `GUS_HEARTBEAT_S`.
* `memory.backend`: `upstash` (`REDIS_GATEWAY` set and `MOCK_CONNECTORS != 1`) or `local-file`
  (a JSON file next to, never inside, `GUS_HOME`: `<GUS_HOME>-external-memory.json`, override with
  `SOUL_STORE_FILE`). `memory.boot`: the startup reconcile kind.
* SHOOK has top mood priority: entered on a new rollback, lasts until Gus has answered two messages
  or `GUS_SHOOK_S` (300 s), whichever comes first. Chat turns are recorded as `chat` events.
* `GET /api/history` entries may carry `seq` and `lost: true` (turn erased from disk, remembered
  from external memory). History is reloaded from external memory at startup.
* New env vars: `SOUL_NAME` (gus), `REDIS_GATEWAY`, `REDIS_TIMEOUT` (5), `SOUL_STORE_FILE`,
  `GUS_HEARTBEAT_S` (10), `GUS_SHOOK_S` (300).
