# M3B: Planning and persistent actions — how to use it

Implements `docs/M3B_CONTRACT.md`. The short version:

* The Thanksgiving **plan** (guests, dishes, emails) lives in SpriteSoul's
  document store (`soul:<name>:docs` → `plan`), so a checkpoint restore cannot
  erase it. Every change is journaled **locally first**, written to the soul
  **second**, all under the memory lock.
* Invitations go through **`spritesoul.once()`**: one durable ledger record per
  guest per year (`soul:<name>:actions` → `invite:<guest_id>:<year>`). A
  rollback can never cause a resend — the second attempt says `already_done`
  with the original timestamp and nothing goes out.
* **Rollback history is permanent**: `/api/state.rollback_history` lists every
  stored restore forever, `/api/history` marks recovered turns
  (`recovered`, `restore_id`), and the room's VHS rewind still triggers only on
  a NEW rollback (`rollback.detected`), never from history.

## The API

| Endpoint | Meaning |
|---|---|
| `GET /api/plan` | the plan view (emails masked, invite status per guest) |
| `POST /api/plan/guests` `{name, email?, dish?}` | 201 + plan view; 422 validation, 409 full table (30), 503 memory degraded |
| `POST /api/plan/dishes` `{guest_id, dish}` | plan view; 404 unknown guest |
| `DELETE /api/plan/guests/{guest_id}` | plan view; 404. The action ledger is never deleted |
| `POST /api/invites/send` `{}` | `{"delivery", "results"}` — one row per guest: `sent`, `already_done` (with the original `at`), `needs_human`, `failed`, `skipped` (no email), `unavailable` |
| `GET /api/actions` | the ledger, safe fields only |
| `GET /api/state` | gains `rollback_history` and the real `plan` view |
| `GET /api/history` | entries gain `recovered` + `restore_id` |

`/api/state.plan` and `/api/plan` mask every address (`l***@example.com`);
full addresses never leave the server.

In LLM mode (`OLLAMA_GATEWAY` set, `MOCK_CONNECTORS=0`), Gus's brain has tools
(`add_guest`, `assign_dish`, `remove_guest`, `show_plan`, `send_invites`) and
runs a native tool-call loop; tool results show up in the chat response's
`tool_results`. In canned mode nothing changes.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `GUS_EVENT_YEAR` | `2026` | the year in invite ledger keys (`invite:<id>:<year>`) |
| `GUS_TOOLS` | `auto` | `auto`/`on` = tools on in LLM mode; `off` disables the loop |
| `MOCK_CONNECTORS` | `0` | `1` = canned brain + local-file soul (offline dev) |

`scripts/sprite/deploy.sh` and `install_on_sprite.sh` pass `GUS_EVENT_YEAR`
and `GUS_TOOLS` through **only when set**.

## Email: mocked by default

**Nothing real is ever sent unless a human deliberately turns it on.** With no
further configuration the mailer is `MockMailer`: it appends
`{to_masked, subject, at, message_id}` to the soul document `outbox` (capped
at the last 100) and returns `mock-<uuid>` message ids. `/api/state.plan`
reports `delivery: "mock"` and the planning book shows the
**"Mock mail — nothing really sent"** badge.

Real delivery (`ResendMailer`, `delivery: "resend"`) requires **ALL five** of
these, set on the Sprite itself — never in code, never via the deploy script:

```bash
GUS_EMAIL_MODE=resend
GUS_EMAIL_AUTHORIZED=yes-send-real-email    # the explicit safety token
RESEND_GATEWAY=https://api.sprites.dev/v1/gateway/resend/<conn_id>
GUS_FROM_EMAIL="Uncle Gus <onboarding@resend.dev>"
GUS_EMAIL_ALLOWLIST=you@example.com;@yourdomain.test   # ';' separated
```

* Any one missing (or `GUS_EMAIL_AUTHORIZED` not exactly the token) silently
  falls back to mock — `Config.delivery` is the single switch.
* `GUS_EMAIL_ALLOWLIST` accepts exact addresses or `@domain` entries. A
  recipient not on the list fails with `not on allowlist` and **nothing is
  sent** for that guest.
- No API key ever lives on the Sprite: the Sprites gateway injects the Resend
  key (`POST {RESEND_GATEWAY}/emails`, no Authorization header).
* For the hackathon demo, **the manager has decided NOT to enable this**. The
  mock flow is the demo; these switches exist so a second agent (or a judge
  with their own Sprite) can safely try the real thing with their own
  addresses only.

## The demo sequence (works offline)

1. `MOCK_CONNECTORS=1 uvicorn gus.main:app --port 8080`, open the room.
2. Open the **planning book** (click the table): add guests, assign dishes.
3. **Send invitations** → confirm → every guest shows `sent`.
4. Checkpoint the machine (`cp -r $GUS_HOME /tmp/cp`), then restore it
   (`rm -rf $GUS_HOME && cp -r /tmp/cp $GUS_HOME`) and restart Gus: he wakes up
   SHOOK, the memory book lists the restore in **Rollback History**, the chat
   book marks the erased turns **recovered after rewind**.
5. Send invitations again → `already_done` with the original time, and the
   mock outbox still holds exactly one entry per guest. *"You can roll back
   the computer. You can't roll back Uncle Gus."*

The `?mock=1` offline demo runs the same flow in the browser: add a guest,
send (mock), press `R` to rewind, send again → `already_done`.
