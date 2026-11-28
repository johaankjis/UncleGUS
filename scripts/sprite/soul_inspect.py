#!/usr/bin/env python3
"""Run INSIDE the Sprite: dump Gus's LOCAL journal and his EXTERNAL memory side by side.

    python3 soul_inspect.py --gateway URL --soul NAME [--home /home/sprite/.gus]

Prints one JSON object:
  local:    seqs + ids from <home>/journal.jsonl, the synced watermark
  external: seq key, event seqs + ids + kinds (soul:<name>:events), restores, lessons
External memory is read through the Sprites gateway with single-command REST calls
(read-only commands: GET HKEYS HMGET LRANGE). Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path


def cmd(gateway: str, *args):
    req = urllib.request.Request(gateway.rstrip("/") + "/", data=json.dumps(list(args)).encode(),
                                 method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            payload = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{args[0]} -> HTTP {e.code}: {e.read()[:300]!r}")
    if "error" in payload:
        raise SystemExit(f"{args[0]} -> {payload['error']}")
    return payload["result"]


def local_view(home: Path) -> dict:
    events = []
    try:
        for line in (home / "journal.jsonl").read_text().splitlines():
            try:
                ev = json.loads(line)
                events.append({"seq": ev["seq"], "id": ev["id"], "kind": ev["kind"]})
            except (ValueError, KeyError, TypeError):
                continue  # torn line: spritesoul skips it too
    except OSError:
        pass
    synced = None
    try:
        synced = int((home / "synced").read_text().strip())
    except (OSError, ValueError):
        pass
    return {"home": str(home), "events": events, "seqs": [e["seq"] for e in events], "synced": synced}


def external_view(gateway: str, soul: str) -> dict:
    k = f"soul:{soul}:"
    seqs = sorted(int(s) for s in (cmd(gateway, "HKEYS", k + "events") or []))
    events = []
    if seqs:
        vals = cmd(gateway, "HMGET", k + "events", *[str(s) for s in seqs])
        for s, raw in zip(seqs, vals):
            try:
                ev = json.loads(raw)
                events.append({"seq": s, "id": ev["id"], "kind": ev["kind"]})
            except (ValueError, KeyError, TypeError):
                events.append({"seq": s, "id": None, "kind": "?"})
    restores = [json.loads(r) for r in (cmd(gateway, "LRANGE", k + "restores", "0", "-1") or [])]
    return {
        "seq_key": cmd(gateway, "GET", k + "seq"),
        "heartbeat": cmd(gateway, "GET", k + "heartbeat"),
        "boot": cmd(gateway, "GET", k + "boot"),
        "events": events,
        "seqs": seqs,
        "restores": restores,
        "lessons": cmd(gateway, "LRANGE", k + "lessons", "0", "-1") or [],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gateway", required=True)
    ap.add_argument("--soul", required=True)
    ap.add_argument("--home", default=str(Path.home() / ".gus"))
    a = ap.parse_args()
    print(json.dumps({"soul": a.soul, "local": local_view(Path(a.home)),
                      "external": external_view(a.gateway, a.soul)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
