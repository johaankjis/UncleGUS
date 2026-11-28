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
     connector -- with the content-hash claim: `SET <h>:val:<f>:<sha256> <value>` (value in
     the body), `SET <h>:claim:<f> <sha256> NX`, then HSET. The preflight walks the whole
     protocol: a winner that crashes before HSET, a rival whose claim loses and repairs the
     field with the WINNER's bytes, the winner's retry, and a prune (HDEL + DEL claim/value)
     after which the seq can be claimed again)
     `spritesoul:preflight:<random>:*`, in the same wire format spritesoul uses
     (see "Wire" below), including a JSON value with quotes, spaces and unicode
     that must round-trip byte for byte. Proves read AND write (a Read Only
     Upstash token fails here). The keys are deleted one by one at the end and read
     back empty; leftover keys make the preflight FAIL (cleanup_ok).
  Access: every Upstash connection's access policy must be a dict without allow_all
     that names the uncle- prefix (summary access_ok; null when --gateway skips listing).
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
import hashlib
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
    # The awkward value: slashes (the gateway decodes %2F in paths), quotes, spaces, %, unicode.
    value = json.dumps({"id": "évt-A 1/2", "text": 'Pie / gravy, "please" & 100% — ünïcode ✓ a/b/c',
                        "seq": 1}, ensure_ascii=False)
    other = json.dumps({"id": "évt-B", "text": 'other / writer "x" ü', "seq": 1}, ensure_ascii=False)
    keys = [s, n, h, li, st]          # every key this run may create, deleted one by one
    results, ok_all = {}, True

    def step(label, cmd, expected):
        nonlocal ok_all
        code, payload = redis(gateway, wire, *cmd)
        good = (code == 200 and isinstance(payload, dict) and "error" not in payload
                and "result" in payload)
        got = payload.get("result") if good else None
        if good:
            good = expected(got) if callable(expected) else got == expected
        results[label] = good
        ok_all &= good
        shown = payload if not isinstance(payload, dict) or len(json.dumps(payload)) < 160 \
            else {"result": "<long value>"}
        print(f"   {'ok ' if good else 'FAIL'} {label:<44} {cmd[0]:<9} -> HTTP {code} {shown!r}")
        return got

    def hgetall_is(expected_map):
        def check(got):
            if isinstance(got, dict):
                return got == expected_map
            return (isinstance(got, list) and len(got) % 2 == 0
                    and dict(zip(got[::2], got[1::2])) == expected_map)
        return check

    try:
        step("set", ["SET", s, "ok"], "OK")
        step("get", ["GET", s], "ok")
        step("incr", ["INCR", n], 1)
        if wire == "path":
            # spritesoul's HSETNX emulation on the connector (content-hash claim), step by
            # step, including a crash window, a competing writer, a retry and a prune.
            dA = hashlib.sha256(value.encode()).hexdigest()
            dB = hashlib.sha256(other.encode()).hexdigest()
            claim, valA, valB = f"{h}:claim:1", f"{h}:val:1:{dA}", f"{h}:val:1:{dB}"
            keys += [claim, valA, valB]
            step("claim: winner stages its value (body)", ["SET", valA, value], "OK")
            step("claim: winner claims with the digest, NX", ["SET", claim, dA, "NX"], "OK")
            step("claim: (winner crashes) field still empty", ["HGET", h, "1"], None)
            step("claim: rival stages its value", ["SET", valB, other], "OK")
            step("claim: rival claim LOSES", ["SET", claim, dB, "NX"], None)
            step("claim: claim still names the winner", ["GET", claim], dA)
            win = step("claim: winner value byte-exact", ["GET", valA], value)
            step("claim: rival repairs with WINNER bytes", ["HSET", h, "1", win or value], 1)
            step("claim: rival deletes its unused value", ["DEL", valB], 1)
            step("claim: winner retry re-stages (idempotent)", ["SET", valA, value], "OK")
            step("claim: winner retry claim -> own digest", ["SET", claim, dA, "NX"], None)
            step("claim: field == winner value", ["HGET", h, "1"], value)
        else:
            step("hsetnx: first write", ["HSETNX", h, "1", value], 1)
            step("hsetnx: second write refused", ["HSETNX", h, "1", other], 0)
        step("hset", ["HSET", h, "2", "x"], 1)
        step("hget", ["HGET", h, "1"], value)
        step("hmget", ["HMGET", h, "1", "2"], [value, "x"])
        step("hgetall", ["HGETALL", h], hgetall_is({"1": value, "2": "x"}))
        step("hlen", ["HLEN", h], 2)
        step("hdel (2 fields: multi-field form)", ["HDEL", h, "1", "2"], 2)
        if wire == "path":
            step("prune: DEL claim", ["DEL", claim], 1)
            step("prune: DEL value", ["DEL", valA], 1)
            step("prune: pruned seq claimable again", ["SET", claim, dB, "NX"], "OK")
        step("lpush", ["LPUSH", li, "lesson one"], 1)
        step("rpush", ["RPUSH", li, value], 2)
        step("ltrim", ["LTRIM", li, "0", "9"], "OK")
        step("lrange", ["LRANGE", li, "0", "-1"], ["lesson one", value])
        step("sadd", ["SADD", st, "R1"], 1)
        step("sismember", ["SISMEMBER", st, "R1"], 1)
    finally:
        for k in keys:                     # one key per DEL: no multi-key assumptions
            redis(gateway, wire, "DEL", k)
        left = []
        empties = {h: (["HLEN", h], 0), li: (["LRANGE", li, "0", "-1"], []),
                   st: (["SISMEMBER", st, "R1"], 0)}
        for k in keys:                     # read each key back empty (strings: GET -> null)
            probe, empty = empties.get(k, (["GET", k], None))
            code, payload = redis(gateway, wire, *probe)
            if not (code == 200 and isinstance(payload, dict) and "result" in payload
                    and payload["result"] == empty):
                left.append(k)
        summary["cleanup_ok"] = not left
        print(f"   cleanup: {len(keys)} keys deleted one by one; leftover: {left}")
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
    if policies is None:
        summary["access_ok"] = None        # --gateway given: policy not listed, check it by hand
    else:
        closed = bool(policies) and all(isinstance(p, dict) and not p.get("allow_all") for p in policies)
        prefixed = bool(policies) and all("uncle-" in json.dumps(p) for p in policies)
        summary["access_ok"] = closed and prefixed
        if not closed:
            print(f"   FAIL: access policy is open or missing (allow_all / no policy): {policies}")
        if not prefixed:
            print(f"   FAIL: access policy does not name the uncle- prefix: {policies}")
    summary["ok"] = bool(ok_all and summary["cleanup_ok"] and summary["access_ok"] is not False)
    print(json.dumps(summary))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
