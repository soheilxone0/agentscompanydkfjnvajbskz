"""Integration gates stop all work when a selected participant fails."""
from __future__ import annotations

import asyncio
import json

import pytest

from ai_company.core.llm import LLMResponse, MockLLM


@pytest.mark.asyncio
@pytest.mark.parametrize("workflow", ["flat", "departmental"])
async def test_failed_specialist_assessment_stops_project_before_assignment(company, monkeypatch, workflow):
    import ai_company.org.readiness as module
    from ai_company.runtime.company_service import ProjectExecutionError
    original = module.call_llm
    calls = []
    async def fail_researcher(llm, messages, **kwargs):
        calls.append((kwargs.get("agent_id"), kwargs.get("kind")))
        if kwargs.get("agent_id") == "researcher" and kwargs.get("kind") == "readiness_review":
            data = json.loads(MockLLM._readiness_review(messages[-1]["content"]))
            data["scores"][0]["score"] = 3
            return LLMResponse(text=json.dumps(data), provider="mock", model="test", tokens_in=20, tokens_out=10)
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(module, "call_llm", fail_researcher)
    service = company["service"]
    project = service.create_project(goal="Evidence review", workflow_mode=workflow)
    plan = {"team": ["researcher"], "objective": "Evidence", "tasks": [
        {"role": "researcher", "title": "Research", "description": "Check evidence"}]}
    with pytest.raises(ProjectExecutionError, match="did not pass"):
        await service.run_project_async(project, plan=plan)
    report = service.project_report(project.project_id)
    assert report["project"]["status"] == "failed"
    assert report["readiness"]["ceo"]["status"] == "passed"
    failed = next(a for a in report["readiness_attempts"] if a["agent_id"] == "researcher")
    assert failed["status"] == "failed" and failed["score"] < 8
    assert not report["tasks"] and not report["artifacts"]
    assert not service.db.list_project_agent_messages(project.project_id, "researcher")
    assert ("researcher", "readiness_answer") in calls and ("researcher", "readiness_review") in calls


def test_failed_ceo_gate_prevents_company_proposal(client, company, monkeypatch):
    import ai_company.org.readiness as readiness_module
    import ai_company.api.controls as routes
    original = readiness_module.call_llm
    proposal_calls = []
    async def fail_review(llm, messages, **kwargs):
        if kwargs.get("kind") == "readiness_review":
            data = json.loads(MockLLM._readiness_review(messages[-1]["content"]))
            data["scores"][0]["score"] = 2
            return LLMResponse(text=json.dumps(data), provider="mock", model="test", tokens_in=1, tokens_out=1)
        return await original(llm, messages, **kwargs)
    async def forbidden(*_args, **_kwargs):
        proposal_calls.append(True)
        pytest.fail("CEO proposal must not run after a failed assessment")
    monkeypatch.setattr(readiness_module, "call_llm", fail_review)
    monkeypatch.setattr(routes, "call_llm", forbidden)
    result = client.post("/api/company/propose", json={"description": "A research company"})
    assert result.status_code == 409 and "did not pass" in result.text
    assert not proposal_calls and company["engine"].readiness.history("ceo")[0]["status"] == "failed"


def test_failed_gate_stops_github_research_before_outbound_request(client, company, monkeypatch):
    import ai_company.org.readiness as readiness_module
    import ai_company.api.tool_discovery as routes
    original = readiness_module.call_llm
    settings = company["settings"]
    settings.require_founder_token, settings.founder_token = True, "test-research-owner"
    async def fail_review(llm, messages, **kwargs):
        if kwargs.get("kind") == "readiness_review":
            data = json.loads(MockLLM._readiness_review(messages[-1]["content"]))
            data["scores"][0]["score"] = 2
            return LLMResponse(text=json.dumps(data), provider="mock", model="test", tokens_in=1, tokens_out=1)
        return await original(llm, messages, **kwargs)
    async def forbidden(*_args, **_kwargs):
        pytest.fail("GitHub must not be contacted for a failed agent")
    monkeypatch.setattr(readiness_module, "call_llm", fail_review)
    monkeypatch.setattr(routes, "search_repositories", forbidden)
    result = client.post("/api/tools/github/search", headers={"X-Founder-Token": "test-research-owner"},
                         json={"agent_id": "researcher", "query": "research tools"})
    assert result.status_code == 409 and "did not pass" in result.text


@pytest.mark.asyncio
async def test_failed_gate_stops_document_study_without_advancing(company, monkeypatch):
    import ai_company.org.readiness as readiness_module
    import ai_company.core.document_study as study_module
    original = readiness_module.call_llm
    async def fail_review(llm, messages, **kwargs):
        if kwargs.get("kind") == "readiness_review":
            data = json.loads(MockLLM._readiness_review(messages[-1]["content"]))
            data["scores"][0]["score"] = 2
            return LLMResponse(text=json.dumps(data), provider="mock", model="test", tokens_in=1, tokens_out=1)
        return await original(llm, messages, **kwargs)
    async def forbidden(*_args, **_kwargs):
        pytest.fail("Study work must not run after readiness failed")
    monkeypatch.setattr(readiness_module, "call_llm", fail_review)
    monkeypatch.setattr(study_module, "call_llm", forbidden)
    service = company["service"]
    doc = service.knowledge.add_document(title="Private research", scope="agent:researcher",
                                         text="Private research evidence for a study.")
    manager = study_module.DocumentStudy(service, company["settings"])
    study = manager.create(doc.doc_id, "researcher")
    manager.start(study["study_id"], 1)
    await asyncio.wait_for(manager.tasks[study["study_id"]], 10)
    result = manager.get(study["study_id"])
    assert result["status"] == "paused" and result["cursor"] == 0 and not result["results"]
    assert "did not pass" in result["last_error"]
