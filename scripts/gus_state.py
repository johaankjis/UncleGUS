#!/usr/bin/env python3
"""Print Gus's memory state from a running server: gus_state.py URL [--history]."""
import json
import sys
import urllib.request


def get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.load(r)


base = sys.argv[1].rstrip("/")
if "--history" in sys.argv:
    for m in get(base + "/api/history")["messages"]:
        tag = "LOST" if m.get("lost") else "kept"
        print(f"    [{tag}] {m['role']}: {m['text']}")
    sys.exit(0)
s = get(base + "/api/state")
rb = s["rollback"]
print(f"  boot={s['memory']['boot']} mood={s['mood']} seq={s['seq']} degraded={s['degraded']}")
print(f"  rollback detected={rb['detected']} lost={[(i['seq'], i['label']) for i in rb['lost']]}")
print(f"  lessons={s['lessons']}")
print(f"  speech: {s['speech']}")
