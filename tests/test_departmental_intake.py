"""Departmental document staffing and unbounded local team selection."""
from __future__ import annotations

import time


def test_document_intake_creates_audited_manager_roles_and_department_rooms(client, company):
    company["settings"].max_turns = 80
    company["settings"].max_rounds = 3
    company["settings"].evolution_enabled = False
    response = client.post("/api/ceo/document", data={"execution_mode": "local", "workflow_mode": "departmental"},
        files={"file": ("school.txt", "برای مدرسه یک پروپوزال مدیریت و تولید محتوا تهیه کن.".encode(), "text/plain")})
    assert response.status_code == 200, response.text
    pid = response.json()["project"]["project_id"]
    for _ in range(400):
        project = client.get(f"/api/projects/{pid}").json()["project"]
        if project["status"] not in {"draft", "planning", "running"} and not company["service"].is_running(pid):
            break
        time.sleep(0.025)
    else:
        raise AssertionError("The mock departmental run did not finish")
    stages = project["metadata"]["departmental"]["stages"]
    assert stages[0]["kind"] == "strategy" and stages[1]["kind"] == "research" and stages[-1]["kind"] == "content"
    assert project["status"] == "completed", project["stop_reason"]
    assert all(s["status"] == "approved" for s in stages)
    research = stages[1]
    content = stages[-1]
    assert research["manager"] != "researcher" and content["manager"] != "copywriter"
    # A unit no longer has a manager invented for it just because its department
    # lacks one. Every unit is given a chair, a producer and a reviewer by
    # org/units.py, and the chair is the executive when the unit has no lead of
    # its own. Creating "Research Manager" and "Content Manager" for every brief
    # regardless of subject was the behaviour this replaces.
    for stage in stages:
        squad = stage["squad"]
        assert len({squad["manager"], squad["producer"], squad["reviewer"]}) == 3, squad
        assert stage["manager"] == squad["manager"]
    assert research["manager_assignment"] in {"ceo_fallback", "profile_manager"}
    assert content["manager_assignment"] in {"ceo_fallback", "profile_manager"}
    assert project["metadata"]["ceo_staffing"]["simulated"] is True
    assert len(client.get(f"/api/projects/{pid}/rooms").json()["rooms"]) == len(stages) + 1


def test_workspace_team_has_no_local_sixteen_person_limit(company):
    service = company["service"]
    for index in range(20):
        service.directory.create(agent_id=f"ws_{index}", name=f"Agent {index}", role=f"Specialist {index}")
    project = service.create_project(goal="Large team", team=[f"ws_{i}" for i in range(20)],
                                     execution_mode="workspace_agents_preview")
    assert len(project.team) == 20
    # This does not claim that an external Workspace, budget or provider can
    # necessarily sustain twenty simultaneously running workers.


def test_founder_can_apply_more_than_thirty_selected_roles(client):
    roles = [{"name": f"Specialist {i}", "role": f"Specialty {i}", "department": "Research"} for i in range(35)]
    response = client.post("/api/company/apply-proposal", json={"name": "Large team", "mission": "Research company", "roles": roles})
    assert response.status_code == 200, response.text
    assert len(response.json()["agents"]) == 35


def test_company_proposal_keeps_large_role_list_and_rejects_invalid_or_truncated(client, company, monkeypatch):
    import json
    import ai_company.api.controls as controls
    from ai_company.core.llm import LLMResponse
    roles = [{"name": f"Staff {i}", "role": f"Specialist {i}", "department": "Research"} for i in range(35)]
    outcome = {"roles": roles}
    finish_reason = "stop"
    calls = []
    async def model(llm, messages, **kwargs):
        calls.append(kwargs)
        return LLMResponse(text=json.dumps(outcome), provider="mock", model="scripted",
                           raw={"choices": [{"finish_reason": finish_reason}]})
    monkeypatch.setattr(controls, "call_llm", model)
    company["settings"].llm_max_tokens = 20000
    response = client.post("/api/company/propose", json={"description": "A large research organization"})
    assert response.status_code == 200 and len(response.json()["proposal"]["roles"]) == 35
    assert calls[0]["max_tokens"] == 20000
    finish_reason = "length"
    assert client.post("/api/company/propose", json={"description": "A large research organization"}).status_code == 502
    finish_reason = "stop"
    outcome = {"roles": [roles[0], {"role": ""}, roles[2]]}
    error = client.post("/api/company/propose", json={"description": "A large research organization"})
    assert error.status_code == 502 and "invalid role" in error.json()["detail"]
