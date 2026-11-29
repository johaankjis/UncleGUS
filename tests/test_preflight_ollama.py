"""scripts/sprite/preflight_ollama.py against a local fake Ollama gateway (no network)."""

from __future__ import annotations

import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sprite" / "preflight_ollama.py"
spec = importlib.util.spec_from_file_location("preflight_ollama", SCRIPT)
po = importlib.util.module_from_spec(spec)
spec.loader.exec_module(po)


class FakeOllama(BaseHTTPRequestHandler):
    models = ["gpt-oss:20b", "qwen3:8b"]
    chat_reply = {"message": {"role": "assistant", "content": "Happy Thanksgiving! Pass the stuffing."}}
    seen: list = []

    def log_message(self, *a):  # quiet
        pass

    def _send(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.endswith("/api/tags"):
            self._send(200, {"models": [{"name": m} for m in self.models]})
        else:
            self._send(404, {"error": "nope"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(n) or b"null")
        FakeOllama.seen.append((self.path, req))
        if self.path.endswith("/api/chat") and req.get("model") in self.models:
            self._send(200, self.chat_reply)
        else:
            self._send(404, {"error": f"model {req.get('model')!r} not found"})


@pytest.fixture()
def gateway():
    FakeOllama.seen = []
    srv = HTTPServer(("127.0.0.1", 0), FakeOllama)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}/v1/gateway/ollama/test"
    srv.shutdown()


def run(monkeypatch, capsys, *argv):
    monkeypatch.setattr("sys.argv", ["preflight_ollama.py", *argv])
    code = po.main()
    out = capsys.readouterr().out.strip().splitlines()
    return code, json.loads(out[-1])


def test_lists_models_and_chats_like_the_brain(gateway, monkeypatch, capsys):
    code, s = run(monkeypatch, capsys, "--gateway", gateway, "--model", "gpt-oss:20b")
    assert code == 0 and s["ok"] and s["models_ok"] and s["chat_ok"] and s["model_listed"]
    assert s["models"] == ["gpt-oss:20b", "qwen3:8b"]
    assert s["access_ok"] is None  # --gateway: policy not listed
    path, req = FakeOllama.seen[-1]
    assert path.endswith("/api/chat")
    assert req["stream"] is False and req["model"] == "gpt-oss:20b"
    assert [m["role"] for m in req["messages"]] == ["system", "user"]


def test_unknown_model_fails(gateway, monkeypatch, capsys):
    code, s = run(monkeypatch, capsys, "--gateway", gateway, "--model", "llama3.2")
    assert code == 1 and not s["ok"] and s["chat_ok"] is False and s["model_listed"] is False


def test_models_only_without_model_flag(gateway, monkeypatch, capsys):
    code, s = run(monkeypatch, capsys, "--gateway", gateway)
    assert code == 0 and s["ok"] and "chat_ok" not in s


def test_unreachable_gateway_fails(monkeypatch, capsys):
    code, s = run(monkeypatch, capsys, "--gateway", "http://127.0.0.1:9/v1/gateway/ollama/x")
    assert code == 1 and s["models_ok"] is False


def test_access_policy_and_discovery_helpers():
    assert po.access_ok([{"name_prefix": "uncle-"}])
    assert not po.access_ok([{"allow_all": True}])
    assert not po.access_ok([{"allow_all": True, "name_prefix": "uncle-"}])
    assert not po.access_ok([{"name_prefix": "prod-"}])
    assert not po.access_ok([])
    listing = {"connections": [
        {"provider": "upstash", "gateway_base_url": "https://g/upstash/a"},
        {"provider": "ollama", "gateway_base_url": "https://g/ollama/b", "access_policy": {"name_prefix": "uncle-"}},
        {"provider": "ollama", "setup_url": "https://x"},
    ]}
    assert [c["gateway_base_url"] for c in po.ollama_connections(listing)] == ["https://g/ollama/b"]
    assert po.chat_text({"message": {"content": "  hi "}}) == "hi"
    assert po.chat_text({"message": {"content": "   "}}) is None
    assert po.chat_text({"message": None}) is None
    assert po.chat_text("oops") is None
