# Demo recording runbook (final, 2–3 minute screen recording)

The take tells the whole story on real infrastructure:
1. Plan a fictional guest.
2. Take a fresh real checkpoint.
3. Tell Gus a fact and send the (mock) invitations.
4. Do a real `sprite restore`.
5. Show the rewind animation and rollback detection.
6. Show Gus recalling the erased conversation from external memory.
7. Show him refusing to send the invitations twice.

Email stays **mock-only** throughout: the service has no `GUS_EMAIL_*`/`RESEND_*` variables, and `/api/state.plan.delivery` must read `mock`.

Placeholders:
* `<sprite-name>`: the Sprite, for example `uncle-gus-m3a`.
* `<demo-soul>`: the active demo soul, for example `gus_demo_<stamp>`.
* `<upstash-gateway-url>`: the Upstash connector gateway, used only for the read-only inspector. Never show it on screen.

Never `tee` terminal output into the repository; see `docs/REPRODUCE.md` §4.

**The Fly org name must never appear on camera.** Two `sprite` commands print it: `sprite restore` (its first line is `<org>: Restoring checkpoint …`) and `sprite proxy` (`Proxying through <org> sprite …`). This runbook therefore:
* pipes `sprite restore` through a filter that replaces the org with `<org>`. The filters use `perl` (shipped with macOS and Linux) rather than GNU-only `sed` flags, so they work on either recording machine. In the shot-list table, `\|` is markdown escaping: type a plain `|`;
* keeps the proxy terminal (**T2**) **off camera**, and filters it as well.

Do not run either command unfiltered while recording. If the name ever shows, cut or blur that segment before publishing.

## 0. Before recording (off camera)

1. **Check the service.** It must run the **demo soul**, deployed per `docs/REPRODUCE.md` §4 (approval gate A1):
   ```bash
   sprite exec -s <sprite-name> --no-stdin -- curl -s localhost:8080/api/state \
     | python3 -c 'import json,sys;d=json.load(sys.stdin);print(d["memory"]["soul"],d["memory"]["backend"],d["degraded"],d["brain"],d["plan"]["delivery"],d["rollback"]["detected"])'
   ```
   Expected: `<demo-soul> upstash False {'mode': 'llm', 'model': 'gpt-oss:20b'} mock False`.
   `rollback.detected` must be `False`. A pending rollback report would replay the rewind on page load before you want it.
2. **Pick a fictional guest who is not already in the demo soul's plan.** An invitation that was already sent returns `already_done` straight away, which ruins the first send. Use one guest per take:

   | Take | Guest | Email | Dish | Fact to remember |
   |---|---|---|---|---|
   | 1 | Bartholomew Finch | `bart.finch@example.com` | sweet potato casserole | Bartholomew is lactose intolerant, so the mashed potatoes need oat milk. |
   | 2 | Wilhelmina Okafor | `wilhelmina@example.com` | green bean casserole | Wilhelmina hates cinnamon, so keep it out of the apple pie. |
   | 3 | Ignatius Thorne | `ignatius@example.com` | dinner rolls | Ignatius is gluten-free, so his rolls need their own basket. |

   Guests from earlier takes stay in the plan; the send step simply reports them as `already_done`.
3. **Window layout.** Put **T1** (commands) on camera on the left and the browser on the right, full height. Keep **T2** (proxy) and **T3** (spare) **off camera**: on another desktop, or outside the recorded area. Do not start the recorder yet.
4. **Inspector gateway (T1, before the recorder starts).** Export the Upstash gateway URL so it is never typed or shown on camera:
   ```bash
   export UPSTASH_GATEWAY='<upstash-gateway-url>'   # off camera; clear the screen afterwards (Ctrl+L)
   ```
5. **Private proxy (T2).** It must stay private: no public URL ever appears in the video.
   ```bash
   sprite proxy -s <sprite-name> 8080:8080 2>&1 | perl -pe 'BEGIN{$|=1} s/through \S+ sprite/through <org> sprite/'
   ```
   Open `http://localhost:8080`. Do one hard reload (Cmd+Shift+R / Ctrl+Shift+R) so the current build loads.
6. **Now start the screen recorder.** The gateway export (step 4) and the proxy (step 5) are already done off camera.

## 1. Shot list (take 1 shown; swap in the take's guest and fact)

| # | Time | Terminal | Browser: action and what to point at |
|---|---|---|---|
| 1 | 0:00–0:15 | — | Pan the room. "This is Uncle Gus, a Thanksgiving agent on a real Fly Sprite. His memory lives outside the machine, in Upstash." |
| 2 | 0:15 | — | Open the chat (click Gus) and type exactly: **`Please add a guest to the Thanksgiving plan: Bartholomew Finch, email bart.finch@example.com, and he is bringing sweet potato casserole.`** Then open the planning book (click the table): Bartholomew and his dish are listed, with the **"Mock mail — nothing really sent"** badge. |
| 3 | 0:35 | T1: `sprite checkpoint create -s <sprite-name> --comment "recording take 1"` | "A real Fly checkpoint of the whole disk." Point at the `Checkpoint vN created` line and note **vN**. |
| 4 | 0:50 | — | Chat, exactly: **`Remember this: Bartholomew is lactose intolerant, so the mashed potatoes need oat milk.`** |
| 5 | 1:00 | — | Chat, exactly: **`Please send the invitations now.`** Planning book: Bartholomew's chip now reads *sent \<time\>*, and earlier guests keep their original *sent* time. "Each invite is claimed once in a ledger that lives in Upstash, not on this disk." |
| 6 | 1:15 | T1 (filtered, so the org never shows): `sprite restore -s <sprite-name> vN 2>&1 \| perl -pe 'BEGIN{$\|=1} s/^[^\s:]+: /<org>: /'` | "Now roll the machine back to before that conversation." Wait for `Restored to checkpoint vN`. |
| 7 | 1:25 | T1: `until sprite exec -s <sprite-name> --no-stdin -- curl -sf localhost:8080/api/health >/dev/null; do sleep 3; done; echo back` <br> T2 (off camera): **Ctrl+C the old proxy, then run it again:** `sprite proxy -s <sprite-name> 8080:8080 2>&1 \| perl -pe 'BEGIN{$\|=1} s/through \S+ sprite/through <org> sprite/'` | The restore restarts the VM and leaves the old proxy connected to nothing, so it must be restarted. As soon as T1 prints `back` and the new proxy is up, **reload the browser** (Cmd/Ctrl+R). |
| 8 | 1:35 | — | **The rewind plays on load:** the VHS rewind and Gus SHOOK. It replays while the rollback report is still pending, which lasts until the next service restart. **Capture it now, before any restart.** Then open the memory book (click the notebook): the rollback card for this wake and the **Rollback History** entry list what the restore erased. |
| 9 | 1:55 | — | Chat, exactly: **`Something got erased. What did I tell you about Bartholomew?`** He answers from external memory (the oat-milk fact). In the chat book, the erased exchange carries the **"recovered after rewind"** marker. |
| 10 | 2:10 | — | Chat, exactly: **`Send the invitations again.`** He refuses to resend (`already_done`). The send result reads *already sent earlier — no second mail*, and Bartholomew's chip keeps the original *sent \<time\>*. "He remembers sending it, so he will not send it twice." |
| 11 | 2:25 | T1: the verification commands in §2 | Show `already_done`, the unchanged `done_at`, and one outbox entry per guest. |

Voice-over line for honesty: *"Everything here is real infrastructure: the Fly Sprite, the checkpoint and restore, Upstash, and Ollama Cloud. The one mock is email: invitations go to a mock outbox, not to real people."*

## 2. Verification on camera (T1, read-only)

* **Rollback detection.** Run this before any restart:
  ```bash
  sprite exec -s <sprite-name> --no-stdin -- curl -s localhost:8080/api/state \
    | python3 -c 'import json,sys;d=json.load(sys.stdin);r=d["rollback"];print(d["memory"]["boot"],d["mood"],r["detected"],[(i["seq"],i["label"]) for i in r["lost"]])'
  ```
  Expected: `ROLLED_BACK <mood> True [...erased events...]`. The mood is `SHOOK` right after the reload (shot 8). Gus stays SHOOK until he has replied twice or 5 minutes have passed (`GUS_SHOOK_S`, default 300 s), so after shots 9–10 it reads a normal mood such as `GROGGY` or `CONTENT`. That is expected: `ROLLED_BACK`, `True` and the lost list stay until the next service restart. To show `SHOOK` on camera, run this command right after shot 8, before the two chats.
* **Recovered memory**, the erased turns flagged `recovered`:
  ```bash
  sprite exec -s <sprite-name> --no-stdin -- curl -s localhost:8080/api/history \
    | python3 -c 'import json,sys;[print(m["seq"],m["role"],m.get("recovered"),m["text"][:70]) for m in json.load(sys.stdin)["messages"] if m.get("recovered")]'
  ```
* **The action ledger.** Each `invite:<guest-id>:2026` must show `status done`, `attempt 1`, and a `done_at` matching the first send:
  ```bash
  sprite exec -s <sprite-name> --no-stdin -- curl -s localhost:8080/api/actions | python3 -m json.tool
  ```
* **The mock outbox in external memory.** It holds exactly one entry per invited guest; nothing is added by the second send:
  ```bash
  sprite exec -s <sprite-name> --no-stdin -- python3 /home/sprite/soul_inspect.py \
    --gateway "$UPSTASH_GATEWAY" --soul <demo-soul> --home /home/sprite/.gus-demo \
    | python3 -c 'import json,sys;e=json.load(sys.stdin)["external"];m=e["docs"]["outbox"]["messages"];print(len(m),[x["to_masked"] for x in m])'
  ```
  `$UPSTASH_GATEWAY` was exported off camera in §0. Never paste the real URL into an on-camera command.

## 3. Optional: the restart check (after the rewind is captured)

```bash
sprite exec -s <sprite-name> --no-stdin -- sprite-env services restart gus
```

After the restart, `/api/state` shows `boot COLD_WAKE` and `rollback.detected False`, and the page does not replay the rewind. A normal wake is distinct from a rollback wake. Do this **only after** the rewind shot: a restart clears the pending rollback report, and the animation cannot be replayed afterwards without another restore.

## 4. Troubleshooting

* **The browser is frozen after the restore.** The old proxy is stale. Ctrl+C it in T2 (off camera), start it again with the filtered command from §0, and reload.
* **There was no rewind on reload.** Check that `rollback.detected` is `True` (§2). If a restart already happened, the report is gone; take a new checkpoint with a new guest (next take).
* **The first send says `already_done`.** That guest was used in an earlier take; switch to the next guest in the table.
* **A reply has no tool call.** Repeat the exact prompt once. Gus uses tools only in LLM mode (`brain.mode == "llm"`).

## 5. After recording (reset: approval gate A3, separate approval)

Redeploy the same SHA with `SOUL_NAME=gus_m3a_202611290452` and **no** `GUS_HOME` (see `docs/REPRODUCE.md` §4). Then confirm that the validated journal `/home/sprite/.gus/journal.jsonl` has the sha256 recorded in the M5 evidence. The demo soul's keys stay in Upstash under `soul:<demo-soul>:*` and do not touch the validated soul.
