"""Opt-in destructive founder-message transport smoke on a real Workspace.

Use only an isolated *mock-model* company and a dedicated disposable Workspace.
This creates a project, a private channel, messages and files; it does not
remove them. It does not test real-model reasoning or acceptance.

Set COMPANY_SMOKE_DISPOSABLE=yes, COMPANY_UI_URL, COMPANY_FOUNDER_TOKEN,
OPENAGENTS_WORKSPACE_URL, OPENAGENTS_WORKSPACE_ID and OPENAGENTS_WORKSPACE_TOKEN.
The company must use mock models and Workspace-agent mode, with enough turns
and time (for example 80 turns and 120 seconds). No credentials are printed.
"""
from __future__ import annotations

import os
import time

import httpx


MEMBERS = ["researcher", "developer", "copywriter", "financial_analyst", "qa_reviewer"]


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Set {name} for this isolated smoke test")
    return value


def main() -> None:
    if os.environ.get("COMPANY_SMOKE_DISPOSABLE") != "yes":
        raise SystemExit("Set COMPANY_SMOKE_DISPOSABLE=yes only for disposable test data")
    company = required("COMPANY_UI_URL").rstrip("/")
    company_headers = {"X-Founder-Token": required("COMPANY_FOUNDER_TOKEN")}
    workspace = required("OPENAGENTS_WORKSPACE_URL").rstrip("/")
    workspace_id = required("OPENAGENTS_WORKSPACE_ID")
    workspace_headers = {"X-Workspace-Token": required("OPENAGENTS_WORKSPACE_TOKEN")}
    project_id, success = None, False
    with httpx.Client(timeout=15, trust_env=False) as client:
        def get(url, **kwargs):
            response = client.get(url, **kwargs)
            response.raise_for_status()
            return response

        try:
            config = get(company + "/api/config").json()
            if not config.get("simulated") or not config.get("openagents", {}).get("workspace_agents_enabled"):
                raise AssertionError("This smoke requires a mock company with Workspace-agent mode enabled")
            if config.get("budgets", {}).get("max_turns", 0) < 20:
                raise AssertionError("The test needs at least 20 configured turns; 80 is recommended")
            roster = get(company + "/api/agents?include_retired=true", headers=company_headers).json()["agents"]
            if any(a["model"]["provider"] not in {"inherit", "mock", "offline", "deterministic"} for a in roster):
                raise AssertionError("Agent-specific real models are not permitted in this smoke")
            if not all(any(a["agent_id"] == member and a["status"] == "active" for a in roster) for member in MEMBERS):
                raise AssertionError("The five standard test specialists must be active")
            response = client.post(company + "/api/projects", headers=company_headers, json={
                "goal": "Evaluate a small accessibility research proposal using evidence.",
                "team": MEMBERS, "execution_mode": "workspace_agents_preview", "workflow_mode": "flat", "run": True,
            })
            response.raise_for_status()
            project_id = response.json()["project"]["project_id"]
            sent = None
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                project = get(f"{company}/api/projects/{project_id}/report", headers=company_headers).json()["project"]
                room_id = project.get("room_id")
                if project["status"] in {"failed", "completed", "cancelled"}:
                    raise AssertionError("Run finished before the founder message was accepted")
                if room_id:
                    result = client.post(f"{company}/api/projects/{project_id}/rooms/{room_id}/messages",
                        headers=company_headers,
                        json={"text": "Please each share one concise evidence concern.", "mentions": MEMBERS})
                    if result.status_code == 200:
                        sent = result.json()["message"]
                        break
                    if result.status_code != 409:
                        result.raise_for_status()
                time.sleep(0.1)
            if not sent:
                raise AssertionError("Founder message was not accepted during the discussion")
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                report = get(f"{company}/api/projects/{project_id}/report", headers=company_headers).json()
                project = report["project"]
                if project["status"] not in {"planning", "running", "draft"}:
                    break
                time.sleep(0.3)
            else:
                raise AssertionError("Workspace run did not finish before the test deadline")
            messages = get(f"{company}/api/projects/{project_id}/rooms/{room_id}/messages?limit=1000",
                           headers=company_headers).json()["messages"]
            replies = [m for m in messages if m.get("reply_to") == sent["message_id"] and m["sender_kind"] == "agent"]
            assert len(replies) == len(MEMBERS) and {m["sender_id"] for m in replies} == set(MEMBERS)
            assert all(m["metadata"].get("source") == "workspace_agents_preview" and m["metadata"].get("simulated")
                       for m in replies)
            events = get(workspace + "/v1/events", params={"network": workspace_id,
                "channel": project["metadata"]["workspace_runtime"]["channel"], "limit": 200},
                headers=workspace_headers).json()["data"]["events"]
            parent = next(e for e in events if e["id"] == sent["metadata"]["workspace_event_id"])
            assert parent["metadata"]["company_runtime"]["founder"] is True
            targets = set(parent["metadata"]["target_agents"])
            assert len(targets) == len(MEMBERS)
            remote_replies = [e for e in events if e.get("metadata", {}).get("in_reply_to") == parent["id"]
                              and e.get("metadata", {}).get("reply_to", {}).get("message_id") == parent["id"]
                              and e["source"].startswith("openagents:")]
            assert {e["source"].removeprefix("openagents:") for e in remote_replies} >= targets
            success = True
            print(f"PASS: {project_id}; five founder recipients and canonical replies on the actual Workspace; "
                  f"project status {project['status']}. Simulated models; this is not real-model acceptance.")
        finally:
            if project_id and not success:
                try:
                    dashboard = client.get(company + "/api/dashboard", headers=company_headers)
                    if dashboard.is_success and project_id in dashboard.json().get("running", []):
                        client.post(f"{company}/api/projects/{project_id}/cancel", headers=company_headers)
                except (httpx.HTTPError, ValueError):
                    pass


if __name__ == "__main__":
    main()
