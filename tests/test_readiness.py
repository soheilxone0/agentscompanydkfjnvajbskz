"""Cold automatic assessments, failure gates, stale sources and concurrency.

All models here are deterministic test doubles, not proof of real expertise.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from ai_company.core.llm import LLMResponse, MockLLM
from ai_company.models import Room


def budget(turns=30, tokens=150_000, seconds=60):
    from ai_company.core.collaboration import BudgetState
    return BudgetState(max_turns=turns, max_tokens=tokens, max_seconds=seconds)


def response_for(prompt: str, kind: str, mode: str = "pass") -> LLMResponse:
    if kind == "readiness_answer":
        data = json.loads(MockLLM._readiness_answer(prompt))
        if mode == "invented_source":
            data["answers"][1]["source_ids"] = ["S999"]
    else:
        data = json.loads(MockLLM._readiness_review(prompt))
        if mode == "low_score":
            data["scores"][0]["score"] = 5
        elif mode == "invented_quote":
            data["scores"][0]["evidence_quote"] = "this quote never appeared"
    raw = {"choices": [{"finish_reason": "length"}]} if mode == "truncated" else {}
    return LLMResponse(text=json.dumps(data), provider="mock", model="test", tokens_in=23, tokens_out=17, raw=raw)


@pytest.mark.asyncio
async def test_cold_ceo_and_new_role_are_tested_before_their_first_work(company):
    service, engine = company["service"], company["engine"]
    specialist = service.directory.create(agent_id="ocean_analyst", name="Mina", role="Ocean analyst",
                                          mission="Estimate coastal flood risk", capabilities=["risk modelling"])
    project = service.create_project(goal="Assess a coastal risk", team=[specialist.agent_id])
    room = Room(name="Assessment order", project_id=project.project_id, members=["ceo", specialist.agent_id])
    service.db.save_room(room)
    project.room_id = room.room_id
    service.db.save_project(project)
    b = budget()
    await engine.plan_project(project, project.goal, b)
    project.team = ["ceo", specialist.agent_id]
    service.db.save_project(project)
    await engine.run_turn(specialist, project, room, instructions="Name the evidence", round_no=1, budget=b)
    calls = list(reversed(service.db.list_usage(project.project_id)))
    for aid, work_kind in (("ceo", "plan"), (specialist.agent_id, "turn")):
        kinds = [u["kind"] for u in calls if u["agent_id"] == aid]
        assert kinds[:3] == ["readiness_answer", "readiness_review", work_kind]
        state = engine.readiness.status(service.directory.get(aid))
        assert state["ready"] and state["latest"]["simulated"]
        record = state["latest"]
        assert record["score"] >= record["threshold"] == 7
        assert record["minimum_question_score"] == 6 and len(record["questions"]) == 3
        assert all(q["answer"] and q["evidence_quote"] in q["answer"] for q in record["questions"])
    assert "Ocean analyst" in engine.readiness.history(specialist.agent_id)[0]["questions"][0]["question"]
    report = service.project_report(project.project_id)
    assert {"ceo", specialist.agent_id} <= set(report["readiness"])
    assert report["agent_usage"][specialist.agent_id]["calls"] == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,expected", [("low_score", "failed"), ("invented_source", "error"),
                                           ("invented_quote", "error"), ("truncated", "error")])
async def test_failed_invalid_or_truncated_assessment_never_grants_work(company, monkeypatch, mode, expected):
    import ai_company.org.readiness as module
    from ai_company.core.collaboration import GuardrailError
    service, engine = company["service"], company["engine"]
    project = service.create_project(goal="A gated project", team=["researcher"])
    room = Room(name="Gated", project_id=project.project_id, members=["researcher"])
    service.db.save_room(room)
    async def scripted(_llm, messages, *, kind, **_kwargs):
        return response_for(messages[-1]["content"], kind, mode)
    monkeypatch.setattr(module, "call_llm", scripted)
    b = budget()
    with pytest.raises(GuardrailError):
        await engine.run_turn(service.directory.get("researcher"), project, room,
                              instructions="Work", round_no=1, budget=b)
    state = engine.readiness.status(service.directory.get("researcher"))
    assert not state["ready"] and state["status"] == expected
    assert not service.db.list_messages(room.room_id)
    if mode in {"low_score", "invented_quote"}:
        assert len(state["latest"]["questions"]) == 3  # answers survive a failed review
    assert b.turns in {1, 2}
    with pytest.raises(GuardrailError, match="explicitly retry"):
        await engine.run_turn(service.directory.get("researcher"), project, room,
                              instructions="Work again", round_no=1, budget=budget())
    assert len(engine.readiness.history("researcher")) == 1


@pytest.mark.asyncio
async def test_deferred_after_a_model_stage_requires_explicit_retry(company):
    from ai_company.org.readiness import ReadinessError
    engine = company["engine"]
    too_small = budget(turns=1)
    with pytest.raises(ReadinessError, match="turn budget"):
        await engine.readiness.ensure("researcher", budget=too_small)
    state = engine.readiness.status(company["directory"].get("researcher"))
    assert state["status"] == "deferred" and not state["ready"]
    assert len(state["latest"]["questions"]) == 3 and too_small.turns == 1
    # The first answer has already used a model call; a new task or model
    # change must not cause a second potentially billable attempt silently.
    company["directory"].update("researcher", {"mission": "Updated after the deferred attempt"})
    with pytest.raises(ReadinessError, match="explicitly retry"):
        await engine.readiness.ensure("researcher", budget=budget())
    assert len(engine.readiness.history("researcher")) == 1
    record = await engine.readiness.ensure("researcher", budget=budget(), force=True)
    assert record["status"] == "passed" and len(engine.readiness.history("researcher")) == 2


@pytest.mark.asyncio
async def test_deferred_before_any_model_stage_can_be_tried_when_budget_changes(company):
    from ai_company.org.readiness import ReadinessError
    engine = company["engine"].readiness
    with pytest.raises(ReadinessError, match="Token budget insufficient"):
        await engine.ensure("researcher", budget=budget(tokens=1))
    previous = engine.history("researcher")[0]
    assert previous["status"] == "deferred" and previous["stage"] == "source_retrieval"
    assert not company["service"].db.list_usage()
    record = await engine.ensure("researcher", budget=budget())
    assert record["status"] == "passed" and len(engine.history("researcher")) == 2


@pytest.mark.asyncio
async def test_role_mission_model_and_source_changes_invalidate_readiness(company):
    service, engine = company["service"], company["engine"]
    agent = service.directory.create(agent_id="quasar_audit", name="Quinn", role="Quasar audit specialist",
                                     mission="Quasar audit verification", capabilities=["quasar audit"])
    allowed = service.knowledge.add_document(title="Permitted quasar notes", scope="agent:quasar_audit",
        text="Quasar audit verification requires an independent sample, documented uncertainty and an acceptance threshold.")
    forbidden = service.knowledge.add_document(title="Other employee secret", scope="agent:developer",
        text="Quasar audit verification confidential from another employee.")
    restricted = service.knowledge.add_document(title="Restricted shared secret", scope="shared", allowed_agents=["developer"],
        text="Quasar audit verification confidential for a different employee.")
    record = await engine.readiness.ensure(agent.agent_id, budget=budget())
    sources = record["sources"]
    assert any(s["doc_id"] == allowed.doc_id for s in sources)
    assert not {forbidden.doc_id, restricted.doc_id} & {s["doc_id"] for s in sources}
    assert all(not s["scope"].startswith("project:") for s in sources)
    service.directory.update(agent.agent_id, {"mission": "Quasar audit verification with revised acceptance"})
    assert engine.readiness.status(service.directory.get(agent.agent_id))["status"] == "stale"
    record2 = await engine.readiness.ensure(agent.agent_id, budget=budget())
    assert record2["assessment_id"] != record["assessment_id"]
    service.directory.update(agent.agent_id, {"role": "Quasar risk auditor"})
    assert engine.readiness.status(service.directory.get(agent.agent_id))["status"] == "stale"
    record3 = await engine.readiness.ensure(agent.agent_id, budget=budget())
    assert record3["status"] == "passed"
    agent = service.directory.get(agent.agent_id)
    agent.model.max_tokens = 850
    service.directory.save(agent)
    assert engine.readiness.status(service.directory.get(agent.agent_id))["status"] == "stale"
    record4 = await engine.readiness.ensure(agent.agent_id, budget=budget())
    selected = record4["sources"][0]
    # Any update to a referenced document changes its index generation.
    service.db.execute("UPDATE knowledge_docs SET title=title || ' changed' WHERE doc_id=?", (selected["doc_id"],))
    assert engine.readiness.status(service.directory.get(agent.agent_id))["status"] == "stale"


@pytest.mark.asyncio
async def test_concurrent_projects_share_one_assessment_without_bypassing_gate(company, monkeypatch):
    import ai_company.org.readiness as module
    original = module.call_llm
    entered, release = asyncio.Event(), asyncio.Event()
    kinds = []
    async def delayed(llm, messages, **kwargs):
        kinds.append(kwargs["kind"])
        if kwargs["kind"] == "readiness_answer":
            entered.set()
            await release.wait()
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(module, "call_llm", delayed)
    readiness = company["engine"].readiness
    first_budget, second_budget = budget(), budget()
    first = asyncio.create_task(readiness.ensure("researcher", budget=first_budget))
    await asyncio.wait_for(entered.wait(), 5)
    second = asyncio.create_task(readiness.ensure("researcher", budget=second_budget))
    await asyncio.sleep(0.2)
    assert len(readiness.history("researcher")) == 1 and not second.done()
    release.set()
    a, b = await asyncio.gather(first, second)
    assert a["assessment_id"] == b["assessment_id"] and a["status"] == "passed"
    assert kinds == ["readiness_answer", "readiness_review"]
    assert first_budget.turns == 2 and second_budget.turns == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["mission", "cancel"])
async def test_inflight_configuration_change_or_cancel_never_commits_pass(company, monkeypatch, change):
    import ai_company.org.readiness as module
    original = module.call_llm
    entered, release = asyncio.Event(), asyncio.Event()
    async def delayed(llm, messages, **kwargs):
        entered.set()
        await release.wait()
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(module, "call_llm", delayed)
    service = company["service"]
    project = service.create_project(goal="Test readiness cancellation", team=["researcher"])
    task = asyncio.create_task(service.engine.ensure_ready("researcher", project, budget()))
    await asyncio.wait_for(entered.wait(), 5)
    if change == "cancel":
        service.cancel_project(project.project_id)
    else:
        service.directory.update("researcher", {"mission": "Changed while model was running"})
    release.set()
    with pytest.raises((asyncio.CancelledError, RuntimeError)):
        await task
    history = service.engine.readiness.history("researcher")
    assert len(history) == 1 and history[0]["status"] in {"error", "interrupted"}
    assert not service.engine.readiness.status(service.directory.get("researcher"))["ready"]
    assert not service.db.list_project_agent_messages(project.project_id, "researcher")


def test_readiness_api_requires_auth_and_retry_records_failed_then_passed(client, company, monkeypatch):
    import ai_company.org.readiness as module
    settings = company["settings"]
    settings.require_founder_token, settings.founder_token = True, "readiness-test-owner"
    mode = {"value": "low_score"}
    calls = []
    async def scripted(_llm, messages, *, kind, **_kwargs):
        calls.append(kind)
        return response_for(messages[-1]["content"], kind, mode["value"])
    monkeypatch.setattr(module, "call_llm", scripted)
    path = "/api/agents/researcher/readiness"
    assert client.get(path).status_code == 403
    assert client.post(path + "/retry").status_code == 403 and not calls
    headers = {"X-Founder-Token": "readiness-test-owner"}
    result = client.post(path + "/retry", headers=headers)
    assert result.status_code == 409
    history = client.get(path, headers=headers).json()
    assert history["status"] == "failed" and len(history["history"][0]["questions"]) == 3
    mode["value"] = "pass"
    result = client.post(path + "/retry", headers=headers)
    assert result.status_code == 200 and result.json()["assessment"]["status"] == "passed"
    state = client.get(path, headers=headers).json()
    assert state["ready"] and [r["status"] for r in state["history"]] == ["passed", "failed"]
    assert client.post("/api/agents/missing/readiness/retry", headers=headers).status_code == 404


@pytest.mark.asyncio
async def test_source_timeout_is_recorded_and_late_worker_cannot_grant_readiness(company, monkeypatch):
    import threading
    from ai_company.org.readiness import ReadinessError
    engine = company["engine"].readiness
    original = engine._snapshot_sources
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    def delayed(agent, project_id=None):
        entered.set()
        release.wait(5)
        try:
            return original(agent, project_id)
        finally:
            finished.set()
    monkeypatch.setattr(engine, "_snapshot_sources", delayed)
    b = budget(seconds=1)
    try:
        with pytest.raises(ReadinessError, match="timed out"):
            await engine.ensure("researcher", budget=b)
        assert entered.is_set() and b.turns == 0
        record = engine.history("researcher")[0]
        assert record["status"] == "error" and record["failure_kind"] == "timeout"
        assert record["stage"] == "source_retrieval" and record["deadline_kind"] == "budget"
        assert "no readiness model call was started" in record["reason"]
        assert company["service"].db.usage_totals()["calls"] == 0
    finally:
        release.set()
        assert await asyncio.to_thread(finished.wait, 5)
    assert not engine.status(company["directory"].get("researcher"))["ready"]
    assert engine.history("researcher")[0]["status"] == "error"


@pytest.mark.asyncio
async def test_model_timeout_records_unknown_usage_and_requires_retry(company, monkeypatch):
    import ai_company.org.readiness as module
    from ai_company.org.readiness import ReadinessError
    service, engine = company["service"], company["engine"].readiness
    company["settings"].llm_timeout = 0.05
    class SlowModel:
        provider, model, db = "mock", "slow-test", service.db
        async def chat(self, *_args, **_kwargs):
            await asyncio.sleep(5)
    monkeypatch.setattr(module, "build_llm", lambda *_args, **_kwargs: SlowModel())
    b = budget()
    with pytest.raises(ReadinessError, match="timed out"):
        await engine.ensure("researcher", budget=b)
    record = engine.history("researcher")[0]
    assert b.turns == 1 and record["status"] == "error"
    assert record["stage"] == "answer_model" and record["failure_kind"] == "timeout"
    assert record["deadline_kind"] == "model" and "usage may be unknown" in record["reason"]
    usage = service.db.list_usage()
    assert len(usage) == 1 and usage[0]["status"] == "cancelled" and usage[0]["cost_usd"] is None
    with pytest.raises(ReadinessError, match="explicitly retry"):
        await engine.ensure("researcher", budget=budget())

@pytest.mark.asyncio
async def test_readiness_retries_bounded_transient_rate_limit_then_passes(company, monkeypatch):
    import ai_company.org.readiness as module
    from ai_company.core.llm import LLMResponse, MockLLM

    engine = company["engine"].readiness
    attempts = {"n": 0}

    async def flaky(_llm, messages, **kwargs):
        attempts["n"] += 1
        if attempts["n"] <= 3:
            return LLMResponse(text="", provider="mock", model="retry-test", tokens_in=8, tokens_out=0,
                               error="HTTP 429: transient test throttling")
        kind = kwargs["kind"]
        prompt = messages[-1]["content"]
        text = (MockLLM._readiness_answer(prompt) if kind == "readiness_answer"
                else MockLLM._readiness_review(prompt))
        return LLMResponse(text=text, provider="mock", model="retry-test", tokens_in=10, tokens_out=20)

    monkeypatch.setattr(module, "call_llm", flaky)
    monkeypatch.setattr(module, "READINESS_429_RETRY_BACKOFF_SECONDS", (0, 0, 0))
    result = await engine.ensure("researcher", budget=budget())
    assert result["status"] == "passed"
    assert attempts["n"] == 5  # three rate-limit retries, answer, independent review
    assert result["automatic_retries_total"] == 3


@pytest.mark.asyncio
async def test_readiness_uses_provider_retry_after_header(company, monkeypatch):
    import ai_company.org.readiness as module

    engine = company["engine"].readiness
    attempts = {"n": 0}
    waits = []
    original_sleep = asyncio.sleep

    async def record_sleep(seconds):
        waits.append(seconds)
        await original_sleep(0)

    async def throttled_once(_llm, messages, **kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return LLMResponse(text="", provider="mock", model="retry-after-test",
                               error="HTTP 429", raw={"_company_retry_after_seconds": 42})
        kind = kwargs["kind"]
        prompt = messages[-1]["content"]
        text = (MockLLM._readiness_answer(prompt) if kind == "readiness_answer"
                else MockLLM._readiness_review(prompt))
        return LLMResponse(text=text, provider="mock", model="retry-after-test",
                           tokens_in=10, tokens_out=20)

    monkeypatch.setattr(module.asyncio, "sleep", record_sleep)
    monkeypatch.setattr(module, "call_llm", throttled_once)
    result = await engine.ensure("researcher", budget=budget())
    assert result["status"] == "passed"
    assert attempts["n"] == 3
    assert waits == [42.0]
    assert result["automatic_retries_total"] == 1
