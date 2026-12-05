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


def test_tokenrouter_free_deepseek_uses_low_reasoning_and_final_text(monkeypatch):
    from ai_company.core.llm import OpenAICompatibleLLM

    seen = []
    def handler(req):
        body = json.loads(req.content)
        seen.append(body)
        return httpx.Response(200, json={"choices": [{"message": {
            "content": "final answer", "reasoning_content": "private reasoning"
        }}]})
    mock_http(monkeypatch, handler)
    llm = OpenAICompatibleLLM(
        "deepseek/deepseek-v4.1-flash-1017-free", "https://api.tokenrouter.com/v1",
        "test-key", provider_label="tokenrouter-com")
    result = asyncio.run(llm.chat([{"role": "user", "content": "test"}], max_tokens=8192))
    assert result.text == "final answer"
    assert "private reasoning" not in result.text
    assert seen[0]["reasoning_effort"] == "low"
    assert seen[0]["max_tokens"] == 8192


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


def test_unsaved_arena_form_lists_models_then_saves_selected_model(client, company, monkeypatch):
    """Reproduce the first-run flow: saved provider is still mock during discovery."""
    from ai_company.core.vault import Vault

    headers = auth(company)
    secret = "temporary-arena-test-key"
    service = company["service"]
    original = service.db.get_company()
    seen = []
    def handler(req):
        seen.append((req.method, str(req.url)))
        assert req.headers["authorization"] == f"Bearer {secret}"
        if req.method == "GET":
            assert str(req.url) == "https://api.arena.ai/v1/models"
            return httpx.Response(200, json={"data": [
                {"id": "vendor/available", "name": "Available"},
                {"id": "vendor/redacted", "name": f"echo {secret}"},
                {"id": secret},
            ]})
        assert str(req.url) == "https://api.arena.ai/v1/chat/completions"
        assert json.loads(req.content)["model"] == "vendor/available"
        return httpx.Response(200, json={"choices": [{"message": {"content": "stub response"}}],
                                        "usage": {"prompt_tokens": 2, "completion_tokens": 1}})
    mock_http(monkeypatch, handler)
    preview = {"provider": "arena", "api_key": secret}  # no model, no prior save
    assert client.post("/api/model/discover", json=preview).status_code == 403
    assert not seen
    response = client.post("/api/model/discover", headers=headers, json=preview)
    assert response.status_code == 200 and secret not in response.text
    assert [row["id"] for row in response.json()["models"]] == ["vendor/available", "vendor/redacted"]
    assert response.json()["models"][1]["name"] == "echo [redacted]"
    assert service.db.get_company() == original
    assert not Vault(company["settings"], service.db).has("company")
    assert client.get("/api/model/shared", headers=headers).json()["effective"]["provider"] == "mock"
    assert client.put("/api/model/shared", headers=headers, json={
        "provider": "arena", "model": "vendor/available", "api_key": secret}).status_code == 200
    tested = client.post("/api/model/test", headers=headers, json={}).json()
    assert tested["ok"] and tested["model"] == "vendor/available" and not tested["simulated"]
    assert seen == [("GET", "https://api.arena.ai/v1/models"),
                    ("POST", "https://api.arena.ai/v1/chat/completions")]


def test_preview_never_forwards_a_saved_key_to_a_changed_destination(client, company, monkeypatch):
    from ai_company.core.vault import Vault

    headers = auth(company)
    saved_key, typed_key = "saved-arena-key", "typed-preview-key"
    assert client.put("/api/model/shared", headers=headers,
        json={"provider": "arena", "model": "original", "api_key": saved_key}).status_code == 200
    requests = []
    def handler(req):
        requests.append((str(req.url), req.headers.get("authorization")))
        return httpx.Response(200, json={"data": [{"id": "valid-model"}]})
    mock_http(monkeypatch, handler)
    changed = {"provider": "arena", "base_url": "https://other.example/v1"}
    response = client.post("/api/model/discover", headers=headers, json=changed)
    assert response.status_code == 400 and "not bound" in response.text and not requests
    response = client.post("/api/model/discover", headers=headers, json={**changed, "api_key": typed_key})
    assert response.status_code == 200 and typed_key not in response.text
    assert requests[-1] == ("https://other.example/v1/models", f"Bearer {typed_key}")
    response = client.post("/api/model/discover", headers=headers, json={"provider": "openai-compatible", "base_url": "https://api.arena.ai/v1"})
    assert response.status_code == 400 and len(requests) == 1
    response = client.post("/api/model/discover", headers=headers, json={"provider": "arena"})
    assert response.status_code == 200
    assert requests[-1] == ("https://api.arena.ai/v1/models", f"Bearer {saved_key}")
    # Previewing removal sends no saved key and does not delete it from the vault.
    response = client.post("/api/model/discover", headers=headers,
                           json={**changed, "clear_api_key": True})
    assert response.status_code == 200 and requests[-1] == ("https://other.example/v1/models", None)
    vault = Vault(company["settings"], company["service"].db)
    assert vault.has("company")
    assert client.post("/api/model/discover", headers=headers, json={}).status_code == 200
    assert requests[-1] == ("https://api.arena.ai/v1/models", f"Bearer {saved_key}")
    assert client.get("/api/model/shared", headers=headers).json()["configured"]["model"] == "original"


@pytest.mark.parametrize("provider,base_url,header,value", [
    ("anthropic", None, "x-api-key", "temporary-key"),
    ("openai-compatible", "https://custom.example/v1", "authorization", "Bearer temporary-key"),
])
def test_unsaved_preview_works_for_other_provider_protocols(client, company, monkeypatch, provider, base_url, header, value):
    headers = auth(company)
    seen = []
    def handler(req):
        seen.append(req)
        assert req.headers[header] == value
        return httpx.Response(200, json={"data": [{"id": "model-a"}]})
    mock_http(monkeypatch, handler)
    response = client.post("/api/model/discover", headers=headers, json={
        "provider": provider, "base_url": base_url, "api_key": "temporary-key"})
    assert response.status_code == 200 and response.json()["models"][0]["id"] == "model-a"
    expected = "https://api.anthropic.com/v1/models" if provider == "anthropic" else "https://custom.example/v1/models"
    assert len(seen) == 1 and str(seen[0].url) == expected
    if provider == "anthropic":
        assert seen[0].headers["anthropic-version"] == "2023-06-01"
    assert client.get("/api/model/shared", headers=headers).json()["effective"]["provider"] == "mock"


def test_agent_preview_uses_typed_key_or_inherited_matching_shared_key_without_saving(client, company, monkeypatch):
    from ai_company.core.vault import Vault

    headers = auth(company)
    assert client.put("/api/model/shared", headers=headers,
        json={"provider": "arena", "model": "company-model", "api_key": "company-key"}).status_code == 200
    service = company["service"]
    agent_before = service.directory.get("researcher").model.model_dump()
    requests = []
    def handler(req):
        requests.append((str(req.url), req.headers.get("authorization")))
        return httpx.Response(200, json={"data": [{"id": "agent-model"}]})
    mock_http(monkeypatch, handler)
    body = {"agent_id": "researcher", "provider": "arena", "api_key": "agent-temporary-key"}
    listing = client.post("/api/model/discover", headers=headers, json=body)
    assert listing.status_code == 200 and listing.json()["models"][0]["id"] == "agent-model"
    assert requests[-1] == ("https://api.arena.ai/v1/models", "Bearer agent-temporary-key")
    assert service.directory.get("researcher").model.model_dump() == agent_before
    assert not Vault(company["settings"], service.db).has("agent:researcher")
    inherited = client.post("/api/model/discover", headers=headers,
                            json={"agent_id": "researcher", "provider": "inherit"})
    assert inherited.status_code == 200
    assert requests[-1] == ("https://api.arena.ai/v1/models", "Bearer company-key")
    assert client.patch("/api/agents/researcher/settings", headers=headers,
        json={"provider": "openrouter", "model": "m", "api_key": "old-agent-key"}).status_code == 200
    count = len(requests)
    mismatched = client.post("/api/model/discover", headers=headers,
                             json={"agent_id": "researcher", "provider": "arena"})
    assert mismatched.status_code == 400 and len(requests) == count
    # Preview clearing the agent key can fall back to the matching shared key,
    # but leaves the actual saved agent credential untouched.
    cleared = client.post("/api/model/discover", headers=headers,
                          json={"agent_id": "researcher", "provider": "arena", "clear_api_key": True})
    assert cleared.status_code == 200 and requests[-1][1] == "Bearer company-key"
    assert service.directory.get("researcher").model.provider == "openrouter"
    assert Vault(company["settings"], service.db).has("agent:researcher")


def test_preview_rejects_invalid_or_conflicting_settings_without_exposing_keys(client, company, monkeypatch):
    headers = auth(company)
    secret = "sensitive-preview-key"
    seen = []
    fail = [False]
    def handler(req):
        seen.append(req)
        return httpx.Response(401, json={"error": secret}) if fail[0] else httpx.Response(200, json={"data": []})
    mock_http(monkeypatch, handler)
    bad = [
        {"api_key": secret},
        {"provider": "inherit", "api_key": secret},
        {"provider": "arena", "api_key": secret, "clear_api_key": True},
        {"provider": "arena", "api_key": secret + chr(10) + "invalid"},
        {"provider": "arena", "base_url": "https://user:password@example.com/v1", "api_key": secret},
    ]
    for index, body in enumerate(bad):
        response = client.post("/api/model/discover", headers=headers, json=body)
        assert response.status_code == 400 and secret not in response.text, f"invalid case {index}"
    assert not seen
    fail[0] = True
    response = client.post("/api/model/discover", headers=headers,
                           json={"provider": "arena", "api_key": secret})
    assert response.status_code == 502 and "401" in response.text and secret not in response.text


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
        json={"provider": "openrouter", "model": "m", "api_key": "shared-test-key", "apply_to_all": False}).status_code == 200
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
    assert client.put("/api/model/shared", headers=headers, json={"provider":"gapgpt", "model":"m", "api_key":"shared-secret", "apply_to_all":False}).status_code == 200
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


@pytest.mark.parametrize("provider,base_url", [
    ("tokenrouter-com", "https://api.tokenrouter.com/v1"),
    ("tokenrouter-me", "https://tokenrouter.me/v1"),
    ("tokenrouter-io", "https://api.tokenrouter.io/v1"),
    ("token-router-org", "https://beta.token-router.org/v1"),
])
def test_tokenrouter_unsaved_list_select_save_and_inherit(client, company, monkeypatch, provider, base_url):
    """Endpoint and Bearer contract via a double; this is not a real account."""
    from ai_company.core.vault import Vault

    headers = auth(company)
    db = company["service"].db
    original = db.get_company()
    seen = []
    def handler(req):
        seen.append((req.method, str(req.url), req.headers.get("authorization")))
        assert req.headers["authorization"] == "Bearer tokenrouter-test-key"
        if req.method == "GET":
            assert str(req.url) == base_url + "/models"
            return httpx.Response(200, json={"object": "list", "data": [
                {"id": "vendor/model-a", "object": "model"},
                {"id": "vendor/model-b", "name": "Model B"},
            ]})
        assert str(req.url) == base_url + "/chat/completions"
        assert json.loads(req.content)["model"] == "vendor/model-b"
        return httpx.Response(200, json={"choices": [{"message": {"content": "test answer"}}]})
    mock_http(monkeypatch, handler)
    # No model and no preliminary save. A copied Bearer prefix and surrounding
    # spaces must not produce a double Bearer header or a different saved key.
    entered = "  Bearer tokenrouter-test-key  "
    preview = client.post("/api/model/discover", headers=headers,
                          json={"provider": provider, "api_key": entered})
    assert preview.status_code == 200 and "tokenrouter-test-key" not in preview.text
    assert preview.json()["provider"] == provider
    assert [row["id"] for row in preview.json()["models"]] == ["vendor/model-a", "vendor/model-b"]
    assert db.get_company() == original and not Vault(company["settings"], db).has("company")
    saved = client.put("/api/model/shared", headers=headers,
                       json={"provider": provider, "model": "vendor/model-b", "api_key": entered})
    assert saved.status_code == 200 and "tokenrouter-test-key" not in saved.text
    assert client.post("/api/model/discover", headers=headers, json={}).status_code == 200
    assert client.post("/api/model/discover", headers=headers,
                       json={"agent_id": "researcher", "provider": "inherit"}).status_code == 200
    result = client.post("/api/model/test", headers=headers, json={}).json()
    assert result["ok"] and result["provider"] == provider and not result["simulated"]
    assert seen == [("GET", base_url + "/models", "Bearer tokenrouter-test-key")] * 3 + [
        ("POST", base_url + "/chat/completions", "Bearer tokenrouter-test-key")]


def test_tokenrouter_domain_isolation_and_agent_own_key(client, company, monkeypatch):
    headers = auth(company)
    seen = []
    def handler(req):
        seen.append((str(req.url), req.headers.get("authorization")))
        return httpx.Response(200, json={"data": [{"id": "vendor/model"}]})
    mock_http(monkeypatch, handler)
    assert client.put("/api/model/shared", headers=headers,
        json={"provider": "tokenrouter-com", "model": "shared", "api_key": "com-key", "apply_to_all": False}).status_code == 200
    # The saved .com key is never sent to .me, even on an otherwise valid form.
    other = client.post("/api/model/discover", headers=headers, json={"provider": "tokenrouter-me"})
    assert other.status_code == 400 and not seen
    own = client.post("/api/model/discover", headers=headers, json={
        "agent_id": "researcher", "provider": "tokenrouter-me", "api_key": "  Bearer me-agent-key  "})
    assert own.status_code == 200
    assert seen == [("https://tokenrouter.me/v1/models", "Bearer me-agent-key")]
    assert company["service"].directory.get("researcher").model.provider == "inherit"
    saved = client.patch("/api/agents/researcher/settings", headers=headers, json={
        "provider": "tokenrouter-me", "model": "vendor/model", "api_key": "  Bearer me-agent-key  "})
    assert saved.status_code == 200 and "me-agent-key" not in saved.text
    assert client.post("/api/model/discover", headers=headers, json={"agent_id": "researcher"}).status_code == 200
    assert seen[-1] == ("https://tokenrouter.me/v1/models", "Bearer me-agent-key")
    assert client.post("/api/model/discover", headers=headers, json={}).status_code == 200
    assert seen[-1] == ("https://api.tokenrouter.com/v1/models", "Bearer com-key")


@pytest.mark.parametrize("status", [302, 400, 401, 403, 404, 429, 500, 502])
def test_discovery_exposes_sanitized_upstream_status_without_fallback(client, company, monkeypatch, status):
    headers = auth(company)
    secret = "never-show-this-key"
    seen = []
    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(status, headers={"location": "https://other.example/models"},
                              json={"error": f"private upstream body {secret}"})
    mock_http(monkeypatch, handler)
    response = client.post("/api/model/discover", headers=headers,
                           json={"provider": "tokenrouter-com", "api_key": secret})
    assert response.status_code == 502
    assert response.json() == {"detail": f"Model list returned HTTP {status}",
                               "code": "upstream_http", "upstream_status": status}
    assert response.headers["cache-control"] == "no-store"
    assert secret not in response.text and "private upstream" not in response.text
    assert seen == ["https://api.tokenrouter.com/v1/models"]  # no redirects or pricing fallback


@pytest.mark.parametrize("exception,code", [
    (httpx.ConnectTimeout("private connection timed out"), "timeout"),
    (httpx.ProxyError("private proxy error"), "proxy_error"),
    (httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] private certificate error"), "tls_error"),
    (httpx.ConnectError("getaddrinfo failed: private address"), "dns_error"),
    (httpx.ConnectError("private network error"), "connection_error"),
    (httpx.DecodingError("private malformed encoding"), "invalid_response"),
])
def test_discovery_categorizes_network_errors_without_exposing_exception(client, company, monkeypatch, exception, code):
    headers = auth(company)
    def handler(req):
        raise exception
    mock_http(monkeypatch, handler)
    response = client.post("/api/model/discover", headers=headers,
                           json={"provider": "tokenrouter-com", "api_key": "local-test-secret"})
    assert response.status_code == 502 and response.json()["code"] == code
    assert response.json()["upstream_status"] is None
    assert "private" not in response.text and "local-test-secret" not in response.text


@pytest.mark.parametrize("body", [b"not-json local-test-secret", b'{"models": []}', b'{"data": {}}'])
def test_discovery_categorizes_incompatible_payload_without_echoing_it(client, company, monkeypatch, body):
    headers = auth(company)
    mock_http(monkeypatch, lambda req: httpx.Response(200, content=body))
    response = client.post("/api/model/discover", headers=headers,
                           json={"provider": "tokenrouter-com", "api_key": "local-test-secret"})
    assert response.status_code == 502 and response.json()["code"] == "invalid_response"
    assert "local-test-secret" not in response.text and "not-json" not in response.text


def test_discovery_stream_size_bound_and_larger_catalog(client, company, monkeypatch):
    headers = auth(company)
    class Oversized(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(5):
                yield b"x" * 1_000_000
    with monkeypatch.context() as patch:
        mock_http(patch, lambda req: httpx.Response(200, stream=Oversized()))
        response = client.post("/api/model/discover", headers=headers,
                               json={"provider": "tokenrouter-com", "api_key": "synthetic-key"})
        assert response.status_code == 502 and response.json()["code"] == "response_too_large"
    models = [{"id": f"vendor/model-{n:04d}"} for n in range(601)]
    mock_http(monkeypatch, lambda req: httpx.Response(200, json={"data": models}))
    response = client.post("/api/model/discover", headers=headers,
                           json={"provider": "tokenrouter-com", "api_key": "synthetic-key"})
    assert response.status_code == 200 and len(response.json()["models"]) == 601
    assert response.json()["models"][-1]["id"] == "vendor/model-0600"
    assert response.json()["truncated"] is False
    models.extend({"id": f"vendor/model-{n:04d}"} for n in range(601, 5001))
    limited = client.post("/api/model/discover", headers=headers,
                          json={"provider": "tokenrouter-com", "api_key": "synthetic-key"})
    assert limited.status_code == 200 and len(limited.json()["models"]) == 5000
    assert limited.json()["truncated"] is True


def test_malformed_new_model_keys_are_rejected_without_reusing_saved_or_changing_it(client, company, monkeypatch):
    headers = auth(company)
    seen = []
    def handler(req):
        seen.append(req.headers.get("authorization"))
        return httpx.Response(200, json={"data": [{"id": "m"}]})
    mock_http(monkeypatch, handler)
    assert client.put("/api/model/shared", headers=headers,
        json={"provider": "tokenrouter-com", "model": "m", "api_key": "saved-secret"}).status_code == 200
    for bad in ("   ", "Bearer ", "contains space", "bad\nkey", "کلید"):
        listing = client.post("/api/model/discover", headers=headers,
                              json={"provider": "tokenrouter-com", "api_key": bad})
        assert listing.status_code == 400 and not seen
        saved = client.put("/api/model/shared", headers=headers,
                           json={"provider": "tokenrouter-com", "model": "m", "api_key": bad})
        assert saved.status_code == 400 and "saved-secret" not in saved.text
        agent = client.patch("/api/agents/researcher/settings", headers=headers,
                             json={"provider": "tokenrouter-com", "api_key": bad})
        assert agent.status_code == 400 and "saved-secret" not in agent.text
    assert client.post("/api/model/discover", headers=headers, json={}).status_code == 200
    assert seen == ["Bearer saved-secret"]
    invalid_url = client.post("/api/model/discover", headers=headers, json={
        "provider": "tokenrouter-com", "base_url": "https://example.com:not-a-port/v1", "api_key": "temp"})
    assert invalid_url.status_code == 400 and len(seen) == 1


# --- Local models: no key, and the context window actually reaches Ollama ---

def test_local_provider_needs_no_api_key(company):
    """A founder with no account anywhere must still be able to run a model."""
    from ai_company.core.llm import build_llm, model_credential_audience
    from ai_company.models import ModelConfig
    for provider in ("local", "ollama"):
        cfg = ModelConfig(provider=provider, model="llama3.1:8b")
        llm = build_llm(company["settings"], cfg, db=company["service"].db)
        assert llm.base_url == "http://127.0.0.1:11434/v1"
        assert llm.api_key == ""          # nothing was demanded, nothing is sent
        assert llm.is_ollama is True
    # The audience is bound to the destination, so a cloud key is never
    # shipped to a local server and vice versa.
    assert json.loads(model_credential_audience("local", None)) == [
        "local", "http://127.0.0.1:11434/v1"]


def test_context_window_reaches_ollama_but_not_other_servers(monkeypatch):
    from ai_company.core.llm import OpenAICompatibleLLM

    seen = []
    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
    mock_http(monkeypatch, handler)

    local = OpenAICompatibleLLM("llama3.1:8b", "http://127.0.0.1:11434/v1", "",
                                provider_label="local", context_window=32768)
    asyncio.run(local.chat([{"role": "user", "content": "hi"}]))
    assert seen[-1]["options"] == {"num_ctx": 32768}

    cloud = OpenAICompatibleLLM("gpt-4o", "https://api.openai.com/v1", "k",
                                context_window=32768)
    asyncio.run(cloud.chat([{"role": "user", "content": "hi"}]))
    assert "options" not in seen[-1]      # unknown keys would be rejected
    assert "num_ctx" not in json.dumps(seen[-1])


def test_ollama_is_detected_by_label_or_port_only():
    from ai_company.core.llm import looks_like_ollama

    assert looks_like_ollama("http://127.0.0.1:11434/v1")
    assert looks_like_ollama(None, "ollama") and looks_like_ollama(None, "local")
    # A remote server on the same port is not Ollama, and a cloud hostnever is.
    assert not looks_like_ollama("http://192.168.1.9:11434/v1")
    assert not looks_like_ollama("https://api.openai.com/v1", "openai")


def test_local_detection_reports_servers_and_models(client, company, monkeypatch):
    headers = auth(company)

    def handler(req):
        if req.url.port == 11434 and req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen3.5:8b"}, {"id": "gemma4:12b"}]})
        raise httpx.ConnectError("closed", request=req)
    mock_http(monkeypatch, handler)

    body = client.get("/api/model/local", headers=headers).json()
    assert body["found"] is True and len(body["servers"]) == 1
    server = body["servers"][0]
    assert server["label"] == "Ollama" and server["needs_key"] is False
    assert server["models"] == ["qwen3.5:8b", "gemma4:12b"]
    assert server["base_url"] == "http://127.0.0.1:11434/v1"


def test_local_detection_is_honest_when_nothing_is_running(client, company, monkeypatch):
    headers = auth(company)

    def handler(req):
        raise httpx.ConnectError("nothing listening", request=req)
    mock_http(monkeypatch, handler)

    body = client.get("/api/model/local", headers=headers).json()
    assert body["found"] is False and body["servers"] == []
    # The hint must tell a beginner what to do, not just report a failure.
    assert "Ollama" in body["hint"] and "no API key" in body["hint"]


def test_local_detection_requires_founder(client, company):
    company["settings"].require_founder_token = True
    company["settings"].founder_token = "test-founder"
    assert client.get("/api/model/local").status_code in (401, 403)


def test_local_preset_is_visible_and_marks_itself_keyless():
    from ai_company.core.providers import PRESETS

    by_id = {p["id"]: p for p in PRESETS}
    assert by_id["local"]["needs_key"] == "no"
    assert by_id["local"]["base_url"] == "http://127.0.0.1:11434/v1"
    assert "کلید" in by_id["local"]["label"]      # the menu itself says it


def test_saved_context_window_travels_from_the_form_to_the_local_server(client, company, monkeypatch):
    """The end-to-end version of the bug: a saved window must actually be sent.

    Saving used to accept a context window and then silently drop it, so a
    long document was truncated by Ollama's 4096-token default with no error
    anywhere in the UI.
    """
    headers = auth(company)
    seen = []
    def handler(req):
        if req.method == "PUT" or req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen3.5:8b"}]})
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
    mock_http(monkeypatch, handler)

    saved = client.put("/api/model/shared", headers=headers, json={
        "provider": "local", "model": "qwen3.5:8b", "context_window": 32768,
        "apply_to_all": True})
    assert saved.status_code == 200, saved.text
    assert saved.json()["has_shared_key"] is False   # nothing was needed

    tested = client.post("/api/model/test", headers=headers, json={})
    assert tested.status_code == 200 and tested.json()["ok"] is True, tested.text
    assert seen and seen[-1]["options"] == {"num_ctx": 32768}


def test_pasted_keys_lose_paste_artifacts_but_keep_security_rejections():
    """A correct key must not look wrong because of how it was copied.

    A key copied from a provider's page arrives with a trailing newline or a
    zero-width mark; a key re-typed on a Persian keyboard has Persian digits.
    All three used to be rejected as "malformed", which reads to a founder as
    "my key is wrong" when the key itself was fine.
    """
    from ai_company.core.llm import normalize_model_api_key as normalize

    # artifacts that are never part of a key are removed
    assert normalize("  sk-abc123  \n") == "sk-abc123"
    assert normalize("sk-abc123\n") == "sk-abc123"
    assert normalize("Bearer sk-abc123") == "sk-abc123"
    assert normalize("Bearer sk-abc123\n") == "sk-abc123"
    assert normalize("\ufeffsk-abc123\u00a0") == "sk-abc123"
    assert normalize("sk-abc\u200c123") == "sk-abc123"      # zero-width non-joiner
    assert normalize("sk-۱۲۳") == "sk-123"                  # Persian digits
    assert normalize("sk-٤٥٦") == "sk-456"                  # Arabic-Indic digits

    # still refused, because joining these would build a different key or
    # allow header injection
    for bad in ("sk abc", "sk-ab\nc123", "sk-ab\tc", "   ", "", "کلید", "x" * 5000):
        with pytest.raises(ValueError):
            normalize(bad)


def test_a_missing_v1_segment_is_corrected_instead_of_reported_as_a_404(client, company, monkeypatch):
    """Pasting the endpoint instead of the base URL is the most common mistake.

    The app must try the corrected path on the SAME host and say which URL
    worked. It must never invent a different destination.
    """
    headers = auth(company)
    seen = []
    def handler(req):
        seen.append(str(req.url))
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "openai/gpt-4o"}]})
        return httpx.Response(404, json={"error": {"message": "no such route"}})
    mock_http(monkeypatch, handler)

    for wrong in ("http://127.0.0.1:8400", "http://127.0.0.1:8400/v1/models",
                  "http://127.0.0.1:8400/v1/chat/completions"):
        body = client.post("/api/model/discover", headers=headers,
                           json={"provider": "openai-compatible", "base_url": wrong,
                                 "api_key": "k"}).json()
        assert body["corrected_base_url"] == "http://127.0.0.1:8400/v1", (wrong, body)
        assert [m["id"] for m in body["models"]] == ["openai/gpt-4o"]
        assert "http://127.0.0.1:8400/v1" in body["note"]
    # every attempt stayed on the typed host
    assert all(url.startswith("http://127.0.0.1:8400") for url in seen)


def test_self_correction_never_leaves_the_typed_host(client, company, monkeypatch):
    """A wrong URL must not turn into a request to somewhere else."""
    headers = auth(company)
    seen = []
    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(404, json={"error": {"message": "no such route"}})
    mock_http(monkeypatch, handler)

    response = client.post("/api/model/discover", headers=headers,
                           json={"provider": "openai-compatible",
                                 "base_url": "https://provider.example/v9/api",
                                 "api_key": "k"})
    assert response.status_code == 502
    assert response.json()["code"] == "upstream_http"
    assert all(url.startswith("https://provider.example/") for url in seen)
    assert not any("openai.com" in url for url in seen)


def test_base_url_suggestions_are_pure_rewrites_of_the_same_destination():
    from ai_company.core.providers import base_url_suggestions

    # a bare host gets the conventional /v1
    assert base_url_suggestions("http://h:1") == ["http://h:1/v1"]
    # a pasted /models is dropped, and the bare host is also offered because
    # some servers really do serve /models at the root
    assert base_url_suggestions("http://h:1/models") == ["http://h:1", "http://h:1/v1"]
    assert base_url_suggestions("http://h:1/v1/chat/completions") == ["http://h:1/v1"]
    assert base_url_suggestions("http://h:1/v1") == []
    # an existing non-v1 version segment is respected, not appended to
    assert base_url_suggestions("https://api.example.com/api/v2") == []
    assert base_url_suggestions("") == []
