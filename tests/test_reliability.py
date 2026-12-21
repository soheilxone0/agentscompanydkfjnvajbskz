"""Regression coverage for project integrity and the founder controls.

These tests use the deterministic model or HTTP doubles, not a live LLM.
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest


@pytest.mark.asyncio
async def test_failed_quality_gate_is_not_masked_by_founder_approval(company, monkeypatch):
    from ai_company.core.llm import MockLLM

    def reject(self, prompt, role, name, seed):
        return json.dumps({"verdict": "request_changes", "findings": ["No verified sources"],
                           "required_changes": ["Provide verified sources"], "criteria_scores": [
                               {"id": "criterion_1", "score": 2, "evidence": "Missing evidence"}]})

    monkeypatch.setattr(MockLLM, "_review", reject)
    monkeypatch.setattr(MockLLM, "_decide", lambda self, prompt, seed: json.dumps({
        "resolution": "Wait for founder", "requires_founder_approval": True}))
    company["settings"].evolution_enabled = False
    service = company["service"]
    project = service.create_project(goal="Test a failed quality gate", goals=["Verified sources"])
    finished = await service.run_project_blocking(project.project_id)
    report = service.project_report(project.project_id)
    assert finished.status == "failed"
    assert report["evaluations"] and all(e["verdict"] == "request_changes" for e in report["evaluations"])
    assert not any(t["status"] == "approved" for t in report["tasks"])
    pending = [a for a in service.list_approvals("pending") if a.project_id == project.project_id]
    assert pending
    assert len(pending) == len([d for d in report["decisions"] if d["status"] == "awaiting_founder"])
    for approval in pending:
        service.decide_approval(approval.approval_id, approve=True)
    assert service.get_project(project.project_id).status == "failed"


@pytest.mark.asyncio
async def test_approved_quality_gate_waits_for_all_founder_decisions(company, monkeypatch):
    from ai_company.core.llm import MockLLM

    def approve(self, prompt, role, name, seed):
        import re
        artifact = re.search(r"\[\[ARTIFACT\]\](.*?)\[\[/ARTIFACT\]\]", prompt, re.S)
        excerpt = re.sub(r"\s+", " ", artifact.group(1)).strip()[:120] if artifact else "Critique without artifact"
        return json.dumps({"verdict": "approve", "findings": ["Found an owner"], "required_changes": [],
            "blocking": False, "criteria_scores": [
            {"id": "criterion_1", "score": 9, "evidence": excerpt}]})

    monkeypatch.setattr(MockLLM, "_review", approve)
    monkeypatch.setattr(MockLLM, "_decide", lambda self, prompt, seed: json.dumps({
        "resolution": "A proposal for the founder", "requires_founder_approval": True}))
    company["settings"].evolution_enabled = False
    service = company["service"]
    project = service.create_project(goal="Test approval and quality", goals=["Name an owner"])
    finished = await service.run_project_blocking(project.project_id)
    report = service.project_report(project.project_id)
    assert finished.status == "awaiting_approval"
    assert report["evaluations"][0]["verdict"] == "approve"
    assert any(t["status"] == "approved" for t in report["tasks"])
    pending = [a for a in service.list_approvals("pending") if a.project_id == project.project_id]
    assert len(pending) >= 2
    for approval in pending[:-1]:
        service.decide_approval(approval.approval_id, approve=True)
        assert service.get_project(project.project_id).status == "awaiting_approval"
    service.decide_approval(pending[-1].approval_id, approve=True)
    assert service.get_project(project.project_id).status == "completed"


@pytest.mark.asyncio
async def test_rejected_founder_decision_cannot_be_overwritten_by_later_approval(company, monkeypatch):
    from ai_company.models import Task, TaskStatus
    service = company["service"]
    project = service.create_project(goal="Test multiple approvals")
    task = Task(project_id=project.project_id, title="Reviewed", status=TaskStatus.APPROVED)
    service.db.save_task(task)
    first = service.request_approval(project.project_id, action="publish", summary="First")
    second = service.request_approval(project.project_id, action="spend", summary="Second")
    service.decide_approval(first.approval_id, approve=False)
    assert service.get_project(project.project_id).status == "awaiting_approval"
    service.decide_approval(second.approval_id, approve=True)
    assert service.get_project(project.project_id).status == "review"


@pytest.mark.asyncio
async def test_same_project_cannot_be_run_twice(company, monkeypatch):
    from ai_company.runtime.company_service import ProjectRunningError
    service = company["service"]
    project = service.create_project(goal="Avoid duplicate runs")
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow_run(project, request_text, **kwargs):
        entered.set()
        await release.wait()
        return project

    monkeypatch.setattr(service.engine, "run_project", slow_run)
    running = asyncio.create_task(service.run_project_blocking(project.project_id))
    await entered.wait()
    with pytest.raises(ProjectRunningError):
        await service.run_project_blocking(project.project_id)
    assert service.start_project(project.project_id).status == "already_running"
    release.set()
    await running
    assert not service.is_running(project.project_id)


def test_latest_artifact_and_messages_are_ordered_even_in_same_second(company):
    from ai_company.models import Artifact, Message, Room
    service = company["service"]
    project = service.create_project(goal="Order history")
    room = Room(name="Ordered", project_id=project.project_id)
    service.db.save_room(room)
    for i in range(75):
        service.db.save_message(Message(room_id=room.room_id, sender_id="researcher", text=f"Message {i}", created_at=100),
                                project_id=project.project_id)
    latest = service.db.list_messages(room.room_id, limit=5)
    assert [m["text"] for m in latest] == [f"Message {i}" for i in range(70, 75)]
    for version in [1, 2, 3]:
        service.db.save_artifact(Artifact(project_id=project.project_id, key="main_deliverable",
                                          title=f"Version {version}", content=f"content {version}",
                                          version=version, updated_at=100))
    assert service.db.find_artifact(project.project_id, "main_deliverable")["version"] == 3
    assert service.db.list_artifacts(project.project_id)[0]["version"] == 3


@pytest.mark.asyncio
async def test_critique_and_answer_link_to_the_correct_peer_messages(company):
    service = company["service"]
    company["settings"].evolution_enabled = False
    project = service.create_project(goal="Test peer reply links")
    finished = await service.run_project_blocking(project.project_id)
    messages = service.transcript(project.project_id, limit=500)
    by_id = {m.message_id: m for m in messages}
    assert any(m.intent == "critique" and m.reply_to in by_id
               and by_id[m.reply_to].sender_id != m.sender_id
               and any(reply.reply_to == m.message_id and reply.sender_id == by_id[m.reply_to].sender_id
                       for reply in messages)
               for m in messages)
    assert finished.room_id


def test_invalid_credential_update_does_not_replace_valid_key(client, company, monkeypatch):
    from test_founder_console import _auth, _mock_http
    seen = []
    def handler(request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}]})
    _mock_http(monkeypatch, handler)
    headers = _auth(company)
    assert client.put("/api/model/shared", headers=headers, json={"provider": "ollama", "model": "local",
                      "base_url": "http://llm:11434/v1", "apply_to_all": False}).status_code == 200
    assert client.patch("/api/agents/researcher/settings", headers=headers,
                        json={"api_key": "original-secret"}).status_code == 200
    bad = client.patch("/api/agents/researcher/settings", headers=headers,
                       json={"api_key": "replacement-secret", "creativity": 5})
    assert bad.status_code == 400
    assert client.post("/api/model/test", headers=headers, json={"agent_id": "researcher"}).json()["ok"]
    assert seen[-1] == "Bearer original-secret"
    assert client.put("/api/model/shared", headers=headers, json={"provider": " ", "model": "x"}).status_code == 400


def test_upload_and_partial_bulk_import_keep_private_documents_scoped(client):
    upload = client.post("/api/knowledge/upload", data={"scope": "agent:researcher"},
                         files={"file": ("../../private.txt", b"Private evidence lemon_254", "text/plain")})
    assert upload.status_code == 200, upload.text
    doc = upload.json()["document"]
    assert doc["allowed_agents"] == ["researcher"]
    assert any(h["doc_id"] == doc["doc_id"] for h in client.get("/api/knowledge/search", params={
        "q": "lemon_254", "agent_id": "researcher"}).json()["hits"])
    assert not any(h["doc_id"] == doc["doc_id"] for h in client.get("/api/knowledge/search", params={
        "q": "lemon_254", "scope": "agent:researcher", "agent_id": "developer"}).json()["hits"])
    imported = client.post("/api/knowledge/import", json={"documents": [
        {"title": "valid", "text": "unique_walnut_249"}, "bad", {"title": "empty", "text": ""}]})
    assert imported.status_code == 200
    assert imported.json()["imported"] == 1 and len(imported.json()["failed"]) == 2


def test_http_integration_configuration_requires_founder_auth(client):
    response = client.post("/api/integrations", json={"name": "Local", "url": "http://127.0.0.1:12345/"})
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_founder_gets_visible_notice_when_model_fails(company, monkeypatch):
    from ai_company.core.llm import LLMResponse
    from ai_company.core import collaboration
    class BrokenModel:
        async def chat(self, *args, **kwargs):
            return LLMResponse(provider="local", model="offline", error="connection failed")
    monkeypatch.setattr(collaboration, "build_llm", lambda *args, **kwargs: BrokenModel())
    service = company["service"]
    project = service.create_project(goal="Model outage")
    human = await service.founder_message(project.project_id, "Can you answer?")
    messages = service.transcript(project.project_id)
    assert messages[0].message_id == human.message_id
    assert messages[-1].sender_kind == "system" and "could not respond" in messages[-1].text
    assert not any(m.sender_kind == "agent" for m in messages)


def test_unknown_model_prices_are_not_reported_as_free(company):
    from ai_company.core.llm import estimate_cost
    from ai_company.models import UsageRecord
    service = company["service"]
    project = service.create_project(goal="Price accounting")
    assert estimate_cost("mock", "mock", 100, 10) == 0.0
    assert estimate_cost("openai-compatible", "unknown", 100, 10) is None
    assert estimate_cost("openai-compatible", "gpt-4o", 100, 10) is None
    assert estimate_cost("openai", "gpt-4o", 1000000, 0) == 2.5
    service.db.save_usage(UsageRecord(agent_id="ceo", project_id=project.project_id,
                                      tokens_in=100, cost_usd=None))
    service.db.save_usage(UsageRecord(agent_id="ceo", project_id=project.project_id,
                                      tokens_in=100, cost_usd=0.2))
    totals = service.db.usage_totals()
    assert totals["cost_usd"] == 0.2 and totals["unknown_cost_calls"] == 1
    assert service.db.agent_usage_totals()["ceo"]["unknown_cost_calls"] == 1
    report = service.project_report(project.project_id)
    assert report["usage"]["cost_usd"] == 0.2 and report["usage"]["unknown_cost_calls"] == 1


def test_project_usage_totals_cover_all_calls_even_when_records_are_paginated(company):
    from ai_company.models import UsageRecord
    service = company['service']
    project = service.create_project(goal='Report complete usage')
    other = service.create_project(goal='Unrelated usage')
    service.db.save_usage(UsageRecord(project_id=project.project_id, provider='mock', tokens_in=10, cost_usd=0.0))
    for _ in range(205):
        service.db.save_usage(UsageRecord(project_id=project.project_id, provider='openai-compatible',
                                          tokens_in=1, tokens_out=2, cost_usd=None))
    service.db.save_usage(UsageRecord(project_id=other.project_id, provider='mock', tokens_in=999, cost_usd=1.0))
    usage = service.project_report(project.project_id)['usage']
    assert len(usage['records']) == 200 and usage['records_truncated'] is True
    assert usage['calls'] == 206 and usage['tokens_in'] == 215 and usage['tokens_out'] == 410
    assert usage['cost_usd'] == 0.0 and usage['unknown_cost_calls'] == 205
    assert usage['simulated_calls'] == 1 and usage['unknown_provider_calls'] == 0
    assert all(row['provider'] != 'mock' for row in usage['records'])  # the first call fell off the page
    assert service.db.usage_totals()['calls'] == 207
    assert usage['incomplete_calls'] == 0


@pytest.mark.asyncio
async def test_model_usage_records_each_retry_and_does_not_price_failed_attempts(company):
    from ai_company.core.llm import LLMResponse, call_llm

    class RetryOnce:
        model = 'gpt-4o-mini'
        provider = 'openai'
        attempts = 0

        async def chat(self, *args, **kwargs):
            self.attempts += 1
            return LLMResponse(model=self.model, provider=self.provider, tokens_in=30, tokens_out=10,
                               text='' if self.attempts == 1 else 'ok',
                               error='HTTP 429: private provider text' if self.attempts == 1 else '')

    service = company['service']
    project = service.create_project(goal='Retry accounting')
    result = await call_llm(RetryOnce(), [{'role': 'user', 'content': 'test'}],
                            agent_id='ceo', project_id=project.project_id, retries=1)
    usage = service.project_report(project.project_id)['usage']
    assert result.text == 'ok' and usage['calls'] == 2
    assert usage['tokens_in'] == 60 and usage['tokens_out'] == 20
    assert usage['incomplete_calls'] == 1 and usage['unknown_cost_calls'] == 1
    by_status = {row['status']: row for row in usage['records']}
    assert by_status['error']['cost_usd'] is None
    assert by_status['completed']['cost_usd'] is not None
    assert 'private provider text' not in json.dumps(usage)
    assert service.db.agent_usage_totals()['ceo']['incomplete_calls'] == 1


@pytest.mark.asyncio
async def test_cancelled_model_attempt_has_unknown_cost_not_zero_usage_claim(company):
    from ai_company.core.llm import call_llm
    entered = asyncio.Event()

    class Interrupted:
        provider = 'openai-compatible'
        model = 'test-model'

        async def chat(self, *args, **kwargs):
            entered.set()
            await asyncio.Event().wait()

    service = company['service']
    project = service.create_project(goal='Interrupted accounting')
    task = asyncio.create_task(call_llm(Interrupted(), [], project_id=project.project_id, retries=0))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    usage = service.project_report(project.project_id)['usage']
    assert usage['calls'] == usage['incomplete_calls'] == usage['unknown_cost_calls'] == 1
    record = usage['records'][0]
    assert record['status'] == 'cancelled' and record['estimated'] is True
    assert record['tokens_in'] == record['tokens_out'] == 0 and record['cost_usd'] is None


def test_legacy_usage_without_status_is_flagged_as_incomplete(company):
    service = company['service']
    project = service.create_project(goal='Legacy accounting')
    legacy = {'usage_id': 'legacy-1', 'provider': 'openai-compatible', 'tokens_in': 20, 'tokens_out': 4,
              'cost_usd': None}
    service.db.execute('INSERT INTO usage (usage_id, agent_id, project_id, data, created_at) VALUES (?, ?, ?, ?, ?)',
                       ('legacy-1', 'ceo', project.project_id, json.dumps(legacy), 1))
    usage = service.project_report(project.project_id)['usage']
    assert usage['calls'] == 1 and usage['incomplete_calls'] == 1
    assert service.db.agent_usage_totals()['ceo']['incomplete_calls'] == 1


@pytest.mark.asyncio
async def test_unexpected_model_exception_records_unknown_usage_and_is_sanitized(company, caplog):
    from ai_company.core.llm import call_llm

    class Broken:
        provider = 'openai-compatible'
        model = 'broken'
        async def chat(self, *args, **kwargs):
            raise RuntimeError('private provider detail')

    service = company['service']
    project = service.create_project(goal='Unexpected model failure')
    response = await call_llm(Broken(), [], project_id=project.project_id, retries=0)
    usage = service.project_report(project.project_id)['usage']
    assert response.error == 'provider error'
    assert usage['incomplete_calls'] == usage['unknown_cost_calls'] == 1
    assert usage['records'][0]['status'] == 'error' and usage['records'][0]['cost_usd'] is None
    assert 'private provider detail' not in json.dumps(usage) + caplog.text


@pytest.mark.parametrize(('error', 'expected'), [
    ('HTTP 429: private-provider-detail-must-not-leak', 'HTTP 429'),
    ('ReadTimeout: private-provider-detail-must-not-leak', 'ReadTimeout'),
    ('private-provider-detail-must-not-leak', 'provider error'),
])
def test_model_failure_category_is_safe_through_project_api_and_history(client, company, monkeypatch,
                                                                        caplog, error, expected):
    from ai_company.core import collaboration
    from ai_company.core.llm import LLMResponse

    class BrokenModel:
        async def chat(self, *args, **kwargs):
            return LLMResponse(text='', provider='openai-compatible', model='offline', error=error)

    monkeypatch.setattr(collaboration, 'build_llm', lambda *args, **kwargs: BrokenModel())
    service = company['service']
    project = service.create_project(goal='Check a model failure diagnostic')
    response = client.post(f'/api/projects/{project.project_id}/run?background=false')
    report = service.project_report(project.project_id)
    assert response.status_code == 502
    assert f'CEO planning failed ({expected})' in response.text
    assert report['project']['status'] == 'failed'
    assert f'CEO planning failed ({expected})' in report['project']['stop_reason']
    assert 'private-provider-detail-must-not-leak' not in response.text + json.dumps(report) + caplog.text


@pytest.mark.asyncio
async def test_usage_meter_failure_warns_without_disclosing_exception_or_losing_response(company, monkeypatch, caplog):
    from ai_company.core import db
    from ai_company.core.llm import LLMResponse, call_llm

    class BrokenMeter:
        def save_usage(self, usage):
            raise RuntimeError('private database detail')

    class Works:
        async def chat(self, *args, **kwargs):
            return LLMResponse(text='ok', provider='openai-compatible', model='local')

    monkeypatch.setattr(db, 'get_db', lambda: BrokenMeter())
    response = await call_llm(Works(), [], retries=0)
    assert response.text == 'ok'
    assert 'accounting is incomplete' in caplog.text
    assert 'private database detail' not in caplog.text


def test_unexpected_project_failure_is_sanitized_in_api_history_and_logs(client, company, monkeypatch, caplog):
    async def broken(*args, **kwargs):
        raise ValueError('private project exception')

    service = company['service']
    monkeypatch.setattr(service.engine, 'run_project', broken)
    project = service.create_project(goal='Sanitize unexpected failure')
    response = client.post(f'/api/projects/{project.project_id}/run?background=false')
    assert response.status_code == 502
    report = service.project_report(project.project_id)
    assert report['project']['status'] == 'failed'
    assert 'Unexpected execution error (ValueError)' in response.text
    assert 'private project exception' not in response.text + json.dumps(report) + caplog.text


def test_unexpected_consultation_failure_is_sanitized(client, company, monkeypatch, caplog):
    async def broken(*args, **kwargs):
        raise ValueError('private consultation exception')

    monkeypatch.setattr(company['engine'], 'run_turn', broken)
    response = client.post('/api/consult', json={'agent_id': 'researcher', 'question': 'What is the status?'})
    assert response.status_code == 502
    assert 'Unexpected execution error (ValueError)' in response.text
    assert 'private consultation exception' not in response.text + caplog.text


@pytest.mark.asyncio
async def test_unexpected_founder_turn_failure_is_sanitized_in_room_and_logs(company, monkeypatch, caplog):
    async def broken(*args, **kwargs):
        raise RuntimeError('private turn exception')

    service = company['service']
    monkeypatch.setattr(company['engine'], 'run_turn', broken)
    project = service.create_project(goal='Sanitize founder turn')
    await service.founder_message(project.project_id, 'Please respond')
    messages = service.transcript(project.project_id)
    assert 'Unexpected execution error (RuntimeError)' in messages[-1].text
    assert 'private turn exception' not in json.dumps([m.model_dump() for m in messages]) + caplog.text


@pytest.mark.parametrize('exception_type', [RuntimeError, ValueError])
@pytest.mark.parametrize('route', ['synchronous', 'background', 'create-and-run'])
def test_pre_execution_errors_do_not_disclose_arbitrary_details(client, company, monkeypatch, caplog,
                                                                 exception_type, route):
    service = company['service']
    project = service.create_project(goal='Test failure before execution')

    def broken_claim(*args, **kwargs):
        raise exception_type('private claim or cleanup detail')

    monkeypatch.setattr(service, '_claim_workspace_run', broken_claim)
    if route == 'create-and-run':
        response = client.post('/api/projects', json={'goal': 'Test a failed start', 'run': True})
    else:
        background = str(route == 'background').lower()
        response = client.post(f'/api/projects/{project.project_id}/run?background={background}')
    assert response.status_code == 502
    assert 'Unexpected project' in response.text
    assert 'private claim or cleanup detail' not in response.text + caplog.text


def test_safe_workspace_configuration_conflict_remains_actionable(client, company):
    from ai_company.runtime.workspace_agents import MODE
    service = company['service']
    project = service.create_project(goal='A preview run requiring configuration', execution_mode=MODE)
    response = client.post(f'/api/projects/{project.project_id}/run?background=false')
    assert response.status_code == 409
    assert response.json()['detail'] == 'Experimental Workspace agents are disabled'


@pytest.mark.asyncio
async def test_event_bus_failures_do_not_log_private_exception_text(company, monkeypatch, caplog):
    from ai_company.core import db
    from ai_company.core.bus import EventBus

    class BrokenDB:
        def save_event(self, event):
            raise RuntimeError('private database detail')

    async def broken_subscriber(event):
        raise ValueError('private subscriber detail')

    monkeypatch.setattr(db, 'get_db', lambda: BrokenDB())
    bus = EventBus()
    bus.subscribe(broken_subscriber)
    await bus.publish('test.event')
    assert 'Failed to persist event' in caplog.text and 'Event subscriber failed' in caplog.text
    assert 'private database detail' not in caplog.text
    assert 'private subscriber detail' not in caplog.text


def test_unexpected_workspace_mirror_error_does_not_log_exception_text(company, monkeypatch, caplog):
    import threading
    from fastapi.testclient import TestClient
    from ai_company.api.app import create_app
    from ai_company.runtime.workspace_bridge import WorkspaceBridge

    entered = threading.Event()
    company['settings'].workspace_enabled = True
    monkeypatch.setattr(WorkspaceBridge, 'configuration_error', lambda self: '')

    def broken_list():
        entered.set()
        raise RuntimeError('private workspace detail')

    monkeypatch.setattr(company['service'], 'list_projects', broken_list)
    with TestClient(create_app()):
        assert entered.wait(3)
    assert 'Workspace bridge cycle failed (RuntimeError)' in caplog.text
    assert 'private workspace detail' not in caplog.text


def test_unexpected_knowledge_errors_do_not_expose_provider_details(client, company, monkeypatch, caplog):
    kb = company['knowledge']

    def broken(*args, **kwargs):
        raise ValueError('private embedding or filesystem detail')

    monkeypatch.setattr(kb, 'add_file', broken)
    monkeypatch.setattr(kb, 'add_document', broken)
    monkeypatch.setattr(kb, 'delete', broken)
    upload = client.post('/api/knowledge/upload', files={'file': ('notes.txt', b'hello', 'text/plain')})
    text = client.post('/api/knowledge/text', json={'title': 'hello', 'text': 'hello'})
    bulk = client.post('/api/knowledge/import', json={'documents': [{'title': 'hello', 'text': 'hello'}]})
    deletion = client.delete('/api/knowledge/doc_example')
    assert upload.status_code == 400
    assert text.status_code == deletion.status_code == 502
    assert bulk.status_code == 200 and bulk.json()['failed'][0]['error'] == 'Could not process document'
    assert 'private embedding or filesystem detail' not in upload.text + text.text + bulk.text + deletion.text + caplog.text
    assert not list(kb.settings.uploads_dir.iterdir())


@pytest.mark.parametrize(('raw', 'expected'), [
    ({'choices': [{'finish_reason': 'length'}]}, True),
    ({'choices': [{'finish_reason': 'stop'}]}, False),
    ({'stop_reason': 'max_tokens'}, True),
    ({'stop_reason': 'end_turn'}, False),
    ({'choices': [{'finish_reason': 'tool_calls'}]}, None),
    ({}, None),
])
def test_model_output_truncation_uses_only_known_provider_stop_reasons(raw, expected):
    from ai_company.core.llm import LLMResponse, model_output_truncated
    # Token counts alone do not establish whether a response is complete.
    assert model_output_truncated(LLMResponse(text='partial?', tokens_out=900, raw=raw)) is expected


@pytest.mark.parametrize(('score', 'evidence', 'error', 'reason'), [
    (None, 'Some evidence', 'invalid_score', 'score is missing'),
    (8, 'specific observation', 'missing_evidence', 'placeholder'),
    (8, 'A plausible but invented paraphrase', 'ungrounded_evidence', 'lacks a matching artifact quote'),
    (4, 'The owner is missing', '', 'below the 7.0 threshold'),
])
def test_quality_gate_explains_invalid_and_failing_scores(score, evidence, error, reason):
    from ai_company.core.evaluation import grade_goals, normalize_goals, review_gate_reasons, review_verdict
    goals = normalize_goals(['Describe the owner'])
    review = {'verdict': 'approve', 'required_changes': [],
              'criteria_scores': [{'id': 'criterion_1', 'score': score, 'evidence': evidence}]}
    rows, overall, passes = grade_goals(goals, review, artifact_text='A named owner is recorded here.')
    assert rows[0]['validation_error'] == error
    assert review_verdict(review, passes) == 'request_changes'
    assert any(reason in item for item in review_gate_reasons(review, rows))


@pytest.mark.asyncio
async def test_local_revision_receives_effective_gate_reasons(company, monkeypatch):
    from ai_company.core.collaboration import BudgetState, TurnOutcome
    from ai_company.models import Message, Room, Task

    service, engine = company['service'], company['engine']
    project = service.create_project(goal='Test QA gate diagnostics', goals=['Name the owner'])
    room = Room(name='Review', project_id=project.project_id)
    service.db.save_room(room)
    task = Task(project_id=project.project_id, title='Deliverable', assignee='business_strategist')
    service.db.save_task(task)
    deliverable_instructions = []

    async def scripted(agent, project, room, *, instructions, purpose, **kwargs):
        if purpose == 'deliverable':
            deliverable_instructions.append(instructions)
            text = 'The initial proposal has no explicit owner.'
            metadata = {'provider': 'mock'}
        else:
            # An ungrounded approval, and a malformed but optional findings field.
            text = json.dumps({'verdict': 'approve', 'findings': None, 'required_changes': [],
                               'criteria_scores': [{'id': 'criterion_1', 'score': 8,
                                                    'evidence': 'A paraphrase not present in the artifact'}]})
            metadata = {'provider': 'mock', 'raw_response': text}
        return TurnOutcome(message=Message(room_id=room.room_id, sender_id=agent.agent_id,
                                           text=text, metadata=metadata))

    monkeypatch.setattr(engine, 'run_turn', scripted)
    budget = BudgetState(max_seconds=30)
    _, verdict = await engine._produce_and_review(project, room, {}, [task], 1, budget)
    assert verdict == 'request_changes'
    assert task.review_notes[-1]['model_verdict'] == 'approve'
    assert task.review_notes[-1]['findings'] == []
    assert any('lacks a matching artifact quote' in reason for reason in task.review_notes[-1]['gate_reasons'])
    await engine._produce_and_review(project, room, {}, [task], 2, budget)
    assert len(deliverable_instructions) == 2
    assert 'effective system quality gate verdict was request_changes' in deliverable_instructions[1]
    assert 'QA model verdict was approve' in deliverable_instructions[1]
    assert 'lacks a matching artifact quote' in deliverable_instructions[1]


@pytest.mark.asyncio
@pytest.mark.parametrize(('case', 'length', 'expected', 'segments'), [
    ('complete', 6000, 'approve', 1),
    # Length is no longer a defect: 6001 characters is reviewed in two
    # segments and, when both pass, the deliverable is approved.
    ('long_but_reviewed', 6800, 'approve', 2),
    ('very_long_but_reviewed', 25000, 'approve', 5),
    ('artifact_output', 100, 'request_changes', 1),
    ('review_output', 100, 'request_changes', 1),
    ('review_record', 100, 'request_changes', 1),
])
async def test_local_gate_reviews_every_segment_and_rejects_known_output_limits(company, monkeypatch, case, length, expected, segments):
    from ai_company.core.collaboration import BudgetState, TurnOutcome
    from ai_company.models import Message, Room, Task

    service, engine = company['service'], company['engine']
    project = service.create_project(goal='Test QA coverage', goals=['Name the owner'])
    room = Room(name='Review coverage', project_id=project.project_id)
    service.db.save_room(room)
    task = Task(project_id=project.project_id, title='Deliverable', assignee='business_strategist')
    service.db.save_task(task)
    artifact_text = 'A named owner owns this plan. '.ljust(length, 'x')
    qa_instructions = []

    async def scripted(agent, project, room, *, instructions, purpose, **kwargs):
        if purpose == 'deliverable':
            text = artifact_text
            metadata = {'provider': 'mock', 'output_truncated': case == 'artifact_output'}
        else:
            qa_instructions.append(instructions)
            # A reviewer that quotes something it was not shown is failing the
            # gate, not passing it, so this double quotes its own segment.
            seen = instructions.split('[[ARTIFACT]]', 1)[1].split('[[/ARTIFACT]]', 1)[0]
            quote = seen.strip()[:40].strip() or seen[:12]
            text = json.dumps({'verdict': 'approve', 'findings': [], 'required_changes': [],
                'criteria_scores': [{'id': 'criterion_1', 'score': 8, 'evidence': quote}]})
            metadata = {'provider': 'mock', 'raw_response': text,
                        'output_truncated': case == 'review_output',
                        'raw_response_record_truncated': case == 'review_record'}
        return TurnOutcome(message=Message(room_id=room.room_id, sender_id=agent.agent_id,
                                           text=text, metadata=metadata))

    monkeypatch.setattr(engine, 'run_turn', scripted)
    _, verdict = await engine._produce_and_review(project, room, {}, [task], 1, BudgetState(max_seconds=30))
    assert verdict == expected
    # Every character of the deliverable reached the QA model exactly once.
    supplied = "".join(i.split('[[ARTIFACT]]', 1)[1].split('[[/ARTIFACT]]', 1)[0] for i in qa_instructions)
    assert supplied == artifact_text
    assert len(qa_instructions) == segments
    reasons = task.review_notes[-1]['gate_reasons']
    if case == 'artifact_output':
        assert any('deliverable reached a provider output limit' in reason for reason in reasons)
    elif case in {'review_output', 'review_record'}:
        assert any('QA review reached a provider or local record output limit' in reason for reason in reasons)
    else:
        assert reasons == []


@pytest.mark.asyncio
async def test_local_turn_records_known_provider_and_raw_record_limits(company, monkeypatch):
    from ai_company.core import collaboration as module
    from ai_company.core.llm import LLMResponse
    from ai_company.models import Room

    async def scripted(*args, **kwargs):
        return LLMResponse(text=json.dumps({'content': 'x' * 16001}), provider='openai-compatible',
                           model='test', tokens_in=10, tokens_out=10,
                           raw={'choices': [{'finish_reason': 'length'}]})

    monkeypatch.setattr(module, 'call_llm', scripted)
    service = company['service']
    project = service.create_project(goal='Test metadata')
    room = Room(name='Metadata', project_id=project.project_id)
    service.db.save_room(room)
    outcome = await service.engine.run_turn(service.directory.get('researcher'), project, room,
        instructions='Contribute.', round_no=1, budget=module.BudgetState(max_seconds=30))
    assert outcome.message.metadata['output_truncated'] is True
    assert outcome.message.metadata['raw_response_record_truncated'] is True
    assert len(outcome.message.metadata['raw_response']) == 16000
    assert len(outcome.message.text) == 16001


@pytest.mark.asyncio
async def test_local_truncated_ceo_summary_cannot_mark_project_complete(company, monkeypatch):
    from ai_company.core.collaboration import BudgetState, TurnOutcome
    from ai_company.models import Message, Room, Task, TaskStatus

    service, engine = company['service'], company['engine']
    company['settings'].evolution_enabled = False
    project = service.create_project(goal='Test summary output')
    room = Room(name='Summary', project_id=project.project_id)
    service.db.save_room(room)
    task = Task(project_id=project.project_id, title='Reviewed', assignee='researcher', status=TaskStatus.APPROVED)
    service.db.save_task(task)

    async def scripted(agent, project, room, **kwargs):
        return TurnOutcome(message=Message(room_id=room.room_id, sender_id=agent.agent_id,
            text='Summary ends mid-sentence', metadata={'output_truncated': True}))

    monkeypatch.setattr(engine, 'run_turn', scripted)
    finished = await engine._finish(project, BudgetState(max_seconds=30), 'quality gate passed', {}, [task], [], room)
    assert finished.status == 'failed'
    assert finished.metadata['summary_output_truncated'] is True
    assert finished.stop_reason == 'model output reached a limit: CEO summary'
    assert finished.usage['stop_reason'] == finished.stop_reason
