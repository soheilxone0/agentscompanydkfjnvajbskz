"""Readiness diagnostics and explicit retries use only deterministic local doubles."""
from __future__ import annotations

import asyncio

import pytest

from ai_company.core.llm import LLMResponse, MockLLM


def assessment_budget(seconds=60):
    from ai_company.core.collaboration import BudgetState
    return BudgetState(max_turns=5, max_tokens=100_000, max_seconds=seconds)


@pytest.mark.asyncio
async def test_unlimited_project_keeps_finite_hard_deadline_for_readiness_calls(company, monkeypatch):
    import ai_company.org.readiness as module

    company["settings"].llm_timeout = None
    calls = []

    async def slow_but_valid(_llm, messages, **kwargs):
        await asyncio.sleep(0.06)
        kind = kwargs["kind"]
        prompt = messages[-1]["content"]
        text = (MockLLM._readiness_answer(prompt) if kind == "readiness_answer"
                else MockLLM._readiness_review(prompt))
        calls.append(kind)
        return LLMResponse(text=text, provider="mock", model="slow-valid", tokens_in=10, tokens_out=20)

    monkeypatch.setattr(module, "call_llm", slow_but_valid)
    engine = company["engine"].readiness
    result = await engine.ensure("researcher", budget=assessment_budget(seconds=-1))
    assert result["status"] == "passed"
    assert calls == ["readiness_answer", "readiness_review"]
    assert result["deadline_kind"] == "model"
    assert result["stage_timeout_seconds"] == 300
    assert result["recovery_after"] >= result["created_at"] + module.MAX_READINESS_ASSESSMENT_SECONDS


@pytest.mark.asyncio
async def test_review_timeout_retains_answers_and_never_grants_readiness(company, monkeypatch):
    import ai_company.org.readiness as module
    company["settings"].llm_timeout = 0.05
    calls = []

    class LocalModel:
        provider, model, db = "mock", "slow-review", company["service"].db

        async def chat(self, messages, **_kwargs):
            prompt = messages[-1]["content"]
            calls.append(prompt)
            if "[[TASK:readiness_answer]]" in prompt:
                return LLMResponse(text=MockLLM._readiness_answer(prompt), provider=self.provider,
                                   model=self.model, tokens_in=10, tokens_out=20)
            await asyncio.sleep(3)

    monkeypatch.setattr(module, "build_llm", lambda *_a, **_kw: LocalModel())
    engine = company["engine"].readiness
    with pytest.raises(module.ReadinessError, match="timed out during review"):
        await engine.ensure("researcher", budget=assessment_budget())
    latest = engine.history("researcher")[0]
    assert latest["status"] == "error" and latest["failure_kind"] == "timeout"
    assert latest["stage"] == "review_model" and latest["deadline_kind"] == "model"
    assert latest["stage_timeout_seconds"] == 0.05
    assert len(latest["questions"]) == 3 and latest["score"] is None
    assert not engine.status(company["directory"].get("researcher"))["ready"]
    assert len(calls) == 2
    usage = company["service"].db.list_usage()
    assert [u["status"] for u in reversed(usage)] == ["completed", "timeout"]
    assert usage[0]["cost_usd"] is None
    with pytest.raises(module.ReadinessError, match="explicitly retry"):
        await engine.ensure("researcher", budget=assessment_budget())
    assert len(calls) == 2  # no automatic provider retry


@pytest.mark.asyncio
async def test_resource_wait_exhausts_budget_before_retrieval_or_model(company, monkeypatch):
    import ai_company.org.readiness as module
    service, engine = company["service"], company["engine"].readiness
    entered = []
    async def wait():
        entered.append(True)
        await asyncio.sleep(3)
    monkeypatch.setattr(service.db.resource_controller, "wait_for_capacity", wait)
    monkeypatch.setattr(module, "build_llm", lambda *_a, **_kw: pytest.fail("model must not be built"))
    with pytest.raises(module.ReadinessDeferred, match="Resource limits"):
        await engine.ensure("researcher", budget=assessment_budget(seconds=1))
    record = engine.history("researcher")[0]
    assert entered and record["stage"] == "resource_wait"
    assert record["status"] == "deferred" and record["failure_kind"] == "budget"
    assert not service.db.list_usage()
    assert not engine.status(company["directory"].get("researcher"))["ready"]


@pytest.mark.asyncio
async def test_model_stage_can_be_limited_by_remaining_total_budget(company, monkeypatch):
    import ai_company.org.readiness as module
    company["settings"].llm_timeout = 90

    class SlowModel:
        provider, model, db = "mock", "budget-test", company["service"].db
        async def chat(self, *_args, **_kwargs):
            await asyncio.sleep(3)

    monkeypatch.setattr(module, "build_llm", lambda *_a, **_kw: SlowModel())
    engine = company["engine"].readiness
    with pytest.raises(module.ReadinessError, match="timed out during answer"):
        await engine.ensure("researcher", budget=assessment_budget(seconds=1))
    record = engine.history("researcher")[0]
    assert record["stage"] == "answer_model" and record["deadline_kind"] == "budget"
    assert record["stage_timeout_seconds"] <= 1
    assert not engine.status(company["directory"].get("researcher"))["ready"]


def test_explicit_retry_can_extend_transport_timeout_but_never_server_budget(client, company, monkeypatch):
    import ai_company.org.readiness as module
    settings, engine = company["settings"], company["engine"].readiness
    settings.require_founder_token, settings.founder_token = True, "owner-for-test"
    settings.max_seconds = 250
    settings.llm_timeout = 1
    headers = {"X-Founder-Token": "owner-for-test"}
    calls = []

    class LocalModel:
        timeout, provider, model = 1, "mock", "local-stub"

    monkeypatch.setattr(module, "build_llm", lambda *_a, **_kw: LocalModel())

    async def answer(llm, messages, *, kind, retries, preflight, **_kwargs):
        preflight()
        calls.append((kind, llm.timeout, retries))
        prompt = messages[-1]["content"]
        text = MockLLM._readiness_answer(prompt) if kind == "readiness_answer" else MockLLM._readiness_review(prompt)
        return LLMResponse(text=text, provider="mock", model="local-stub", tokens_in=3, tokens_out=4)

    monkeypatch.setattr(module, "call_llm", answer)
    path = "/api/agents/researcher/readiness/retry"
    assert client.post(path, json={"model_timeout_seconds": 180}).status_code == 403
    for value in (0, 9, 301, -1):
        assert client.post(path, headers=headers, json={"model_timeout_seconds": value}).status_code == 422
    assert not calls
    response = client.post(path, headers=headers, json={"model_timeout_seconds": 180})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["assessment"]["status"] == "passed"
    assert payload["assessment"]["model_timeout_seconds"] == 180
    assert payload["usage"]["max_seconds"] == 250  # min(2*180+30, server cap)
    assert calls == [("readiness_answer", 180, 0), ("readiness_review", 180, 0)]
    assert settings.llm_timeout == 1  # only this explicit attempt changed
    assert engine.status(company["directory"].get("researcher"))["ready"]


@pytest.mark.asyncio
async def test_force_retry_does_not_replace_a_longer_running_assessment(company, monkeypatch):
    import ai_company.org.readiness as module
    settings, service = company["settings"], company["service"]
    settings.llm_timeout = 0.05
    engine = company["engine"].readiness
    entered = asyncio.Event()
    calls = []

    class LocalModel:
        provider, model, timeout, db = "mock", "slow", 0.05, service.db
        async def chat(self, *_args, **_kwargs):
            calls.append(1)
            entered.set()
            await asyncio.sleep(30)

    monkeypatch.setattr(module, "build_llm", lambda *_a, **_kw: LocalModel())
    job = asyncio.create_task(engine.ensure("researcher", budget=assessment_budget(seconds=60),
                                            force=True, model_timeout_seconds=10))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        first = engine.history("researcher")[0]
        # Simulate an old created_at: the former two-default-timeouts recovery
        # rule would have replaced this still-active longer assessment.
        service.db.execute("UPDATE readiness_assessments SET created_at=created_at-1000 WHERE assessment_id=?",
                           (first["assessment_id"],))
        assert first["recovery_after"] > first["created_at"] + 30
        with pytest.raises(module.ReadinessError, match="already running"):
            await engine.ensure("researcher", budget=assessment_budget(), force=True)
        assert engine.history("researcher")[0]["assessment_id"] == first["assessment_id"]
        assert calls == [1]
    finally:
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
    assert engine.history("researcher")[0]["status"] == "interrupted"
    assert not engine.status(company["directory"].get("researcher"))["ready"]


@pytest.mark.asyncio
async def test_timeout_override_is_never_accepted_for_automatic_assessments(company):
    import ai_company.org.readiness as module
    with pytest.raises(module.ReadinessError, match="explicit readiness retry"):
        await company["engine"].readiness.ensure("researcher", budget=assessment_budget(), model_timeout_seconds=180)
    assert not company["engine"].readiness.history("researcher")
