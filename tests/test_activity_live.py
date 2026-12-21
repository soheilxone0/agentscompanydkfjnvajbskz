from __future__ import annotations

import asyncio

import pytest


def test_activity_api_lists_persisted_project_statuses_and_observed_calls(client, company):
    from ai_company.core.activity import get_activity_tracker
    from ai_company.models import ProjectStatus

    service = company["service"]
    expected = {}
    for status in ProjectStatus:
        project = service.create_project(goal=f"Activity status fixture for {status.value}.",
                                        name=f"Status {status.value}")
        project.status = status
        service.db.save_project(project)
        expected[project.project_id] = status.value

    ticket = get_activity_tracker().begin(agent_id="ceo", project_id=None, kind="company_proposal")
    try:
        response = client.get("/api/activity")
        assert response.status_code == 200
        body = response.json()
        visible = {project["project_id"]: project["status"] for project in body["projects"]}
        assert all(visible.get(project_id) == status for project_id, status in expected.items())
        assert any(call["agent_id"] == "ceo" and call["kind"] == "company_proposal"
                   for call in body["active"])
        assert isinstance(body["sampled_at"], int)
    finally:
        get_activity_tracker().end(ticket)



@pytest.mark.asyncio
async def test_call_llm_tracker_tracks_a_real_inflight_adapter_call():
    from ai_company.core.activity import get_activity_tracker
    from ai_company.core.llm import LLMResponse, call_llm

    entered, release = asyncio.Event(), asyncio.Event()

    class Meter:
        resource_controller = None
        def save_usage(self, _record):
            pass

    class SlowModel:
        db = Meter()
        provider = "mock"
        model = "activity-test"
        async def chat(self, *_args, **_kwargs):
            entered.set()
            await release.wait()
            return LLMResponse(text="ok", provider="mock", model="activity-test")

    task = asyncio.create_task(call_llm(SlowModel(), [{"role":"user","content":"test"}],
                                        agent_id="ceo", project_id="project-test", kind="turn", retries=0))
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        active = get_activity_tracker().snapshot("project-test")
        assert len(active) == 1 and active[0]["kind"] == "turn" and active[0]["agent_id"] == "ceo"
    finally:
        release.set()
    result = await asyncio.wait_for(task, timeout=2)
    assert result.text == "ok"
    assert get_activity_tracker().snapshot("project-test") == []


@pytest.mark.asyncio
async def test_tool_operation_activity_is_visible_only_while_the_operation_runs():
    from ai_company.core.activity import get_activity_tracker, track_operation

    async with track_operation("research_page_read", agent_id="researcher",
                               project_id="project-tool", timeout_seconds=45):
        active = get_activity_tracker().snapshot("project-tool")
        assert len(active) == 1
        assert active[0]["activity_type"] == "tool"
        assert active[0]["kind"] == "research_page_read"
        assert active[0]["timeout_seconds"] == 45
    assert get_activity_tracker().snapshot("project-tool") == []


def test_activity_api_requires_founder_auth_when_enabled(client, company):
    company["settings"].require_founder_token = True
    assert client.get("/api/activity").status_code == 403
    assert client.get("/api/activity", headers={"X-Founder-Token": "test-founder"}).status_code == 200
