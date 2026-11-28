#!/usr/bin/env python3
"""Run INSIDE a Fly Sprite: verify the Upstash Redis connector before deploying Gus.

    python3 preflight_gateway.py                 # discover the connector, probe it
    python3 preflight_gateway.py --gateway URL   # probe a known gateway URL
    python3 preflight_gateway.py --gateway URL --wire json   # force a wire (default auto)

Standard library only (works before any pip install). Checks, in order:
  1. GET https://api.sprites.dev/v1/gateway/list answers (we are inside a Sprite,
     the gateway knows us) and lists an Upstash connector; prints its base URL.
  2. Every Redis command spritesoul's client sends in that wire, on throwaway keys
     (on the connector: HKEYS is emulated with HGETALL, and HSETNX -- rejected by the
     connector -- with an atomic claim `SET <hash>:claim:<field> <value> NX` + HSET, so
     the claim is checked: first SET NX wins, a second cannot overwrite it)
     `spritesoul:preflight:<random>:*`, in the same wire format spritesoul uses
     (see "Wire" below), including a JSON value with quotes, spaces and unicode
     that must round-trip byte for byte. Proves read AND write (a Read Only
     Upstash token fails here). The keys are deleted one by one at the end and read
     back empty; leftover keys make the preflight FAIL (cleanup_ok).
  Access: the connector's access policy must not be allow_all (summary access_ok);
     the raw policy is printed so the name prefix can be checked.
  3. Informational: whether HKEYS and POST {gateway}/pipeline are allowed
     (spritesoul does not need either on the connector).
Exit status 0 only if 1 and 2 pass, cleanup_ok, and access_ok (when listed). Prints a JSON summary on the last line.
No credentials are read or printed: the gateway injects them.

Wire (same rule as spritesoul.UpstashRedis wire="auto"):
  * path (a /v1/gateway/ URL, i.e. the Fly connector): POST {gw}/<cmd lowercase>/<arg>/...
    with every argument but the last percent-encoded in the path; with 2+ arguments the
    last one is the raw request body (Upstash appends the body as the last argument).
    The connector rejects the JSON wire (POST {gw}/ and /pipeline) and HKEYS (403).
  * json (a direct Upstash URL): POST {gw}/ with body ["CMD", ...].
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

LIST_URL = "https://api.sprites.dev/v1/gateway/list"


def http(method: str, url: str, body: bytes | None = None, ctype: str | None = None,
         timeout: float = 10.0):
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Content-Type": ctype} if ctype else {})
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


def wire_for(gateway: str, forced: str) -> str:
    if forced != "auto":
        return forced
    return "path" if "/v1/gateway/" in urllib.parse.urlsplit(gateway).path else "json"


def redis(gateway: str, wire: str, *cmd):
    """One Redis command -> (http status, payload)."""
    if wire == "json":
        return http("POST", gateway + "/", json.dumps(list(cmd)).encode(), "application/json")
    name, args = str(cmd[0]).lower(), [str(a) for a in cmd[1:]]
    body = None
    if len(args) >= 2:
        args, body = args[:-1], args[-1].encode("utf-8")
    path = "/".join([name] + [urllib.parse.quote(a, safe="") for a in args])
    return http("POST", f"{gateway}/{path}", body, "text/plain; charset=utf-8" if body is not None else None)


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
                if not (isinstance(url, str) and url.startswith(("http://", "https://"))):
                    url = next((v for v in scalars.values()
                                if isinstance(v, str) and v.startswith(("http://", "https://"))
                                and "/v1/gateway/" in v),
                               None)
                if isinstance(url, str) and url.startswith(("http://", "https://")):
                    found.append(url)
            for v in node.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(listing)
    return list(dict.fromkeys(found))


def access_policies(listing) -> list:
    """The access_policy of each configured Upstash connection (informational)."""
    conns = listing.get("connections", []) if isinstance(listing, dict) else []
    return [c.get("access_policy") for c in conns
            if isinstance(c, dict) and c.get("provider") == "upstash"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gateway", help="Upstash gateway base URL (skip discovery)")
    ap.add_argument("--wire", choices=("auto", "path", "json"), default="auto")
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
        hits = find_upstash(listing)
        summary["access_policy"] = access_policies(listing)
        if not hits:
            print("   FAIL: no configured Upstash connector visible to this Sprite.")
            print("   Check the connector exists and its access policy matches this Sprite's name.")
            print(json.dumps(summary))
            return 1
        gateway = hits[0]
        if len(hits) > 1:
            print(f"   note: {len(hits)} Upstash connectors visible; using the first. Pass --gateway to choose.")
        print(f"   access policy: {summary['access_policy']}")
    gateway = gateway.rstrip("/")
    wire = wire_for(gateway, args.wire)
    summary["gateway"], summary["wire"] = gateway, wire
    print(f"   Upstash gateway: {gateway}  (wire: {wire})")

    print("== 2. every spritesoul command on throwaway keys (write + read)")
    base = f"spritesoul:preflight:{secrets.token_hex(6)}"
    s, n, h, li, st = (f"{base}:{x}" for x in ("s", "n", "h", "l", "set"))
    claim = f"{h}:claim:1"
    value = json.dumps({"id": "évt 1/2", "text": "Pie, \"please\" & thanks % 100", "seq": 1},
                       ensure_ascii=False)
    steps = [
        (["SET", s, "ok"], "OK"),
        (["GET", s], "ok"),
        (["INCR", n], 1),
        *([(["SET", claim, value, "NX"], "OK"),         # atomic write-once claim wins
           (["SET", claim, "other", "NX"], None),       # a second claim cannot overwrite
           (["GET", claim], value),                     # the winner's value is intact
           (["HSET", h, "1", value], 1)]                # then the event lands in the hash
          if wire == "path" else
          [(["HSETNX", h, "1", value], 1),
           (["HSETNX", h, "1", "other"], 0)]),
        (["HSET", h, "2", "x"], 1),
        (["HGET", h, "1"], value),
        (["HMGET", h, "1", "2"], [value, "x"]),
        (["HGETALL", h], None),            # checked below (field order is not guaranteed)
        (["HLEN", h], 2),
        (["HDEL", h, "2"], 1),
        (["LPUSH", li, "lesson one"], 1),
        (["RPUSH", li, value], 2),
        (["LTRIM", li, "0", "9"], "OK"),
        (["LRANGE", li, "0", "-1"], ["lesson one", value]),
        (["SADD", st, "R1"], 1),
        (["SISMEMBER", st, "R1"], 1),
    ]
    results, ok_all = {}, True
    try:
        for cmd, expected in steps:
            code, payload = redis(gateway, wire, *cmd)
            got = payload.get("result") if isinstance(payload, dict) else None
            good = (code == 200 and isinstance(payload, dict) and "error" not in payload
                    and "result" in payload)
            if cmd[0] == "HGETALL" and good:
                flat = got if isinstance(got, list) and len(got) % 2 == 0 else []
                good = dict(zip(flat[::2], flat[1::2])) == {"1": value, "2": "x"} or got == {"1": value, "2": "x"}
            elif good:
                good = got == expected
            results[cmd[0] if cmd[0] not in results else f"{cmd[0]}#2"] = good
            shown = payload if not isinstance(payload, dict) or len(json.dumps(payload)) < 200 \
                else {"result": "<long value>"}
            print(f"   {'ok ' if good else 'FAIL'} {cmd[0]:<9} -> HTTP {code} {shown!r}")
            ok_all &= good
    finally:
        for k in (s, n, h, li, st, claim):          # one key per DEL: no multi-key assumptions
            code, payload = redis(gateway, wire, "DEL", k)
            print(f"   cleanup DEL {k.rsplit(':', 1)[-1] if k != claim else 'claim'} -> HTTP {code} {payload!r}")
        left = []
        for k, probe, empty in ((s, ["GET", s], None), (n, ["GET", n], None), (h, ["HLEN", h], 0),
                                (li, ["LRANGE", li, "0", "-1"], []), (st, ["SISMEMBER", st, "R1"], 0),
                                (claim, ["GET", claim], None)):
            code, payload = redis(gateway, wire, *probe)
            if not (code == 200 and isinstance(payload, dict) and "result" in payload
                    and payload["result"] == empty):
                left.append(k)
        summary["cleanup_ok"] = not left
        if left:
            print(f"   WARNING: throwaway keys may remain: {left}")
    summary["commands"] = results
    summary["single_command_ok"] = ok_all
    if not ok_all:
        print("   A 403 'not supported' names a command the connector does not allow;")
        print("   a write failing alone means the connector holds a Read Only token (needs STANDARD).")

    print("== 3. informational: HSETNX, HKEYS and /pipeline (spritesoul avoids all three on the connector)")
    code, payload = redis(gateway, wire, "HSETNX", f"{base}:nx-probe", "1", "x")
    summary["hsetnx_supported"] = code == 200 and isinstance(payload, dict) and "result" in payload
    print(f"   HSETNX    -> HTTP {code} {payload!r}")
    if summary["hsetnx_supported"]:
        redis(gateway, wire, "DEL", f"{base}:nx-probe")
    code, payload = redis(gateway, wire, "HKEYS", h)
    summary["hkeys_supported"] = code == 200 and isinstance(payload, dict) and "result" in payload
    print(f"   HKEYS     -> HTTP {code} {payload!r}")
    code, payload = http("POST", gateway + "/pipeline",
                         json.dumps([["GET", "spritesoul:pipeline-probe"]]).encode(), "application/json")
    pipeline_ok = (code == 200 and isinstance(payload, list) and len(payload) == 1
                   and isinstance(payload[0], dict) and "result" in payload[0])
    summary["pipeline_supported"] = pipeline_ok
    print(f"   /pipeline -> HTTP {code} {payload!r}")

    policies = summary.get("access_policy")
    summary["access_ok"] = None if policies is None else bool(policies) and not any(
        isinstance(p, dict) and p.get("allow_all") for p in policies)
    if summary["access_ok"] is False:
        print("   FAIL: the connector is open to every Sprite (allow_all); set the uncle- name prefix")
    summary["ok"] = bool(ok_all and summary["cleanup_ok"] and summary["access_ok"] is not False)
    print(json.dumps(summary))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
