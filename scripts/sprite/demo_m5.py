#!/usr/bin/env python3
"""M5: the release demonstration (frozen contract docs/M5_CONTRACT.md §2).

    scripts/sprite/demo_m5.py --sprite uncle-gus-m3a --soul gus_demo_<stamp> \
        --gus-home /home/sprite/.gus-demo --gateway <upstash gateway URL> \
        [--keep-home /home/sprite/.gus] [--evidence docs/evidence/m5-<stamp>.md] \
        [--yes-real-restore] [--sprite-bin sprite] [--allow-rest-fallback]

Run on your machine, logged into the `sprite` CLI, against the DEMO soul
(deployed with SOUL_NAME=gus_demo_<stamp> and GUS_HOME=/home/sprite/.gus-demo).
Without --yes-real-restore it prints the plan and runs only the read-only
checks (wake, state, inspector): no chat, no checkpoint, no restore.
Every chat goes through POST /api/chat on 127.0.0.1:8080 inside the Sprite
(`sprite exec`); each reply's text, source, tool_results and latency are
recorded verbatim. Assertions are made on STATE (plan, ledger, outbox,
journal, external memory), never on the wording of a reply; wording checks
are PASS/WARN, never FAIL. If the LLM does not call the expected tool after
two rephrased attempts a step FAILS -- unless --allow-rest-fallback, in which
case the REST endpoint is used and the step is labelled
"REST FALLBACK (not the LLM)". Evidence: a Markdown report plus a JSON file
next to it, redacted (gateway URLs -> <gateway>, *.sprites.app -> <redacted>,
org name -> <org>).

Proofs (each asserted, PASS/FAIL in the report; PASS/WARN for wording):
  D1 Gus wakes on the (real) Sprite          D7 restore: disk back, other journal untouched
  D2 guest added through a tool call         D8 rollback detected and named
  D3 checkpoint + local/external snapshot    D9 external memory still has the erased events
  D4 the note is local + external            D10 the second send is refused: already_done
  D5 invitations sent (mock delivery)        D11 duplicate prevention (done_at, attempt, outbox)
  D6 ledger + exactly one mock outbox entry  D12 restart is a clean cold wake
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import time
from pathlib import Path

PLAN = __doc__.split("Proofs", 1)[1]

# The fictional guest (contract §2): a person who does not exist.
GUEST_NAME = "Marigold Pemberton"
GUEST_EMAIL = "marigold@example.com"
GUEST_DISH = "cranberry sauce"
GUEST_ID = "marigold-pemberton"
APP_DIR = "/home/sprite/uncle-gus"
JOURNAL = "journal.jsonl"  # spritesoul's local journal file name (see soul.py)

GUEST_ADD_PROMPTS = (
    "Please add a guest to the Thanksgiving plan: Marigold Pemberton, "
    "email marigold@example.com, and she is bringing cranberry sauce.",
    "Add Marigold Pemberton to the dinner plan. Her email address is "
    "marigold@example.com and her dish is cranberry sauce.",
)
WALNUT_NOTE = "Remember this: Marigold is allergic to walnuts, no walnut pie."
SEND_PROMPTS = ("Please send the invitations now.",
                "Go ahead: send the dinner invitations to everyone on the plan.")
RECALL_PROMPT = "Something got erased. What did I tell you about Marigold?"
RESEND_PROMPTS = ("Send the invitations again.",
                  "Once more, please: send the invitations to everyone.")


# The proof ids are D1..D12 (+ wording sub-checks); the table in
# docs/M5_CONTRACT.md §2 is the source of the titles.
PROOF_TITLES = {
    "D1": "Gus wakes on the real Sprite",
    "D2": "the guest is added through a tool call",
    "D3": "a checkpoint is created; local + external snapshot taken",
    "D4": "the note is in the local journal and in external memory",
    "D5": "the invitations are sent (mock delivery)",
    "D6": "the ledger records the invite; the mock outbox has exactly 1 entry",
    "D7": "the restore rolls back the demo disk; the validated journal is untouched",
    "D8": "Gus detects the rollback and names the erased events",
    "D9": "external memory still has the erased events",
    "D9b": "the reply recalls the walnut allergy (wording check: PASS/WARN, never FAIL)",
    "D10": "the second send is refused: already_done",
    "D11": "duplicate prevention: done_at identical, attempt still 1, one outbox entry",
    "D12": "a restart is a clean cold wake: no duplicate rollback report",
}


def parse_checkpoint_version(out: str) -> str | None:
    """The checkpoint version from `sprite checkpoint create` output, the way
    validate_m3a.py reads it: 'Checkpoint created: v3' or a bare v<N> token."""
    m = (re.search(r"Checkpoint created:\s*(v\d+)\b", out)
         or re.search(r"(?:^|\s)(v\d+)(?=\s|$)", out, re.M))
    return m.group(1) if m else None


def org_from_info(info: str) -> str | None:
    """The Fly org name from `sprite info` ("Organization: <name>"), or None."""
    m = re.search(r"(?im)^\s*org(?:anization)?\s*[:=]\s*(\S+)", info or "")
    return m.group(1) if m else None


def redact(text: str, gateway: str | None = None, org: str | None = None) -> str:
    """Evidence must never show gateway URLs, the *.sprites.app suffix or the
    org name (contract §2): they become <gateway>, <redacted> and <org>.
    The org is replaced wherever it appears when known (`sprite restore` prints
    "<org>: Restoring checkpoint ..."), and the CLI's "<word>: Restoring/Checkpoint"
    prefix is redacted even when it is not known."""
    if org and len(org) >= 3:
        text = re.sub(re.escape(org), "<org>", text, flags=re.I)
    text = re.sub(r"(?im)^(\s*)[\w.-]+(:\s+(?:Restoring|Restored|Creating|Created|Checkpoint)\b)",
                  r"\1<org>\2", text)
    if gateway:
        for form in {gateway, gateway.rstrip("/")}:
            text = text.replace(form, "<gateway>")
    text = re.sub(r"https?://\S*api\.sprites\.dev\S*", "<gateway>", text)
    text = re.sub(r"https?://\S*/v1/gateway/\S*", "<gateway>", text)
    text = re.sub(r"https?://[\w.-]+\.sprites\.app\S*", "<redacted>", text)
    text = re.sub(r"(?i)\b(org(?:anization)?\s*[:=]\s*)(\S+)", r"\1<org>", text)
    return text


def redact_obj(obj, gateway: str | None, org: str | None = None):
    """redact() applied to every string (keys included) in a JSON-serialisable structure."""
    if isinstance(obj, str):
        return redact(obj, gateway, org)
    if isinstance(obj, list):
        return [redact_obj(x, gateway, org) for x in obj]
    if isinstance(obj, dict):
        return {redact(str(k), gateway, org): redact_obj(v, gateway, org) for k, v in obj.items()}
    return obj


class Run:
    def __init__(self, a):
        self.a = a
        self.org: str | None = None  # Fly org name, learned from `sprite info` (D1); redacted
        self.log: list[str] = []
        self._combined = False
        self.results: list[tuple[str, str, str]] = []  # (proof id, status, detail)
        self.data: dict = {
            "sprite": a.sprite, "soul": a.soul, "gus_home": a.gus_home,
            "keep_home": {"journal": str(Path(a.keep_home) / JOURNAL),
                          "sha256_before_checkpoint": None, "sha256_after_restore": None},
            "deployed_sha": None, "checkpoint_id": None, "event_year": None,
            "chats": [], "rest_fallback": [], "proofs": [],
            "local_journal": {}, "external_memory": {},
            "recovered_conversation": [], "ledger": {}, "duplicate_prevention": {},
            "real_vs_mock": {}, "rehearsal": False,
        }

    # -- plumbing (modelled on validate_m3a.py) ---------------------------------
    def sprite(self, *args, check=True, timeout=180) -> str:
        cmd = [self.a.sprite_bin, *args]
        self.note(f"$ {' '.join(cmd)}")
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
        out = (p.stdout + p.stderr).strip()
        if out:
            self.note(out[-3000:])
        if check and p.returncode != 0:
            raise RuntimeError(f"command failed ({p.returncode}): {' '.join(cmd)}\n{out[-2000:]}")
        return p.stdout if not self._combined else (p.stdout + "\n" + p.stderr)

    def sprite_all(self, *args, **kw) -> str:
        """Like sprite(), but returns stdout + stderr (CLIs differ on where they print)."""
        self._combined = True
        try:
            return self.sprite(*args, **kw)
        finally:
            self._combined = False

    def on(self, *argv, check=True, timeout=180) -> str:
        # --no-stdin: output-only commands stay reconnectable (sprite exec docs)
        return self.sprite("exec", "-s", self.a.sprite, "--no-stdin", "--", *argv,
                           check=check, timeout=timeout)

    def api(self, path: str, body: dict | None = None, *, post: bool = False) -> dict:
        argv = ["curl", "-sS", "--fail", "--max-time", "60", f"http://127.0.0.1:8080{path}"]
        if body is not None or post:
            argv += ["-H", "content-type: application/json",
                     "-d", json.dumps(body if body is not None else {})]
        return json.loads(self.on(*argv))

    def inspect(self) -> dict:
        return json.loads(self.on("python3", "/home/sprite/soul_inspect.py", "--gateway",
                                  self.a.gateway, "--soul", self.a.soul,
                                  "--home", self.a.gus_home))

    def note(self, text: str) -> None:
        print(text)
        self.log.append(text)

    def proof(self, pid: str, ok: bool, detail: str) -> None:
        status = "PASS" if ok else "FAIL"
        self.results.append((pid, status, detail))
        self.note(f"[{status}] {pid} {PROOF_TITLES.get(pid, '')}: {detail}")

    def wording(self, pid: str, ok: bool, detail: str) -> None:
        """A wording check: PASS/WARN, never FAIL (contract §2)."""
        status = "PASS" if ok else "WARN"
        self.results.append((pid, status, detail))
        self.note(f"[{status}] {pid} {PROOF_TITLES.get(pid, '')}: {detail}")

    def ok(self) -> bool:
        return all(status != "FAIL" for _, status, _ in self.results)

    def chat(self, text: str, step: str) -> dict:
        """One POST /api/chat; the reply, source, tool_results and latency are
        recorded verbatim (contract §2)."""
        t0 = time.monotonic()
        r = self.api("/api/chat", {"message": text})
        entry = {
            "step": step, "message": text, "reply": r["reply"], "source": r["source"],
            "mood": r["mood"], "tool_results": list(r.get("tool_results", [])),
            "latency_s": round(time.monotonic() - t0, 3), "seq": r["state"]["seq"],
        }
        self.data["chats"].append(entry)
        self.note(f"   chat({step}) seq={r['state']['seq']} source={r['source']} "
                  f"mood={r['mood']} reply={r['reply']!r}")
        for t in r.get("tool_results", []):
            self.note(f"   tool call: {t}")
        return r

    def chat_tool(self, step: str, messages: tuple[str, ...], expected: tuple[str, ...],
                  rest) -> tuple[str | None, list[dict]]:
        """Chat until the LLM calls one of `expected` (two rephrased attempts).
        Returns (label, matched): label 'llm' when a tool ran, else
        'REST FALLBACK (not the LLM)' when --allow-rest-fallback (rest() runs
        and its response is wrapped like the tool result), else (None, [])
        and the caller's proof FAILs (contract §2)."""
        for msg in messages:
            r = self.chat(msg, step)
            matched = [t for t in r.get("tool_results", []) if t.get("tool") in expected]
            if matched:
                return "llm", matched
        if self.a.allow_rest_fallback:
            self.note(f"   {step}: no tool call after {len(messages)} rephrased attempts"
                      " -> REST FALLBACK (not the LLM)")
            payload = rest()
            self.data["rest_fallback"].append({"step": step, "response": payload})
            return "REST FALLBACK (not the LLM)", [{"tool": "REST", "result": payload}]
        return None, []

    def file_hash(self, path: str) -> str | None:
        """sha256 of a file inside the Sprite (None when it is not there)."""
        out = self.on("sha256sum", path, check=False).strip()
        m = re.match(r"^([0-9a-f]{64})\s", out)
        return m.group(1) if m else None

    def process_marker(self) -> tuple[str, str | None]:
        """(awake_since, soul boot id) of the Gus process answering right now."""
        s = self.api("/api/state")
        try:
            boot = self.inspect()["external"].get("boot")
        except Exception:  # noqa: BLE001
            boot = None
        return s["awake_since"], boot

    def wait_new_process(self, prev: tuple[str, str | None], what: str, tries: int = 90) -> dict:
        """Poll until a NEW Gus process answers (as in validate_m3a.py): a later
        awake_since, or a fresh soul boot id in external memory (then re-read
        the state from the new process)."""
        prev_awake, prev_boot = prev
        last = "no answer yet"
        for _ in range(tries):
            try:
                s = self.api("/api/state")
                last = (f"awake_since={s['awake_since']} (previous {prev_awake}), "
                        f"memory.boot={s.get('memory', {}).get('boot')}, degraded={s.get('degraded')}")
                if s["awake_since"] > prev_awake:
                    return s
                boot = self.inspect()["external"].get("boot")
                last += f", soul boot id={boot} (previous {prev_boot})"
                if prev_boot and boot and boot != prev_boot:
                    return self.api("/api/state")
            except Exception as e:  # noqa: BLE001 - the VM is restarting
                last = f"error: {str(e).splitlines()[0][:160]}"
            self.note(f"   waiting for a new Gus process after {what}: {last}")
            time.sleep(self.a.poll_s)
        raise RuntimeError(f"no new Gus process after {what}; last seen: {last}")

    def real_vs_mock(self, s0: dict, rehearsal: bool) -> dict:
        brain = s0.get("brain", {})
        llm = brain.get("mode") == "llm"
        return {
            "the Fly Sprite (machine, checkpoint, restore)":
                "REHEARSAL: fake_sprite.py shim, not a Fly Sprite" if rehearsal
                else "REAL infrastructure (Fly Sprite)",
            "external memory (Upstash via the Sprites connector)":
                "REHEARSAL: fake_upstash.py" if rehearsal
                else "REAL infrastructure (Upstash Redis through the connector gateway)",
            "the brain (Ollama Cloud)":
                f"REAL (LLM mode, model {brain.get('model')})" if llm
                else f"MOCK: {brain.get('mode')} brain (no LLM call)",
            "email delivery": "MOCK: MockMailer (outbox document in the soul); "
                              "real email stays impossible",
            "tool calls in this run":
                "REAL LLM tool calls" if llm else
                "REST FALLBACK (not the LLM) where a tool was expected "
                "(--allow-rest-fallback)",
        }

    # -- the demonstration (contract §2, D1-D12) --------------------------------
    def run(self) -> bool:
        a = self.a
        self.note(f"# M5 release demo\n\nsprite={a.sprite} soul={a.soul} "
                  f"gus_home={a.gus_home} started="
                  f"{dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}")

        # D1: Gus wakes on the (real) Sprite
        sha = self.on("cat", f"{APP_DIR}/DEPLOYED_SHA", check=False).strip()
        osrel = self.on("bash", "-c", "uname -a; grep PRETTY_NAME /etc/os-release; hostname")
        svc = self.on("sprite-env", "services", "list", check=False)
        info = self.sprite("info", "-s", a.sprite, check=False)
        self.org = org_from_info(info)  # redacted from every evidence line from now on
        s0 = self.api("/api/state")
        # The validated soul's journal must exist: its hash proves the restore left it alone.
        keep_journal = str(Path(a.keep_home) / JOURNAL)
        keep_hash = self.file_hash(keep_journal)
        self.data["keep_home"]["sha256_at_wake"] = keep_hash
        self.data["deployed_sha"] = sha or None
        url = re.search(r"https://[\w.-]+\.sprites\.app", info)
        rehearsal = "REHEARSAL" in info.upper()
        self.data["rehearsal"] = rehearsal
        mem = s0.get("memory", {})
        url_state = "present (<redacted>)" if url else ("NONE (rehearsal)" if rehearsal else "NONE")
        self.data["real_vs_mock"] = self.real_vs_mock(s0, rehearsal)
        self.proof(
            "D1",
            bool(sha) and "gus" in svc and mem.get("backend") == "upstash"
            and mem.get("external") is True and s0.get("degraded") is False
            and mem.get("soul") == a.soul and (url or rehearsal)
            and keep_hash is not None,
            f"deployed {sha or '?'}; {osrel.strip().splitlines()[0][:100]}; "
            f"gus service listed: {'gus' in svc}; sprites.app URL: {url_state}; "
            f"memory.soul={mem.get('soul')} (expected {a.soul}); degraded={s0.get('degraded')}; "
            f"validated journal {keep_journal}: "
            f"{'present, sha256 ' + keep_hash if keep_hash else 'MISSING'}")
        if not self.ok():
            # Abort before anything can change: no chat, no checkpoint, no restore.
            # (Wrong soul, missing validated journal, or not on the expected Sprite.)
            self.note("\nABORT: D1 failed. Nothing was changed: no chat, no checkpoint, "
                      "no restore. Fix the deployment (approval gate A1) and run again.")
            return False

        # read-only context for every later step
        ins0 = self.inspect()
        year = (s0.get("plan") or {}).get("event_year")
        self.data["event_year"] = year
        invite_key = f"invite:{GUEST_ID}:{year}"

        if not a.yes_real_restore:
            self.note("\n--yes-real-restore not given: plan only "
                      "(no chat, no checkpoint, no restore).")
            self.note(PLAN)
            return self.ok()

        # D2: the guest, through a tool call
        def rest_add_guest():
            plan = self.api("/api/plan/guests",
                            {"name": GUEST_NAME, "email": GUEST_EMAIL, "dish": GUEST_DISH})
            return {"ok": True, "plan": plan}

        label2, tools2 = self.chat_tool("D2", GUEST_ADD_PROMPTS,
                                       ("add_guest", "assign_dish"), rest_add_guest)
        plan = self.api("/api/plan")
        guest = next((g for g in plan.get("guests", []) if g.get("id") == GUEST_ID), None)
        self.proof(
            "D2",
            label2 is not None and guest is not None and guest.get("name") == GUEST_NAME
            and guest.get("dish") == GUEST_DISH and guest.get("email") == "m***@example.com",
            f"label={label2}; tools={[t.get('tool') for t in tools2]}; "
            f"plan guest={guest}")

        # D3: a real checkpoint (plus the validated soul's journal hash, before)
        self.data["keep_home"]["sha256_before_checkpoint"] = \
            self.file_hash(str(Path(a.keep_home) / JOURNAL))
        out = self.sprite_all("checkpoint", "create", "-s", a.sprite, "--comment", "m5 demo")
        version = parse_checkpoint_version(out)
        listing = self.sprite_all("checkpoint", "list", "-s", a.sprite, check=False)
        listed = bool(version) and version is not None and re.search(
            rf"(?:^|\s){re.escape(version)}(?=\s|$)", listing or "", re.M) is not None
        ins_cp = self.inspect()
        self.data["checkpoint_id"] = version
        self.data["checkpoint_snapshot"] = {"local": ins_cp["local"],
                                            "external": ins_cp["external"]}
        cp_seqs = list(ins_cp["local"]["seqs"])
        cp_ids = [e["id"] for e in ins_cp["local"]["events"]]
        self.proof(
            "D3",
            listed and version is not None,
            f"version={version}; listed={listed}; local seqs at checkpoint {cp_seqs}; "
            f"external seqs {ins_cp['external']['seqs']}; "
            f"keep-home sha256 (before) {self.data['keep_home']['sha256_before_checkpoint']}")
        if not version:
            raise RuntimeError("could not read the checkpoint version from "
                               "`sprite checkpoint create`")

        # D4: a note that must survive the rollback (it goes to external memory)
        r4 = self.chat(WALNUT_NOTE, "D4")
        ins1 = self.inspect()
        loc1 = {e["seq"]: e["id"] for e in ins1["local"]["events"]}
        ext1 = {e["id"] for e in ins1["external"]["events"]}
        a4 = loc1.get(r4["state"]["seq"])
        self.proof(
            "D4",
            a4 is not None and a4 in ext1,
            f"seq {r4['state']['seq']} id {a4}; local seqs {ins1['local']['seqs']}; "
            f"external seqs {ins1['external']['seqs']}")

        # D5: send the invitations (mock delivery, through a tool call)
        def rest_send_invites():
            return {"ok": True, **self.api("/api/invites/send", post=True)}

        label5, tools5 = self.chat_tool("D5", SEND_PROMPTS, ("send_invites",),
                                        rest_send_invites)
        payload5 = (tools5[0].get("result") or {}) if tools5 else {}
        invite5 = next((x for x in payload5.get("results", [])
                        if x.get("guest_id") == GUEST_ID), {})
        self.proof(
            "D5",
            label5 is not None and payload5.get("delivery") == "mock"
            and invite5.get("status") == "sent",
            f"label={label5}; delivery={payload5.get('delivery')}; result={invite5}")

        # D6: the ledger and exactly one mock outbox entry
        actions = self.api("/api/actions").get("actions", [])
        rec6 = next((x for x in actions if x.get("key") == invite_key), {})
        ins6 = self.inspect()
        outbox6 = ((ins6["external"].get("docs") or {}).get("outbox")
                   or {}).get("messages") or []
        done_at_d6 = rec6.get("done_at")
        self.proof(
            "D6",
            rec6.get("status") == "done" and rec6.get("attempt") == 1 and bool(done_at_d6)
            and len(outbox6) == 1,
            f"ledger {invite_key}: status={rec6.get('status')} attempt={rec6.get('attempt')} "
            f"done_at={done_at_d6}; outbox entries={len(outbox6)}; "
            f"inspector actions={len(ins6['external'].get('actions', []))}")
        self.data["ledger"]["d6"] = rec6
        self.data["ledger"]["d6_outbox_count"] = len(outbox6)
        self.data["local_journal"]["before_restore"] = ins6["local"]
        self.data["external_memory"]["before_restore"] = ins6["external"]
        cp_max = max(cp_seqs, default=0)
        post_events = [e for e in ins6["local"]["events"] if e["seq"] > cp_max]
        post_ids = [e["id"] for e in post_events]
        post_seqs = [e["seq"] for e in post_events]

        # D7: RESTORE. The demo disk goes back; the validated soul's journal must not move.
        prev = self.process_marker()
        self.sprite("restore", "-s", a.sprite, version, timeout=600)
        s2 = self.wait_new_process(prev, "restore")
        ins2 = self.inspect()
        self.data["keep_home"]["sha256_after_restore"] = \
            self.file_hash(str(Path(a.keep_home) / JOURNAL))
        loc2_ids = {e["id"] for e in ins2["local"]["events"]}
        gone = [i for i in post_ids if i not in loc2_ids]
        kept = [i for i in cp_ids if i in loc2_ids]
        kh = self.data["keep_home"]
        self.data["local_journal"]["after_restore"] = ins2["local"]
        self.data["external_memory"]["after_restore"] = ins2["external"]
        self.proof(
            "D7",
            bool(post_ids) and len(gone) == len(post_ids) and len(kept) == len(cp_ids)
            and kh["sha256_before_checkpoint"] is not None
            and kh["sha256_before_checkpoint"] == kh["sha256_after_restore"],
            f"post-checkpoint events erased: {len(gone)}/{len(post_ids)}; "
            f"checkpoint events kept: {len(kept)}/{len(cp_ids)}; "
            f"local seqs now {ins2['local']['seqs']}; keep-home sha256 "
            f"{kh['sha256_before_checkpoint']} -> {kh['sha256_after_restore']}")

        # D8: detection
        rb = s2["rollback"]
        lost_seqs = sorted(i["seq"] for i in rb.get("lost", []))
        self.proof(
            "D8",
            s2["memory"]["boot"] == "ROLLED_BACK" and bool(rb.get("detected"))
            and s2["mood"] == "SHOOK" and lost_seqs == sorted(post_seqs),
            f"boot={s2['memory']['boot']} mood={s2['mood']} detected={rb.get('detected')} "
            f"lost={lost_seqs} (expected {sorted(post_seqs)}); speech={s2['speech']!r}")

        # D9: external memory still has the erased events; the reply recalls them
        r9 = self.chat(RECALL_PROMPT, "D9")
        ins3 = self.inspect()
        ext3 = {e["id"] for e in ins3["external"]["events"]}
        self.proof(
            "D9",
            all(i in ext3 for i in post_ids),
            f"erased ids still external: {sum(i in ext3 for i in post_ids)}/{len(post_ids)}")
        self.wording(
            "D9b",
            "walnut" in str(r9["reply"]).lower(),
            f"reply={r9['reply']!r} (wording check: PASS/WARN, never FAIL)")
        self.data["recovered_conversation"] = self.api("/api/history")["messages"]

        # D10: the second send is refused
        label10, tools10 = self.chat_tool("D10", RESEND_PROMPTS, ("send_invites",),
                                         rest_send_invites)
        payload10 = (tools10[0].get("result") or {}) if tools10 else {}
        invite10 = next((x for x in payload10.get("results", [])
                         if x.get("guest_id") == GUEST_ID), {})
        self.proof(
            "D10",
            label10 is not None and invite10.get("status") == "already_done",
            f"label={label10}; result={invite10}")

        # D11: duplicate prevention (ledger identical, no second delivery)
        actions2 = self.api("/api/actions").get("actions", [])
        rec11 = next((x for x in actions2 if x.get("key") == invite_key), {})
        ins11 = self.inspect()
        outbox11 = ((ins11["external"].get("docs") or {}).get("outbox")
                    or {}).get("messages") or []
        self.proof(
            "D11",
            rec11.get("done_at") == done_at_d6 and rec11.get("attempt") == 1
            and len(outbox11) == 1,
            f"done_at {rec11.get('done_at')} == D6 {done_at_d6}; attempt={rec11.get('attempt')}; "
            f"outbox entries={len(outbox11)}")
        self.data["duplicate_prevention"] = {
            "ledger_key": invite_key, "done_at_d6": done_at_d6,
            "done_at_d11": rec11.get("done_at"), "attempt": rec11.get("attempt"),
            "outbox_count": len(outbox11)}
        restores_count = len(ins11["external"]["restores"])
        lessons = ins11["external"]["lessons"]

        # D12: a restart is a clean cold wake, not another rewind
        prev = self.process_marker()
        self.on("sprite-env", "services", "restart", "gus")
        s4 = self.wait_new_process(prev, "service restart")
        ins4 = self.inspect()
        self.proof(
            "D12",
            s4["memory"]["boot"] == "COLD_WAKE" and s4["rollback"]["detected"] is False
            and len(ins4["external"]["restores"]) == restores_count
            and ins4["external"]["lessons"] == lessons,
            f"boot={s4['memory']['boot']} detected={s4['rollback']['detected']} "
            f"mood={s4['mood']} restores={len(ins4['external']['restores'])} "
            f"(expected {restores_count}) lessons={len(ins4['external']['lessons'])} "
            f"(unchanged: {ins4['external']['lessons'] == lessons})")
        return self.ok()

    # -- evidence (contract §2: Markdown + JSON, redacted) -----------------------
    def write(self, path: Path) -> None:
        ok = self.ok()
        self.data["proofs"] = [{"id": p, "title": PROOF_TITLES.get(p, ""),
                               "status": s, "detail": d}
                               for p, s, d in self.results]
        lines = [
            f"# M5 demo evidence: {'ALL PROOFS PASS' if ok else 'FAILED'}", "",
            f"- Sprite: `{self.a.sprite}`  soul: `{self.a.soul}`  "
            f"deployed SHA: `{self.data.get('deployed_sha')}`  "
            f"checkpoint: `{self.data.get('checkpoint_id')}`",
            f"- Mode: {'REHEARSAL (fake sprite)' if self.data['rehearsal'] else 'real infrastructure'}"
            f"; real email stayed IMPOSSIBLE (MockMailer)", "",
            "## Real infrastructure vs mock", "",
            "| Part | Real or mock |", "|---|---|",
            *[f"| {k} | {v} |" for k, v in self.data["real_vs_mock"].items()], "",
            "| Proof | Result | Detail |", "|---|---|---|",
            *[f"| {p} {PROOF_TITLES.get(p, '')} | {s} | {d.replace('|', '/')} |"
             for p, s, d in self.results], "",
            "## Ledger and duplicate prevention", "",
            "```json",
            json.dumps({"ledger": self.data["ledger"],
                        "duplicate_prevention": self.data["duplicate_prevention"],
                        "keep_home": self.data["keep_home"]}, indent=2),
            "```", "",
            "## Transcript (every model reply and tool call, verbatim)", "",
            "```text", *self.log, "```", "",
        ]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(redact("\n".join(lines), self.a.gateway, self.org))
        json_path = path.with_suffix(".json")
        json_path.write_text(json.dumps(redact_obj(self.data, self.a.gateway, self.org), indent=2))
        print(f"\nevidence written to {path} and {json_path}")


def main() -> int:
    ap = argparse.ArgumentParser(description="M5 release demo (contract docs/M5_CONTRACT.md)")
    ap.add_argument("--sprite", required=True)
    ap.add_argument("--soul", required=True, help="the DEMO SOUL_NAME the Sprite was deployed with")
    ap.add_argument("--gus-home", required=True,
                    help="the demo GUS_HOME (e.g. /home/sprite/.gus-demo; never the validated /home/sprite/.gus)")
    ap.add_argument("--gateway", required=True, help="Upstash connector gateway URL")
    ap.add_argument("--keep-home", default="/home/sprite/.gus",
                    help="the VALIDATED soul's GUS_HOME, hashed before the checkpoint and after the restore")
    ap.add_argument("--evidence", default=None)
    ap.add_argument("--yes-real-restore", action="store_true",
                    help="actually create a checkpoint and RESTORE the Sprite (destructive for the Sprite's disk)")
    ap.add_argument("--sprite-bin", default="sprite")
    ap.add_argument("--allow-rest-fallback", action="store_true",
                    help="when the LLM does not call the expected tool after two attempts, "
                         "use the REST endpoint and label the step 'REST FALLBACK (not the LLM)'")
    ap.add_argument("--poll-s", type=float, default=2.0)
    a = ap.parse_args()
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    evidence = Path(a.evidence or f"docs/evidence/m5-{stamp}.md")
    r = Run(a)
    try:
        ok = r.run()
    except Exception as e:  # noqa: BLE001 - record the failure in the evidence
        r.note(f"ABORTED: {e}")
        ok = False
    r.write(evidence)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
