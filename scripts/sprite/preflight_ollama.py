#!/usr/bin/env python3
"""Run INSIDE a Fly Sprite: verify the Ollama Cloud connector before giving Gus a brain.

    python3 preflight_ollama.py                       # discover the connector, list models
    python3 preflight_ollama.py --model gpt-oss:20b   # ...and run one tiny chat with that model
    python3 preflight_ollama.py --gateway URL --model M

Standard library only. Checks, in order:
  1. GET https://api.sprites.dev/v1/gateway/list answers and lists a configured Ollama
     connector; prints its gateway base URL (this is OLLAMA_GATEWAY for deploy.sh).
  Access: every Ollama connection's access policy must be closed (no allow_all) and name the
     uncle- prefix (summary access_ok; null when --gateway skips listing).
  2. GET {gateway}/api/tags lists the models this account can use (models_ok).
  3. With --model: the model is in that list, and POST {gateway}/api/chat with
     {"model", "messages", "stream": false} -- exactly what gus/brain.py sends -- returns
     a non-empty message.content within --timeout seconds (chat_ok, latency_s).
Exit status 0 only if every check that ran passed (with --model: chat_ok too).
Prints a JSON summary on the last line. No credentials are read or printed: the gateway
injects them. The chat prompt is fixed and contains no user data.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

LIST_URL = "https://api.sprites.dev/v1/gateway/list"
PROBE_MESSAGES = [
    {"role": "system", "content": "You are Uncle Gus, a warm, slightly dramatic uncle. One short sentence."},
    {"role": "user", "content": "Say hello and name one Thanksgiving dish."},
]


def http(method: str, url: str, body: bytes | None = None, timeout: float = 15.0):
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Content-Type": "application/json"} if body is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw, status = r.read(), r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return None, f"transport error: {e}"
    try:
        return status, json.loads(raw.decode() or "null")
    except ValueError:
        return status, raw.decode(errors="replace")[:500]


def ollama_connections(listing) -> list[dict]:
    """Configured Ollama connections (dicts with provider == 'ollama' and a gateway URL)."""
    conns = listing.get("connections", []) if isinstance(listing, dict) else []
    return [c for c in conns
            if isinstance(c, dict) and c.get("provider") == "ollama"
            and isinstance(c.get("gateway_base_url"), str)
            and c["gateway_base_url"].startswith(("http://", "https://"))]


def access_ok(policies: list) -> bool:
    """Closed (no allow_all) and names the uncle- prefix, for every connection."""
    if not policies:
        return False
    for p in policies:
        if not isinstance(p, dict) or p.get("allow_all"):
            return False
        if p.get("name_prefix") != "uncle-" and "uncle-" not in json.dumps(p):
            return False
    return True


def model_names(tags_payload) -> list[str]:
    models = tags_payload.get("models", []) if isinstance(tags_payload, dict) else []
    names = []
    for m in models:
        if isinstance(m, dict):
            n = m.get("name") or m.get("model")
            if isinstance(n, str) and n:
                names.append(n)
    return names


def chat_text(payload) -> str | None:
    """Same parsing as gus/brain.py: message.content, non-empty string."""
    msg = payload.get("message") if isinstance(payload, dict) else None
    text = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(text, str):
        return None
    return text.strip() or None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gateway", help="Ollama gateway base URL (skip discovery)")
    ap.add_argument("--model", help="model to test with one tiny /api/chat (GUS_MODEL)")
    ap.add_argument("--timeout", type=float, default=30.0, help="chat timeout seconds (GUS_LLM_TIMEOUT)")
    args = ap.parse_args()
    summary: dict = {"ok": False}

    print("== 1. gateway list")
    gateway = args.gateway
    if gateway:
        summary["access_policy"] = None
        summary["access_ok"] = None
        print("   skipped (--gateway given); check the access policy by hand")
    else:
        status, listing = http("GET", LIST_URL)
        summary["list_status"] = status
        if status != 200:
            print(f"   FAIL: {LIST_URL} -> {status} {listing!r}")
            print(json.dumps(summary))
            return 1
        conns = ollama_connections(listing)
        if not conns:
            print("   FAIL: no configured Ollama connector visible to this Sprite.")
            print("   Connect Ollama in the Sprites dashboard (Connectors), access: name prefix uncle-.")
            print(json.dumps(summary))
            return 1
        if len(conns) > 1:
            print(f"   note: {len(conns)} Ollama connectors visible; using the first. Pass --gateway to choose.")
        gateway = conns[0]["gateway_base_url"]
        summary["access_policy"] = [c.get("access_policy") for c in conns]
        summary["access_ok"] = access_ok(summary["access_policy"])
        print(f"   access policy: {summary['access_policy']}")
        if not summary["access_ok"]:
            print("   FAIL: access policy must be closed (no allow_all) and name the uncle- prefix")
    gateway = gateway.rstrip("/")
    summary["gateway"] = gateway
    print(f"   Ollama gateway: {gateway}")

    print("== 2. GET /api/tags")
    status, tags = http("GET", f"{gateway}/api/tags")
    names = model_names(tags) if status == 200 else []
    summary["tags_status"] = status
    summary["models"] = names
    summary["models_ok"] = status == 200 and bool(names)
    print(f"   HTTP {status}; {len(names)} models: {', '.join(names[:25])}{' ...' if len(names) > 25 else ''}")
    if status != 200:
        print(f"   FAIL: {tags!r}"[:400])

    if args.model:
        print(f"== 3. POST /api/chat model={args.model}")
        summary["model"] = args.model
        summary["model_listed"] = args.model in names
        if not summary["model_listed"]:
            print("   note: model not in /api/tags (trying anyway)")
        body = json.dumps({"model": args.model, "messages": PROBE_MESSAGES, "stream": False}).encode()
        t0 = time.monotonic()
        status, payload = http("POST", f"{gateway}/api/chat", body, timeout=args.timeout)
        summary["latency_s"] = round(time.monotonic() - t0, 2)
        text = chat_text(payload) if status == 200 else None
        summary["chat_status"] = status
        summary["chat_ok"] = bool(text)
        print(f"   HTTP {status} in {summary['latency_s']} s: {text!r}"[:400] if text else f"   FAIL: HTTP {status} {payload!r}"[:400])
        if summary["latency_s"] > args.timeout * 0.8:
            print("   warning: close to the timeout; raise GUS_LLM_TIMEOUT or pick a smaller model")

    checks = [summary["models_ok"], summary.get("access_ok") is not False]
    if args.model:
        checks.append(summary["chat_ok"])
    summary["ok"] = all(checks)
    print(json.dumps(summary))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
