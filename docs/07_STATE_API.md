# 07 : State API (backend to 3D room contract)

One FastAPI app on port 8080 serves `web/` at `/` and the API at `/api/*`.

```
 browser (3D room)                         Gus service
 ─────────────────                         ───────────
  every 1.5s while ACTIVE ── GET /api/state ──►  body + soul + plan snapshot
  on send ───────────────── POST /api/chat ──►  brain -> tools -> reply
  on load ──────────────── GET /api/events?since=0 ► recent soul events
```

## GET /api/state

```json
{
  "mood": "SHOOK",
  "vitals": {"stomach": 0.31, "temper": 0.08, "heartbeat": 0.40},
  "activity": "at_table",
  "speech": "Somebody rewound my evening. I remember.",
  "seq": 45,
  "rollback": {
    "detected": true,
    "detected_at": "2026-11-28T18:31:02Z",
    "lost": [
      {"seq": 42, "kind": "wrote_note", "label": "Ode to Gravy"},
      {"seq": 43, "kind": "action_done", "label": "Invites sent (4)"},
      {"seq": 44, "kind": "chat", "label": "You asked about pie"}
    ]
  },
  "last_wake": {"kind": "cold", "slept_s": 840},
  "plan": {"guests": [{"name": "Aunt Lisa", "dish": "stuffing", "invited": true}]},
  "lessons": ["Installing fancy_gravy got me rolled back."],
  "degraded": false,
  "family": []
}
```

`activity` values the 3D room understands:

| activity | when |
|---|---|
| `at_table` | default |
| `on_couch` | mood DROWSY |
| `waking` | mood GROGGY |
| `sending_invites` | send_invites tool ran in last 5s |
| `writing` | write_note / thankful_note ran in last 5s |
| `loosening_belt` | loosen_belt ran in last 5s |

## POST /api/chat

Request `{"message": "send the invites"}`
Response `{"reply": "...", "tool_results": [...], "state": { ...same as above... }}`

## GET /api/events?since=<seq>

Recent soul events for the notebook panel. Each: `{seq, ts, kind, label}`.

## Optional demo endpoints

Guarded by header `X-Demo-Token: $DEMO_TOKEN`. Only for recording convenience. The real demo should use the terminal so judges see it is a real machine.

```
POST /api/demo/feed      runs feed_gus.sh
POST /api/demo/argue     runs argue.sh
POST /api/demo/burp      clears pantry
```

Never expose a restore endpoint. Restores happen with the `sprite` CLI from your laptop.

## Polling rules (affects real sleep)

HTTP requests keep a Sprite awake. So:

```
 tab hidden (visibilitychange)        ─► stop polling
 mood == DROWSY                       ─► stop polling, show "Zzz, click to wake"
 no user input for 3 min              ─► slow to every 15s, then stop at 5 min
 user clicks / types                  ─► resume 1.5s polling (this request wakes
                                          the Sprite if it was asleep)
```

## Errors

If `/api/state` fails or takes > 4s (Sprite waking from cold), show the room dimmed with "Gus is getting up..." and retry with backoff. A cold wake is part of the show.
