# M3B: Intelligent Gus and persistent actions (FROZEN contract)

Base: `m4b/integration` @ `002b3d0`, which is live on `uncle-gus-m3a` with soul `gus_m3a_202611290452`.
The contract commit is the commit that adds this file. Every rule in `AGENTS.md` still applies:

* Every real-world side effect goes through `spritesoul.once()`.
* Write to the local journal first, and to the soul second.
* External APIs are reached only through gateway URLs taken from env vars.
* spritesoul stays free of Gus code.

## Priorities

1. **Permanent rollback history.** Stored restore records are shown forever, and recovered events are marked permanently.
   History stays separate from the *new-rollback* notification. A normal restart never replays the rewind.
2. **Thanksgiving planning.** Add guests, assign dishes and view the plan. The plan is persisted in SpriteSoul (external),
   and the planning book shows real data.
3. **Duplicate-action prevention.** A durable action ledger in external Redis means invitations are never sent twice,
   even after a checkpoint restore. Email is mocked by default; real delivery needs explicit authorization.
4. **Ready for Ollama tool calling.** Tools are defined once, and the brain can run a tool-call loop when it is in LLM mode.

## A. spritesoul (generic library, no Gus words)

### A1. `Soul.once(key, meta=None) -> Action`: the idempotent action guard (new module `spritesoul/actions.py`)

* `key` must match `[A-Za-z0-9_.:-]{1,128}`, otherwise `ValueError`. It must also be a valid path segment on the connector wire.
  Keys are deterministic from intent, for example `invite:aunt-lisa:2026`.
* Storage is the store hash `soul:<name>:actions`, keyed by field `<key>`, with a JSON record:
  `{"key", "status": "started"|"done"|"failed", "attempt": n, "started_at", "done_at"?, "failed_at"?, "error"?, "result"?, "meta"?, "boot_id"}`.
* Claim: `HSETNX actions <key> <started record>`. Use the store's HSETNX, which is native on the JSON wire and
  emulated through the content-hash claim on the connector wire. Never use a plain read-then-write.

| Stored state | `should_run` | `status` | `needs_human` |
|---|---|---|---|
| none, and we win the HSETNX | True | `new` | False |
| `done` | False | `done` | False (`record` holds `done_at` and `result`) |
| `started` (someone crashed mid-action) | False | `started` | **True**: never guess |
| `failed` | True **only if** we win `HSETNX actions <key>.a<attempt+1> …`; then HSET the main field to `started` with the attempt incremented | `retry` | False |
| store unavailable or soul degraded | **False** (fail closed) | `unavailable` | False |

* `Action.done(result: dict|None)`:
  1. HSET the record to `done` (plus `done_at` and `result`).
  2. Then `soul.record("action_done", {"key", "result"})`. The journal event shows the action and appears in lost-event lists.
  3. Return a bool and never raise.
* `Action.fail(error: str)`: HSET the record to `failed` (`error`, `failed_at`), then `record("action_failed", {"key", "error"})`.
* Context manager: `with soul.once(k) as a:`. Leaving with an exception while `should_run` is True and the action is not yet done or failed calls `fail(repr(exc))`, and the exception propagates.
* `Soul.actions() -> list[dict]` returns all ledger records sorted by `started_at`. It returns `[]` when unavailable and does not degrade on success.
* The ledger lives only in the store: a checkpoint restore of the disk cannot erase it.

### A2. `Soul.get_doc(name) -> dict | None` and `Soul.put_doc(name, value: dict) -> bool`

* Small JSON documents in the store hash `soul:<name>:docs`. The name must be a valid path segment.
* `put_doc` stores compact JSON with sorted keys (byte-stable) and returns False if unavailable, degrading the soul.
* `get_doc` returns None if missing or unavailable.

### A3. Tests

Use FakeRedis and the path-wire emulator, parametrized like the existing tests. Cover:
* `once()` twice: the second call has `should_run` False.
* `once()` after a simulated rollback (journal dir copied back) is still False.
* Crash between claim and `done`: the record stays `started` and `needs_human` is True.
* `failed` then retry: exactly one of two concurrent retriers wins.
* Store down: fails closed.
* Invalid key: `ValueError`.
* `get_doc`/`put_doc` round-trip with unicode, quotes and slashes in values.
* `actions()` listing.

## B. Gus backend

### B1. Permanent rollback history

* `Memory.restore_history()` turns `soul.restores()` into
  `[{"restore_id","detected_at","from_seq","to_seq","lost_count","lost_kinds","diverged"}]`, oldest first.
  `lost_count` is `to_seq - from_seq + 1` when it isn't present.
* `/api/state` gains **`rollback_history`** (that list, cached and refreshed on reconcile and every heartbeat).
  The existing `rollback` object keeps meaning "a NEW rollback detected by this process". It is unchanged, so the
  room's rewind trigger (`rollback.detected`, `active`, `detected_at`, `restore_id`) never fires from history.
* `/api/history` entries gain **`recovered: bool`** and **`restore_id: str | null`**.
  `recovered` is True when the event's seq is inside any stored restore's `[from_seq, to_seq]`.
  `lost` keeps its current meaning (erased by the rollback detected in this process).
* The lessons prompt block is unchanged. When there is history, the brain's memory context also gets the
  restore count and the latest `detected_at`.

### B2. Planning: plan in SpriteSoul (`gus/plan.py`)

* The plan document is `get_doc("plan")`:
  `{"guests": [{"id","name","email","dish","added_at"}], "updated_at"}`.
  * `id` is a slug of the name (`[a-z0-9-]`, max 40 characters), made unique with `-2`, `-3` and so on.
  * `name` is 1–60 characters after trimming.
  * `email` is optional; validate the format and keep it lowercase.
  * `dish` is optional, 0–60 characters.
  * The guest cap is 30.
* Write order for every change:
  1. `soul.record("plan_guest_added" | "plan_dish_assigned" | "plan_guest_removed", {...})`. This writes the local journal first.
  2. Then `put_doc("plan", …)`.
* All changes are serialized under the memory lock. If memory is degraded, the change is refused with 503.
* The plan survives a disk rollback because the document is external.
* REST (JSON):
  * `GET  /api/plan` returns the plan view below.
  * `POST /api/plan/guests` with `{name, email?, dish?}` returns 201 and the plan view. Validation errors are 422 (Pydantic style), and a full guest list is 409.
  * `POST /api/plan/dishes` with `{guest_id, dish}` returns the plan view, or 404 for an unknown guest.
  * `DELETE /api/plan/guests/{guest_id}` returns the plan view, or 404. The action ledger is never deleted.
* The plan view is also `/api/state.plan`, which replaces the hard-coded `{"guests": []}`:
  `{"guests": [{"id","name","email","dish","invite": {"status","at"} | null}], "updated_at", "delivery": "mock"|"resend", "event_year"}`.
  * `invite` comes from the ledger record `invite:<id>:<year>`, with status `done`, `started`, `failed` or null.
  * Mask the email in `/api/state` and `/api/plan` (`l***@example.com`). Full addresses never leave the server.

### B3. Invitations through the ledger (`gus/invites.py`, `gus/mailer.py`)

* `POST /api/invites/send` with `{}` returns `{"delivery": "mock"|"resend", "results": [...]}`, with one result per guest:
  `{"guest_id","name","status": "sent"|"already_done"|"needs_human"|"failed"|"skipped"|"unavailable","at"?,"detail"?}`.
  * `skipped` means the guest has no email.
  * `already_done` carries the original `done_at`.
* Each guest goes through `with soul.once(f"invite:{guest_id}:{event_year}", meta={"guest_id","name"})`:
  * If the action should run, send via the mailer, then call `a.done({"delivery","message_id"})`, or `a.fail(err)` on an exception.
* `event_year` comes from `GUS_EVENT_YEAR` and defaults to 2026.
* **Mailer:**
  * The default is `MockMailer`, which never touches the network. It appends
    `{to_masked, subject, at, message_id}` to `get_doc("outbox")` (cap 100) and returns `message_id = "mock-<uuid>"`.
  * `ResendMailer` is used **only** when all of these are set:
    * `GUS_EMAIL_MODE=resend`
    * `GUS_EMAIL_AUTHORIZED=yes-send-real-email`
    * `RESEND_GATEWAY` (a gateway URL)
    * `GUS_FROM_EMAIL`
    * `GUS_EMAIL_ALLOWLIST`, a comma-free list separated by `;`, of addresses or `@domain` entries. Any recipient not on it gets `failed: "not on allowlist"`.
  * If any one is missing, mock is used and `/api/state.plan.delivery` says `mock`.
  * Real mode `POST {RESEND_GATEWAY}/emails` with `{from, to:[…], subject, html}`.
  * No API keys on the Sprite.
* A rollback must never cause a resend. The test sequence:
  1. Add a guest and send. The result is `sent`.
  2. Simulate a restore of the local journal dir.
  3. Run reconcile and send again. The result is `already_done`, and the mock outbox has exactly 1 entry.

### B4. Tools for Ollama (`gus/tools.py`)

* One registry: `name`, `description`, a JSON-schema `parameters`, and an async `handler(gus, **args) -> dict`. The tools are:
  * `add_guest(name, email?, dish?)`
  * `assign_dish(guest_id|name, dish)`
  * `remove_guest(guest_id|name)`
  * `show_plan()`
  * `send_invites()`
* `tools_schema()` returns the Ollama/OpenAI `tools` list (`{"type":"function","function":{name,description,parameters}}`).
* `Brain.reply()` has a tool loop when `mode == "llm"` and tools are enabled (`GUS_TOOLS`, default `auto`, which means on in LLM mode):
  1. Send `tools`.
  2. If the reply has `message.tool_calls`, run each one (at most 3 per turn and 2 rounds), append `{"role":"tool","content": json}` messages and call again.
  3. Return the final text.
  * Tool results go into the chat response's existing `tool_results` field.
  * Any failure falls back exactly as today.
* Replace `RULES` with tool-aware rules for LLM mode: never claim something was sent unless the tool says `sent`, and narrate `already_done` honestly.
  The canned mode keeps the no-tools rule.
* Tests use `httpx.MockTransport` for an Ollama reply with `tool_calls` → the tool runs → a second call → the final text, and an `already_done` path.

## C. Frontend (books only; the room and scene don't change unless needed)

* `web/api.js` gains the plan, invite and actions methods on **both** adapters:
  * HTTP: the endpoints above.
  * Mock: an in-memory plan, ledger and mock outbox. The mock's `triggerRollback()` keeps the plan and ledger, so a second "send" in mock returns `already_done`.
* `web/main.js` and `web/app/contract.js`:
  * Add `actions.plan = { addGuest({name,email,dish}), assignDish(guest_id, dish), removeGuest(guest_id), sendInvites() }`.
  * Each returns `{ok:true, plan|results}` or `{ok:false, error}`, then polls state.
  * Bump `CONTRACT_VERSION` to `m4b-2` and document it in the contract file.
* **Planning book** (`web/panels/book_planning.js`):
  * Guest list with dish and an invite status chip (sent at…, already sent, needs a human, failed).
  * Add-guest form with name, optional email and optional dish.
  * Assign-dish inline control and remove-guest control.
  * A "Send invitations" button that shows a confirmation, then the per-guest results.
  * A clear **"Mock mail — nothing really sent"** badge when `delivery == "mock"`.
  * An honest empty state. No fabricated data.
* **Memory book:** a permanent "Rollback history" section listing `rollback_history`:
  * each restore's detected time and erased range;
  * the kinds and counts of what was lost;
  * the restore id.
  The "new rollback" card stays driven by `rollback`.
* **Chat book:** `recovered` messages get a permanent "recovered after rewind" marker, kept separate from this session's `lost`.
* The room must not replay the rewind on load unless `rollback.detected` is true. Add a test that `rollback_history` alone never triggers it.

## D. Non-negotiables

* Preserve the live Sprite and its memory. **Do not deploy.** No network in tests. No real email anywhere.
* Every existing test keeps passing. Add tests for every item above.
* Do not change the existing `soul:<name>:events`, `restores`, `lessons` or `seq` formats. New keys only: `actions` and `docs`.
* The Python and JS behaviour of the existing `?mock=1` demo stays working.
