"""Funding diagnostics against HTTP doubles only; no live account or charge."""
from __future__ import annotations

import httpx
import pytest


def install_stub(monkeypatch, handler):
    original = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: original(*a, transport=transport, **kw))


@pytest.mark.parametrize("code,expected", [
    ("paid_credits_required", "paid_credits_required"),
    ("out_of_credits", "out_of_credits"),
    ("insufficient_credits_for_request", "insufficient_credits_for_request"),
    ("insufficient_credits", "insufficient_credits"),
    ("private-body-secret", ""),
    (None, ""),
])
def test_arena_model_list_can_succeed_but_funding_refusal_is_safe(client, company, monkeypatch, code, expected):
    settings = company["settings"]
    settings.require_founder_token, settings.founder_token = True, "test-owner"
    headers = {"X-Founder-Token": "test-owner"}
    key = "private-key-not-returned"
    calls = []

    def handler(req):
        calls.append(req.method)
        assert req.headers["authorization"] == f"Bearer {key}"
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "vendor/direct-model"}]})
        if code is None:
            return httpx.Response(402, text="<html>private-body-secret " + key + "</html>")
        return httpx.Response(402, json={"error": {"code": code, "message": "private-body-secret " + key,
                                                  "billing_url": "https://unsafe.example/" + key}})

    install_stub(monkeypatch, handler)
    assert client.put("/api/model/shared", headers=headers, json={
        "provider": "arena", "model": "vendor/direct-model", "api_key": key}).status_code == 200
    discovered = client.post("/api/model/discover", headers=headers, json={})
    assert discovered.status_code == 200 and discovered.json()["models"][0]["id"] == "vendor/direct-model"
    result = client.post("/api/model/test", headers=headers, json={})
    assert result.status_code == 200
    data = result.json()
    assert not data["ok"] and data["error"] == "HTTP 402" and data["error_code"] == expected
    assert key not in result.text and "private-body-secret" not in result.text and "unsafe.example" not in result.text
    assert calls == ["GET", "POST"]  # no costly hidden retry


def test_arena_readiness_keeps_safe_code_and_remains_blocked(client, company, monkeypatch):
    settings = company["settings"]
    settings.require_founder_token, settings.founder_token = True, "test-owner"
    headers = {"X-Founder-Token": "test-owner"}
    key = "synthetic-funding-key"
    calls = []

    def handler(req):
        calls.append(req.method)
        return httpx.Response(402, json={"error": {"code": "paid_credits_required",
                                                  "message": f"do not expose {key}"}})

    install_stub(monkeypatch, handler)
    assert client.put("/api/model/shared", headers=headers, json={
        "provider": "arena", "model": "vendor/direct-model", "api_key": key}).status_code == 200
    result = client.post("/api/agents/ceo/readiness/retry", headers=headers)
    assert result.status_code == 409 and "HTTP 402" in result.text and key not in result.text
    history = client.get("/api/agents/ceo/readiness", headers=headers)
    data = history.json()
    assert not data["ready"] and data["latest"]["status"] == "error"
    assert data["latest"]["stage"] == "answer_model"
    assert data["latest"]["provider_error_code"] == "paid_credits_required"
    assert key not in history.text and "do not expose" not in history.text
    assert calls == ["POST"]


def test_other_provider_codes_are_not_reinterpreted_as_arena(client, company, monkeypatch):
    settings = company["settings"]
    settings.require_founder_token, settings.founder_token = True, "test-owner"
    headers = {"X-Founder-Token": "test-owner"}
    install_stub(monkeypatch, lambda _req: httpx.Response(402, json={"error": {"code": "paid_credits_required"}}))
    assert client.put("/api/model/shared", headers=headers, json={"provider": "openai-compatible", "model": "m",
        "base_url": "https://example.test/v1", "api_key": "synthetic-key"}).status_code == 200
    data = client.post("/api/model/test", headers=headers, json={}).json()
    assert data["error"] == "HTTP 402" and data["error_code"] == ""


def test_anthropic_html_error_keeps_http_status(client, company, monkeypatch):
    settings = company["settings"]
    settings.require_founder_token, settings.founder_token = True, "test-owner"
    headers = {"X-Founder-Token": "test-owner"}
    install_stub(monkeypatch, lambda _req: httpx.Response(503, text="<html>private details</html>"))
    assert client.put("/api/model/shared", headers=headers, json={
        "provider": "anthropic", "model": "stub", "api_key": "synthetic-key"}).status_code == 200
    response = client.post("/api/model/test", headers=headers, json={})
    assert response.json()["error"] == "HTTP 503" and "private details" not in response.text
