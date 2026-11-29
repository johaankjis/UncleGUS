# Demo recording runbook (2–3 minute screen recording)

Goal: show the full story — plan a guest, checkpoint, act, restore, rollback detection, refusal to resend.

## Setup (before recording)

* Private proxy so the browser never exposes the public URL in the video: `sprite proxy -s <sprite-name> 8080:8080`, then browse `http://localhost:8080`. Browser full screen, one hard reload after the page first loads.
* Terminal on one side, browser on the other (50/50 split).
* The service runs the **demo soul** (`SOUL_NAME=gus_demo_<stamp>`, `GUS_HOME=/home/sprite/.gus-demo`), deployed per `docs/REPRODUCE.md` §4 (gate A1).

## Shot list

| # | Time | Terminal | Browser: what to say / point at |
|---|---|---|---|
| 0 | 0:00–0:20 | — | Pan the room: Gus sits by the table; vitals and mood are live. One line: "This is Uncle Gus, a Thanksgiving agent on a Fly Sprite." |
| 1 | 0:20 | — | Chat: "Please add Marigold Pemberton, marigold@example.com, and she's bringing cranberry sauce." → point at the planning book: the guest + dish appear. |
| 2 | 0:40 | `sprite checkpoint create -s <sprite-name> --comment "m5 demo"` | "This snapshots the whole Sprite disk — his memory body." Show the checkpoint id. |
| 3 | 0:55 | — | Chat: "Remember this: Marigold is allergic to walnuts, no walnut pie." → the notebook (memory book) gains the event. |
| 4 | 1:10 | — | Chat: "Please send the invitations now." → point at the planning book: **"Mock mail — nothing really sent"** badge and the sent chip. "Every invite goes through an idempotent ledger that lives outside the machine." |
| 5 | 1:30 | `sprite restore -s <sprite-name> <checkpoint-id>` | — |
| 6 | 1:40 | — | The page auto-refreshes: **VHS rewind animation**, Gus SHOOK. Point at the notebook: the walnut memory is gone from the disk journal but the rollback panel lists what was erased. |
| 7 | 1:55 | — | Chat: "Something got erased. What did I tell you about Marigold?" → he recalls the walnut allergy from **external** memory. |
| 8 | 2:10 | — | Chat: "Send the invitations again." → tool result `already_done`; the planning book shows the already-sent chips, the outbox still holds exactly one entry. "He remembers sending them, so he refuses to send twice." |
| 9 | 2:30 | `sprite exec -s <sprite-name> --no-stdin -- sprite-env services restart gus` | After restart: `boot == COLD_WAKE`, no rollback detected — normal wake vs rollback wake. |

## Voice-over line for honesty

"Everything here is real infrastructure: the Sprite, the checkpoint and restore, Upstash, and Ollama Cloud. The one mock is email delivery — the invites go to a mock outbox, not to real people."

## Reset (gate A3)

After the take: redeploy the same SHA with `SOUL_NAME=gus_m3a_202611290452` and no `GUS_HOME` (see `docs/REPRODUCE.md` §4), and confirm the validated journal is unchanged (`demo_m5.py` asserts the sha256 before/after).
