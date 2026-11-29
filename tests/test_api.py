"""API contract tests (FastAPI TestClient)."""

import pytest
from fastapi.testclient import TestClient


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
    assert "RAVINQA" in page.text and "OpenAgents" not in page.text
    guide = client.get("/static/guide.html")
    assert guide.status_code == 200
    assert "GB10" in guide.text and "OpenAgents" not in guide.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200


def test_openagents_bundle_is_runnable_config(client):
    bundle = client.get("/api/openagents/bundle").json()
    import yaml

    network = yaml.safe_load(bundle["network_yaml"])["network"]
    assert bundle["agent_files"], "no agent definitions generated"
    http_port = next(t["config"]["port"] for t in network["transports"] if t["type"] == "http")
    assert network["recommended_transport"] == "grpc"
    for definition in bundle["agent_files"].values():
        worker = yaml.safe_load(definition)
        # The SDK first discovers the network over HTTP, then connects over gRPC.
        assert worker["connection"]["port"] == http_port
        assert any(mod["name"] == "company_bridge" for mod in worker["mods"])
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


def test_founder_mention_wakes_the_agent(client, company):
    """Autonomous participation: an @mention triggers a real turn from that agent."""
    project = client.post("/api/projects", json={"goal": "Test founder mentions", "run": False}).json()["project"]
    run = client.post(f"/api/projects/{project['project_id']}/run", params={"background": "false"})
    assert run.status_code == 200
    before = len(client.get(f"/api/projects/{project['project_id']}/messages?limit=500").json()["messages"])

    response = client.post(
        f"/api/projects/{project['project_id']}/messages",
        json={"text": "@financial_analyst what is our break-even in units?",
              "mentions": ["financial_analyst"]},
    )
    assert response.status_code == 200
    messages = client.get(f"/api/projects/{project['project_id']}/messages?limit=500").json()["messages"]
    assert len(messages) > before
    assert messages[-1]["sender_id"] == "financial_analyst"
    assert messages[-1]["sender_kind"] == "agent"
    assert messages[-1]["reply_to"] == response.json()["message"]["message_id"]
    assert company["directory"].get("financial_analyst").metrics.turns > 0


def test_knowledge_import_and_search(client, company):
    """External knowledge stores (WeKnora-style export) can be imported and retrieved."""
    payload = {"knowledge_bases": [{"name": "growth", "documents": [
        {"title": "Referral loop",
         "content": "A referral loop pays out only after the second purchase. Keep k-factor above 0.4 "
                    "before spending on paid channels."}]}]}
    result = client.post("/api/knowledge/import", json=payload).json()
    assert result["imported"] == 1
    hits = client.get("/api/knowledge/search", params={"q": "referral k-factor", "top_k": 3}).json()["hits"]
    assert hits and hits[0]["title"] == "Referral loop"
    assert hits[0]["scope"] == "growth"

    scoped = client.get("/api/knowledge/search",
                        params={"q": "referral", "agent_id": "financial_analyst"}).json()["hits"]
    assert all(hit["scope"] in {"shared", "finance"} for hit in scoped)


def test_agent_model_can_be_swapped_per_agent(client, company):
    """Each agent keeps its own model/temperature/system prompt (brief section 6)."""
    response = client.patch("/api/agents/developer/settings", json={
        "provider": "openai-compatible", "model": "qwen2.5-coder:14b",
        "base_url": "http://localhost:11434/v1", "temperature": 0.2, "max_tokens": 700,
    })
    assert response.status_code == 200
    agent = response.json()["agent"]
    assert agent["model"]["model"] == "qwen2.5-coder:14b"
    assert agent["model"]["temperature"] == 0.2
    assert agent["model"]["max_tokens"] == 700

    # the CEO can stay on a different (stronger) model
    client.patch("/api/agents/ceo/settings", json={"provider": "openai", "model": "gpt-4o-mini"})
    assert client.get("/api/agents/ceo").json()["agent"]["model"]["model"] == "gpt-4o-mini"
    # and the seed instruction is untouched unless explicitly changed
    original = company["directory"].get("developer").instruction
    assert "Operating rules" in original

    bad = client.patch("/api/agents/developer/settings", json={})
    assert bad.status_code == 400
