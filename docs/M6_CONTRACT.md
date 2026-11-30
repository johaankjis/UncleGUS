# M6: final dialogue polish (FROZEN contract)

The baseline is `main` @ `450fbac` (the M5 release).

All validated engineering behaviour must stay exactly as it is:
* SpriteSoul, rollback detection, recovered memory, the action ledger and planning;
* mock email, Ollama tool calling, and the M4 scene and movement;
* the `build.json` module versioning.

There are no backend architecture changes, and no new LLM calls of any kind. The model stays `GUS_MODEL`.

## 1. Ownership (disjoint)

| Owner | May create/modify |
|---|---|
| **Worker A: Fable (frontend)** | `web/dialogue/**` (new: the dialogue box, the family dialogue scheduler and its lines), `web/scene/**`, `web/room.js` (only for speaker anchors, if needed), `web/main.js`, `web/app/contract.js`, `web/index.html`, `web/styles/**`, `web/panels/panels.js` and `web/panels/panels.css` (only to expose open/close state or styles), `web/tests/**` (new test files plus `web/tests/index.js` registration), `web/build.json` (restamped via `node scripts/web_build.mjs`) |
| **Worker B: GLM 5.3 (personality)** | `gus/brain.py` (`PERSONA`, `MOOD_MODIFIERS`, `RULES`/`RULES_TOOLS` wording, `CANNED` lines, `CANNED_MOOD_LINE`), `tests/test_brain.py`, `tests/test_tools_brain.py`, a new `tests/test_personality.py` |
| Manager | this file, integration, real-browser verification, and a live-model personality check |
| Read-only for both | everything else, including all other `gus/**`, `spritesoul/**`, `scripts/**`, `web/api.js`, `web/mock.js`, `web/state_view.js`, `web/scheduler.js`, the other `web/panels/book_*.js`, and `web/assets/**` |

## 2. Worker A: dialogue box, family lines, bubble fix

### 2.1 Gus's dialogue box

* **Opening it.** Clicking Gus (the hotspot, or the speech bubble) opens a compact RPG-style dialogue panel near the bottom of the screen; the room stays visible behind it.
* **Contents.** The panel shows:
  * Gus's name;
  * a portrait, cropped from existing Gus sprite art at runtime (no new asset files);
  * his latest reply;
  * a text input and a Send button;
  * 3–4 contextual suggested questions, chosen from mood, plan and rollback state (for example after a rollback: "What got erased?"; with guests but no invites: "Send the invitations").
* **Sending.** It sends through the existing `actions.sendChat(text)`; there is no new API.
* **Closing.** Escape or a close button dismisses it, and focus returns to where it was.
* **Accessibility.** It is `role="dialog"` with labels, and it is keyboard usable.
* **The chat book stays as the full conversation history.** That includes the `recovered after rewind` and lost markers. Keep a "History" link from the dialogue into the chat book.

  The other books (memory, body, clock, planning) and their hotspots are unchanged. `HOTSPOTS.gus` now opens the dialogue; the chat book stays reachable from the dialogue and the HUD.

### 2.2 Family dialogue scheduler (`web/dialogue/family.js`, pure and testable, with an injectable clock and seeded random)

**Scripted lines only.** There are never LLM or network calls, and lines are never sent to the backend: nothing lands in the history, memory or soul.

**Triggers**, derived only from changes in polled `/api/state`:

| Trigger | Speaker and line |
|---|---|
| a guest is added | Lisa welcomes the guest by name |
| a dish is assigned | June comments on the dish |
| mood becomes STUFFED | Lisa jokes about Gus eating too much |
| mood becomes HEATED | Ray comments on the football game |
| mood becomes DROWSY | Ray notices Gus nodding off |
| a new rollback is detected | June is confused by the rewind (after the rewind animation ends) |
| idle | a random family member makes a casual remark |

**Rules:**
* only one speaker at a time, Gus or family;
* Gus's live conversation always wins;
* a line stays up 3–5 s;
* at least 15 s pass between ambient lines;
* an idle line comes every 30–60 s (randomized);
* the scheduler pauses while the dialogue box is open, any book is open, the VHS rewind or notebook recall is playing, or `document.hidden`;
* a trigger whose speaker is mid-walk or off-screen may be skipped;
* lines are anchored above the speaking character (positions from the movement snapshot), and the bubble style differs from Gus's.

### 2.3 Gus speech-bubble fix

**The problem:** Gus's room bubble restarts its typewriter on polls and loops.

**The fix:**
* Key each utterance by a stable identity derived from existing state, for example the last Gus history message `seq`/`ts`, or `last_chat_at` plus the text. Don't add backend fields.
* Type each utterance once. Identical polls never restart it.
* Dismiss it after a reading duration that scales with length (about 4–10 s).
* Never replay old messages when a panel reopens or the page regains focus.
* Keep one timer at a time, with no overlapping bubbles.

**Tests:** pure tests for the scheduler (one speaker, spacing, idle window, the pauses, the trigger mapping, no network) and for the bubble utterance identity and dedupe.

## 3. Worker B: personality

**Voice:** keep Gus warm, humorous and Thanksgiving-flavoured, with varied, natural language.
* Answer the user's question directly, first.
* Use Thanksgiving humour only occasionally.
* **Don't end replies with a catchphrase** ("Pass the gravy", "I remember", "I'm just saying" are rare spice, not sign-offs).
* Avoid repeating phrases from recent replies.
  * The prompt can tell the model so; the recent history is already in the messages.
  * Canned lines must vary, and must not end with a fixed catchphrase.

**Must not change:**
* accurate memory recall (the RECOVERED MEMORIES block and lessons);
* the tool-calling rules (never claim an action without a tool result; narrate `already_done` honestly; report mock delivery truthfully);
* the canned fallback.

**Tests:**
* the persona and rules keep the tool-truthfulness and no-invention clauses;
* no `CANNED` line ends with a catchphrase;
* each mood keeps ≥ 3 distinct lines;
* existing brain and tool tests pass.

## 4. Verification (manager)

**Real browser, local backend `uvicorn gus.main:app`, real HTTP adapter:**
* clicking Gus opens the dialogue;
* chat works;
* family members speak occasionally without overlap;
* old Gus replies do not loop;
* recovered history is still accessible;
* rollback detection still works (local rollback via `scripts/demo_local_rollback.sh` or the rehearsal);
* planning and the ledger are unchanged.

**Live-model personality check:**
* a side-effect-free script sends the new prompt to `gpt-oss:20b` through the Sprite's Ollama gateway;
* no soul writes and no deploy.

**Tests:** all of `pytest`, `node --test web/tests/`, and `web_build.mjs --check`.

**Review:** an independent DaisyRose review. Stop before deploying or pushing.
