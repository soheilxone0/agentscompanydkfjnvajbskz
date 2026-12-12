"""The model capability probe, tested against a stand-in that is not a model.

A scripted endpoint that always returns the same paragraph must be reported as
incapable, not accepted. That is the whole point: a real key against a wrong
model id looks exactly like a working setup until someone reads the output.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "stub-model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        # Always the same prose: no JSON, no canvas, no Persian, no word game.
        text = "## Strategy\n\nThe founder asked for something. This is a stub reply."
        body = json.dumps({"choices": [{"message": {"content": text}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def stub_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()


def test_no_key_is_a_setup_error(monkeypatch, capsys):
    import importlib
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        module = importlib.import_module("check_live_model")
    finally:
        sys.path.pop(0)
    for name in module.KEY_VARS:
        monkeypatch.delenv(name, raising=False)
    import asyncio
    monkeypatch.setattr(sys, "argv", ["check_live_model.py"])
    code = asyncio.run(module.main())
    out = capsys.readouterr().out
    assert code == 2
    assert "MISSING" in out
    assert "RAVINQA_LIVE_API_KEY" in out


def test_a_scripted_endpoint_is_reported_incapable(stub_server, monkeypatch, capsys):
    import importlib
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        module = importlib.import_module("check_live_model")
    finally:
        sys.path.pop(0)
    monkeypatch.setenv("RAVINQA_LIVE_API_KEY", "sk-test-not-real-123456")
    monkeypatch.setattr(sys, "argv", [
        "check_live_model.py", "--base-url", stub_server, "--model", "stub-model"])
    import asyncio
    code = asyncio.run(module.main())
    out = capsys.readouterr().out
    assert code == 1, out
    assert "0/5" in out
    assert "[FAIL] JSON mode" in out
    assert "[FAIL] long output (code)" in out
    # The key must never be printed whole.
    assert "sk-test-not-real-123456" not in out
    assert "sk-te" in out


class _CapableHandler(BaseHTTPRequestHandler):
    """Answers every capability the probe asks for. Still not a model."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "capable-stub"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length) or b"{}")
        prompt = "\n".join(str(m.get("content") or "") for m in request.get("messages") or [])
        wants_json = bool(request.get("response_format"))
        if wants_json:
            text = '{"ok": true, "n": 3}'
        elif "READY" in prompt:
            text = "READY"
        elif "canvas" in prompt.lower():
            text = ("<html><body><canvas id=c></canvas><script>"
                    "const x=document.getElementById('c').getContext('2d');"
                    "function tick(){x.fillRect(0,0,10,10);requestAnimationFrame(tick);}"
                    "tick();</script></body></html>")
        elif "\u0645\u0627\u0633\u062a" in prompt:
            # A real answer to this question is a paragraph, not one clause;
            # the 33-character stub failed a check the script is right to make.
            text = ("\u0628\u0627\u0632\u0627\u0631 \u0645\u0627\u0633\u062a "
                    "\u0645\u06cc\u0648\u0647\u200c\u0627\u06cc \u062f\u0631 "
                    "\u0627\u06cc\u0631\u0627\u0646 \u062f\u0631 "
                    "\u0633\u0627\u0644\u200c\u0647\u0627\u06cc "
                    "\u0627\u062e\u06cc\u0631 \u0631\u0648\u0628\u0647 "
                    "\u0631\u0634\u062f \u062f\u0627\u0634\u062a\u0647 "
                    "\u0627\u0633\u062a \u0648 "
                    "\u0628\u0631\u0646\u062f\u0647\u0627\u06cc "
                    "\u0645\u062d\u0644\u06cc \u0633\u0647\u0645 "
                    "\u0628\u0632\u0631\u06af\u06cc \u0627\u0632 "
                    "\u0641\u0631\u0648\u0634 "
                    "\u0631\u0627 \u062f\u0631 \u062f\u0633\u062a "
                    "\u062f\u0627\u0631\u0646\u062f.")
        else:
            text = "YES"
        body = json.dumps({"choices": [{"message": {"content": text}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_a_capable_endpoint_passes_every_capability(monkeypatch, capsys):
    import asyncio
    import importlib
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        module = importlib.import_module("check_live_model")
    finally:
        sys.path.pop(0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _CapableHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("RAVINQA_LIVE_API_KEY", "sk-test-capable-123456")
        monkeypatch.setattr(sys, "argv", [
            "check_live_model.py", "--base-url", f"http://127.0.0.1:{server.server_address[1]}",
            "--model", "capable-stub"])
        code = asyncio.run(module.main())
    finally:
        server.shutdown()
    out = capsys.readouterr().out
    assert code == 0, out
    assert "5/5 capabilities present" in out
    assert "This model can drive the pipeline" in out
