"""Security, cancellation and concurrency behaviour (phase 6 of the brief)."""

from __future__ import annotations

import asyncio

import pytest

from ai_company.core.collaboration import BudgetState
from ai_company.core.security import AccessDenied, AgentGuard, redact
from ai_company.models import AgentStatus, ProjectStatus


# --------------------------------------------------------------------- guard
def test_sensitive_actions_need_founder_approval(company):
    guard = AgentGuard()
    # a normal action is always fine
    guard.check_agent_action("draft")
    with pytest.raises(AccessDenied):
        guard.check_agent_action("publish")
    # once the founder approves, the same action is allowed
    guard.check_agent_action("publish", founder_approved=True)
    guard.check_agent_action("spend", founder_approved=True)


def test_secret_material_is_redacted():
    fake_model_key = "sk-" + "abcdefghijklmnopqrstuvwxyz012345"
    fake_github_token = "ghp_" + "012345678901234567890123456789012345"
    cleaned = redact(f"key {fake_model_key} and token {fake_github_token}")
    assert fake_model_key not in cleaned
    assert fake_github_token not in cleaned
    assert cleaned.count("[REDACTED]") == 2


def test_founder_token_gate(client, company):
    service = company["service"]
    service.settings.require_founder_token = True
    service.settings.founder_token = "s3cret"
    try:
        blocked = client.post("/api/agents", json={"agent_id": "ghost", "name": "Ghost", "role": "Ghost"})
        assert blocked.status_code == 403
        allowed = client.post("/api/agents", headers={"X-Founder-Token": "s3cret"},
                              json={"agent_id": "ghost", "name": "Ghost", "role": "Ghost"})
        assert allowed.status_code in {200, 201}
    finally:
        service.settings.require_founder_token = False


# ------------------------------------------------------------------- budgets
def test_budget_guardrail_stops_a_run(company):
    async def scenario():
        from ai_company.runtime.company_service import ProjectExecutionError
        service = company["service"]
        project = service.create_project(goal="Budget test")
        project.budget = {"max_rounds": 1, "max_turns": 2, "max_seconds": 600, "max_tokens": 50}
        service.db.save_project(project)
        # Planning now rejects an insufficient input budget before making even
        # the CEO call; the service must persist the resulting failed state.
        with pytest.raises(ProjectExecutionError, match="insufficient"):
            await service.run_project_async(project)
        finished = service.get_project(project.project_id)
        assert finished.usage["turns"] == 0
        assert "insufficient" in finished.stop_reason
        assert finished.status == ProjectStatus.FAILED
        assert not service.db.list_usage(project_id=project.project_id)

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(scenario())


# --------------------------------------------------------------- concurrency
def test_two_projects_can_run_concurrently(company):
    service = company["service"]

    async def scenario():
        first = service.create_project(goal="Concurrent project A")
        second = service.create_project(goal="Concurrent project B")
        results = await asyncio.gather(
            service.run_project_async(first, first.goal),
            service.run_project_async(second, second.goal),
        )
        return results

    a, b = asyncio.get_event_loop_policy().new_event_loop().run_until_complete(scenario())
    assert a.project_id != b.project_id
    assert a.usage["turns"] > 0 and b.usage["turns"] > 0
    assert a.summary and b.summary
    # rooms and transcripts stay separated
    assert a.room_id != b.room_id


def test_cancel_stops_a_running_project(client, company):
    service = company["service"]
    project = client.post("/api/projects", json={"goal": "Cancel me"}).json()["project"]
    response = client.post(f"/api/projects/{project['project_id']}/cancel")
    assert response.status_code == 200
    assert response.json()["project"]["status"] == "cancelled"
    stored = client.get(f"/api/projects/{project['project_id']}").json()["project"]
    assert stored["status"] == "cancelled"


def test_cancelled_project_cannot_be_overwritten_by_stale_snapshot(company):
    from ai_company.core.db import Database
    from ai_company.models import now_ts

    service = company['service']
    stale = service.create_project(goal='Cancellation survives stale writes')
    other = Database(company['settings'])
    try:
        other.cancel_project(stale.project_id, now_ts())
        stale.status = ProjectStatus.RUNNING
        service.db.save_project(stale)
        assert service.get_project(stale.project_id).status == ProjectStatus.CANCELLED
    finally:
        other.close()


def test_cancel_wins_race_with_stale_project_save_on_independent_connections(company):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from ai_company.core.db import Database
    from ai_company.models import now_ts

    service = company['service']
    writer, canceller = Database(company['settings']), Database(company['settings'])

    def save_stale(project, barrier):
        try:
            barrier.wait(timeout=5)
            return writer.save_project(project)
        finally:
            writer.close()

    def cancel(project_id, barrier):
        try:
            barrier.wait(timeout=5)
            canceller.cancel_project(project_id, now_ts())
        finally:
            canceller.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            for _ in range(12):
                stale = service.create_project(goal='Race a stale save with cancellation')
                stale.status = ProjectStatus.RUNNING
                barrier = threading.Barrier(2)
                write = pool.submit(save_stale, stale, barrier)
                stop = pool.submit(cancel, stale.project_id, barrier)
                write.result(timeout=10)
                stop.result(timeout=10)
                assert service.get_project(stale.project_id).status == ProjectStatus.CANCELLED
    finally:
        writer.close()
        canceller.close()


@pytest.mark.asyncio
async def test_stale_local_run_never_starts_after_cancellation(company, monkeypatch):
    from ai_company.core.db import Database
    from ai_company.models import now_ts

    service = company['service']
    stale = service.create_project(goal='Cancelled before run')
    other = Database(company['settings'])
    try:
        other.cancel_project(stale.project_id, now_ts())
    finally:
        other.close()

    async def no_plan(*args, **kwargs):
        raise AssertionError('Cancelled runs must not call the planner')

    monkeypatch.setattr(service.engine, 'plan_project', no_plan)
    with pytest.raises(asyncio.CancelledError):
        await service.run_project_async(stale)
    assert service.get_project(stale.project_id).status == ProjectStatus.CANCELLED
    assert not service.transcript(stale.project_id)


@pytest.mark.asyncio
async def test_local_model_response_after_external_cancel_is_discarded(company, monkeypatch):
    import json
    from ai_company.core import collaboration
    from ai_company.core.db import Database
    from ai_company.core.llm import LLMResponse
    from ai_company.models import now_ts

    service = company['service']
    project = service.create_project(goal='Cancel an in-flight local run')
    entered, release = asyncio.Event(), asyncio.Event()
    marker = 'late-model-response-must-not-be-saved'

    class SlowModel:
        async def chat(self, *args, **kwargs):
            entered.set()
            await release.wait()
            return LLMResponse(text=json.dumps({'content': marker, 'intent': 'propose'}),
                               provider='openai-compatible', model='test')

    monkeypatch.setattr(collaboration, 'build_llm', lambda *args, **kwargs: SlowModel())
    plan = {'team': ['business_strategist'], 'tasks': [{'role': 'business_strategist',
            'title': 'Draft', 'description': 'Draft a plan'}], 'decisions': []}
    job = asyncio.create_task(service.run_project_async(project, plan=plan))
    await asyncio.wait_for(entered.wait(), timeout=10)
    other = Database(company['settings'])
    try:
        # Simulate a cancellation from another database connection: no local
        # Task.cancel() is delivered to the model-running process.
        other.cancel_project(project.project_id, now_ts())
    finally:
        other.close()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(job, timeout=10)
    assert service.get_project(project.project_id).status == ProjectStatus.CANCELLED
    assert all(marker not in message.text for message in service.transcript(project.project_id))


@pytest.mark.asyncio
async def test_local_planner_does_not_retry_after_external_cancel(company, monkeypatch):
    from ai_company.core import collaboration
    from ai_company.core.db import Database
    from ai_company.core.llm import LLMResponse
    from ai_company.models import now_ts

    service = company['service']
    project = service.create_project(goal='Cancel while the CEO is planning')
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    class SlowPlanner:
        async def chat(self, *args, **kwargs):
            calls.append(1)
            entered.set()
            await release.wait()
            return LLMResponse(text='{}', provider='openai-compatible', model='test')

    monkeypatch.setattr(collaboration, 'build_llm', lambda *args, **kwargs: SlowPlanner())
    job = asyncio.create_task(service.run_project_async(project))
    await asyncio.wait_for(entered.wait(), timeout=10)
    other = Database(company['settings'])
    try:
        other.cancel_project(project.project_id, now_ts())
    finally:
        other.close()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(job, timeout=10)
    assert len(calls) == 1  # invalid plan would otherwise have been retried
    assert service.get_project(project.project_id).status == ProjectStatus.CANCELLED
    assert not any(event['type'] == 'project.plan' for event in service.db.list_events(project.project_id))


@pytest.mark.asyncio
async def test_local_response_insert_rechecks_cancellation_atomically(company, monkeypatch):
    from ai_company.core.db import Database
    from ai_company.models import now_ts

    service = company['service']
    project = service.create_project(goal='Cancel at the response write boundary')
    plan = {'team': ['business_strategist'], 'tasks': [{'role': 'business_strategist',
            'title': 'Draft', 'description': 'Draft a plan'}], 'decisions': []}
    other = Database(company['settings'])
    original = service.db.save_message_if_project_active
    intercepted = []

    def cancel_before_insert(message, project_id):
        if message.metadata.get('kind') == 'plan':
            return original(message, project_id)
        intercepted.append(message.text)
        other.cancel_project(project_id, now_ts())
        return original(message, project_id)

    monkeypatch.setattr(service.db, 'save_message_if_project_active', cancel_before_insert)
    try:
        with pytest.raises(asyncio.CancelledError):
            await service.run_project_async(project, plan=plan)
    finally:
        other.close()
    assert len(intercepted) == 1
    assert service.get_project(project.project_id).status == ProjectStatus.CANCELLED
    assert all(message.text != intercepted[0] for message in service.transcript(project.project_id))


def test_cancelled_project_rejects_new_model_outputs_and_approval_decisions(company):
    from ai_company.core.db import Database
    from ai_company.models import Artifact, Message, Room, now_ts

    service = company['service']
    project = service.create_project(goal='Cancel guarded project writes')
    room = Room(name='Private project', project_id=project.project_id)
    service.db.save_room(room)
    approval = service.request_approval(project.project_id, action='publish', summary='Pending')
    other = Database(company['settings'])
    try:
        other.cancel_project(project.project_id, now_ts())
    finally:
        other.close()
    message = Message(room_id=room.room_id, sender_id='researcher', text='Late result')
    artifact = Artifact(project_id=project.project_id, key='draft', title='Late draft', content='Late result')
    approval.status = 'approved'  # stale copy from before cancellation
    assert not service.db.save_message_if_project_active(message, project.project_id)
    assert not service.db.save_artifact_if_project_active(artifact)
    assert not service.db.save_approval(approval)
    assert service.db.get_message(message.message_id) is None
    assert service.db.get_artifact(artifact.artifact_id) is None
    assert service.db.get_approval(approval.approval_id)['status'] == 'cancelled'


def test_cancelled_project_blocks_explicit_messages_and_pending_approval(client, company):
    service = company['service']
    project = service.create_project(goal='Cancel explicit actions', team=['researcher'])
    approval = service.request_approval(project.project_id, action='publish', summary='Pending')
    response = client.post(f'/api/projects/{project.project_id}/cancel')
    assert response.json()['project']['status'] == 'cancelled'
    decision = client.post(f'/api/approvals/{approval.approval_id}/decision', json={'approve': True})
    message = client.post(f'/api/projects/{project.project_id}/messages', json={'text': 'Continue'})
    question = client.post(f'/api/projects/{project.project_id}/ask', json={
        'agent_id': 'researcher', 'question': 'Continue?'})
    assert decision.status_code == message.status_code == 409
    assert question.status_code == 400
    assert service.db.get_approval(approval.approval_id)['status'] == 'cancelled'
    assert not service.transcript(project.project_id)
    events = service.db.list_events(project.project_id)
    assert any(event['type'] == 'project.cancelled' for event in events)


@pytest.mark.asyncio
async def test_cancel_before_scheduled_task_starts_cleans_up_handle(company):
    service = company['service']
    project = service.create_project(goal='Cancel before scheduled task starts')
    service.start_project(project.project_id)
    task = service._runs[project.project_id]
    service.cancel_project(project.project_id)
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)  # allow task done callbacks to run
    assert project.project_id not in service._runs
    assert service.get_project(project.project_id).status == ProjectStatus.CANCELLED


@pytest.mark.parametrize('background', ['true', 'false'])
def test_cancelled_project_cannot_be_restarted(client, company, background):
    service = company['service']
    project = service.create_project(goal='Do not restart cancelled work')
    service.cancel_project(project.project_id)
    response = client.post(f'/api/projects/{project.project_id}/run?background={background}')
    assert response.status_code == 409
    assert service.get_project(project.project_id).status == ProjectStatus.CANCELLED


# -------------------------------------------------------------- paused agent
def test_paused_agent_is_never_consulted(company):
    async def scenario():
        service, directory = company["service"], company["directory"]
        project = service.create_project(goal="Paused agent test")
        directory.set_status("developer", AgentStatus.PAUSED)
        finished = await service.run_project_async(project, project.goal)
        transcript = service.transcript(finished.project_id, limit=500)
        assert "developer" not in {m.sender_id for m in transcript}
        return finished

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(scenario())


# ------------------------------------------------------------ backup/restore
def test_backup_and_restore_roundtrip(company, tmp_path):
    service, directory = company["service"], company["directory"]
    agent = directory.get("researcher")
    agent.learned_notes.append("A lesson that must survive a restore.")
    directory.save(agent)

    backup_path = service.backup(tmp_path / "company-backup.db")
    assert backup_path.exists() and backup_path.stat().st_size > 0

    agent = directory.get("researcher")
    agent.learned_notes = []
    directory.save(agent)
    assert not directory.get("researcher").learned_notes

    service.restore(backup_path)
    restored = directory.get("researcher")
    assert "A lesson that must survive a restore." in restored.learned_notes


def test_decisions_requiring_signoff_create_an_approval(client, company):
    """A decision the CEO flags as needing founder sign-off must open a real approval."""
    service, directory = company["service"], company["directory"]
    project = client.post("/api/projects", json={"goal": "Approval gate test", "run": False}).json()["project"]
    pid = project["project_id"]
    assert client.post(f"/api/projects/{pid}/run", params={"background": "false"}).status_code == 200

    decisions = client.get("/api/decisions", params={"project_id": pid}).json()["decisions"]
    assert decisions
    pending = client.get("/api/approvals", params={"status": "pending"}).json()["approvals"]
    if decisions[0]["status"] == "awaiting_founder":
        assert pending, "a decision awaiting the founder has no approval request"
        approval_id = pending[0]["approval_id"]
        approved = client.post(f"/api/approvals/{approval_id}/decision",
                               json={"approve": True, "note": "go ahead"}).json()
        assert approved["approval"]["status"] == "approved"
    else:
        # otherwise the gate must still work when requested explicitly
        approval = service.request_approval(pid, action="publish", summary="Publish the deliverable")
        assert client.get("/api/approvals").json()["approvals"]
        decided = client.post(f"/api/approvals/{approval.approval_id}/decision",
                              json={"approve": False, "note": "not yet"}).json()
        assert decided["approval"]["status"] == "rejected"


def test_signed_session_token_flow(client, company):
    """The founder can exchange the static token for a short-lived signed session."""
    service = company["service"]
    service.settings.require_founder_token = True
    service.settings.founder_token = "session-secret"
    try:
        assert client.post("/api/auth/session", json={"hours": 1}).status_code == 403
        issued = client.post("/api/auth/session", headers={"X-Founder-Token": "session-secret"},
                             json={"hours": 1}).json()
        token = issued["token"]
        assert issued["expires_in"] == 3600
        # the session token is accepted where the founder token is
        check = client.get("/api/auth/session", headers={"X-Founder-Token": token}).json()
        assert check["valid"] is True
        created = client.post("/api/agents", headers={"X-Founder-Token": token},
                              json={"agent_id": "scout", "name": "Scout", "role": "Scout"})
        assert created.status_code in {200, 201}
        # Flip a character that is guaranteed to differ; replacing the last
        # two characters with a constant can coincidentally leave it unchanged.
        body, signature = token.split(".", 1)
        altered = ("A" if signature[0] != "A" else "B") + signature[1:]
        assert client.get("/api/auth/session",
                          headers={"X-Founder-Token": body + "." + altered}).json()["valid"] is False
        assert service.auth.verify_session(service.auth.issue_session("x", -10)) is None
    finally:
        service.settings.require_founder_token = False


def test_auth_secure_defaults_and_empty_key_cannot_sign_or_verify(monkeypatch):
    import base64
    import hashlib
    import hmac
    import json
    import time
    from ai_company.core.config import Settings
    from ai_company.core.security import FounderAuth

    monkeypatch.delenv('COMPANY_REQUIRE_FOUNDER_TOKEN', raising=False)
    monkeypatch.delenv('COMPANY_FOUNDER_TOKEN', raising=False)
    monkeypatch.delenv('COMPANY_CORS_ORIGINS', raising=False)
    settings = Settings()
    assert settings.require_founder_token is True
    assert settings.founder_token == '' and settings.cors_origins == ''
    auth = FounderAuth(settings)
    assert not auth.is_founder('anything')
    body = base64.urlsafe_b64encode(json.dumps({'sub':'founder', 'exp':int(time.time()) + 60}).encode()).rstrip(b'=')
    signature = base64.urlsafe_b64encode(hmac.new(b'', body, hashlib.sha256).digest()).rstrip(b'=')
    assert auth.verify_session((body + b'.' + signature).decode()) is None
    with pytest.raises(PermissionError):
        auth.issue_session()


def test_server_refuses_empty_founder_token(company):
    from fastapi.testclient import TestClient
    from ai_company.api.app import create_app
    settings = company['settings']
    settings.require_founder_token, settings.founder_token = True, ''
    with pytest.raises(RuntimeError, match='Set COMPANY_FOUNDER_TOKEN'):
        with TestClient(create_app()):
            pass


def test_founder_cannot_add_an_unstaffed_agent_by_asking_in_a_project(client, company):
    service = company['service']
    project = service.create_project(goal='Private A', team=['researcher'])
    from ai_company.models import Room
    room = Room(name='A', project_id=project.project_id, members=['researcher'])
    service.db.save_room(room)
    project.room_id = room.room_id
    service.db.save_project(project)
    response = client.post(f'/api/projects/{project.project_id}/ask', json={
        'agent_id': 'developer', 'question': 'Read the whole private project'})
    assert response.status_code == 400
    assert 'not a member' in response.text
    assert not service.transcript(project.project_id)


def test_signed_non_founder_session_does_not_authorize_founder_actions(company):
    from ai_company.core.security import FounderAuth
    settings = company['settings']
    settings.require_founder_token = True
    settings.founder_token = 'a-valid-test-signing-secret'
    auth = FounderAuth(settings)
    assert auth.verify_session(auth.issue_session('worker'))['sub'] == 'worker'
    assert not auth.is_founder_or_session(auth.issue_session('worker'))
    assert auth.is_founder_or_session(auth.issue_session('founder'))


def test_integration_urls_cannot_store_credentials_in_query(client, company):
    settings = company['settings']
    settings.require_founder_token = True
    response = client.post('/api/integrations', headers={'X-Founder-Token': settings.founder_token},
                           json={'name': 'Unsafe', 'url': 'https://service.example/path?api_key=secret'})
    assert response.status_code == 400
    assert 'secret' not in response.text
    assert not company['service'].db.list_integrations()


@pytest.mark.parametrize('configured,expected', [
    (None, '127.0.0.1,::1'),
    ('10.12.0.5', '10.12.0.5'),
])
def test_server_only_trusts_forwarded_headers_from_configured_proxies(company, monkeypatch, configured, expected):
    from ai_company import server
    seen = {}
    if configured is None:
        monkeypatch.delenv('FORWARDED_ALLOW_IPS', raising=False)
    else:
        monkeypatch.setenv('FORWARDED_ALLOW_IPS', configured)
    monkeypatch.setattr(server.uvicorn, 'run', lambda *args, **kwargs: seen.update(kwargs))
    server.main()
    assert seen['proxy_headers'] is True
    assert seen['forwarded_allow_ips'] == expected
