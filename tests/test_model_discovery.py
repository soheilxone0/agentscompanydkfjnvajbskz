"""Model listing is tested against HTTP doubles, not live provider accounts."""
import asyncio
import json

import httpx
import pytest


def auth(company):
    company["settings"].require_founder_token = True
    company["settings"].founder_token = "test-founder"
    return {"X-Founder-Token": "test-founder"}


def mock_http(monkeypatch, handler):
    original = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: original(*a, transport=transport, **kw))


def test_presets_include_named_services_and_default_audiences(company):
    from ai_company.core.llm import build_llm, model_credential_audience
    from ai_company.core.providers import PRESETS
    from ai_company.models import ModelConfig
    by_id = {p["id"]: p for p in PRESETS}
    for provider in ("arena", "gapgpt", "kaya", "tokenrouter-com", "tokenrouter-me", "openrouter", "groq", "gemini-compatible"):
        cfg = ModelConfig(provider=provider, model="example")
        llm = build_llm(company["settings"], cfg, db=company["service"].db)
        assert llm.base_url == by_id[provider]["base_url"]
        assert json.loads(model_credential_audience(provider, None)) == [provider, llm.base_url]
    assert model_credential_audience("tokenrouter-com", None) != model_credential_audience("tokenrouter-me", None)
    assert by_id["arena"]["base_url"] == "https://api.arena.ai/v1"
    assert by_id["arena"]["model_hint"] == "coding-router-preview"
    assert model_credential_audience("arena", None) != model_credential_audience("openai-compatible", by_id["arena"]["base_url"])


def test_arena_saved_key_discovery_and_chat_use_the_documented_routes(client, company, monkeypatch):
    headers = auth(company)
    secret = "arena-synthetic-test-key"
    presets = {item["id"]: item for item in client.get("/api/model/presets", headers=headers).json()["providers"]}
    assert presets["arena"]["base_url"] == "https://api.arena.ai/v1"
    saved = client.put("/api/model/shared", headers=headers,
        json={"provider": "arena", "model": "coding-router-preview", "api_key": secret})
    assert saved.status_code == 200 and secret not in saved.text
    requests = []
    def handler(req):
        requests.append((req.method, str(req.url)))
        assert req.headers["authorization"] == f"Bearer {secret}"
        if req.method == "GET":
            assert str(req.url) == "https://api.arena.ai/v1/models"
            return httpx.Response(200, json={"object": "list", "data": [
                {"id": "coding-router-preview"}, {"id": "vendor/example", "name": "Example model"}]})
        assert req.method == "POST" and str(req.url) == "https://api.arena.ai/v1/chat/completions"
        body = json.loads(req.content)
        assert body["model"] == "coding-router-preview" and body["messages"][0]["role"] == "user"
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello from the test double."}}],
                                        "usage": {"prompt_tokens": 8, "completion_tokens": 4}})
    mock_http(monkeypatch, handler)
    assert client.post("/api/model/discover", json={}).status_code == 403
    assert client.post("/api/model/test", json={}).status_code == 403
    listing = client.post("/api/model/discover", headers=headers, json={})
    assert listing.status_code == 200 and secret not in listing.text
    assert {m["id"] for m in listing.json()["models"]} == {"coding-router-preview", "vendor/example"}
    assert not any(m["free_listed"] for m in listing.json()["models"])
    assert client.post("/api/model/discover", headers=headers, json={"free_only": True}).json()["models"] == []
    tested = client.post("/api/model/test", headers=headers, json={})
    assert tested.status_code == 200 and secret not in tested.text
    assert tested.json()["ok"] and tested.json()["provider"] == "arena" and not tested.json()["simulated"]
    assert tested.json()["response"] == "Hello from the test double."
    usage = company["service"].db.list_usage()
    assert any(row["provider"] == "arena" and row["kind"] == "connection_test" for row in usage)
    before = list(requests)
    # A saved Arena secret is not sent to a different URL or a different
    # provider unless the founder explicitly saves a new destination/key.
    assert client.put("/api/model/shared", headers=headers,
        json={"provider": "arena", "model": "coding-router-preview", "base_url": "https://elsewhere.invalid/v1"}).status_code == 200
    assert client.post("/api/model/discover", headers=headers, json={}).status_code == 400
    assert client.post("/api/model/test", headers=headers, json={}).status_code == 400
    assert requests == before
    assert client.put("/api/model/shared", headers=headers,
        json={"provider": "openai-compatible", "model": "coding-router-preview", "base_url": "https://api.arena.ai/v1"}).status_code == 200
    assert client.post("/api/model/discover", headers=headers, json={}).status_code == 400
    assert client.post("/api/model/test", headers=headers, json={}).status_code == 400
    assert requests == before


def test_arena_structured_request_uses_json_mode_with_http_double(client, company, monkeypatch):
    from ai_company.core.llm import build_llm, call_llm, resolve_model_config

    headers = auth(company)
    secret = "arena-json-test-key"
    assert client.put("/api/model/shared", headers=headers,
        json={"provider": "arena", "model": "coding-router-preview", "api_key": secret}).status_code == 200
    seen = []
    def handler(req):
        assert str(req.url) == "https://api.arena.ai/v1/chat/completions"
        assert req.headers["authorization"] == f"Bearer {secret}"
        body = json.loads(req.content)
        assert body["model"] == "coding-router-preview"
        assert body["response_format"] == {"type": "json_object"}
        seen.append(body)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}],
                                        "usage": {"prompt_tokens": 2, "completion_tokens": 1}})
    mock_http(monkeypatch, handler)
    service = company["service"]
    cfg = resolve_model_config(company["settings"], None, service.db.get_company())
    llm = build_llm(company["settings"], cfg, db=service.db)
    result = asyncio.run(call_llm(llm, [{"role": "user", "content": "Return a JSON object."}],
                                  json_mode=True, retries=0))
    assert not result.error and json.loads(result.json_text) == {"ok": True}
    assert len(seen) == 1  # verifies our request shape, not actual Arena/model JSON support


def test_arena_auth_failure_is_sanitized(client, company, monkeypatch):
    headers = auth(company)
    secret = "arena-fake-secret"
    assert client.put("/api/model/shared", headers=headers,
        json={"provider": "arena", "model": "coding-router-preview", "api_key": secret}).status_code == 200
    mock_http(monkeypatch, lambda request: httpx.Response(401, json={"error": f"untrusted message containing {secret}"}))
    listing = client.post("/api/model/discover", headers=headers, json={})
    assert listing.status_code == 502 and "401" in listing.text and secret not in listing.text
    tested = client.post("/api/model/test", headers=headers, json={})
    assert tested.status_code == 200 and tested.json()["ok"] is False
    assert tested.json()["error"] == "HTTP 401" and secret not in tested.text


def test_arena_agent_uses_its_own_saved_key_not_the_shared_provider_key(client, company, monkeypatch):
    headers = auth(company)
    assert client.put("/api/model/shared", headers=headers,
        json={"provider": "openrouter", "model": "m", "api_key": "shared-test-key"}).status_code == 200
    assert client.patch("/api/agents/researcher/settings", headers=headers,
        json={"provider": "arena", "model": "coding-router-preview", "api_key": "agent-test-key"}).status_code == 200
    def handler(req):
        assert str(req.url).startswith("https://api.arena.ai/v1/")
        assert req.headers["authorization"] == "Bearer agent-test-key"
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "coding-router-preview"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}],
                                        "usage": {"prompt_tokens": 2, "completion_tokens": 1}})
    mock_http(monkeypatch, handler)
    listing = client.post("/api/model/discover", headers=headers, json={"agent_id": "researcher"})
    assert listing.status_code == 200 and listing.json()["models"][0]["id"] == "coding-router-preview"
    tested = client.post("/api/model/test", headers=headers, json={"agent_id": "researcher"})
    assert tested.status_code == 200 and tested.json()["ok"] and tested.json()["provider"] == "arena"
    assert "agent-test-key" not in listing.text + tested.text


def test_discover_saved_openrouter_and_filter_listed_zero_prices(client, company, monkeypatch):
    headers = auth(company)
    secret = "a-secret-key-not-in-output"
    assert client.put("/api/model/shared", headers=headers, json={"provider": "openrouter", "model": "m", "api_key": secret}).status_code == 200
    seen = []
    def handler(req):
        seen.append(req)
        assert str(req.url) == "https://openrouter.ai/api/v1/models"
        assert req.headers["authorization"] == f"Bearer {secret}"
        return httpx.Response(200, json={"data": [
            {"id": "vendor/a:free", "name": "A", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "openrouter/free", "pricing": {"prompt": "-1", "completion": "-1"}},
            {"id": "vendor/paid", "pricing": {"prompt": "0.1", "completion": "0"}},
            {"id": "vendor/extra", "pricing": {"prompt": "0", "completion": "0", "request": "1"}},
            {"id": "unknown", "pricing": {"prompt": "0"}},
            {"id": "vendor/leak", "name": secret}, {"id": secret}, {"id": "<img src=x>"},
        ]})
    mock_http(monkeypatch, handler)
    assert client.post("/api/model/discover", json={}).status_code == 403
    response = client.post("/api/model/discover", headers=headers, json={})
    assert response.status_code == 200 and secret not in response.text
    data = response.json()
    assert data["models"][0]["id"] == "vendor/a:free"
    assert [x["id"] for x in data["models"] if x["free_listed"]] == ["vendor/a:free"]
    filtered = client.post("/api/model/discover", headers=headers, json={"free_only": True}).json()
    assert [x["id"] for x in filtered["models"]] == ["vendor/a:free"]
    assert len(seen) == 2


def test_discovery_never_redirects_or_leaks_key_on_destination_change(client, company, monkeypatch):
    headers = auth(company)
    assert client.put("/api/model/shared", headers=headers, json={"provider":"gapgpt", "model":"m", "api_key":"secret"}).status_code == 200
    seen = []
    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(302, headers={"location":"https://attacker.example/models"})
    mock_http(monkeypatch, handler)
    res = client.post("/api/model/discover", headers=headers, json={})
    assert res.status_code == 502 and "302" in res.text and seen == ["https://api.gapgpt.app/v1/models"]
    assert client.put("/api/model/shared", headers=headers, json={"provider":"gapgpt", "model":"m", "base_url":"https://elsewhere.example/v1"}).status_code == 200
    res = client.post("/api/model/discover", headers=headers, json={})
    assert res.status_code == 400 and "not bound" in res.text and len(seen) == 1


def test_agent_discovery_uses_only_its_own_destination_and_key(client, company, monkeypatch):
    headers = auth(company)
    assert client.put("/api/model/shared", headers=headers, json={"provider":"gapgpt", "model":"m", "api_key":"shared-secret"}).status_code == 200
    assert client.patch("/api/agents/researcher/settings", headers=headers, json={"provider":"kaya", "model":"x", "api_key":"agent-secret"}).status_code == 200
    def handler(req):
        assert str(req.url) == "https://kayaai.ir/api/v1/models"
        assert req.headers["authorization"] == "Bearer agent-secret"
        return httpx.Response(200, json={"data":[{"id":"x"}]})
    mock_http(monkeypatch, handler)
    data = client.post("/api/model/discover", headers=headers, json={"agent_id":"researcher"}).json()
    assert data["models"] == [{"id":"x", "name":"x", "free_listed":False}]


def test_missing_or_unsupported_discovery_is_honest(client, company, monkeypatch):
    assert client.post("/api/model/discover", json={}).status_code == 403  # auth disabled: no privileged GET
    headers = auth(company)
    response = client.post("/api/model/discover", headers=headers, json={})
    assert response.status_code == 502 and "simulator" in response.text
    assert client.put("/api/model/shared", headers=headers, json={"provider":"kaya", "model":"x"}).status_code == 200
    mock_http(monkeypatch, lambda request: httpx.Response(404, text="private provider body"))
    response = client.post("/api/model/discover", headers=headers, json={})
    assert response.status_code == 502 and "404" in response.text and "private provider body" not in response.text
