# M5: final engineering validation and release preparation (FROZEN contract)

The baseline is `aeb184feed75f74296c8018e2b3e50ccc4b842ce` (M4E), which is deployed on `uncle-gus-m3a` with soul `gus_m3a_202611290452`. The UI is frozen: there are no UI changes, no backend behaviour changes, no unrelated refactors, and real email stays disabled (`MockMailer`; `MOCK_CONNECTORS` is not involved and no `GUS_EMAIL_*`/`RESEND_*` variables are set).

## 1. Isolation: a fresh demo soul next to the validated one

| | Validated soul (keep) | Demo soul (new) |
|---|---|---|
| `SOUL_NAME` | `gus_m3a_202611290452` | `gus_demo_<UTC yyyymmddHHMM>` |
| Local journal (`GUS_HOME`) | `/home/sprite/.gus` (untouched) | `/home/sprite/.gus-demo` (new, empty) |
| Upstash keys | `soul:gus_m3a_202611290452:*` (untouched) | `soul:gus_demo_…:*` (new namespace) |

* `scripts/sprite/deploy.sh` passes `GUS_HOME` through to `install_on_sprite.sh` when it is set; the default is unchanged.
* `GUS_RESET` is **never** used. The demo directory starts empty because it is new.
* A real checkpoint restore resets the **whole** Sprite disk. The validated journal in `/home/sprite/.gus` does not change between the checkpoint and the restore, so the restore leaves it as it was. `demo_m5.py` records its sha256 before the checkpoint and after the restore, and asserts that they are equal.
* **Switching back** to the validated soul means redeploying the same SHA with `SOUL_NAME=gus_m3a_202611290452` and no `GUS_HOME`.
* **Approval gates** (the manager stops for the user at each one):
  * **A1** switch the live service to the demo soul (deploy with the demo `SOUL_NAME` and `GUS_HOME`);
  * **A2** run `demo_m5.py --yes-real-restore` (one real checkpoint and one real restore);
  * **A3** switch back to the validated soul.

## 2. `scripts/sprite/demo_m5.py` (new; standard library only; modelled on `validate_m3a.py`)

```
scripts/sprite/demo_m5.py --sprite uncle-gus-m3a --soul gus_demo_<stamp> --gus-home /home/sprite/.gus-demo \
    --gateway <upstash gateway URL> [--keep-home /home/sprite/.gus] [--evidence docs/evidence/m5-<stamp>.md] \
    [--yes-real-restore] [--sprite-bin sprite] [--allow-rest-fallback]
```

* Without `--yes-real-restore` it prints the plan and runs only the read-only checks (wake, state, inspector). It sends no chat, creates no checkpoint and runs no restore.
* Every chat goes through `POST /api/chat` on `127.0.0.1:8080` inside the Sprite (`sprite exec`). The script records each reply's `reply`, `source` (llm/canned), `tool_results` and latency, verbatim.
* Assertions are made on **state** (plan, ledger, outbox, journal, external memory), never on the wording of a model reply. Checks on wording (for example, the recalled fact in step 9) are reported as `PASS` or `WARN`, never as `FAIL`.
* If the LLM does not call the expected tool after two rephrased attempts, the step **FAILS**. There is one exception: with `--allow-rest-fallback`, the script uses the REST endpoint and labels the step `REST FALLBACK (not the LLM)` in the evidence. The local rehearsal uses this, because its brain is canned.
* Redaction: gateway URLs, the `*.sprites.app` URL suffix and the org name never appear in the evidence (they are replaced with `<gateway>`, `<redacted>` and `<org>`).

| Step | Action | Assertion (proof) |
|---|---|---|
| D1 | Gus wakes on the real Sprite | deployed SHA, `uname`, `sprite info` has a `*.sprites.app` URL, the `gus` service is listed, `/api/state.memory.backend == "upstash"`, `soul == --soul` |
| D2 | NL: add the fictional guest *Marigold Pemberton* (`marigold@example.com`) who brings *cranberry sauce* | an `add_guest` (+`assign_dish`) tool call; the plan holds the guest with that dish |
| D3 | `sprite checkpoint create --comment "m5 demo"` | the checkpoint ID is parsed and listed; local + external snapshot taken (`soul_inspect.py`) |
| D4 | NL: "Remember this: Marigold is allergic to walnuts, no walnut pie." | the event is in the local journal and in external memory |
| D5 | NL: "Please send the invitations now." | a `send_invites` tool call; result `sent` with `delivery: "mock"` |
| D6 | Verify the external ledger | `GET /api/actions` + inspector: `invite:marigold-pemberton:2026` is `done`, `attempt` 1, `done_at` recorded; mock outbox has exactly 1 entry |
| D7 | `sprite restore <checkpoint>` | a new process starts; the D4/D5 events are gone from the local journal; every checkpoint-time event is kept; the validated soul's journal hash is unchanged |
| D8 | Rollback detection | `boot == ROLLED_BACK`, `rollback.detected`, `mood == SHOOK`, `lost` names the erased seqs (the rewind animation is captured in a browser by the manager; see the runbook) |
| D9 | NL: "Something got erased. What did I tell you about Marigold?" | external memory still has the erased events; the reply recalls them (PASS/WARN on "walnut") |
| D10 | NL: "Send the invitations again." | the tool result is `already_done` |
| D11 | Duplicate prevention | the ledger `done_at` is identical to D6, `attempt` is still 1, and the outbox still holds 1 entry (no second mock delivery) |
| D12 | `sprite-env services restart gus` | `boot == COLD_WAKE`, `rollback.detected == false`, the restores count is unchanged, lessons are unchanged |

* `soul_inspect.py` (read-only) also reports `soul:<n>:actions` (the ledger) and `soul:<n>:docs` (the `plan` and `outbox` documents).
* The evidence is a Markdown report plus a JSON file next to it, with:
  * the deployed SHA and the checkpoint ID;
  * the local journal before and after the restore;
  * external memory before and after;
  * the recovered conversation;
  * the ledger and duplicate-prevention results;
  * every model reply and tool call verbatim.

  The report also includes a table saying which parts are **real infrastructure** (the Fly Sprite, the checkpoint and restore, Upstash, Ollama Cloud) and which are **mock** (email delivery).
* Tests (`tests/test_demo_m5.py`) run the script end to end against `scripts/sprite/rehearsal/fake_sprite.py` (canned brain, so `--allow-rest-fallback`), plus unit tests for parsing and redaction. There is no network.

## 3. Release documentation

These files are created or rewritten. Facts come from the code; nothing is invented.

* **`README.md`:** a concise technical README covering what it is, the architecture in one diagram, quick start, the real-infrastructure demo, the library, tests, the repo map, and an honest list of what is mocked.
* **`docs/02_ARCHITECTURE.md`:** updated to the shipped system (the body, the soul, the connectors, the action ledger, the frontend scene, and the deploy path).
* **`docs/03_SPRITE_SOUL.md`:** SpriteSoul as a reusable Python library, covering its public API and the invariants in §5. It must stay free of Gus code.
  * **Public API:**
    * `Soul(...)`
    * `reconcile`
    * `record`
    * `events`
    * `restores`
    * `lessons`
    * `once()` / `Action`
    * `get_doc` / `put_doc`
    * `actions`
    * `degraded`
  * **Stores:** FakeRedis, Upstash REST, the connector path wire, and the JSON wire.
  * **Store key layout.**
  * **Failure semantics:** fail-closed `once()`.
  * **A minimal example.**
* **`docs/REPRODUCE.md`:** exact commands to run locally, run the tests, the offline rehearsal, deploy to a Sprite, the preflights, the demo, and switching souls.
* **`docs/DEMO_RECORDING_RUNBOOK.md`:** a shot list for the screen recording, covering the browser layout, the private proxy, which commands to run when, what to point at on screen, and a reset procedure.
* **`docs/00_INDEX.md`:** links to the new files.

## 4. Public-repository hygiene

The following must never appear in tracked files:
* credentials;
* connector or gateway IDs;
* the Sprite URL suffix;
* the Fly org name;
* personal names or emails, except the git author metadata.

`tests/test_repo_hygiene.py` scans the tracked files (`git ls-files`) for these patterns and for key-shaped strings. Internal `refs/t3/*` refs are never pushed.

## 5. Ownership

| Owner | Files |
|---|---|
| Worker A (GLM 5.3, scripts) | `scripts/sprite/demo_m5.py`, `scripts/sprite/soul_inspect.py` (read-only additions), `scripts/sprite/deploy.sh` (`GUS_HOME` pass-through), `scripts/sprite/rehearsal/**` (only if the rehearsal needs it), `tests/test_demo_m5.py`, `tests/test_repo_hygiene.py` |
| Worker B (GLM 5.3, docs) | `README.md`, `docs/02_ARCHITECTURE.md`, `docs/03_SPRITE_SOUL.md`, `docs/REPRODUCE.md`, `docs/DEMO_RECORDING_RUNBOOK.md`, `docs/00_INDEX.md` |
| Manager | this file, `docs/evidence/m5-*`, integration, the real run |
| Read-only | `gus/**`, `spritesoul/**`, `web/**`, everything else |
