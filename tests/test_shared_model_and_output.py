"""Shared model scope and output limits, exercised with local doubles only."""
from __future__ import annotations

import json

import httpx
import pytest

from ai_company.core.llm import LLMResponse, MockLLM
from ai_company.models import CompanyProfile


def budget(tokens=100_000):
    from ai_company.core.collaboration import BudgetState
    return BudgetState(max_turns=8, max_tokens=tokens, max_seconds=60)


def local_response(prompt, kind):
    text = MockLLM._readiness_answer(prompt) if kind == "readiness_answer" else MockLLM._readiness_review(prompt)
    return LLMResponse(text=text, provider="mock", model="scripted", tokens_in=10, tokens_out=20)


def auth(company):
    company["settings"].require_founder_token = True
    company["settings"].founder_token = "owner-for-test"
    return {"X-Founder-Token": "owner-for-test"}


def mock_http(monkeypatch, handler):
    original = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **kwargs: original(*args, transport=transport, **kwargs))


def test_default_and_explicit_environment_output_limit(monkeypatch):
    from ai_company.core.config import DEFAULT_MODEL_OUTPUT_TOKENS, Settings
    monkeypatch.delenv("COMPANY_LLM_MAX_TOKENS", raising=False)
    assert Settings().llm_max_tokens == DEFAULT_MODEL_OUTPUT_TOKENS == 8192
    monkeypatch.setenv("COMPANY_LLM_MAX_TOKENS", "900")
    assert Settings().llm_max_tokens == 900  # an intentional existing setting is not overwritten
    monkeypatch.setenv("COMPANY_LLM_MAX_TOKENS", "0")
    assert Settings().llm_max_tokens == 1


def test_unlimited_project_setting_keeps_a_finite_per_call_model_deadline(monkeypatch):
    from ai_company.core.config import Settings
    from ai_company.core.llm import MAX_LLM_CALL_SECONDS, OpenAICompatibleLLM, effective_llm_timeout

    monkeypatch.delenv("COMPANY_LLM_TIMEOUT", raising=False)
    assert Settings().llm_timeout == 90.0
    monkeypatch.setenv("COMPANY_LLM_TIMEOUT", "unlimited")
    settings = Settings()
    assert settings.llm_timeout is None  # the project-level preference remains explicit
    llm = OpenAICompatibleLLM("test-model", "https://example.invalid/v1", timeout=settings.llm_timeout)
    assert llm.timeout == MAX_LLM_CALL_SECONDS
    assert effective_llm_timeout(900) == MAX_LLM_CALL_SECONDS
    assert effective_llm_timeout(float("inf")) == MAX_LLM_CALL_SECONDS
    assert effective_llm_timeout(12) == 12


@pytest.mark.asyncio
async def test_direct_model_adapter_request_has_an_absolute_deadline(monkeypatch):
    import asyncio
    from ai_company.core.llm import OpenAICompatibleLLM, safe_model_error

    class StuckClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, *_args, **_kwargs):
            await asyncio.Event().wait()

    monkeypatch.setattr("httpx.AsyncClient", lambda *_a, **_k: StuckClient())
    model = OpenAICompatibleLLM("slow", "https://example.invalid/v1", timeout=0.02)
    result = await asyncio.wait_for(
        model.chat([{"role": "user", "content": "wait forever"}]), timeout=0.5)
    assert safe_model_error(result.error) == "ReadTimeout"


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_anthropic_adapter_request_has_an_absolute_deadline(monkeypatch):
    import asyncio
    from ai_company.core.llm import AnthropicLLM, safe_model_error

    class StuckClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, *_args, **_kwargs):
            await asyncio.Event().wait()

    monkeypatch.setattr("httpx.AsyncClient", lambda *_a, **_k: StuckClient())
    model = AnthropicLLM("slow", "test-key", base_url="https://example.invalid/v1", timeout=0.02)
    result = await asyncio.wait_for(
        model.chat([{"role": "user", "content": "wait forever"}]), timeout=0.5)
    assert safe_model_error(result.error) == "ReadTimeout"


@pytest.mark.parametrize("configured,expected", [(None, 8192), (300, 300), (4096, 4096), (16000, 16000)])
async def test_readiness_answer_and_review_honor_effective_output_limit(company, monkeypatch, configured, expected):
    import ai_company.org.readiness as module
    company["settings"].llm_max_tokens = 8192
    service = company["service"]
    profile = CompanyProfile(**service.db.get_company())
    profile.default_model.max_tokens = configured
    service.db.save_company(profile)
    calls = []

    async def model(_llm, messages, *, kind, max_tokens, retries, preflight, **_kwargs):
        preflight()
        calls.append((kind, max_tokens, retries))
        return local_response(messages[-1]["content"], kind)

    monkeypatch.setattr(module, "call_llm", model)
    assessment = await company["engine"].readiness.ensure("ceo", budget=budget())
    assert assessment["status"] == "passed"
    assert calls == [("readiness_answer", expected, 0), ("readiness_review", expected, 0)]
    assert assessment["stage_output_tokens"] == expected
    assert assessment["stage_output_limit_kind"] == ("server_default" if configured is None else "model_setting")
    assert assessment["configured_output_tokens"] == expected


@pytest.mark.asyncio
async def test_readiness_remains_bounded_by_remaining_budget_and_reports_it(company, monkeypatch):
    import ai_company.org.readiness as module
    company["settings"].llm_max_tokens = 50_000
    limits = []

    async def model(_llm, messages, *, kind, max_tokens, **_kwargs):
        limits.append(max_tokens)
        return local_response(messages[-1]["content"], kind)

    monkeypatch.setattr(module, "call_llm", model)
    assessment = await company["engine"].readiness.ensure("researcher", budget=budget(tokens=15_000))
    assert assessment["status"] == "passed"
    assert len(limits) == 2 and all(0 < value < 15_000 for value in limits)
    assert assessment["stage_output_tokens"] == limits[-1]
    assert assessment["configured_output_tokens"] == 50_000
    assert assessment["stage_output_limit_kind"] == "budget"


@pytest.mark.asyncio
@pytest.mark.parametrize("truncated_stage", ["readiness_answer", "readiness_review"])
async def test_empty_reasoning_length_stop_is_truncation_and_never_retries_implicitly(company, monkeypatch, truncated_stage):
    import ai_company.org.readiness as module
    calls = []
    company["settings"].llm_max_tokens = 8192

    async def model(_llm, messages, *, kind, retries, max_tokens, **_kwargs):
        calls.append((kind, retries, max_tokens))
        if kind == truncated_stage:
            return LLMResponse(text="", provider="mock", model="reasoner", tokens_in=10, tokens_out=8192,
                error="The model returned no text", raw={"choices": [{"finish_reason": "length"}]})
        return local_response(messages[-1]["content"], kind)

    monkeypatch.setattr(module, "call_llm", model)
    engine = company["engine"].readiness
    with pytest.raises(module.ReadinessError, match="Readiness model output was truncated"):
        await engine.ensure("ceo", budget=budget())
    record = engine.history("ceo")[0]
    assert record["status"] == "error" and record["failure_kind"] == "output_truncated"
    assert record["stage"] == ("answer_model" if truncated_stage == "readiness_answer" else "review_model")
    assert record["stage_output_tokens"] == 8192 and record["stage_output_limit_kind"] == "server_default"
    assert len(record["questions"]) == (0 if truncated_stage == "readiness_answer" else 3)
    assert not engine.status(company["directory"].get("ceo"))["ready"]
    before = list(calls)
    with pytest.raises(module.ReadinessError, match="explicitly retry"):
        await engine.ensure("ceo", budget=budget())
    assert calls == before and all(retries == 0 for _, retries, _ in calls)
    # Fixing a model setting makes the failed record stale but must not start a
    # new paid attempt behind the founder's back, even at the reservation race.
    profile = CompanyProfile(**company["service"].db.get_company())
    profile.default_model.model = "changed-after-error"
    company["service"].db.save_company(profile)
    agent = company["directory"].get("ceo")
    assert engine.status(agent)["status"] == "stale"
    with pytest.raises(module.ReadinessError, match="explicitly retry"):
        await engine.ensure("ceo", budget=budget())
    with pytest.raises(module.ReadinessError, match="explicitly retry"):
        engine._reserve(agent, None, force=False, budget=budget())
    assert calls == before
    async def fixed(_llm, messages, *, kind, **_kwargs):
        calls.append((kind, 0, 8192))
        return local_response(messages[-1]["content"], kind)
    monkeypatch.setattr(module, "call_llm", fixed)
    assert (await engine.ensure("ceo", budget=budget(), force=True))["status"] == "passed"
    assert len(calls) == len(before) + 2


def test_shared_save_applies_to_all_preserves_old_settings_and_routes_calls(client, company, monkeypatch):
    """Models and keys must resolve identically even for an overridden CEO and a new member."""
    headers = auth(company)
    service = company["service"]
    old_key, shared_key = "individual-test-key", "shared-test-key"
    old = {"provider": "openrouter", "model": "individual/model", "base_url": "https://individual.example/v1",
           "max_tokens": 333, "temperature": 0.7, "network_route": "direct", "api_key": old_key}
    assert client.patch("/api/agents/ceo/settings", headers=headers, json=old).status_code == 200
    saved_old = service.directory.get("ceo").model.model_dump()
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append((str(request.url), request.headers.get("authorization"), body))
        prompt = body["messages"][-1]["content"]
        if "[[TASK:readiness_answer]]" in prompt:
            text = MockLLM._readiness_answer(prompt)
        elif "[[TASK:readiness_review]]" in prompt:
            text = MockLLM._readiness_review(prompt)
        elif "Reply with a short greeting" in prompt:
            text = "hello"
        else:
            text = '{"content":"The CEO is responding.","intent":"answer"}'
        return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 20}})

    mock_http(monkeypatch, handler)
    shared = {"provider": "tokenrouter-com", "model": "vendor/reasoner", "base_url": "https://shared.example/v1",
              "api_key": shared_key, "max_tokens": 6000, "temperature": 0.4, "network_route": "auto"}
    response = client.put("/api/model/shared", headers=headers, json=shared)
    assert response.status_code == 200 and response.json()["shared_model_for_all"] is True
    assert not seen  # saving or selecting a model never makes a paid model call
    assert service.directory.get("ceo").model.model_dump() == saved_old
    created = client.post("/api/agents", headers=headers, json={"agent_id": "later", "name": "Later", "role": "Research",
        "model": {"provider": "openrouter", "model": "other", "base_url": "https://individual.example/v1"}})
    assert created.status_code == 200, created.text
    for agent in service.directory.list(include_retired=True):
        detail = client.get(f"/api/agents/{agent.agent_id}", headers=headers).json()
        cfg = detail["effective_model"]
        assert detail["shared_model_for_all"] is True
        assert (cfg["provider"], cfg["model"], cfg["base_url"], cfg["api_key_ref"], cfg["network_route"]) == (
            "tokenrouter-com", "vendor/reasoner", "https://shared.example/v1", "company", "auto")
        assert cfg["max_tokens"] == detail["effective_output_tokens"] == 6000
    attempt = client.post("/api/agents/ceo/readiness/retry", headers=headers)
    assert attempt.status_code == 200, attempt.text
    assert attempt.json()["assessment"]["status"] == "passed"
    assert len(seen) == 2 and all(url == "https://shared.example/v1/chat/completions" for url, _, _ in seen)
    assert all(key == f"Bearer {shared_key}" and body["model"] == "vendor/reasoner" and body["max_tokens"] == 6000
               for _, key, body in seen)
    answer = client.post("/api/consult", headers=headers, json={"agent_id": "ceo", "question": "Please answer"})
    assert answer.status_code == 200, answer.text
    assert len(seen) == 3 and seen[-1][1] == f"Bearer {shared_key}" and seen[-1][2]["max_tokens"] == 6000
    assert old_key not in response.text and shared_key not in response.text

    # Explicitly selecting advanced member overrides restores, rather than
    # deleting, the original config and original destination-bound key.
    reset = client.put("/api/model/shared", headers=headers, json={
        "provider": shared["provider"], "model": shared["model"], "base_url": shared["base_url"],
        "apply_to_all": False})
    assert reset.status_code == 200 and reset.json()["shared_model_for_all"] is False
    assert service.directory.get("ceo").model.model_dump() == saved_old
    tested = client.post("/api/model/test", headers=headers, json={"agent_id": "ceo"})
    assert tested.status_code == 200 and tested.json()["ok"]
    assert seen[-1][0] == "https://individual.example/v1/chat/completions"
    assert seen[-1][1] == f"Bearer {old_key}" and seen[-1][2]["max_tokens"] == 333


def test_staged_member_key_and_preview_never_bind_or_leak_to_shared_destination(client, company, monkeypatch):
    headers = auth(company)
    shared = {"provider": "tokenrouter-com", "model": "shared", "api_key": "shared-key"}
    assert client.put("/api/model/shared", headers=headers, json=shared).status_code == 200
    seen = []

    def handler(request):
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200, json={"data": [{"id": "listed"}]} if request.method == "GET" else
                              {"choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}]})

    mock_http(monkeypatch, handler)
    staged = client.patch("/api/agents/researcher/settings", headers=headers,
                          json={"provider": "openrouter", "model": "individual", "api_key": "member-key"})
    assert staged.status_code == 200 and staged.json()["model_override_active"] is False
    active = client.post("/api/model/test", headers=headers, json={"agent_id": "researcher"})
    assert active.status_code == 200 and active.json()["ok"]
    assert seen[-1] == ("https://api.tokenrouter.com/v1/chat/completions", "Bearer shared-key")
    # An explicit unsaved preview addresses the intended member destination.
    listing = client.post("/api/model/discover", headers=headers,
                          json={"agent_id": "researcher", "provider": "openrouter"})
    assert listing.status_code == 200
    assert seen[-1] == ("https://openrouter.ai/api/v1/models", "Bearer member-key")
    assert client.put("/api/model/shared", headers=headers, json={**shared, "apply_to_all": False}).status_code == 200
    active = client.post("/api/model/test", headers=headers, json={"agent_id": "researcher"})
    assert active.status_code == 200 and active.json()["ok"]
    assert seen[-1] == ("https://openrouter.ai/api/v1/chat/completions", "Bearer member-key")


def test_legacy_scope_is_preserved_until_a_shared_model_is_saved(client, company):
    service = company["service"]
    agent = service.directory.get("ceo")
    agent.model.model = "legacy-override"
    service.directory.save(agent)
    before = client.get("/api/model/shared").json()
    assert before["shared_model_for_all"] is None
    assert client.get("/api/agents/ceo").json()["effective_model"]["model"] == "legacy-override"
    assert client.put("/api/model/shared", json={"provider": "mock", "model": "shared-model"}).status_code == 200
    assert client.get("/api/agents/ceo").json()["effective_model"]["model"] == "shared-model"
    assert service.directory.get("ceo").model.model == "legacy-override"
    # The other supported shared-settings endpoint has the same default.
    assert client.patch("/api/company", json={"default_model": {"provider": "mock", "model": "new-shared"}}).status_code == 200
    assert client.get("/api/agents/ceo").json()["effective_model"]["model"] == "new-shared"


def test_connection_test_honors_limit_and_reports_empty_length_stop(client, company, monkeypatch):
    headers = auth(company)
    assert client.put("/api/model/shared", headers=headers, json={"provider": "tokenrouter-com", "model": "reasoner",
        "api_key": "key", "max_tokens": 4096}).status_code == 200
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": None}, "finish_reason": "length"}]})

    mock_http(monkeypatch, handler)
    result = client.post("/api/model/test", headers=headers, json={}).json()
    assert seen[0]["max_tokens"] == result["max_output_tokens"] == 4096
    assert result["ok"] is False and result["output_truncated"] is True
    assert result["error"] == "Model test output was truncated"


def test_direct_budget_can_be_adjusted_and_never_exceeds_server_cap(client, company, monkeypatch):
    import ai_company.org.readiness as module
    settings = company["settings"]
    settings.max_tokens_budget = 100_000
    settings.llm_max_tokens = 50_000
    assert client.get("/api/resources").json()["direct_budget_tokens"] == {
        "consult": 20_000, "room": 30_000, "readiness": 30_000, "multi_recipient": 60_000}
    changed = client.put("/api/resources/limits", json={"direct_max_tokens": 75_000, "hard_enabled": False})
    assert changed.status_code == 200
    assert changed.json()["direct_budget_tokens"]["readiness"] == 75_000
    assert client.get("/api/config").json()["direct_budget_tokens"]["readiness"] == 75_000
    calls = []

    async def model(_llm, messages, *, kind, max_tokens, **_kwargs):
        calls.append(max_tokens)
        return local_response(messages[-1]["content"], kind)

    monkeypatch.setattr(module, "call_llm", model)
    result = client.post("/api/agents/ceo/readiness/retry")
    assert result.status_code == 200, result.text
    assert result.json()["usage"]["max_tokens"] == 75_000 and calls == [50_000, 50_000]

    changed = client.put("/api/resources/limits", json={"direct_max_tokens": 200_000, "hard_enabled": False})
    assert changed.status_code == 200 and changed.json()["direct_budget_tokens"]["readiness"] == 100_000
    restored = client.put("/api/resources/limits", json={"direct_max_tokens": None, "hard_enabled": False})
    assert restored.status_code == 200 and restored.json()["direct_budget_tokens"]["readiness"] == 30_000


def test_shared_mode_fingerprint_ignores_inactive_override_and_invalidates_on_active_change(client, company):
    service, engine = company["service"], company["engine"].readiness
    # Keep an actual legacy override, then apply the shared mock to everyone.
    assert client.patch("/api/agents/ceo/settings", json={"provider": "mock", "model": "individual"}).status_code == 200
    shared = {"provider": "mock", "model": "shared-one"}
    assert client.put("/api/model/shared", json=shared).status_code == 200
    result = client.post("/api/agents/ceo/readiness/retry")
    assert result.status_code == 200 and result.json()["assessment"]["status"] == "passed"
    prior = result.json()["assessment"]["assessment_id"]
    assert engine.status(service.directory.get("ceo"))["ready"]
    # Saving a dormant per-member config neither changes effective routing nor
    # invalidates a passed assessment in shared mode.
    assert client.patch("/api/agents/ceo/settings", json={"provider": "mock", "model": "individual-two"}).status_code == 200
    state = engine.status(service.directory.get("ceo"))
    assert state["ready"] and state["latest"]["assessment_id"] == prior
    # A changed effective model or explicit activation of the dormant override
    # invalidates it; saving alone never generates a new assessment.
    assert client.put("/api/model/shared", json={**shared, "model": "shared-two"}).status_code == 200
    assert engine.status(service.directory.get("ceo"))["status"] == "stale"
    assert client.put("/api/model/shared", json=shared).status_code == 200
    assert engine.status(service.directory.get("ceo"))["ready"]
    assert client.put("/api/model/shared", json={**shared, "apply_to_all": False}).status_code == 200
    assert engine.status(service.directory.get("ceo"))["status"] == "stale"
    assert len(engine.history("ceo")) == 1


def test_readiness_http_error_has_priority_over_untrusted_length_metadata(client, company, monkeypatch):
    headers = auth(company)
    assert client.put("/api/model/shared", headers=headers, json={"provider": "arena", "model": "reasoner",
        "api_key": "local-key"}).status_code == 200
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(402, json={"error": {"code": "paid_credits_required", "message": "private"},
            "choices": [{"finish_reason": "length", "message": {"content": None}}]})
    mock_http(monkeypatch, handler)
    result = client.post("/api/agents/ceo/readiness/retry", headers=headers)
    assert result.status_code == 409 and "HTTP 402" in result.text
    record = company["engine"].readiness.history("ceo")[0]
    assert record["status"] == "error" and record["failure_kind"] == "provider_error"
    assert record["provider_error_code"] == "paid_credits_required" and "truncated" not in record["reason"]
    tested = client.post("/api/model/test", headers=headers, json={}).json()
    assert tested["error"] == "HTTP 402" and tested["output_truncated"] is False
    assert len(calls) == 2 and "local-key" not in result.text and "private" not in result.text


@pytest.mark.asyncio
async def test_direct_budgets_reach_all_non_project_paths_without_changing_time_or_turn_caps(company, monkeypatch):
    from types import SimpleNamespace
    from ai_company.core.resource_limits import ResourcePolicy
    from ai_company.models import Message, Room
    service, settings = company["service"], company["settings"]
    settings.max_tokens_budget, settings.max_seconds, settings.max_turns = 100_000, 160, 2
    service.resources.update(ResourcePolicy(direct_max_tokens=150_000, hard_enabled=False))
    captured = []

    async def turn(_agent, _project, room, *, budget, **_kwargs):
        captured.append((budget.max_tokens, budget.max_seconds, budget.max_turns))
        return SimpleNamespace(message=Message(room_id=room.room_id, sender_id="ceo", text="local reply"))

    async def ready(_agent_id, _project, budget, **_kwargs):
        captured.append((budget.max_tokens, budget.max_seconds, budget.max_turns))
        return {"status": "passed"}

    monkeypatch.setattr(service.engine, "run_turn", turn)
    monkeypatch.setattr(service.engine, "ensure_ready", ready)
    await service.consult("ceo", "question")
    room = Room(name="Local room", members=["ceo", "researcher"])
    service.db.save_room(room)
    await service.consult_in_room("ceo", room, "question")
    project = service.create_project(goal="Direct follow-up test", team=["researcher"])
    project.room_id = room.room_id
    service.db.save_project(project)
    await service.ask_agent(project.project_id, "researcher", "question")
    message = Message(room_id=room.room_id, sender_id="founder", text="question")
    await service._respond_to_founder(project, room, message, ["ceo", "researcher"], "question")
    await service.ensure_direct_agent("ceo")
    assert captured == [(100_000, 120, 2), (100_000, 160, 2), (100_000, 120, 2),
                        (100_000, 120, 2), (100_000, 120, 2), (100_000, 120, 2)]


def test_example_and_compose_model_defaults_match_runtime():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    assert "COMPANY_LLM_MAX_TOKENS=8192" in (root / ".env.example").read_text()
    compose = (root / "docker-compose.yml").read_text()
    assert "COMPANY_LLM_MAX_TOKENS=${COMPANY_LLM_MAX_TOKENS:-8192}" in compose
    assert "COMPANY_MAX_TURNS=${COMPANY_MAX_TURNS:-80}" in compose


@pytest.mark.parametrize("truncated_stage", ["answer", "review"])
def test_readiness_empty_length_stop_through_http_adapter(client, company, monkeypatch, truncated_stage):
    headers = auth(company)
    assert client.put("/api/model/shared", headers=headers, json={"provider": "tokenrouter-com", "model": "reasoner",
        "api_key": "local-key", "max_tokens": 4096}).status_code == 200
    seen = []
    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        prompt = body["messages"][-1]["content"]
        stage = "answer" if "[[TASK:readiness_answer]]" in prompt else "review"
        text = None if stage == truncated_stage else MockLLM._readiness_answer(prompt)
        return httpx.Response(200, json={"choices": [{"message": {"content": text},
            "finish_reason": "length" if stage == truncated_stage else "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 4096 if stage == truncated_stage else 50}})
    mock_http(monkeypatch, handler)
    result = client.post("/api/agents/ceo/readiness/retry", headers=headers)
    assert result.status_code == 409 and "truncated" in result.text
    record = company["engine"].readiness.history("ceo")[0]
    assert record["failure_kind"] == "output_truncated" and record["status"] == "error"
    assert record["stage"] == f"{truncated_stage}_model" and record["stage_output_tokens"] == 4096
    assert all(body["max_tokens"] == 4096 for body in seen)
    assert len(seen) == (1 if truncated_stage == "answer" else 2)
    assert len(record["questions"]) == (0 if truncated_stage == "answer" else 3)
    assert not company["engine"].readiness.status(company["directory"].get("ceo"))["ready"]
