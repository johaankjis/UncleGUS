#!/usr/bin/env python3
"""M3A: prove spritesoul on a REAL Fly Sprite with a REAL checkpoint + restore.

Run on your machine (needs the `sprite` CLI, logged in) AFTER deploy.sh:

    scripts/sprite/validate_m3a.py --sprite uncle-gus-m3a --soul gus_m3a_<stamp> \
        --gateway https://api.sprites.dev/v1/gateway/... --yes-real-restore

Without --yes-real-restore it only prints the plan (no checkpoint, no restore).
Every step talks to the Sprite through `sprite exec` (Gus's API on 127.0.0.1:8080
inside the VM) and reads external memory through the Upstash connector with
soul_inspect.py on the Sprite. Writes a Markdown evidence report (--evidence).

Proofs (each asserted, PASS/FAIL in the report):
  P1 Gus runs on a real Fly Sprite          P5 restore removes those local events
  P2 external memory goes through Upstash   P6 Gus detects the rollback, names the lost events
  P3 a real Sprite checkpoint is created    P7 external memory and lessons survive
  P4 Gus records additional events          P8 a restart does not duplicate the report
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


class Run:
    def __init__(self, a):
        self.a = a
        self.log: list[str] = []
        self._combined = False
        self.results: list[tuple[str, bool, str]] = []

    # -- plumbing ---------------------------------------------------------------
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

    def api(self, path: str, body: dict | None = None) -> dict:
        argv = ["curl", "-sS", "--fail", "--max-time", "60", f"http://127.0.0.1:8080{path}"]
        if body is not None:
            argv += ["-H", "content-type: application/json", "-d", json.dumps(body)]
        return json.loads(self.on(*argv))

    def inspect(self) -> dict:
        return json.loads(self.on("python3", "/home/sprite/soul_inspect.py", "--gateway",
                                  self.a.gateway, "--soul", self.a.soul, "--home", self.a.gus_home))

    def note(self, text: str) -> None:
        print(text)
        self.log.append(text)

    def proof(self, pid: str, ok: bool, detail: str) -> None:
        self.results.append((pid, bool(ok), detail))
        self.note(f"[{'PASS' if ok else 'FAIL'}] {pid}: {detail}")

    def chat(self, text: str) -> dict:
        r = self.api("/api/chat", {"message": text})
        self.note(f"   chat seq={r['state']['seq']} mood={r['mood']} reply={r['reply']!r}")
        return r

    def process_marker(self) -> tuple[str, str | None]:
        """(awake_since, soul boot id) of the Gus process answering right now."""
        s = self.api("/api/state")
        try:
            boot = self.inspect()["external"].get("boot")
        except Exception:  # noqa: BLE001
            boot = None
        return s["awake_since"], boot

    def wait_new_process(self, prev: tuple[str, str | None], what: str, tries: int = 90) -> dict:
        """Poll until a NEW Gus process answers: its awake_since is later than the previous
        process's own awake_since (that one started seconds/minutes ago, so second precision
        cannot hide a fast restart), or the soul's boot id in Upstash changed (every
        successful startup reconcile writes a fresh one). Right after `sprite restore` or a
        restart returns, the old process may still answer: that is not accepted."""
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
                    # A new process wrote a fresh boot id, but `s` above may have come from
                    # the OLD process (restore is async): read the state again, from the new one.
                    return self.api("/api/state")
            except Exception as e:  # noqa: BLE001 - the VM is restarting
                last = f"error: {str(e).splitlines()[0][:160]}"
            self.note(f"   waiting for a new Gus process after {what}: {last}")
            time.sleep(self.a.poll_s)
        raise RuntimeError(f"no new Gus process after {what}; last seen: {last}")

    # -- the demonstration ----------------------------------------------------------
    def run(self) -> bool:
        a = self.a
        self.note(f"# M3A real Sprite validation\n\nsprite={a.sprite} soul={a.soul} "
                  f"started={dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}")

        # P1: a real Sprite
        sha = self.on("cat", "/home/sprite/uncle-gus/DEPLOYED_SHA", check=False).strip()
        osrel = self.on("bash", "-c", "uname -a; grep PRETTY_NAME /etc/os-release; hostname")
        svc = self.on("sprite-env", "services", "list", check=False)
        info = self.sprite("info", "-s", a.sprite, check=False)
        s0 = self.api("/api/state")
        # A real Sprite has a *.sprites.app URL; the local rehearsal shim does not, so a
        # rehearsal can never report P1 as passed.
        real = bool(re.search(r"https://[\w.-]+\.sprites\.app", info))
        url = next((m.group(0) for m in [re.search(r"https://[\w.-]+\.sprites\.app\S*", info)] if m), None)
        self.proof("P1 runs on a real Fly Sprite", real and "gus" in svc and s0.get("mood") is not None,
                   f"deployed {sha or '?'}; {osrel.strip().splitlines()[0][:100]}; "
                   f"gus service listed: {'gus' in svc}; sprites.app URL: {url or 'NONE'}")

        # P2: external memory through the Upstash connector
        mem = s0.get("memory", {})
        self.proof("P2a memory backend is Upstash via the gateway",
                   mem.get("backend") == "upstash" and mem.get("external") is True and s0["degraded"] is False,
                   f"memory={mem} degraded={s0['degraded']}")
        before = self.chat("Before the checkpoint: turkey or ham this year?")
        ins0 = self.inspect()
        ext_ids = {e["id"] for e in ins0["external"]["events"]}
        loc = {e["seq"]: e["id"] for e in ins0["local"]["events"]}
        a_id = loc.get(before["state"]["seq"])
        self.proof("P2b event written through the connector is in Upstash",
                   a_id is not None and a_id in ext_ids,
                   f"seq {before['state']['seq']} id {a_id} present externally: {a_id in ext_ids}; "
                   f"external seqs {ins0['external']['seqs']}")
        restores_before = len(ins0["external"]["restores"])
        lessons_before = len(ins0["external"]["lessons"])

        if not a.yes_real_restore:
            self.note("\n--yes-real-restore not given: stopping before the checkpoint (plan only).")
            self.note(PLAN)
            return all(ok for _, ok, _ in self.results)

        # P3: a real checkpoint
        out = self.sprite_all("checkpoint", "create", "-s", a.sprite, "--comment",
                              f"m3a before-dinner {a.soul}")
        m = (re.search(r"Checkpoint created:\s*(v\d+)\b", out)
             or re.search(r"(?:^|\s)(v\d+)(?=\s|$)", out, re.M))
        version = m.group(1) if m else None
        listing = self.sprite_all("checkpoint", "list", "-s", a.sprite, check=False)
        listed = bool(version) and re.search(rf"(?:^|\s){re.escape(version)}(?=\s|$)", listing, re.M)
        cp_local = self.inspect()["local"]
        self.proof("P3 real Sprite checkpoint created", bool(listed),
                   f"version={version}; listed={bool(listed)}; local seqs at checkpoint {cp_local['seqs']}")
        if not version:
            raise RuntimeError("could not read the checkpoint version from `sprite checkpoint create`")

        # P4: more events after the checkpoint
        b = self.chat("After the checkpoint: write me a poem about gravy")
        c = self.chat("After the checkpoint: who is bringing the pie?")
        ins1 = self.inspect()
        loc1 = {e["seq"]: e["id"] for e in ins1["local"]["events"]}
        erased = {b["state"]["seq"]: loc1.get(b["state"]["seq"]), c["state"]["seq"]: loc1.get(c["state"]["seq"])}
        ext1 = {e["id"] for e in ins1["external"]["events"]}
        self.proof("P4 additional events recorded (local + external)",
                   len(erased) == 2 and all(erased.values()) and all(i in ext1 for i in erased.values())
                   and min(erased) > max(cp_local["seqs"], default=0),
                   f"new seqs {sorted(erased)} ids {list(erased.values())}")

        # P5: a real restore removes them from the disk
        prev = self.process_marker()
        self.sprite("restore", "-s", a.sprite, version, timeout=600)
        s2 = self.wait_new_process(prev, "restore")
        ins2 = self.inspect()
        loc2_ids = {e["id"] for e in ins2["local"]["events"]}
        gone = [i for i in erased.values() if i is not None and i not in loc2_ids]
        kept_cp = [e["id"] for e in cp_local["events"] if e["id"] in loc2_ids]
        # The disk must be the CHECKPOINT's disk: post-checkpoint events gone AND every
        # pre-checkpoint event still there (a wiped disk must not pass).
        self.proof("P5 restore removed the post-checkpoint events from the local journal",
                   all(erased.values()) and a_id is not None and a_id in loc2_ids
                   and len(gone) == len(erased) and len(kept_cp) == len(cp_local["events"]),
                   f"erased ids absent locally: {len(gone)}/{len(erased)}; checkpoint events kept: "
                   f"{len(kept_cp)}/{len(cp_local['events'])}; local seqs now {ins2['local']['seqs']}")

        # P6: detection
        rb = s2["rollback"]
        lost_seqs = sorted(i["seq"] for i in rb["lost"])
        self.proof("P6 Gus detects the rollback and names the erased events",
                   s2["memory"]["boot"] == "ROLLED_BACK" and s2["mood"] == "SHOOK" and rb["detected"]
                   and lost_seqs == sorted(erased),
                   f"boot={s2['memory']['boot']} mood={s2['mood']} lost={[(i['seq'], i['label']) for i in rb['lost']]}; "
                   f"speech={s2['speech']!r}")

        # P7: external memory and lessons survive
        lessons = []
        deadline = time.monotonic() + 30.0  # the lesson is written just after boot
        while time.monotonic() < deadline:
            lessons = self.api("/api/state")["lessons"]
            if len(lessons) > lessons_before:
                break
            time.sleep(self.a.poll_s)
        ins3 = self.inspect()
        ext3 = {e["id"] for e in ins3["external"]["events"]}
        hist = self.api("/api/history")["messages"]
        lost_hist = [m["text"] for m in hist if m.get("lost") and m["role"] == "user"]
        self.proof("P7 external memory and lessons survive the restore",
                   all(i in ext3 for i in erased.values()) and lessons
                   and len(ins3["external"]["lessons"]) > lessons_before
                   and len(lost_hist) == len(erased)
                   and len(ins3["external"]["restores"]) == restores_before + 1,
                   f"erased ids still external: {all(i in ext3 for i in erased.values())}; lessons={lessons}; "
                   f"history lost turns={lost_hist}; restores={len(ins3['external']['restores'])}")

        # P8: restart does not re-report
        prev = self.process_marker()
        self.on("sprite-env", "services", "restart", "gus")
        s4 = self.wait_new_process(prev, "service restart")
        ins4 = self.inspect()
        self.proof("P8 restart does not duplicate the rollback report",
                   s4["memory"]["boot"] == "COLD_WAKE" and s4["rollback"]["detected"] is False
                   and s4["mood"] != "SHOOK"
                   and len(ins4["external"]["restores"]) == restores_before + 1
                   and ins4["external"]["lessons"] == ins3["external"]["lessons"],
                   f"boot={s4['memory']['boot']} detected={s4['rollback']['detected']} mood={s4['mood']} "
                   f"restores={len(ins4['external']['restores'])} lessons={len(ins4['external']['lessons'])}")
        return all(ok for _, ok, _ in self.results)

    def write(self, path: Path, ok: bool) -> None:
        lines = [f"# M3A evidence: {'ALL PROOFS PASS' if ok else 'FAILED'}", "",
                 f"- Sprite: `{self.a.sprite}`  soul: `{self.a.soul}`", "",
                 "| Proof | Result | Detail |", "|---|---|---|"]
        lines += [f"| {p} | {'PASS' if o else 'FAIL'} | {d.replace('|', '/')} |" for p, o, d in self.results]
        lines += ["", "## Transcript", "", "```text", *self.log, "```", ""]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines))
        print(f"\nevidence written to {path}")


def main() -> int:
    ap = argparse.ArgumentParser(description="M3A real Sprite validation")
    ap.add_argument("--sprite", required=True)
    ap.add_argument("--soul", required=True, help="the SOUL_NAME the Sprite was deployed with")
    ap.add_argument("--gateway", required=True, help="Upstash connector gateway URL")
    ap.add_argument("--gus-home", default="/home/sprite/.gus")
    ap.add_argument("--sprite-bin", default="sprite")
    ap.add_argument("--poll-s", type=float, default=2.0)
    ap.add_argument("--evidence", default=None)
    ap.add_argument("--yes-real-restore", action="store_true",
                    help="actually create a checkpoint and RESTORE the Sprite (destructive for the Sprite's disk)")
    a = ap.parse_args()
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    evidence = Path(a.evidence or f"docs/evidence/m3a-{a.sprite}-{stamp}.md")
    r = Run(a)
    try:
        ok = r.run()
    except Exception as e:  # noqa: BLE001 - record the failure in the evidence
        r.note(f"ABORTED: {e}")
        ok = False
    r.write(evidence, ok)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
