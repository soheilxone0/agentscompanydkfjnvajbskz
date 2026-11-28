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
    text = "key sk-abcdefghijklmnopqrstuvwxyz012345 and token ghp_012345678901234567890123456789012345"
    cleaned = redact(text)
    assert "sk-abcdefghijklmnop" not in cleaned
    assert "ghp_0123456789" not in cleaned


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
        service = company["service"]
        project = service.create_project(goal="Budget test")
        budget = BudgetState(max_rounds=1, max_turns=2, max_seconds=600, max_tokens=50)
        finished = await service.engine.run_project(project, project.goal, budget=budget)
        assert finished.usage["turns"] <= 2
        assert finished.stop_reason
        assert finished.status in {ProjectStatus.COMPLETED, ProjectStatus.AWAITING_APPROVAL,
                                   ProjectStatus.FAILED, ProjectStatus.CANCELLED}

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
    stored = client.get(f"/api/projects/{project['project_id']}").json()["project"]
    assert stored["status"] in {"cancelled", "draft", "completed"}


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
    project = client.post("/api/projects", json={"goal": "Approval gate test"}).json()["project"]
    pid = project["project_id"]
    client.post(f"/api/projects/{pid}/run", params={"background": "false"})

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
        # tampering breaks the signature
        assert client.get("/api/auth/session",
                          headers={"X-Founder-Token": token[:-2] + "aa"}).json()["valid"] is False
        assert service.auth.verify_session(service.auth.issue_session("x", -10)) is None
    finally:
        service.settings.require_founder_token = False
