# spritesoul — roll back the machine, not the memory

Sprite checkpoints snapshot the filesystem. Great for undo — but your agent
gets amnesia: it repeats the mistake that got it restored, re-does real world
actions because the record was rolled back too, and never learns anything.

`spritesoul` keeps a seq-numbered event journal on disk (**inside** the
checkpoint) and mirrors it to an external store (**outside** it — Upstash
Redis via a Sprites gateway URL, or any Redis-like backend). On boot,
`reconcile()` compares the two and tells you what happened.

Gus is the demo; this library is the product. Stdlib + `httpx` only, nothing
Gus-specific.

## Two REST wires: `wire="json"` (Upstash) and `wire="path"` (Sprites connector)

`UpstashRedis` speaks two different Upstash REST surfaces, selected with
`wire=`:

```python
store = UpstashRedis(base_url)                  # wire="auto" (default)
store = UpstashRedis(base_url, wire="json")     # classic Upstash REST
store = UpstashRedis(base_url, wire="path")     # the Fly connector's wire
```

**`"json"` — the classic Upstash wire.** `POST {base_url}/` with body
`["CMD", ...]` and `POST {base_url}/pipeline` with `[[...], ...]`. What
direct `*.upstash.io` URLs speak.

**`"path"` — the wire the Fly Sprites Upstash connector actually accepts.**
Verified on the real connector: it *rejects* both JSON endpoints with
HTTP 403 `{"error": "endpoint is not supported by the Upstash Redis connector"}`
and only accepts per-command paths:

* `POST {base_url}/{command}/{arg}/{arg}...` — the command segment must be
  **lowercase** (`/GET/<key>` → 403);
* every argument except the last is a percent-encoded path segment;
* with 2+ arguments the **last** argument is the raw request body
  (`Content-Type: text/plain; charset=utf-8`) — keys stay in the path the
  connector routes on, large values stay out of the URL;
* no `/pipeline` and no root `/` — batches are always sent one by one, so
  `store.pipeline_mode` reports `"off"`;
* the command allow-list is narrower (individual key/value, hash, list, set
  and sorted-set commands; no pipelines, scripts, transactions or admin).
  **HKEYS is rejected**, so the path wire transparently emulates it with
  `hgetall` and extracts the field names client-side.
* **HSETNX is rejected too** (verified on the real connector: HTTP 403),
  so the path wire emulates it with an atomic **claim key**:

  ```
  HSETNX h f v          (path wire)
  -> SET  {h}:claim:{f}  v    NX     <- the write-once decision:
  |                                      the connector runs this atomically
  |- won  ("OK"):     HSET h f v            -> return 1
  `- lost (null):     GET  {claim}          -> the winner's value
                      HGET h f
                      `- field missing (the winner crashed between its
                         claim and its HSET): HSET h f {claimed} -- a
                         repair with the WINNER'S OWN VALUE, never the
                         caller's; concurrent repairs write identical
                         bytes                          -> return 0
  ```

  The observable semantics are real HSETNX's: a crashed winner retrying its
  own value gets `0` and finds its event byte-identical (the id comparison
  `_mirror_event` does holds); a different writer gets `0`, reads the
  winner's event, and reports a fork. A claim key that vanishes between the
  `SET ... NX` and the `GET` (it existed, now it does not) retries the whole
  protocol once — after a vanish a fresh claim may legitimately win — then
  raises `SoulUnavailable`; it never loops. A failure between a won claim
  and its `HSET` also raises: the claim stays behind as the repair anchor,
  and the next attempt takes the lost-claim lane and finishes the write.

* **HDEL** goes out as itself, and the pruned fields' claim keys
  (`{h}:claim:{f}`) are deleted right AFTER it — so a pruned field can be
  written again, like on real Redis. A crash between the HDEL and the DEL
  leaves claims behind, the conservative side: spritesoul never HSETNXes
  below the store's held window, so a stale claim is only ever observed on
  a field nothing legitimately re-writes (and a lost claim there merely
  repairs the old winner's value back in).

Claim keys are plain string keys *outside* the events hash: they never
appear in the hash's `HGETALL`/`HKEYS` results.

Invalid input on the path wire — a non-list command, an empty or blank
command name, an empty path-segment argument, or an empty LAST argument
(a 0-byte body is indistinguishable from no body) — raises
`SoulUnavailable` before any request is sent.

**`"auto"`** (default) decides deterministically, with no network probe:
`"path"` if the base URL's path contains `/v1/gateway/` (a Sprites gateway
URL), else `"json"`. An explicit `wire=` always wins. The decided wire is
exposed read-only as `store.wire_mode`.

On either wire a non-200 response surfaces the server's `{"error": ...}`
text in the `SoulUnavailable` message.

## Gateway note: `/pipeline` may not be proxied (json wire)

On the json wire, the Fly Sprites Upstash connector proxies **individual**
commands; `/pipeline` may or may not be available through a given gateway.
`UpstashRedis` therefore also takes a `pipeline=` mode (ignored on the path
wire, which has no batch endpoint):

```python
store = UpstashRedis(base_url, wire="json")        # pipeline="auto" (default)
store = UpstashRedis(base_url, wire="json", pipeline="on")   # always POST /pipeline
store = UpstashRedis(base_url, wire="json", pipeline="off")  # one command per request
```

* `"on"` / `"off"` are explicit.
* `"auto"` probes **once**, on the first `pipeline()` call, with a harmless
  read-only `GET` command against `/pipeline`:
  * a valid one-element `{"result": ...}` response decides `"on"`;
  * HTTP 400/403/404/405 — or a 200 payload that is not a valid pipeline
    response (e.g. not a list) — decides `"off"` (the gateway does not
    proxy `/pipeline`);
  * a transport error, timeout, 5xx or unparseable JSON raises
    `SoulUnavailable` **without deciding** — the next call probes again.
* In `"off"` mode each command is sent individually, in order; the first
  error raises and the remaining commands are never sent. Upstash pipelines
  are *not* atomic and nothing here relies on pipeline atomicity, so the two
  wires are semantically equivalent.
* Only the probe ever decides. A failing *real* pipeline call is never
  replayed command-by-command (earlier commands may already have applied).

The decided mode is exposed read-only as `store.pipeline_mode`
(`None` until the probe runs in `"auto"`) for diagnostics.

## Quick start

```python
from spritesoul import Soul, FakeRedis, UpstashRedis

store = UpstashRedis("https://api.sprites.dev/v1/gateway/upstash/<conn>")
# offline / tests:
store = FakeRedis()                      # in memory
store = FakeRedis(path="/tmp/ext.json")  # same, survives process restarts
                                        # (keep the file OUTSIDE local_dir!)

soul = Soul(name="gus", local_dir="/home/sprite/.gus", store=store)

r = soul.reconcile()          # once at startup (mandatory); never raises
if r.kind == "ROLLED_BACK":
    for ev in r.lost_events:  # exactly what the restore erased
        ...
    soul.add_lesson("Never install fancy_gravy again.")

soul.record("wrote_note", {"title": "Ode to Gravy"})
soul.lessons()                # survives every rollback
```

`reconcile()` at startup is mandatory: until the first successful
reconcile (or `retry()`), `record()` writes **locally only**. The same
holds while degraded. That is the point: mirroring events from an
unconfirmed timeline could silently collide with the erased history the
store still holds (HSETNX no-ops) and mask the rollback. Once reconcile
confirms the timelines, records flow to the store again.

Store keys (prefix `soul:<name>:`): `seq`, `events` (HASH, write-once per
seq), `heartbeat`, `boot`, `lessons`, `restores`, `restore_ids`. The
`soul:<name>:once:*` namespace stays free for M3's idempotent action guard.

## Reconcile outcomes

| local | store | kind | heals by |
|---|---|---|---|
| none | none | `NEWBORN` | nothing destructive; writes boot + heartbeat |
| none | N | `REINCARNATED` | lost = all events still held; `rollback_detected` event |
| L | N, same event at L, L==N | `COLD_WAKE` | `asleep_for = now − heartbeat` |
| L | N, same event at L, L<N | `ROLLED_BACK` | lost = L+1..N, one `restores` record |
| L | N, same event at N, L>N | `RESYNC` | pushes N+1..L up (write-once) |
| L | N, ids differ at min(L,N) | `ROLLED_BACK`, `diverged=True` | lost = store tail after the fork; local-only events re-recorded under new seqs with `data.origin_seq`/`origin_id` |
| any | store error | `DEGRADED` | journal keeps writing locally; `retry()`/next reconcile recovers |

## Rollback handling, in order (crash-safe at every step)

1. **local:** a `rollback_detected` event (seq = max(local, store)+1) carrying
   `{restore_id, lost_from, lost_to, lost_count, lost_kinds, diverged}` —
   this line is the durable memo of the deterministic `restore_id`.
2. **store:** the same event, `HSETNX`, then the seq key advanced
   monotonically (never backwards).
3. **store:** one `restores` record — appended only after scanning the list
   confirms it is not there yet, so a torn `RPUSH`/`SADD` pipeline can never
   duplicate it; `new_detection=True` only on that first completion.
4. divergent local events are re-recorded under fresh seqs (nothing
   dropped). A copy left local by a crash is *ensured* into the store
   (HSETNX + id compare), never assumed to be there.
5. boot + heartbeat updated; every local event the store is missing —
   a hole at **any** seq, not just above the store's max — is pushed
   (write-once), then events are pruned to `event_cap`.

Any interrupted reconcile resumes from the `rollback_detected` event and
reproduces the same `restore_id`, so a rollback is reported **exactly once**
no matter where it crashed. A rollback that newer store history has already
superseded (the store moved past its marker — including a marker pruned by
`event_cap`) is never resumed: that is how a *second* rollback of the same
body gets detected instead of swallowing the old one forever.

## Guarantees

1. **Monotonic seqs, never reused** — after a rollback is handled, the next
   local seq is above every seq the store has ever held.
2. **Local first, then store** — an event is fsynced to disk before any
   store write; a crash in between reads as `RESYNC`, never a false alarm.
3. **Write once externally** — a seq in the store's `events` hash is never
   overwritten or deleted (only `event_cap` pruning removes, oldest-first).
   A colliding different id at a seq is divergence, never an overwrite. A
   **partial** wipe (events hash flushed, `seq` key left behind) is caught
   by the empty hash alone: `record()` refuses to write into it and
   degrades, so the next reconcile resyncs the whole history instead of
   stranding it below a lone event.
4. **Reconcile is idempotent** — repeated reconciles, restarts, or crashes
   mid-handling yield exactly one `restores` record per rollback
   (deterministic `restore_id` + `restore_ids` set + list-scan dedupe).
   Fork originals are skipped only once an `origin_id` copy **actually
   exists** locally — a crash after the local `rollback_detected` but
   before the copies were written (plus a store wipe) never drops them:
   the recovery resync pushes them as-is.
5. **Divergence detected by event id** at the shared head, both directions
   (local behind or ahead of the store); forked local events are preserved
   via re-recorded copies.
6. **Torn writes tolerated** — a corrupt last journal line, or a `seq` file
   disagreeing with the journal, never crashes: the last valid event wins.
   A `synced` watermark left **ahead** of the torn journal (it counted
   events the journal no longer holds) is clamped to the last valid seq and
   persisted before the next append, so a crash in between cannot re-open
   the hole for the event just written.
7. **Degraded mode** — store failures never raise to callers; the journal
   keeps recording (locally only); `retry()`/next reconcile resyncs
   everything missed. `degraded` stays `True` until a *successful*
   `reconcile()`/`retry()`: reads (`lessons`, `recent`, `restores`) and
   write-behinds (`heartbeat`, `add_lesson`) never clear it, so a caller
   that retries "while degraded" keeps retrying until the timelines are
   really re-confirmed. A **legacy** directory (from before the watermark
   existed) freezes its "everything so far was confirmed" assumption at
   the first append, so events recorded after that are never mistaken for
   pruned common history.
8. **Monotonic store seq key** — the `seq` key only ever moves forward
   (a colliding `HSETNX` never touches it), self-heals when a torn write
   leaves it missing or behind, and always equals the highest stored seq
   after a successful reconcile.

## Local testing

```bash
python -m pytest spritesoul/tests -q     # offline, fast, no network
```

`FakeRedis` is the in-memory store: `FakeRedis(path=...)` persists across
processes, and `fail_after=`/`fail_when=` break the store between any two
commands so tests can crash it at every step of `record()` and of rollback
handling, then assert recovery. `UpstashRedis` request/response format and
error mapping are tested with `httpx.MockTransport`.

## What's next

`once()` (M3): a `HSETNX`-based action ledger under `soul:<name>:once:*`
that makes real-world side effects (emails, payments) idempotent across
restores. The key namespace is already reserved.
