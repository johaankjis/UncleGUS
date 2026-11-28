# 09 : The family (STRETCH, only after 1 to 5 in the roadmap are done)

Purpose: prove `spritesoul` is a reusable system, not a Gus trick. Each relative is a separate agent on its **own Sprite**, using the same library.

```
        ┌───────── Upstash Redis ──────────┐
        │ soul:gus:*  soul:grandma:*        │
        │ soul:cousin:*  family:*:state     │
        └──▲──────────────▲──────────────▲──┘
           │              │              │      (all via gateway)
   ┌───────┴─────┐ ┌──────┴──────┐ ┌─────┴───────┐
   │ Sprite      │ │ Sprite      │ │ Sprite      │
   │ uncle-gus   │ │ uncle-gma   │ │ uncle-cousin│
   │ (hosts 3D   │ │ recipes →   │ │ day of      │
   │  room, reads│ │ grocery list│ │ reminders   │
   │  family     │ │ (Exa)       │ │ (Pushover)  │
   │  state)     │ │             │ │             │
   └─────────────┘ └─────────────┘ └─────────────┘
```

Name all Sprites with the prefix `uncle-` so one connector grant by prefix covers them all.

## Roles (max two extra)

| Relative | One job | Connector | once() keys |
|---|---|---|---|
| Grandma (Sprite `uncle-gma`) | finds recipes for assigned dishes, writes grocery list | Exa | `grocery:<date>` |
| Cousin Ray | sends day of reminders | Pushover | `remind:<guest>:<date>` |

## Same codebase

Run the same app with `ROLE=grandma` etc. Role picks persona text, tool set, and disables the 3D frontend. Each relative publishes its state every 10s to `family:<role>:state` in Redis. Gus's `/api/state` includes them under `family`, and the 3D room seats them at the table.

## The demo beat it enables

```
 1. Grandma builds the grocery list (once: grocery:2026-11-28 done)
 2. restore Grandma's Sprite only:  sprite restore -s uncle-gma <v>
 3. Grandma (in the room) does her own rewind, then:
    "I already made that list, dear. It's in my head, not my hard drive."
 4. Gus, unaffected, at the table: "Welcome to the club."
```

Shows: separate machines, separate rollbacks, same library, consistent behavior. That is the Grand Prize argument.

## Cut rule

If it is Sunday afternoon and Gus alone is not polished, skip this file entirely.
