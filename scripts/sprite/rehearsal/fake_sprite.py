#!/usr/bin/env python3
"""REHEARSAL ONLY: a fake `sprite` CLI so validate_m3a.py can be dry-run on one machine.

    export FAKE_SPRITE_ROOT=$(mktemp -d)
    fake_sprite.py setup [--no-pipeline | --connector]   # fake Upstash + Gus on 127.0.0.1:8080
    (--connector: path-style Fly connector emulation at a /v1/gateway/ URL)
    validate_m3a.py --sprite-bin scripts/sprite/rehearsal/fake_sprite.py ... --yes-real-restore
    fake_sprite.py teardown

Emulates only what validate_m3a.py uses: `exec -s S [--env ..] -- argv` (with
/home/sprite mapped into FAKE_SPRITE_ROOT, and `sprite-env services list|restart`),
`info`, `checkpoint create|list`, `restore`. A "checkpoint" is a directory copy and a
"restore" stops Gus, puts the copy back and starts him again. This exercises the
scripts and the HTTP REST client end to end; it is NOT Fly Sprite validation.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
ROOT = Path(os.environ.get("FAKE_SPRITE_ROOT", "/tmp/fake-sprite"))
HOME = ROOT / "home"
UP_PORT = int(os.environ.get("FAKE_UPSTASH_PORT", "18790"))
GATEWAY = f"http://127.0.0.1:{UP_PORT}"
CFG = ROOT / "config.json"


def cfg() -> dict:
    return json.loads(CFG.read_text())


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _wait_http(url: str, tries: int = 100) -> None:
    for _ in range(tries):
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:  # noqa: BLE001
            time.sleep(0.1)
    raise SystemExit(f"{url} did not come up")


def _python() -> str:
    """A python that can run Gus (uvicorn): the repo venv, else $FAKE_PYTHON,
    else the interpreter running this script (a checkout may have no .venv)."""
    venv_py = REPO / ".venv/bin/python"
    if venv_py.exists():
        return str(venv_py)
    return os.environ.get("FAKE_PYTHON") or sys.executable


def start_gus() -> None:
    c = cfg()
    env = dict(os.environ, MOCK_CONNECTORS="0", REDIS_GATEWAY=c.get("gateway", GATEWAY), SOUL_NAME=c["soul"],
               GUS_HOME=str(c.get("gus_home", HOME / ".gus")), REDIS_PIPELINE=c.get("pipeline", "auto"),
               GUS_GROGGY_S="0")
    env.pop("OLLAMA_GATEWAY", None)
    log = open(ROOT / "gus.log", "a")
    p = subprocess.Popen([_python(), "-m", "uvicorn", "gus.main:app",
                          "--host", "127.0.0.1", "--port", "8080", "--log-level", "warning"],
                         cwd=REPO, env=env, stdout=log, stderr=log, start_new_session=True)
    (ROOT / "gus.pid").write_text(str(p.pid))
    _wait_http("http://127.0.0.1:8080/api/health")


def stop_gus() -> None:
    pidf = ROOT / "gus.pid"
    if pidf.exists():
        pid = int(pidf.read_text())
        if _alive(pid):
            os.killpg(pid, signal.SIGTERM)
            for _ in range(50):
                if not _alive(pid):
                    break
                time.sleep(0.1)
        pidf.unlink()


def setup(args: list[str]) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    (HOME / "uncle-gus").mkdir(parents=True, exist_ok=True)
    (ROOT / "checkpoints").mkdir(exist_ok=True)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    (HOME / "uncle-gus" / "DEPLOYED_SHA").write_text(sha + "\n")
    shutil.copy(REPO / "scripts/sprite/soul_inspect.py", HOME / "soul_inspect.py")
    soul = f"gus_rehearsal_{int(time.time())}"
    gateway = GATEWAY + ("/v1/gateway/upstash/rehearsal" if "--connector" in args else "")
    # A demo run uses a separate GUS_HOME (contract docs/M5_CONTRACT.md §1); unset = the old default.
    gus_home = os.environ.get("FAKE_GUS_HOME") or str(HOME / ".gus")
    CFG.write_text(json.dumps({"soul": soul, "pipeline": "auto", "n": 0, "gateway": gateway,
                               "gus_home": gus_home}))
    up = subprocess.Popen([_python(), str(Path(__file__).with_name("fake_upstash.py")),
                           "--port", str(UP_PORT), "--data", str(ROOT / "upstash.json"), *args],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    (ROOT / "upstash.pid").write_text(str(up.pid))
    time.sleep(0.5)
    start_gus()
    print(json.dumps({"soul": soul, "gateway": gateway, "root": str(ROOT)}))


def teardown() -> None:
    stop_gus()
    pidf = ROOT / "upstash.pid"
    if pidf.exists():
        pid = int(pidf.read_text())
        if _alive(pid):
            os.killpg(pid, signal.SIGTERM)
        pidf.unlink()


def remap(arg: str) -> str:
    return arg.replace("/home/sprite", str(HOME))


def do_exec(argv: list[str]) -> int:
    if argv[:2] == ["sprite-env", "services"]:
        if argv[2] == "list":
            pid = int((ROOT / "gus.pid").read_text()) if (ROOT / "gus.pid").exists() else 0
            print(f"gus  {'running' if pid and _alive(pid) else 'stopped'}  (rehearsal)")
            return 0
        if argv[2] == "restart" and argv[3] == "gus":
            stop_gus()
            start_gus()
            return 0
        print(f"unsupported in rehearsal: {argv}", file=sys.stderr)
        return 2
    p = subprocess.run([remap(a) for a in argv])
    return p.returncode


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 2
    sub = args[0]
    if sub == "setup":
        setup(args[1:])
        return 0
    if sub == "teardown":
        teardown()
        return 0
    if sub == "exec":
        rest = args[args.index("--") + 1:]
        return do_exec(rest)
    if sub == "info":
        print("url: http://127.0.0.1:8080 (REHEARSAL, not a Sprite)")
        return 0
    if sub == "checkpoint" and args[1] == "create":
        c = cfg()
        c["n"] += 1
        CFG.write_text(json.dumps(c))
        v = f"v{c['n']}"
        shutil.copytree(HOME, ROOT / "checkpoints" / v)
        print(f"Checkpoint created: {v}")
        return 0
    if sub == "checkpoint" and args[1] in ("list", "ls"):
        for d in sorted((ROOT / "checkpoints").iterdir()):
            print(d.name)
        return 0
    if sub == "restore":
        v = args[-1]
        stop_gus()
        shutil.rmtree(HOME)
        shutil.copytree(ROOT / "checkpoints" / v, HOME)
        start_gus()
        print(f"Restoring {v} (rehearsal)")
        return 0
    print(f"unsupported in rehearsal: {args}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
