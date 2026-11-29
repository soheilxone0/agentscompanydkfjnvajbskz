"""Model listing is tested against HTTP doubles, not live provider accounts."""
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
    for provider in ("gapgpt", "kaya", "tokenrouter-com", "tokenrouter-me", "openrouter", "groq", "gemini-compatible"):
        cfg = ModelConfig(provider=provider, model="example")
        llm = build_llm(company["settings"], cfg, db=company["service"].db)
        assert llm.base_url == by_id[provider]["base_url"]
        assert json.loads(model_credential_audience(provider, None)) == [provider, llm.base_url]
    assert model_credential_audience("tokenrouter-com", None) != model_credential_audience("tokenrouter-me", None)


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
