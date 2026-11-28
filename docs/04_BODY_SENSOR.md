# 04 : Body sensor

`gus/body.py` turns machine numbers into feelings. No AI here. Just reads and if statements.

## Body map

```
                 .-"""-.
                /  o o  \  <── TEMPER  = CPU load      (/proc/stat deltas)
                |   ^   |
                |  \_/  |
                 \_____/
              ___/|   |\___
             |   |  ♥  |   | <── HEARTBEAT = memory   (/proc/meminfo)
             |   |     |   |
             |   (     )   | <── STOMACH = disk       (statvfs + pantry dir)
             |    `---'    |
              \___________/
                 |     |      <── AWAKE / ASLEEP = clock gaps + soul heartbeat
                _|     |_
```

## Signals

| Signal | Source | Notes |
|---|---|---|
| `cpu_pct` | `/proc/stat`, delta between ticks | Average over last 3 ticks to avoid flicker |
| `mem_pct` | `/proc/meminfo` (MemTotal, MemAvailable) | |
| `disk_pct` | `os.statvfs("/home/sprite")` | Real disk usage |
| `pantry_pct` | bytes in `/home/sprite/.gus/pantry/` / `GUS_STOMACH_BYTES` | Demo knob, see below |
| `stomach_pct` | `max(disk_pct, pantry_pct)` | What the room shows |
| `uptime_s` | `/proc/uptime` | |
| `tick_gap_s` | wall clock now minus last tick | > 30s means we were paused (warm wake) |

### Why the pantry exists

The Sprite disk may be large, so filling it to 80% for a demo could take forever. `GUS_STOMACH_BYTES` (default 2 GB) defines a "stomach size." `scripts/feed_gus.sh` drops files into the pantry dir. Real disk usage still counts (max of the two), so the metaphor stays honest: if the real disk fills, he is really stuffed.

## Moods (priority order, first match wins)

```
 priority  mood         condition                         lasts
 ────────  ────         ─────────                         ─────
 1         SHOOK        rollback detected this boot       until user replies twice
                                                          or 5 min
 2         GROGGY       woke up (cold or warm) < 45s ago  45s
 3         HEATED       cpu_pct >= 85 for 3 ticks         until < 60 for 3 ticks
 4         STUFFED      stomach_pct >= 80                 until < 70
 5         DROWSY       no chat for GUS_DROWSY_AFTER      until any chat
                        (default 4 min)
 6         CONTENT      otherwise
```

Hysteresis (enter at 85, leave at 60) keeps the 3D room from flickering.

## Sleep handling

```
 no chat for 4 min ──► mood DROWSY
                       ├─ once("notify:nap:<date>:<n>") Pushover:
                       │    "Going to rest my eyes. Don't touch the pie."
                       ├─ 3D: walks to couch, Zzz
                       └─ frontend STOPS polling (see 07_STATE_API.md)
                                   │
                        no HTTP traffic, no sessions
                                   ▼
                        Sprite actually pauses (real scale to zero)
                                   │
                        next request wakes it
                                   ▼
            warm wake: tick_gap_s > 30  ──► GROGGY, soul.record("woke", {slept_s})
            cold wake: reconcile() COLD_WAKE ──► GROGGY, same record
                                   │
                        Pushover: "I'm up. How long was I out? (14 min)"
```

The background sensor loop does **not** keep the Sprite awake (services do not prevent pausing), so a 2s loop is fine. The **browser polling** does keep it awake, which is why the frontend stops polling when Gus is drowsy.

## State object produced

```json
{
  "mood": "STUFFED",
  "vitals": {"stomach": 0.86, "temper": 0.12, "heartbeat": 0.41},
  "raw": {"cpu_pct": 12.0, "mem_pct": 41.0, "disk_pct": 9.1, "pantry_pct": 86.0},
  "awake_since": "2026-11-28T18:02:10Z",
  "last_wake": {"kind": "warm", "slept_s": 840}
}
```

`vitals` values are 0..1 for the 3D room. Keep the raw numbers for the debug panel.

## Demo scripts

```bash
# scripts/feed_gus.sh  : fill the stomach
mkdir -p ~/.gus/pantry
for dish in turkey stuffing yams pie gravy; do
  fallocate -l 400M ~/.gus/pantry/$dish.bin
  sleep 2
done

# scripts/burp.sh  : relieve the stomach (or let Gus ask to clear it)
rm -f ~/.gus/pantry/*.bin

# scripts/argue.sh  : spike CPU for 40s on all cores
for i in $(seq $(nproc)); do timeout 40 sh -c 'while :; do :; done' & done; wait
```

Gus can also clear his own pantry via a tool when the user agrees ("Can I loosen my belt?"), see `05_GUS_BRAIN.md`.
