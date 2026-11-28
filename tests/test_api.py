"""API contract tests (FastAPI TestClient)."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(company):
    from ai_company.api.app import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


def test_health_and_config(client):
    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["agents"] >= 13
    config = client.get("/api/config").json()
    assert config["provider"] == "mock"
    assert config["budgets"]["max_turns"] > 0


def test_dashboard_and_organization(client):
    dash = client.get("/api/dashboard").json()
    assert "counts" in dash and dash["counts"]["agents"] >= 13
    org = client.get("/api/organization").json()
    assert org["founder"]["name"]
    assert "Engineering" in org["departments"]


def test_agent_crud(client):
    created = client.post("/api/agents", json={
        "agent_id": "content_lead", "name": "Roya", "role": "Content Lead",
        "department": "Marketing", "capabilities": ["content strategy"],
    }).json()["agent"]
    assert created["agent_id"] == "content_lead"
    patched = client.patch("/api/agents/content_lead", json={"mission": "Own the content engine."}).json()
    assert patched["agent"]["mission"] == "Own the content engine."
    assert client.get("/api/agents/content_lead").json()["agent"]["name"] == "Roya"
    assert client.post("/api/agents/content_lead/pause").json()["agent"]["status"] == "paused"
    assert client.post("/api/agents/content_lead/resume").json()["agent"]["status"] == "active"
    assert client.delete("/api/agents/content_lead").json()["agent"]["status"] == "retired"


def test_project_lifecycle_end_to_end(client):
    resp = client.post("/api/projects", json={"goal": "Design a new online business", "run": False})
    project = resp.json()["project"]
    project_id = project["project_id"]

    run = client.post(f"/api/projects/{project_id}/run?background=false")
    assert run.status_code == 200
    finished = run.json()["project"]
    assert finished["status"] in {"completed", "awaiting_approval"}

    messages = client.get(f"/api/projects/{project_id}/messages").json()["messages"]
    assert len(messages) > 10
    report = client.get(f"/api/projects/{project_id}/report").json()
    assert report["artifacts"], "no deliverable in the report"
    assert report["decisions"], "no decisions recorded"
    assert any(d["conflict"] for d in report["decisions"])


def test_knowledge_endpoints(client):
    uploaded = client.post("/api/knowledge/text", json={
        "title": "Launch checklist", "text": "Checklist: legal review before publish, numeric metric.",
        "scope": "shared",
    }).json()["document"]
    assert uploaded["chunks"] >= 1
    docs = client.get("/api/knowledge").json()
    assert any(d["doc_id"] == uploaded["doc_id"] for d in docs["documents"])
    hits = client.get("/api/knowledge/search", params={"q": "legal review publish"}).json()["hits"]
    assert hits
    assert client.delete(f"/api/knowledge/{uploaded['doc_id']}").json()["deleted"] == uploaded["doc_id"]


def test_events_and_stream_endpoint_registered(client):
    events = client.get("/api/events").json()["events"]
    assert isinstance(events, list)
    paths = {route.path for route in client.app.routes}
    assert "/api/stream" in paths


def test_ui_is_served(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "AI Company" in page.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200


def test_openagents_bundle_is_runnable_config(client):
    bundle = client.get("/api/openagents/bundle").json()
    assert "network:" in bundle["network_yaml"]
    assert bundle["agent_files"], "no agent definitions generated"
    mod = bundle["mod_files"]
    assert "mod.py" in mod and "adapter.py" in mod
    assert "class NetworkMod" in mod["mod.py"]


def test_approval_gate(client):
    service_project = client.post("/api/projects", json={"goal": "Publish the launch page", "run": False}).json()
    project_id = service_project["project"]["project_id"]
    from ai_company.runtime.company_service import get_service

    approval = get_service().request_approval(
        project_id, action="publish", summary="Publish the launch page publicly",
        requested_by="marketing_specialist",
    )
    pending = client.get("/api/approvals?status=pending").json()["approvals"]
    assert any(a["approval_id"] == approval.approval_id for a in pending)
    decided = client.post(f"/api/approvals/{approval.approval_id}/decision",
                          json={"approve": True, "note": "ok"}).json()["approval"]
    assert decided["status"] == "approved"
