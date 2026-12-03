"""Founder intake coverage and explicit recovery; all providers are local doubles."""
from __future__ import annotations

import asyncio
import json
import re
import time

import pytest


def wait_project(client, service, project_id):
    for _ in range(800):
        report = client.get(f"/api/projects/{project_id}/report").json()
        if not service.is_running(project_id) and report["project"]["status"] not in {"draft", "planning", "running"}:
            return client.get(f"/api/projects/{project_id}/report").json()
        time.sleep(0.025)
    raise AssertionError("Project did not stop")


def large_founder_text():
    sections = [f"Section {n}: objective and numbered requirement {n:04d}. " + ("Relevant details and constraints. " * 20)
                for n in range(140)]
    sections[0] += " FIRST_SENTINEL "
    sections[70] += " MIDDLE_SENTINEL "
    sections[-1] += " LAST_SENTINEL "
    return "\n\n".join(sections)


def test_long_founder_document_is_studied_before_plan_and_all_notes_folded(client, company, monkeypatch):
    import ai_company.core.document_study as study_module
    import ai_company.core.document_analysis as analysis_module
    import ai_company.core.collaboration as collab
    from ai_company.core.llm import LLMResponse

    service = company["service"]
    original_study, original_plan = study_module.call_llm, collab.call_llm
    sent_batches, reductions, plans, work_prompts = [], [], [], []

    async def study(llm, messages, **kwargs):
        prompt = messages[-1]["content"]
        sent_batches.append(prompt)
        labels = re.findall(r"\[chunk=([^ ]+)", prompt)
        return LLMResponse(text="NOTE: " + ", ".join(labels) + " " + "important requirement " * 40,
                           provider="mock", model="scripted", tokens_in=100, tokens_out=30)

    async def reduce(llm, messages, **kwargs):
        reductions.append(messages[-1]["content"])
        return LLMResponse(text=f"Combined digest for group {len(reductions)}", provider="mock", model="scripted",
                           tokens_in=100, tokens_out=20)

    async def plan(llm, messages, **kwargs):
        if kwargs.get("kind") == "plan":
            plans.append(messages[-1]["content"])
        else:
            work_prompts.append((kwargs.get("agent_id"), kwargs.get("kind"), messages[-1]["content"]))
        return await original_plan(llm, messages, **kwargs)

    monkeypatch.setattr(study_module, "call_llm", study)
    monkeypatch.setattr(analysis_module, "call_llm", reduce)
    monkeypatch.setattr(collab, "call_llm", plan)
    text = large_founder_text()
    assert len(text) > 92_000
    result = client.post("/api/ceo/document", files={"file": ("founder.txt", text.encode(), "text/plain")})
    assert result.status_code == 200, result.text
    project_id, doc_id = result.json()["project"]["project_id"], result.json()["document"]["doc_id"]
    report = wait_project(client, service, project_id)
    coverage = report["founder_document_study"]
    assert coverage["status"] == "completed" and coverage["cursor"] == coverage["total_chunks"]
    assert len(sent_batches) == coverage["batches"] > 8
    sent_ids = [label for prompt in sent_batches for label in re.findall(r"\[chunk=([^ ]+)", prompt)]
    indexed = [row["chunk_id"] for row in service.db.query(
        "SELECT chunk_id FROM knowledge_chunks WHERE doc_id=? ORDER BY rowid", (doc_id,))]
    assert sent_ids == indexed and len(set(sent_ids)) == len(indexed)
    assert all(any(sentinel in prompt for prompt in sent_batches)
               for sentinel in ("FIRST_SENTINEL", "MIDDLE_SENTINEL", "LAST_SENTINEL"))
    assert reductions and plans and "FOUNDER DOCUMENT STUDY DIGEST" in plans[0]
    first_level = [prompt for prompt in reductions if "Batch " in prompt]
    for chunk_id in indexed:
        assert any(chunk_id in prompt for prompt in first_level)
    processing = report["project"]["metadata"]["ceo_document_processing"]
    assert processing["phase"] == "planned" and processing["digest"]
    assert work_prompts and any(agent_id != "ceo" for agent_id, _kind, _prompt in work_prompts)
    assert all(processing["digest"] in prompt and "FOUNDER DOCUMENT DIGEST" in prompt
               for _agent_id, _kind, prompt in work_prompts)
    assert report["project"]["metadata"]["ceo_intake"]["model_read_all_pages"] is False
    assert service.db.find_artifact(project_id, "founder_document")["content"] == text.strip()


def test_truncation_can_be_retried_as_six_validated_small_calls(client, company, monkeypatch):
    import ai_company.org.readiness as readiness
    from ai_company.core.llm import LLMResponse, MockLLM
    calls = []

    async def model(_llm, messages, *, kind, **kwargs):
        prompt = messages[-1]["content"]
        name = "ASSESSMENT_QUESTIONS_JSON" if kind == "readiness_answer" else "ASSESSMENT_ANSWERS_JSON"
        selected = MockLLM._readiness_field(prompt, name, [])
        calls.append((kind, len(selected)))
        if len(selected) > 1:
            return LLMResponse(text="", provider="mock", model="reasoner", error="The model returned no text",
                               tokens_in=300, tokens_out=2048, raw={"choices": [{"finish_reason": "length"}]})
        text = MockLLM._readiness_answer(prompt) if kind == "readiness_answer" else MockLLM._readiness_review(prompt)
        return LLMResponse(text=text, provider="mock", model="reasoner", tokens_in=30, tokens_out=50)

    monkeypatch.setattr(readiness, "call_llm", model)
    failed = client.post("/api/agents/ceo/readiness/retry")
    assert failed.status_code == 409
    state = client.get("/api/agents/ceo/readiness").json()
    assert state["latest"]["failure_kind"] == "output_truncated"
    assert state["latest"]["stage"] == "answer_model" and state["latest"]["stage_response_tokens_out"] == 2048
    retried = client.post("/api/agents/ceo/readiness/retry", json={"split_questions": True})
    assert retried.status_code == 200, retried.text
    data = retried.json()
    assert data["assessment"]["status"] == "passed" and data["assessment"]["protocol"] == "split_questions"
    assert len(data["assessment"]["questions"]) == 3 and data["usage"]["turns"] == 6
    assert calls == [("readiness_answer", 3)] + [("readiness_answer", 1)] * 3 + [("readiness_review", 1)] * 3


@pytest.mark.parametrize("legacy", [False, True])
def test_interrupted_readiness_recovery_reuses_saved_document(client, company, monkeypatch, legacy):
    import ai_company.org.readiness as readiness
    from ai_company.core.llm import LLMResponse
    original = readiness.call_llm

    async def truncated(_llm, _messages, **kwargs):
        return LLMResponse(text="", provider="mock", model="scripted", error="The model returned no text",
                           raw={"choices": [{"finish_reason": "length"}]})

    monkeypatch.setattr(readiness, "call_llm", truncated)
    result = client.post("/api/ceo/document", data={"workflow_mode": "departmental"},
                         files={"file": ("founder.txt", large_founder_text().encode(), "text/plain")})
    assert result.status_code == 200
    project_id = result.json()["project"]["project_id"]
    report = wait_project(client, company["service"], project_id)
    assert report["project"]["status"] == "failed"
    assert report["founder_document_study"]["cursor"] == 0
    if legacy:
        # The previous release persisted the same project/source but lacked
        # the new workflow/version markers. Keep its real readiness failure.
        old = company["service"].get_project(project_id)
        old.metadata["ceo_intake"].pop("full_text_workflow_version")
        old.metadata.pop("ceo_document_processing", None)
        company["service"].db.save_project(old)
        report = client.get(f"/api/projects/{project_id}/report").json()
    assert not report["document_resume"]["available"]
    assert client.post(f"/api/projects/{project_id}/resume-document").status_code == 409
    assert client.post(f"/api/projects/{project_id}/run").status_code == 409
    monkeypatch.setattr(readiness, "call_llm", original)
    assert client.post("/api/agents/ceo/readiness/retry", json={"split_questions": True}).status_code == 200
    ready = client.get(f"/api/projects/{project_id}/report").json()
    assert ready["document_resume"]["available"]
    resumed = client.post(f"/api/projects/{project_id}/resume-document", json={"use_current_budget": True})
    assert resumed.status_code == 200, resumed.text
    report = wait_project(client, company["service"], project_id)
    assert report["founder_document_study"]["cursor"] == report["founder_document_study"]["total_chunks"]
    assert report["project"]["metadata"]["ceo_document_processing"]["phase"] == "planned"
    assert len(company["service"].list_projects()) == 1


def test_budget_stops_without_planning_and_explicit_resume_skips_committed_batches(client, company, monkeypatch):
    import ai_company.core.document_study as module
    service = company["service"]
    original = module.call_llm
    sent = []
    async def capture(llm, messages, **kwargs):
        sent.append(re.findall(r"\[chunk=([^ ]+)", messages[-1]["content"]))
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(module, "call_llm", capture)
    company["settings"].max_turns = 3  # two readiness calls and one batch
    result = client.post("/api/ceo/document", data={"workflow_mode": "departmental"},
                         files={"file": ("founder.txt", large_founder_text().encode(), "text/plain")})
    pid, doc_id = result.json()["project"]["project_id"], result.json()["document"]["doc_id"]
    report = wait_project(client, service, pid)
    study = report["founder_document_study"]
    assert report["project"]["status"] == "failed" and 0 < study["cursor"] < study["total_chunks"]
    assert "budget" in report["project"]["stop_reason"].lower()
    assert not any(u["kind"] == "plan" for u in report["usage"]["records"])
    assert report["document_resume"]["available"]
    before = list(sent)
    assert len(before) == 1
    assert client.post(f"/api/projects/{pid}/run").status_code == 409
    time.sleep(0.1)
    assert sent == before  # no automatic replay
    company["settings"].max_turns = 80
    resumed = client.post(f"/api/projects/{pid}/resume-document", json={"use_current_budget": True})
    assert resumed.status_code == 200, resumed.text
    report = wait_project(client, service, pid)
    assert report["founder_document_study"]["status"] == "completed"
    assert report["project"]["metadata"]["ceo_document_processing"]["phase"] == "planned"
    indexed = [r["chunk_id"] for r in service.db.query(
        "SELECT chunk_id FROM knowledge_chunks WHERE doc_id=? ORDER BY rowid", (doc_id,))]
    assert [chunk for batch in sent for chunk in batch] == indexed
    assert sent[0] == before[0]


def test_failed_synthesis_is_not_replayed_and_committed_reductions_are_reused(client, company, monkeypatch):
    import ai_company.core.document_study as study_module
    import ai_company.core.document_analysis as analysis_module
    from ai_company.core.llm import LLMResponse
    service = company["service"]
    reductions = []
    async def study(_llm, messages, **kwargs):
        ids = re.findall(r"\[chunk=([^ ]+)", messages[-1]["content"])
        return LLMResponse(text=" ".join(ids) + " evidence" * 180, provider="mock", model="scripted",
                           tokens_in=50, tokens_out=30)
    async def reduce(_llm, messages, **kwargs):
        reductions.append(messages[-1]["content"])
        if len(reductions) == 2:
            return LLMResponse(text="", provider="mock", model="scripted", error="ReadTimeout")
        return LLMResponse(text="A compact simulated digest", provider="mock", model="scripted", tokens_in=10, tokens_out=10)
    monkeypatch.setattr(study_module, "call_llm", study)
    monkeypatch.setattr(analysis_module, "call_llm", reduce)
    result = client.post("/api/ceo/document", files={"file": ("founder.txt", large_founder_text().encode(), "text/plain")})
    pid = result.json()["project"]["project_id"]
    report = wait_project(client, service, pid)
    assert report["project"]["status"] == "failed" and report["founder_document_study"]["status"] == "completed"
    assert report["project"]["metadata"]["ceo_document_processing"]["phase"] == "synthesizing"
    assert len(reductions) == 2 and report["document_resume"]["available"]
    sid = report["founder_document_study"]["study_id"]
    assert len(service.db.query("SELECT 1 FROM document_study_reductions WHERE study_id=?", (sid,))) == 1
    assert not any(u["kind"] == "plan" for u in report["usage"]["records"])
    first, failed = reductions[:]
    assert client.post(f"/api/projects/{pid}/run").status_code == 409
    assert len(reductions) == 2
    assert client.post(f"/api/projects/{pid}/resume-document").status_code == 200
    completed = wait_project(client, service, pid)
    assert completed["project"]["metadata"]["ceo_document_processing"]["phase"] == "planned"
    assert reductions.count(first) == 1 and reductions.count(failed) == 2


def test_split_readiness_never_passes_on_partial_review_or_insufficient_turns(client, company, monkeypatch):
    import ai_company.org.readiness as readiness
    from ai_company.core.llm import LLMResponse, MockLLM
    calls = []
    async def model(_llm, messages, *, kind, **kwargs):
        prompt = messages[-1]["content"]
        field = "ASSESSMENT_QUESTIONS_JSON" if kind == "readiness_answer" else "ASSESSMENT_ANSWERS_JSON"
        item = MockLLM._readiness_field(prompt, field, [])[0]
        calls.append((kind, item["id"]))
        if kind == "readiness_review" and item["id"] == "Q2":
            return LLMResponse(text="", error="The model returned no text", provider="mock", model="test",
                               raw={"choices": [{"finish_reason": "length"}]})
        text = MockLLM._readiness_answer(prompt) if kind == "readiness_answer" else MockLLM._readiness_review(prompt)
        return LLMResponse(text=text, provider="mock", model="test", tokens_in=5, tokens_out=5)
    monkeypatch.setattr(readiness, "call_llm", model)
    company["settings"].max_turns = 5
    assert client.post("/api/agents/ceo/readiness/retry", json={"split_questions": True}).status_code == 409
    assert not calls  # do not start a protocol that cannot fit the turn budget
    company["settings"].max_turns = 80
    assert client.post("/api/agents/ceo/readiness/retry", json={"split_questions": True}).status_code == 409
    state = client.get("/api/agents/ceo/readiness").json()
    assert not state["ready"] and state["latest"]["status"] == "error"
    assert state["latest"]["stage"] == "review_model" and state["latest"]["stage_question_id"] == "Q2"
    assert len(calls) == 5 and calls[-1] == ("readiness_review", "Q2")
    assert len(state["latest"]["questions"]) == 3  # answers survived, but no partial grade grants readiness


def test_crash_after_last_batch_can_finalize_without_resending(client, company, monkeypatch):
    import ai_company.core.document_study as module
    from ai_company.runtime.company_service import RunHandle
    service = company["service"]
    original_start = service.start_project
    monkeypatch.setattr(service, "start_project", lambda pid: RunHandle(project_id=pid, status="running"))
    result = client.post("/api/ceo/document", files={"file": ("brief.txt", b"A valid document with full extractable text.", "text/plain")}).json()
    pid, doc_id = result["project"]["project_id"], result["document"]["doc_id"]
    created = client.post("/api/document-studies", json={"doc_id": doc_id, "agent_id": "ceo", "project_id": pid}).json()["study"]
    sid = created["study_id"]
    assert client.post(f"/api/document-studies/{sid}/advance", json={"max_calls": 2}).status_code == 200
    from test_document_study import wait_study
    study = wait_study(client, sid)
    assert study["status"] == "completed"
    study.update(status="interrupted", run_id="", last_error="Server stopped after committing last batch")
    service.db.execute("UPDATE document_studies SET status='interrupted',data=? WHERE study_id=?", (json.dumps(study), sid))
    project = service.get_project(pid)
    from ai_company.models import ProjectStatus
    project.status = ProjectStatus.FAILED
    project.metadata["ceo_document_processing"] = {"phase": "studying", "study_id": sid}
    service.db.save_project(project)
    monkeypatch.setattr(service, "start_project", original_start)
    async def unexpected(*args, **kwargs):
        pytest.fail("A committed last batch must not be sent again")
    monkeypatch.setattr(module, "call_llm", unexpected)
    assert client.post(f"/api/projects/{pid}/resume-document").status_code == 200
    report = wait_project(client, service, pid)
    assert report["founder_document_study"]["status"] == "completed"
    assert report["project"]["metadata"]["ceo_document_processing"]["phase"] == "planned"


def test_no_recovery_after_planning_started_or_for_cancelled_project(client, company, monkeypatch):
    from ai_company.runtime.company_service import RunHandle
    from ai_company.models import ProjectStatus
    service = company["service"]
    monkeypatch.setattr(service, "start_project", lambda pid: RunHandle(project_id=pid, status="running"))
    data = client.post("/api/ceo/document", files={"file": ("brief.txt", b"A valid document with meaningful content.", "text/plain")}).json()
    pid = data["project"]["project_id"]
    project = service.get_project(pid)
    project.status = ProjectStatus.FAILED
    project.metadata["ceo_document_processing"] = {"phase": "planning_call"}
    service.db.save_project(project)
    response = client.post(f"/api/projects/{pid}/resume-document")
    assert response.status_code == 409 and "Planning" in response.json()["detail"]
    service.cancel_project(pid)
    assert client.post(f"/api/projects/{pid}/resume-document").status_code == 409


@pytest.mark.parametrize("status", ["planning", "running", "review", "awaiting_approval", "completed", "failed"])
def test_general_run_does_not_replay_an_already_started_document_project(client, company, monkeypatch, status):
    from ai_company.models import ProjectStatus
    from ai_company.runtime.company_service import ProjectConfigurationError, RunHandle

    service = company["service"]
    original_start = service.start_project
    monkeypatch.setattr(service, "start_project", lambda pid: RunHandle(project_id=pid, status="running"))
    response = client.post("/api/ceo/document", files={
        "file": ("brief.txt", b"A valid document whose earlier work must not be replayed.", "text/plain")})
    assert response.status_code == 200, response.text
    pid = response.json()["project"]["project_id"]
    monkeypatch.setattr(service, "start_project", original_start)
    project = service.get_project(pid)
    project.status = ProjectStatus(status)
    project.metadata["ceo_document_processing"] = {"phase": "planned"}
    service.db.save_project(project)
    before = service.db.get_project(pid)

    # Both public run modes fail before scheduling or overwriting the project.
    for suffix in ("", "?background=false"):
        rejected = client.post(f"/api/projects/{pid}/run{suffix}")
        assert rejected.status_code == 409, rejected.text
    assert not service.is_running(pid)
    assert service.db.get_project(pid) == before
    assert not service.db.list_usage(project_id=pid)

    # A stale in-memory draft cannot bypass the stored status through the
    # internal execution entry point either.
    stale = project.model_copy(deep=True)
    stale.status = ProjectStatus.DRAFT
    with pytest.raises(ProjectConfigurationError, match="already started"):
        asyncio.run(service.run_project_async(stale))
    assert service.db.get_project(pid) == before


def test_split_retry_through_openai_compatible_http_adapter(client, company, monkeypatch):
    """A real httpx adapter with a fake upstream; no network or paid account."""
    import httpx
    from ai_company.core.llm import MockLLM
    from ai_company.models import CompanyProfile
    profile = CompanyProfile(**company["service"].db.get_company())
    profile.default_model.provider = "openai-compatible"
    profile.default_model.model = "local/reasoner"
    profile.default_model.base_url = "http://127.0.0.1:9876/v1"
    profile.default_model.network_route = "direct"
    profile.default_model.max_tokens = 2048
    profile.shared_model_for_all = True
    company["service"].db.save_company(profile)
    requests = []
    def upstream(request):
        payload = json.loads(request.content)
        prompt = payload["messages"][-1]["content"]
        kind = "answer" if "[[TASK:readiness_answer]]" in prompt else "review"
        field = "ASSESSMENT_QUESTIONS_JSON" if kind == "answer" else "ASSESSMENT_ANSWERS_JSON"
        group = MockLLM._readiness_field(prompt, field, [])
        requests.append((kind, len(group), payload["max_tokens"]))
        truncated = len(group) > 1
        content = "" if truncated else (MockLLM._readiness_answer(prompt) if kind == "answer" else MockLLM._readiness_review(prompt))
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content},
                                                       "finish_reason": "length" if truncated else "stop"}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 2048 if truncated else 30}})
    original = httpx.AsyncClient
    transport = httpx.MockTransport(upstream)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **kwargs: original(*args, transport=transport, **kwargs))
    response = client.post("/api/agents/ceo/readiness/retry")
    assert response.status_code == 409
    record = client.get("/api/agents/ceo/readiness").json()["latest"]
    assert record["stage_output_tokens"] == 2048 and record["failure_kind"] == "output_truncated"
    assert record["stage_response_tokens_in"] == 100 and record["stage_response_tokens_out"] == 2048
    assert record["stage_response_estimated"] is False and record["stage_response_text_chars"] == 0
    response = client.post("/api/agents/ceo/readiness/retry", json={"split_questions": True})
    assert response.status_code == 200, response.text
    assert response.json()["assessment"]["status"] == "passed"
    assert requests == [("answer", 3, 2048)] + [("answer", 1, 2048)] * 3 + [("review", 1, 2048)] * 3
    totals = company["service"].db.agent_usage_totals(agent_id="ceo")["ceo"]
    assert totals["calls"] == 7 and totals["unknown_cost_calls"] == 7


def test_older_failed_project_only_resumes_when_readiness_was_known_to_stop_it(client, company, monkeypatch):
    from ai_company.runtime.company_service import RunHandle
    from ai_company.models import ProjectStatus
    service = company["service"]
    monkeypatch.setattr(service, "start_project", lambda pid: RunHandle(project_id=pid, status="running"))
    data = client.post("/api/ceo/document", files={"file": ("brief.txt", b"A valid founder document to preserve.", "text/plain")}).json()
    pid = data["project"]["project_id"]
    p = service.get_project(pid)
    p.metadata["ceo_intake"].pop("full_text_workflow_version")
    p.status = ProjectStatus.FAILED
    p.stop_reason = "Unexpected error without a saved stage"
    service.db.save_project(p)
    assert client.post(f"/api/projects/{pid}/resume-document").status_code == 409
    p.stop_reason = "error: Agent ceo readiness is error: Readiness model output was truncated; inspect and explicitly retry"
    service.db.save_project(p)
    # A legacy readiness failure is recoverable once the current readiness
    # state has no failed/running attempt; there is no fabricated evidence.
    assert client.get(f"/api/projects/{pid}/report").json()["document_resume"]["available"]


@pytest.mark.asyncio
async def test_deleted_document_during_synthesis_never_commits_or_reaches_plan(client, company, monkeypatch):
    import ai_company.core.document_study as study_module
    import ai_company.core.document_analysis as analysis_module
    from ai_company.core.llm import LLMResponse
    from ai_company.runtime.company_service import RunHandle, ProjectExecutionError
    service = company["service"]
    monkeypatch.setattr(service, "start_project", lambda pid: RunHandle(project_id=pid, status="running"))
    data = client.post("/api/ceo/document", files={"file": ("brief.txt", large_founder_text().encode(), "text/plain")}).json()
    pid, doc_id = data["project"]["project_id"], data["document"]["doc_id"]
    entered, release = asyncio.Event(), asyncio.Event()
    async def study(_llm, messages, **kwargs):
        kwargs["preflight"]()
        ids = re.findall(r"\[chunk=([^ ]+)", messages[-1]["content"])
        return LLMResponse(text=" ".join(ids) + " evidence" * 180, provider="mock", model="test", tokens_in=10, tokens_out=10)
    async def slow(_llm, messages, **kwargs):
        kwargs["preflight"]()
        entered.set()
        await release.wait()
        return LLMResponse(text="Untrusted stale summary", provider="mock", model="test", tokens_in=10, tokens_out=10)
    monkeypatch.setattr(study_module, "call_llm", study)
    monkeypatch.setattr(analysis_module, "call_llm", slow)
    task = asyncio.create_task(service.run_project_async(service.get_project(pid)))
    await asyncio.wait_for(entered.wait(), 20)
    service.knowledge.delete(doc_id)
    release.set()
    with pytest.raises(ProjectExecutionError):
        await task
    assert not service.db.query("SELECT 1 FROM document_study_reductions")
    assert not service.db.query("SELECT 1 FROM document_studies WHERE doc_id=?", (doc_id,))
    assert not any(u["kind"] == "plan" for u in service.db.list_usage(project_id=pid))
    report = service.project_report(pid)
    assert report["project"]["status"] == "failed" and not report["document_resume"]["available"]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["allowlist", "index", "deleted"])
async def test_participant_digest_rechecks_access_after_capacity_wait(client, company, monkeypatch, change):
    """A stale digest must not be sent after a separate connection changes its source."""
    from ai_company.core.collaboration import BudgetState, GuardrailError
    from ai_company.core.db import Database
    from ai_company.models import Room

    service = company["service"]
    created = client.post("/api/ceo/document", files={
        "file": ("brief.txt", b"Build a documented research service and disclose its limitations.", "text/plain")})
    assert created.status_code == 200, created.text
    pid, doc_id = created.json()["project"]["project_id"], created.json()["document"]["doc_id"]
    report = wait_project(client, service, pid)
    assert report["project"]["metadata"]["ceo_document_processing"]["phase"] == "planned"
    project = service.get_project(pid)
    aid = next(a for a in project.team if a != "ceo")
    assert "FOUNDER DOCUMENT DIGEST" in service.engine._founder_document_context(project, aid)
    await service.ensure_direct_agent(aid, pid)
    room = Room(**service.db.get_room(project.room_id))
    before_usage = len(service.db.list_usage(project_id=pid))
    before_messages = len(service.db.list_messages(room.room_id, limit=500))
    entered, release = asyncio.Event(), asyncio.Event()
    gates = 0

    async def capacity():
        nonlocal gates
        gates += 1
        if gates == 2:  # call_llm's gate, after the prompt has been built
            entered.set()
            await release.wait()

    monkeypatch.setattr(service.resources, "wait_for_capacity", capacity)
    task = asyncio.create_task(service.engine.run_turn(
        service.directory.get(aid), project, room, instructions="Please check the next step.", round_no=1,
        budget=BudgetState(max_turns=4, max_seconds=30, max_tokens=100_000), update_project=False))
    await asyncio.wait_for(entered.wait(), 10)
    other = Database(company["settings"])
    try:
        if change == "allowlist":
            doc = other.get_knowledge_doc(doc_id)
            doc["allowed_agents"] = ["ceo"]
            other.execute("UPDATE knowledge_docs SET data=? WHERE doc_id=?", (json.dumps(doc), doc_id))
        elif change == "index":
            other.execute("UPDATE knowledge_chunks SET content=content || ' changed' WHERE chunk_id=("
                          "SELECT chunk_id FROM knowledge_chunks WHERE doc_id=? ORDER BY rowid LIMIT 1)", (doc_id,))
        else:
            other.delete_knowledge_doc(doc_id)
    finally:
        other.close()
        release.set()
    with pytest.raises(GuardrailError):
        await task
    # No stale prompt reached even the mock model and no message was recorded.
    assert len(service.db.list_usage(project_id=pid)) == before_usage
    assert len(service.db.list_messages(room.room_id, limit=500)) == before_messages
    with pytest.raises(GuardrailError):
        service.engine._founder_document_context(project, aid)


@pytest.mark.asyncio
async def test_project_owned_study_excludes_other_claims_and_cross_connection_cancel(client, company, monkeypatch):
    """Two connections may stop a call, but cannot commit its cancelled batch."""
    import ai_company.core.document_study as module
    from ai_company.core.db import Database
    from ai_company.core.document_study import DocumentStudy, StudyError
    from ai_company.core.llm import LLMResponse
    from ai_company.models import now_ts
    from ai_company.runtime.company_service import RunHandle

    service = company["service"]
    monkeypatch.setattr(service, "start_project", lambda pid: RunHandle(project_id=pid, status="running"))
    created = client.post("/api/ceo/document", files={
        "file": ("brief.txt", b"Plan a reliable service using the full saved founder document.", "text/plain")})
    pid = created.json()["project"]["project_id"]
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow(_llm, _messages, **kwargs):
        kwargs["preflight"]()
        entered.set()
        await release.wait()
        return LLMResponse(text="An uncommitted, stale batch note", provider="mock", model="test",
                           tokens_in=20, tokens_out=10)

    monkeypatch.setattr(module, "call_llm", slow)
    task = asyncio.create_task(service.run_project_async(service.get_project(pid)))
    await asyncio.wait_for(entered.wait(), 10)
    row = service.db.query("SELECT study_id FROM document_studies WHERE project_id=?", (pid,))[0]
    sid = row["study_id"]
    other_manager = DocumentStudy(service, service.settings)
    with pytest.raises(StudyError, match="already running"):
        other_manager._claim(sid, 1, owner="project")
    with pytest.raises(StudyError, match="project is running"):
        other_manager.start(sid, 1)
    with pytest.raises(StudyError, match="cancel the project"):
        other_manager.cancel(sid)
    other = Database(company["settings"])
    try:
        other.cancel_project(pid, now_ts())
    finally:
        other.close()
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    study = service.document_study.get(sid)
    assert study["cursor"] == 0 and study["results"] == []
    assert study["status"] == "interrupted" and "billed" in study["last_error"]
    assert service.get_project(pid).status.value == "cancelled"
    assert not any(u["kind"] == "plan" for u in service.db.list_usage(project_id=pid))


def test_agent_turn_retrieves_exact_founder_document_source_by_relevance(client, company):
    service = company["service"]
    source = ("Operating rule: reach 84 percent gross margin before expanding. "
              "The retention review happens every 30 days and requires founder approval.")
    created = client.post("/api/ceo/document", files={
        "file": ("operating-plan.txt", source.encode(), "text/plain")})
    assert created.status_code == 200, created.text
    pid, doc_id = created.json()["project"]["project_id"], created.json()["document"]["doc_id"]
    report = wait_project(client, service, pid)
    assert report["project"]["metadata"]["ceo_document_processing"]["phase"] == "planned"
    project = service.get_project(pid)
    agent_id = next(aid for aid in project.team if aid != "ceo")

    context = service.engine._founder_document_context(
        project, agent_id, query="What margin is required before expansion?", include_evidence=True)
    assert "84 percent gross margin" in context
    assert "DIRECT SOURCE EXCERPTS" in context
    assert doc_id in {citation.doc_id for citation in service.knowledge.search(
        "margin before expansion", agent_id=agent_id, project_id=pid, doc_ids=[doc_id])}
