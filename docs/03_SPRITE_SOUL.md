# 03 : spritesoul (the library)

> Roll back the machine, not the memory.

`spritesoul` is a small Python library any agent on a Sprite can use. It is the actual invention. Gus is the demo. Keep it free of Gus code.

## The three jobs

```
 ┌──────────────────────────────────────────────────────────────┐
 │ 1. JOURNAL     every meaningful event gets a seq number,     │
 │                written to disk AND to Redis                  │
 │                                                              │
 │ 2. RECONCILE   on every fresh start, compare disk vs Redis   │
 │                => know if we were rolled back, and what we   │
 │                   lost                                       │
 │                                                              │
 │ 3. ONCE        a ledger in Redis that makes real world       │
 │                actions idempotent across rollbacks           │
 └──────────────────────────────────────────────────────────────┘
        + LESSONS: short text facts in Redis that survive
                   everything and get fed to the LLM
```

## Public API (target)

```python
from spritesoul import Soul

soul = Soul(name="gus")                # namespace in Redis: soul:gus:*
result = soul.reconcile()              # call once at startup
# result.kind in {"NEWBORN","COLD_WAKE","ROLLED_BACK","REINCARNATED","RESYNC","DEGRADED"}
# result.lost_events -> list[Event]    (only for ROLLED_BACK / REINCARNATED)
# result.asleep_for  -> seconds         (COLD_WAKE)

soul.record("wrote_note", {"title": "Ode to Gravy", "path": "notes/gravy.md"})

with soul.once("invite:aunt_lisa:2026") as act:
    if act.should_run:                 # False if already done (even pre rollback)
        send_email(...)
        act.done(result={"message_id": "..."})
    else:
        print("already did this on", act.previous["done_at"])

soul.add_lesson("Installing 'fancy_gravy' got me rolled back. Do not install it.")
soul.lessons(limit=10)                 # -> list[str], newest first
soul.recent(limit=20)                  # -> recent events from Redis
soul.heartbeat()                       # called by the agent's loop every ~10s
```

## Event shape

```json
{
  "seq": 42,
  "ts": "2026-11-28T18:20:11Z",
  "boot_id": "b_7f3a",
  "kind": "wrote_note",
  "data": {"title": "Ode to Gravy", "path": "notes/gravy.md"}
}
```

## Storage layout

```
 LOCAL DISK (rolls back)                 REDIS (never rolls back)
 /home/sprite/.<name>/                   soul:<name>:seq          INT   last seq
 ├── journal.jsonl   one event/line      soul:<name>:events       LIST  event JSON
 └── seq             last local seq      soul:<name>:heartbeat    STR   iso ts
                                         soul:<name>:boot         STR   last boot_id
                                         soul:<name>:lessons      LIST  strings
                                         soul:<name>:once:<key>   HASH  status,
                                                                        started_at,
                                                                        done_at,
                                                                        result
                                         soul:<name>:restores     LIST  restore records
```

Use Upstash REST through the Sprites gateway (see `06_CONNECTORS.md`). Cap `events` with `LTRIM` to the last 500.

## Write ordering (important)

**Local first, then Redis.**

```
 record(kind, data):
     seq = local_seq + 1
     append to journal.jsonl, fsync, write seq file      (1) LOCAL
     RPUSH soul events + SET soul seq = seq               (2) REDIS

 crash between (1) and (2)  => local seq > soul seq  => RESYNC (harmless,
                                                        push missing up)
 if we did it the other way => local seq < soul seq  => FALSE rollback alarm
```

## Reconcile algorithm

```
 local = read local seq (None if no journal dir)
 soul  = GET soul seq   (None if key missing)

 ┌────────────────────┬────────────────────┬───────────────────────────────┐
 │ local              │ soul               │ result                        │
 ├────────────────────┼────────────────────┼───────────────────────────────┤
 │ None               │ None               │ NEWBORN                       │
 │ None               │ N                  │ REINCARNATED  (body wiped,    │
 │                    │                    │   lost = all events)          │
 │ L                  │ N,  L < N          │ ROLLED_BACK  lost = seq L+1..N│
 │ L                  │ N,  L == N         │ COLD_WAKE  asleep_for =       │
 │                    │                    │   now - heartbeat             │
 │ L                  │ N,  L > N          │ RESYNC  push local L..N up    │
 │ any                │ Redis error        │ DEGRADED                      │
 └────────────────────┴────────────────────┴───────────────────────────────┘

 ROLLED_BACK extra step: verify the local journal's event at seq L matches
 the soul's event at seq L (same ts + kind). If not, the timelines forked:
 treat as ROLLED_BACK from the last matching seq.
```

On ROLLED_BACK, append a record to `soul:<name>:restores` with `{detected_at, from_seq, to_seq, lost_kinds}` and then **advance the local seq to match soul** (write a `rollback_detected` event locally that carries the gap), so the next boot does not re-detect the same rollback.

```
 before reconcile:  local ... 40 41            soul ... 40 41 42 43 44
 detect:            lost = [42, 43, 44]
 write local:       local ... 40 41 [45: rollback_detected {lost:42..44}]
 write soul:        soul  ... 40 41 42 43 44 45
 next boot:         local 45 == soul 45 => COLD_WAKE or normal. Good.
```

## once(): the idempotent action guard

```
 once("invite:aunt_lisa:2026")
     │
     ├─ HSETNX soul:gus:once:<key> status "started" ──► got it?
     │        │ yes                                      │ no
     │        ▼                                          ▼
     │   should_run = True                         read hash
     │   run the side effect                        status "done"    => should_run False
     │   act.done(result) => status "done"          status "started" => should_run False,
     │   act.fail(err)    => status "failed"                           needs_human True
     │                                                               (we may have crashed
     │                                                                mid send; never guess)
     │                                              status "failed"  => should_run True
     │                                                                 (retry allowed)
```

Rules:

* Keys are **deterministic from intent**, not from time: `invite:<guest_id>:<year>`, `notify:rollback:<to_seq>`, `email:reminder:<guest_id>:<date>`.
* If Redis is down, `should_run` is **False** (fail closed) and `degraded` is True.
* Also `soul.record("action_done", {"key": ...})` after success so the action shows in the journal and in lost event lists.

## Lessons

* After ROLLED_BACK, the agent passes the lost events to its LLM with: "These events happened right before you were restored. Write one short lesson (max 20 words) about what to avoid or remember." Store with `add_lesson`.
* Lessons are injected into every prompt (see `05_GUS_BRAIN.md`).
* Cap at 50, newest first.

## Library README (for judges and other builders)

The library ships its own short README:

```
spritesoul: roll back the machine, not the memory

Sprite checkpoints snapshot the filesystem. Great for undo, but your agent
gets amnesia: it repeats the mistake that got it restored, and it can redo
real world actions (emails, payments) because the record was rolled back too.

spritesoul keeps a seq numbered journal on disk and in Redis (via the Sprites
gateway, no keys on the Sprite). On boot it tells you if you were restored and
exactly what was lost. once() makes side effects idempotent across restores.

  soul = Soul("my-agent"); r = soul.reconcile()
  with soul.once("email:welcome:alice") as a:
      if a.should_run: send(); a.done()
```

## Tests to write (fast, no network)

* Fake Redis (dict) + temp dir. Simulate a rollback by copying the journal dir before events and restoring it after. Assert ROLLED_BACK and the lost list.
* once() twice => second should_run False. once() after simulated rollback => still False.
* Crash between local and soul write => RESYNC, no alarm.
* Redis down => DEGRADED, once() fails closed.
