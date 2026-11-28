#!/usr/bin/env python3
"""Run INSIDE a Fly Sprite: verify the Upstash Redis connector before deploying Gus.

    python3 preflight_gateway.py                 # discover the connector, probe it
    python3 preflight_gateway.py --gateway URL   # probe a known gateway URL

Standard library only (works before any pip install). Checks, in order:
  1. GET https://api.sprites.dev/v1/gateway/list answers (we are inside a Sprite,
     the gateway knows us) and lists an Upstash connector; prints its base URL.
  2. Single-command REST through the gateway: SET (with 300 s expiry), GET, DEL on
     a throwaway key `spritesoul:preflight:<random>` -- proves read AND write
     (a Read Only Upstash token fails here).
  3. Whether POST {gateway}/pipeline is proxied (spritesoul's UpstashRedis
     pipeline="auto" decides the same way; this just reports it up front).
Exit status 0 only if 1 and 2 pass. Prints a JSON summary on the last line.
No credentials are read or printed: the gateway injects them.
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import urllib.error
import urllib.request

LIST_URL = "https://api.sprites.dev/v1/gateway/list"


def http(method: str, url: str, body=None, timeout: float = 10.0):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            status = r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return None, f"transport error: {e}"
    try:
        return status, json.loads(raw.decode() or "null")
    except ValueError:
        return status, raw.decode(errors="replace")[:500]


def find_upstash(listing) -> list[str]:
    """Gateway base URLs of Upstash connectors in the (partly documented) list.

    Only a dict whose OWN scalar fields mention upstash counts (not a wrapper that
    merely contains one), and its URL must be a gateway URL: `gateway_base_url`,
    or any field whose value contains /v1/gateway/. Entries that are available but
    not configured (they carry a setup_url instead) are ignored."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            scalars = {k: v for k, v in node.items() if isinstance(v, (str, int, float, bool))}
            if "upstash" in json.dumps(scalars).lower():
                url = node.get("gateway_base_url")
                if not (isinstance(url, str) and url.startswith("http")):
                    url = next((v for v in scalars.values()
                                if isinstance(v, str) and v.startswith("http") and "/v1/gateway/" in v),
                               None)
                if isinstance(url, str) and url.startswith("http"):
                    found.append(url)
            for v in node.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(listing)
    return list(dict.fromkeys(found))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gateway", help="Upstash gateway base URL (skip discovery)")
    args = ap.parse_args()
    summary: dict = {"ok": False}

    print("== 1. gateway list")
    gateway = args.gateway
    if gateway:
        summary["list_status"] = None
        print("   skipped (--gateway given)")
    else:
        status, listing = http("GET", LIST_URL)
        summary["list_status"] = status
        if status != 200:
            print(f"   FAIL: {LIST_URL} -> {status} {listing!r}")
            print("   (401 means this is not running inside a Sprite, or the Sprite has no access)")
            print(json.dumps(summary))
            return 1
        print(json.dumps(listing, indent=2)[:4000])
        hits = find_upstash(listing)
        if not hits:
            print("   FAIL: no configured Upstash connector visible to this Sprite.")
            print("   Check the connector exists and its access policy matches this Sprite's name.")
            print(json.dumps(summary))
            return 1
        gateway = hits[0]
        if len(hits) > 1:
            print(f"   note: {len(hits)} Upstash connectors visible; using the first. Pass --gateway to choose.")
    gateway = gateway.rstrip("/")
    summary["gateway"] = gateway
    print(f"   Upstash gateway: {gateway}")

    print("== 2. single-command REST (write + read)")
    key = f"spritesoul:preflight:{secrets.token_hex(6)}"
    steps = [
        (["SET", key, "ok", "EX", "300"], "OK"),
        (["GET", key], "ok"),
        (["DEL", key], 1),
    ]
    single_ok = True
    for cmd, expected in steps:
        st, payload = http("POST", gateway + "/", cmd)
        got = payload.get("result") if isinstance(payload, dict) else None
        good = st == 200 and isinstance(payload, dict) and "error" not in payload and got == expected
        print(f"   {'ok ' if good else 'FAIL'} {cmd[0]:<4} -> HTTP {st} {payload!r}")
        single_ok &= good
    summary["single_command_ok"] = single_ok
    if not single_ok:
        print("   Writes need the Upstash STANDARD REST token in the connector (not Read Only).")

    print("== 3. /pipeline support (informational)")
    st, payload = http("POST", gateway + "/pipeline", [["GET", "spritesoul:pipeline-probe"]])
    pipeline_ok = (st == 200 and isinstance(payload, list) and len(payload) == 1
                   and isinstance(payload[0], dict) and "result" in payload[0])
    summary["pipeline_supported"] = pipeline_ok
    summary["pipeline_probe"] = {"status": st, "payload": payload if isinstance(payload, (list, dict)) else str(payload)}
    print(f"   /pipeline -> HTTP {st} {payload!r}")
    print(f"   => {'pipelines proxied' if pipeline_ok else 'NOT proxied: use REDIS_PIPELINE=off (auto detects this too)'}")

    summary["ok"] = bool(single_ok)
    print(json.dumps(summary))
    return 0 if single_ok else 1


if __name__ == "__main__":
    sys.exit(main())
