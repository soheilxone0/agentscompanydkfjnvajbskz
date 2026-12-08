"""Founder-only aggregate reporting includes all records and honest unknowns."""
from __future__ import annotations

from ai_company.models import UsageRecord


def test_usage_overview_aggregates_all_calls_unknowns_projects_and_unassigned(client, company):
    settings, service = company["settings"], company["service"]
    settings.require_founder_token, settings.founder_token = True, "usage-owner-test"
    headers = {"X-Founder-Token": "usage-owner-test"}
    project = service.create_project(goal="Account for more than one page")
    other = service.create_project(goal="Another separate project")
    for i in range(205):
        service.db.save_usage(UsageRecord(project_id=project.project_id,
            agent_id="researcher" if i % 2 == 0 else None,
            provider="mock" if i % 4 == 0 else "openai-compatible", model="test", kind="turn",
            tokens_in=10, tokens_out=3, cost_usd=None if i % 5 == 0 else 0.01,
            estimated=i % 3 == 0, status="cancelled" if i % 17 == 0 else "completed"))
    service.db.save_usage(UsageRecord(project_id=other.project_id, agent_id="developer", provider="test",
                                     model="another", tokens_in=100, tokens_out=20, cost_usd=None,
                                     estimated=True, status="error"))
    for net_id, category, aid, pid, sent, received, complete in (
        ("net-a", "model", "researcher", project.project_id, 1_000_000, 500_000, 1),
        ("net-b", "integrations", None, project.project_id, 10, 20, 0),
        ("net-c", "model", "developer", other.project_id, 7, 9, 1),
        ("net-d", "model", "deleted_agent", None, 2, 3, 1),
    ):
        service.db.execute("INSERT INTO network_transfers VALUES (?,?,?,?,?,?,?,?,?)",
                           (net_id, category, aid, pid, "test", sent, received, complete, 100))
    assert client.get("/api/usage/overview").status_code == 403
    result = client.get("/api/usage/overview", headers=headers)
    assert result.status_code == 200
    data = result.json()
    assert data["tokens"]["calls"] == 206
    assert (data["tokens"]["tokens_in"], data["tokens"]["tokens_out"]) == (2150, 635)
    assert data["tokens"]["estimated_calls"] == sum(i % 3 == 0 for i in range(205)) + 1
    assert data["tokens"]["incomplete_calls"] == sum(i % 17 == 0 for i in range(205)) + 1
    assert data["tokens"]["unknown_cost_calls"] == sum(i % 5 == 0 for i in range(205)) + 1
    assert data["agents"]["researcher"]["calls"] == 103
    assert data["agents"]["developer"]["calls"] == 1
    assert sum(a["calls"] for a in data["agents"].values()) < data["tokens"]["calls"]
    assert data["network"]["sent_bytes"] == 1_000_019
    assert data["network"]["received_bytes"] == 500_032
    assert data["network"]["transfers"] == 4 and data["network"]["partial_transfers"] == 1
    assert data["network"]["by_agent"]["deleted_agent"]["transfers"] == 1
    assert "embeddings" in data["note"] and "not an ISP" in data["note"]
    report = client.get(f"/api/projects/{project.project_id}/report", headers=headers).json()
    assert report["usage"]["calls"] == 205 and len(report["usage"]["records"]) == 200
    assert report["usage"]["records_truncated"] is True
    assert report["agent_usage"]["researcher"]["calls"] == 103
    assert "developer" not in report["agent_usage"]
    assert report["network"]["transfers"] == 2 and report["network"]["received_bytes"] == 500_020


def test_legacy_usage_is_marked_incomplete_and_estimated(client, company):
    service = company["service"]
    # Before these fields existed, zero token/cost values cannot prove an
    # uncancelled call or trustworthy provider-supplied usage.
    service.db.execute("INSERT INTO usage(usage_id,agent_id,project_id,data,created_at) VALUES(?,?,?,?,?)",
        ("legacy", "researcher", None, '{"tokens_in":4,"tokens_out":2,"cost_usd":null,"provider":""}', 1))
    data = client.get("/api/usage/overview").json()
    assert data["tokens"]["calls"] == 1 and data["tokens"]["incomplete_calls"] == 1
    assert data["tokens"]["estimated_calls"] == 1 and data["tokens"]["unknown_provider_calls"] == 1
    assert data["tokens"]["unknown_cost_calls"] == 1
