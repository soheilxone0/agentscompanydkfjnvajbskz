"""The model capability probe, tested against a stand-in that is not a model.

A scripted endpoint that always returns the same paragraph must be reported as
incapable, not accepted. That is the whole point: a real key against a wrong
model id looks exactly like a working setup until someone reads the output.
"""
from __future__ import annotations

import asyncio
import json
import sys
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


class _ThinkingHandler(BaseHTTPRequestHandler):
    """A reasoning model that fills its budget thinking and answers only when
    given more room. This is what the live free model did: 0 chars in 70s."""

    calls = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "thinking-stub"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length) or b"{}")
        budget = int(request.get("max_tokens") or 0)
        type(self).calls.append(budget)
        prompt = "\n".join(str(m.get("content") or "") for m in request.get("messages") or [])
        if request.get("response_format"):
            message = {"role": "assistant", "content": '{"ok": true, "n": 3}'}
            finish = "stop"
        elif "READY" in prompt:
            message = {"role": "assistant", "content": "READY"}
            finish = "stop"
        elif "\u0645\u0627\u0633\u062a" in prompt:
            message = {"role": "assistant", "content": "\u0628\u0627\u0632\u0627\u0631 "
                       "\u0645\u0627\u0633\u062a \u0645\u06cc\u0648\u0647\u200c\u0627\u06cc "
                       "\u062f\u0631 \u0627\u06cc\u0631\u0627\u0646 \u0631\u0648\u0628\u0647 "
                       "\u0631\u0634\u062f \u062f\u0627\u0631\u062f \u0648 \u0628\u0631\u0646\u062f\u0647\u0627\u06cc "
                       "\u0645\u062d\u0644\u06cc \u0633\u0647\u0645 \u0628\u0632\u0631\u06af\u06cc "
                       "\u0627\u0632 \u0641\u0631\u0648\u0634 \u0631\u0627 \u062f\u0631 \u062f\u0633\u062a \u062f\u0627\u0631\u0646\u062f."}
            finish = "stop"
        elif "canvas" in prompt.lower() and budget < 16000:
            # The whole budget goes to reasoning; content comes back empty.
            message = {"role": "assistant", "content": "",
                       "reasoning_content": "x" * 5000}
            finish = "length"
        elif "canvas" in prompt.lower():
            message = {"role": "assistant", "content":
                       "<html><canvas id=c></canvas><script>"
                       "const g=document.getElementById('c').getContext('2d');"
                       "function f(){g.fillRect(0,0,5,5);requestAnimationFrame(f);}f();"
                       "</script></html>"}
            finish = "stop"
        else:
            message = {"role": "assistant", "content": "YES"}
            finish = "stop"
        body = json.dumps({"choices": [{"message": message, "finish_reason": finish}],
                           "usage": {"completion_tokens": 4000 if budget < 16000 else 300}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _load_module():
    import importlib
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    try:
        return importlib.import_module("check_live_model")
    finally:
        sys.path.pop(0)


def test_a_reasoning_model_gets_more_room_instead_of_being_called_empty(monkeypatch, capsys):
    module = _load_module()
    _ThinkingHandler.calls = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ThinkingHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("RAVINQA_LIVE_API_KEY", "sk-test-thinking-123456")
        monkeypatch.setattr(sys, "argv", [
            "check_live_model.py", "--base-url", f"http://127.0.0.1:{server.server_address[1]}",
            "--model", "thinking-stub"])
        code = asyncio.run(module.main())
    finally:
        server.shutdown()
    out = capsys.readouterr().out

    # It must have actually retried with a bigger budget, not just said so.
    assert max(_ThinkingHandler.calls) >= 16000, (
        f"the probe never gave the starved model a bigger budget: {_ThinkingHandler.calls}")
    assert "[PASS] long output (code)" in out, out
    assert "answered at" in out, out
    assert code == 0, out


class _TruncatingHandler(BaseHTTPRequestHandler):
    """Answers, but the endpoint says the answer was cut off at the limit.

    This is what the real free model did with a 4000-token budget: a real HTML
    file that stopped in the middle of a style block. The text was present, so
    only finish_reason revealed that the limit, not the model, was at fault.
    """

    calls = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "truncating-stub"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length) or b"{}")
        budget = int(request.get("max_tokens") or 0)
        type(self).calls.append(budget)
        if budget < 16000:
            message = {"role": "assistant", "content": "<!DOCTYPE html><html><style>:root {"}
            finish = "length"
        else:
            message = {"role": "assistant", "content":
                       "<!DOCTYPE html><html><canvas id=c></canvas><script>"
                       "const g=document.getElementById('c').getContext('2d');"
                       "function f(){g.fillRect(0,0,5,5);requestAnimationFrame(f);}f();"
                       "</script></html>"}
            finish = "stop"
        body = json.dumps({"choices": [{"message": message, "finish_reason": finish}],
                           "usage": {"completion_tokens": 8000}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_a_truncated_answer_is_retried_even_though_text_came_back(monkeypatch):
    """Empty output is the obvious failure; a half-written file is the quiet one."""
    module = _load_module()
    _TruncatingHandler.calls = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TruncatingHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        reply = asyncio.run(module.call_roomy(
            f"http://127.0.0.1:{server.server_address[1]}", "sk-test-123456789",
            "truncating-stub",
            [{"role": "user", "content": "Write a complete HTML canvas game."}],
            max_tokens=8000, ceiling=32000))
    finally:
        server.shutdown()

    assert reply["finish_reason"] == "stop", reply
    assert "requestAnimationFrame" in reply["text"]
    assert "cut off" in reply["note"], reply["note"]
    assert max(_TruncatingHandler.calls) >= 16000, _TruncatingHandler.calls


class _RefusingHandler(BaseHTTPRequestHandler):
    """Says nothing, and the endpoint confirms it simply stopped. Not starved."""

    calls = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length) or b"{}")
        type(self).calls.append(int(request.get("max_tokens") or 0))
        body = json.dumps({"choices": [{"message": {"role": "assistant", "content": ""},
                                        "finish_reason": "stop"}],
                           "usage": {"completion_tokens": 3}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_a_refusal_is_not_retried_into_a_different_answer():
    module = _load_module()
    _RefusingHandler.calls = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _RefusingHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        reply = asyncio.run(module.call_roomy(
            f"http://127.0.0.1:{server.server_address[1]}", "sk-test-123456789",
            "refusing-stub", [{"role": "user", "content": "Say something."}],
            max_tokens=8000, ceiling=32000))
    finally:
        server.shutdown()
    assert len(_RefusingHandler.calls) == 1, _RefusingHandler.calls
    assert reply["note"] == ""


def test_a_starved_reply_is_reported_as_starved_not_as_a_broken_model():
    """The live company failed a unit six times with "no text", which read as a
    broken model. The endpoint had said finish_reason=length the whole time."""
    from ai_company.core.llm import LLMResponse, safe_model_error, reply_was_starved

    cut = LLMResponse(text="", provider="openai-compatible", model="m",
                      raw={"choices": [{"message": {"content": ""}, "finish_reason": "length"}],
                           "usage": {"completion_tokens": 8000}})
    thinking = LLMResponse(text="", provider="openai-compatible", model="m",
                           raw={"choices": [{"message": {"content": "",
                                                         "reasoning_content": "x" * 9000},
                                            "finish_reason": "stop"}],
                                "usage": {"completion_tokens": 3000}})
    refused = LLMResponse(text="", provider="openai-compatible", model="m",
                          raw={"choices": [{"message": {"content": ""}, "finish_reason": "stop"}],
                               "usage": {"completion_tokens": 2}})
    answered = LLMResponse(text="READY", provider="openai-compatible", model="m",
                           raw={"choices": [{"message": {"content": "READY"}, "finish_reason": "stop"}]})

    # Both starved shapes get more room, capped so a cheap model cannot become
    # expensive by accident; a refusal and a real answer get nothing.
    assert reply_was_starved(cut, 8192) == 16384
    assert reply_was_starved(thinking, 8192) == 16384
    assert reply_was_starved(refused, 8192) is None
    assert reply_was_starved(answered, 8192) is None
    # A caller already using a large window still gets a proportional increase.
    assert reply_was_starved(cut, 24576) == 49152
    assert reply_was_starved(cut, 32768) == 65536

    # And the category survives classification instead of becoming "provider error".
    assert "cut off" in safe_model_error("The answer was cut off by the output limit before any text (finish_reason=length)")
    assert "reasoning" in safe_model_error("The model spent its whole budget reasoning (9000 characters) and wrote no answer (finish_reason=stop)")
