#!/usr/bin/env python3
"""REHEARSAL ONLY: a local Upstash-REST-compatible server backed by spritesoul.FakeRedis.

    fake_upstash.py --port 18790 --data /tmp/x/upstash.json [--no-pipeline | --connector]

Direct Upstash (JSON wire, default):
POST /          body ["CMD", ...]        -> {"result": ...} | {"error": ...}
POST /pipeline  body [["CMD", ...], ...] -> [{"result": ...}, ...]  (404 with --no-pipeline,
                mimicking a gateway that does not proxy pipelines)

--connector: mimics the Fly Sprites Upstash connector as observed on 2026-11-28, served
under CONNECTOR_PREFIX (a /v1/gateway/ URL, so clients pick the path wire):
GET|POST {prefix}/<cmd>/<arg>/...  [body = last argument]  -> {"result": ...}
  (the path is percent-decoded before splitting, so an encoded '/' in an argument splits it)
  command must be lowercase and in ALLOWED; the JSON wire ({prefix}/, {prefix}/pipeline),
  uppercase commands and anything else (e.g. hkeys, hsetnx) -> 403
  {"error": "endpoint is not supported by the Upstash Redis connector"}.
Used by fake_sprite.py to rehearse scripts/sprite/validate_m3a.py. It proves nothing
about Fly or Upstash; only that our scripts and the REST client behave.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # repo root
from spritesoul import FakeRedis, SoulUnavailable  # noqa: E402


CONNECTOR_PREFIX = "/v1/gateway/upstash/rehearsal"
# Observed on the real connector, 2026-11-28 (read probes + write preflight): allowed.
# NOT allowed there (403): hsetnx, hkeys, hvals, hscan, hstrlen, strlen, type, scan, keys,
# dbsize, info, the JSON wire (root POST) and /pipeline.
ALLOWED = {"get", "exists", "lrange", "hget", "hmget", "hlen", "hgetall", "hexists", "sismember",
           "smembers", "scard", "llen", "lindex", "mget", "ttl", "zrange", "ping",
           "set", "del", "incr", "hset", "hdel", "lpush", "rpush", "ltrim", "sadd"}
NOT_SUPPORTED = {"error": "endpoint is not supported by the Upstash Redis connector"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--no-pipeline", action="store_true")
    ap.add_argument("--connector", action="store_true")
    a = ap.parse_args()
    store = FakeRedis(path=a.data)
    lock = Lock()

    def run(cmd):
        try:
            return {"result": store.execute(cmd)}
        except SoulUnavailable as e:
            return {"error": str(e)}

    def reply(h, code, out):
        data = json.dumps(out).encode()
        h.send_response(code)
        h.send_header("content-type", "application/json")
        h.send_header("content-length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def connector(h, raw: bytes):
        # Like the real gateway (verified 2026-11-28: `SET k a%2Fb NX` -> 400 syntax error):
        # the path is percent-decoded ONCE as a whole and only THEN split on "/".
        path = urllib.parse.unquote(urllib.parse.urlsplit(h.path).path)
        if not path.startswith(CONNECTOR_PREFIX + "/"):
            return reply(h, 404, {"error": "unknown connector"})
        segs = path[len(CONNECTOR_PREFIX) + 1:].split("/")
        name = segs[0]
        if name not in ALLOWED:  # also rejects "", "pipeline" and uppercase names
            return reply(h, 403, NOT_SUPPORTED)
        args = segs[1:]
        if raw:
            args.append(raw.decode("utf-8"))
        with lock:
            out = run([name.upper(), *args])
        return reply(h, 200 if "result" in out else 400, out)

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            if a.connector:
                return connector(self, b"")
            return reply(self, 405, {"error": "method not allowed"})

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if a.connector:
                return connector(self, raw)
            body = json.loads(raw or b"null")
            path = self.path.rstrip("/")
            with lock:
                if path == "" and isinstance(body, list):
                    out, code = run(body), 200
                elif path == "/pipeline" and not a.no_pipeline and isinstance(body, list):
                    out, code = [run(c) for c in body], 200
                else:
                    out, code = {"error": "not supported"}, 404
            reply(self, code, out)

        def log_message(self, *args):
            pass

    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
