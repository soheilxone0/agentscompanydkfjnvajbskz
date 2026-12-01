"""Separate reversible project pause from atomic terminal cancellation."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import asyncio
import threading

import pytest

from ai_company.models import ProjectStatus, now_ts


@pytest.mark.parametrize("status", [ProjectStatus.COMPLETED, ProjectStatus.FAILED])
def test_active_only_does_not_cancel_a_project_that_already_finished(client, company, status):
    project = company["service"].create_project(goal="Finish before the stop request arrives")
    project.status = status
    company["service"].db.save_project(project)
    response = client.post(f"/api/projects/{project.project_id}/cancel?active_only=true")
    assert response.status_code == 409
    assert company["service"].get_project(project.project_id).status == status
    assert client.post(f"/api/projects/{project.project_id}/cancel").json()["project"]["status"] == "cancelled"


@pytest.mark.parametrize("status", [ProjectStatus.DRAFT, ProjectStatus.PLANNING, ProjectStatus.RUNNING,
                                    ProjectStatus.PAUSED, ProjectStatus.REVIEW, ProjectStatus.AWAITING_APPROVAL])
def test_active_only_cancels_all_offered_statuses_and_is_idempotent(client, company, status):
    project = company["service"].create_project(goal="Stop an active or queued project")
    project.status = status
    company["service"].db.save_project(project)
    path = f"/api/projects/{project.project_id}/cancel?active_only=true"
    assert client.post(path).json()["project"]["status"] == "cancelled"
    assert client.post(path).json()["project"]["status"] == "cancelled"
    assert client.post(f"/api/projects/{project.project_id}/run").status_code == 409
    assert client.post(f"/api/projects/{project.project_id}/messages", json={"text": "continue"}).status_code == 409


def test_stop_is_authenticated_and_missing_project_is_not_a_conflict(client, company):
    settings = company["settings"]
    settings.require_founder_token, settings.founder_token = True, "test-owner"
    project = company["service"].create_project(goal="Authentication on stop")
    path = f"/api/projects/{project.project_id}/cancel?active_only=true"
    assert client.post(path).status_code == 403
    assert company["service"].get_project(project.project_id).status == ProjectStatus.DRAFT
    assert client.post("/api/projects/missing/cancel?active_only=true",
                       headers={"X-Founder-Token": "test-owner"}).status_code == 404


def test_committed_stop_is_successful_even_if_event_notification_fails(client, company, monkeypatch):
    from ai_company.core.bus import get_bus
    project = company["service"].create_project(goal="Stop even if live event cannot be delivered")
    async def failure(*_a, **_kw):
        raise RuntimeError("private event bus details")
    monkeypatch.setattr(get_bus(), "publish", failure)
    response = client.post(f"/api/projects/{project.project_id}/cancel?active_only=true")
    assert response.status_code == 200 and "private event bus details" not in response.text
    assert company["service"].get_project(project.project_id).status == ProjectStatus.CANCELLED


def test_pause_and_resume_are_reversible_and_preserve_run_budget(client, company, monkeypatch):
    from ai_company.core.collaboration import BudgetState

    service = company["service"]
    project = service.create_project(goal="Pause and resume without cancelling")
    project.status = ProjectStatus.RUNNING
    service.db.save_project(project)
    monkeypatch.setattr(service, "is_running", lambda _pid: True)
    budget = BudgetState(max_seconds=60)
    service._budgets[project.project_id] = budget

    paused = client.post(f"/api/projects/{project.project_id}/pause")
    assert paused.status_code == 200 and paused.json()["project"]["status"] == "paused"
    assert budget.paused_at is not None
    # A stale worker checkpoint cannot erase the pause.
    stale = project.model_copy(deep=True)
    stale.updated_at = now_ts() + 1
    assert service.db.save_project(stale)
    assert service.get_project(project.project_id).status == ProjectStatus.PAUSED
    assert service.get_project(project.project_id).metadata["pause_resume_status"] == "running"

    resumed = client.post(f"/api/projects/{project.project_id}/resume")
    assert resumed.status_code == 200 and resumed.json()["project"]["status"] == "running"
    assert budget.paused_at is None and budget.elapsed() < 10
    service._budgets.pop(project.project_id, None)


@pytest.mark.asyncio
async def test_project_model_calls_wait_at_pause_boundary_until_resumed(company, monkeypatch):
    from ai_company.core.llm import LLMResponse, OpenAICompatibleLLM, call_llm

    service = company["service"]
    project = service.create_project(goal="Hold model calls until resumed")
    project.status = ProjectStatus.RUNNING
    service.db.save_project(project)
    service.db.pause_project(project.project_id, now_ts())
    llm = OpenAICompatibleLLM("local/test", "http://model.invalid/v1", db=service.db)
    sent = []

    async def chat(messages, **kwargs):
        sent.append(messages)
        return LLMResponse(text="answer", provider="test", model="test", tokens_in=1, tokens_out=1)

    monkeypatch.setattr(llm, "chat", chat)
    pending = asyncio.create_task(call_llm(llm, [{"role": "user", "content": "hello"}],
                                           project_id=project.project_id, retries=0))
    await asyncio.sleep(0.05)
    assert sent == [] and not pending.done()
    service.db.resume_project(project.project_id, now_ts())
    result = await asyncio.wait_for(pending, timeout=2)
    assert result.text == "answer" and len(sent) == 1


@pytest.mark.asyncio
async def test_paused_budget_deadline_freezes_until_resume():
    from ai_company.core.collaboration import BudgetState

    budget = BudgetState(max_seconds=10)
    budget.pause()
    pending = asyncio.create_task(budget.wait_for(asyncio.sleep(0.2), timeout=0.05))
    await asyncio.sleep(0.1)
    assert not pending.done()
    budget.resume()
    with pytest.raises(asyncio.TimeoutError):
        await pending


def test_pause_requires_an_active_run_and_cancel_remains_terminal(client, company, monkeypatch):
    service = company["service"]
    project = service.create_project(goal="Pause is not cancel")
    project.status = ProjectStatus.RUNNING
    service.db.save_project(project)
    assert client.post(f"/api/projects/{project.project_id}/pause").status_code == 409
    monkeypatch.setattr(service, "is_running", lambda _pid: True)
    assert client.post(f"/api/projects/{project.project_id}/pause").json()["project"]["status"] == "paused"
    assert client.post(f"/api/projects/{project.project_id}/cancel?active_only=true").json()["project"]["status"] == "cancelled"
    assert client.post(f"/api/projects/{project.project_id}/resume").status_code == 409


def test_completion_race_and_active_only_cancel_are_decided_atomically(company):
    from ai_company.core.db import Database
    service = company["service"]
    for _ in range(8):
        project = service.create_project(goal="Race completion and an old stop button")
        project.status = ProjectStatus.PLANNING
        service.db.save_project(project)
        completed = project.model_copy(deep=True)
        completed.status = ProjectStatus.COMPLETED
        barrier = threading.Barrier(2)
        def finish():
            db = Database(company["settings"])
            try:
                barrier.wait(timeout=5)
                return db.save_project(completed)
            finally:
                db.close()
        def cancel():
            db = Database(company["settings"])
            try:
                barrier.wait(timeout=5)
                try:
                    return db.cancel_project(project.project_id, now_ts(), active_only=True)["status"]
                except ValueError:
                    return "conflict"
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1, f2 = pool.submit(finish), pool.submit(cancel)
            saved, stopped = f1.result(timeout=10), f2.result(timeout=10)
        final = service.get_project(project.project_id).status
        assert (stopped == "cancelled" and final == ProjectStatus.CANCELLED) or (
            stopped == "conflict" and saved and final == ProjectStatus.COMPLETED)
