#!/usr/bin/env python3
"""REHEARSAL ONLY: a local Upstash-REST-compatible server backed by spritesoul.FakeRedis.

    fake_upstash.py --port 18790 --data /tmp/x/upstash.json [--no-pipeline]

POST /          body ["CMD", ...]        -> {"result": ...} | {"error": ...}
POST /pipeline  body [["CMD", ...], ...] -> [{"result": ...}, ...]  (404 with --no-pipeline,
                mimicking a gateway that does not proxy pipelines)
Used by fake_sprite.py to rehearse scripts/sprite/validate_m3a.py. It proves nothing
about Fly or Upstash; only that our scripts and the REST client behave.
"""

from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # repo root
from spritesoul import FakeRedis, SoulUnavailable  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--no-pipeline", action="store_true")
    a = ap.parse_args()
    store = FakeRedis(path=a.data)
    lock = Lock()

    def run(cmd):
        try:
            return {"result": store.execute(cmd)}
        except SoulUnavailable as e:
            return {"error": str(e)}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"null")
            path = self.path.rstrip("/")
            with lock:
                if path == "" and isinstance(body, list):
                    out, code = run(body), 200
                elif path == "/pipeline" and not a.no_pipeline and isinstance(body, list):
                    out, code = [run(c) for c in body], 200
                else:
                    out, code = {"error": "not supported"}, 404
            data = json.dumps(out).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
