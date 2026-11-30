"""Atomic active-state cancellation used by the project and room UI."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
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
                                    ProjectStatus.REVIEW, ProjectStatus.AWAITING_APPROVAL])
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
