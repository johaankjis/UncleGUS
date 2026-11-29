#!/usr/bin/env python3
"""Run INSIDE the Sprite: dump Gus's LOCAL journal and his EXTERNAL memory side by side.

    python3 soul_inspect.py --gateway URL --soul NAME [--home /home/sprite/.gus]

Prints one JSON object:
  local:    seqs + ids from <home>/journal.jsonl, the synced watermark
  external: seq key, event seqs + ids + kinds (soul:<name>:events), restores, lessons
External memory is read through the Sprites gateway with single-command REST calls
(read-only commands: GET HGETALL HGET LRANGE). Also reports the durable action
ledger (soul:<name>:actions) and the plan + outbox documents (soul:<name>:docs).
Standard library only. Wire as in
spritesoul.UpstashRedis wire="auto": path-style (POST {gw}/<cmd>/<arg>/...) for a
/v1/gateway/ URL (the Fly connector rejects the JSON wire and HKEYS), else the JSON
wire (POST {gw}/ with ["CMD", ...]); --wire overrides.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


WIRE = "auto"


def wire_for(gateway: str) -> str:
    if WIRE != "auto":
        return WIRE
    return "path" if "/v1/gateway/" in urllib.parse.urlsplit(gateway).path else "json"


def cmd(gateway: str, *args):
    gateway = gateway.rstrip("/")
    if wire_for(gateway) == "json":
        url, data, ctype = gateway + "/", json.dumps(list(args)).encode(), "application/json"
    else:  # read-only commands here have at most 3 args; keys stay in the path
        parts, data, ctype = [str(a) for a in args[1:]], None, None
        if len(parts) >= 2:
            parts, data, ctype = parts[:-1], parts[-1].encode(), "text/plain; charset=utf-8"
        url = "/".join([gateway, str(args[0]).lower()] + [urllib.parse.quote(a, safe="") for a in parts])
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": ctype} if ctype else {})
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


def _hgetall(gateway: str, key: str) -> list[tuple[str, str]]:
    flat = cmd(gateway, "HGETALL", key) or []
    return list(flat.items()) if isinstance(flat, dict) else list(zip(flat[::2], flat[1::2]))


def actions_view(gateway: str, soul: str) -> list:
    """The durable action ledger (soul:<name>:actions), parsed records."""
    actions = []
    for field, raw in _hgetall(gateway, f"soul:{soul}:actions"):
        try:
            rec = json.loads(raw)
        except ValueError:
            rec = {"key": field, "status": "unparsable"}
        if isinstance(rec, dict):
            actions.append(rec)
    actions.sort(key=lambda r: (str(r.get("started_at") or ""), str(r.get("key") or "")))
    return actions


def docs_view(gateway: str, soul: str) -> dict:
    """The plan and outbox documents (soul:<name>:docs), or None per name."""
    docs = {}
    for name in ("plan", "outbox"):
        raw = cmd(gateway, "HGET", f"soul:{soul}:docs", name)
        try:
            docs[name] = json.loads(raw) if raw else None
        except ValueError:
            docs[name] = None
    return docs


def external_view(gateway: str, soul: str) -> dict:
    k = f"soul:{soul}:"
    flat = cmd(gateway, "HGETALL", k + "events") or []
    pairs = flat.items() if isinstance(flat, dict) else zip(flat[::2], flat[1::2])
    events = []
    for s, raw in sorted(((int(f), v) for f, v in pairs), key=lambda p: p[0]):
        try:
            ev = json.loads(raw)
            events.append({"seq": s, "id": ev["id"], "kind": ev["kind"]})
        except (ValueError, KeyError, TypeError):
            events.append({"seq": s, "id": None, "kind": "?"})
    seqs = [e["seq"] for e in events]
    restores = [json.loads(r) for r in (cmd(gateway, "LRANGE", k + "restores", "0", "-1") or [])]
    return {
        "seq_key": cmd(gateway, "GET", k + "seq"),
        "heartbeat": cmd(gateway, "GET", k + "heartbeat"),
        "boot": cmd(gateway, "GET", k + "boot"),
        "events": events,
        "seqs": seqs,
        "restores": restores,
        "lessons": cmd(gateway, "LRANGE", k + "lessons", "0", "-1") or [],
        "actions": actions_view(gateway, soul),
        "docs": docs_view(gateway, soul),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gateway", required=True)
    ap.add_argument("--soul", required=True)
    ap.add_argument("--home", default=str(Path.home() / ".gus"))
    ap.add_argument("--wire", choices=("auto", "path", "json"), default="auto")
    a = ap.parse_args()
    global WIRE
    WIRE = a.wire
    print(json.dumps({"soul": a.soul, "local": local_view(Path(a.home)),
                      "external": external_view(a.gateway, a.soul)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
