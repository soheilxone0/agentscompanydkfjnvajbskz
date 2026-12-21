"""Opt-in destructive smoke of the one-document workflow on a real Workspace.

Use ONLY disposable company data and a dedicated test Workspace. This creates a
project, private channel, files, mock-generated roles and reflection records;
it does not delete them. It deliberately rejects real model configurations.
Set COMPANY_SMOKE_DISPOSABLE=yes, COMPANY_UI_URL, COMPANY_FOUNDER_TOKEN,
OPENAGENTS_WORKSPACE_URL, OPENAGENTS_WORKSPACE_ID and OPENAGENTS_WORKSPACE_TOKEN.
The company server must have mock models and Workspace-agent mode enabled, with
enough project turns/time for finalization and reflection. No credentials are
printed or stored by this script. This is not real-model acceptance testing.
"""
from __future__ import annotations

import os
import time

import httpx


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Set {name} for the isolated integration test")
    return value


def main() -> None:
    if os.environ.get("COMPANY_SMOKE_DISPOSABLE") != "yes":
        raise SystemExit("Set COMPANY_SMOKE_DISPOSABLE=yes only for disposable test data")
    company = required("COMPANY_UI_URL").rstrip("/")
    company_headers = {"X-Founder-Token": required("COMPANY_FOUNDER_TOKEN")}
    workspace = required("OPENAGENTS_WORKSPACE_URL").rstrip("/")
    workspace_id = required("OPENAGENTS_WORKSPACE_ID")
    workspace_headers = {"X-Workspace-Token": required("OPENAGENTS_WORKSPACE_TOKEN")}
    text = "Design a small accessible research service. Identify assumptions and do not publish externally."
    project_id = None
    success = False
    with httpx.Client(timeout=15, trust_env=False) as client:
        def get(url, **kwargs):
            response = client.get(url, **kwargs)
            response.raise_for_status()
            return response

        try:
            config = get(company + "/api/config").json()
            if not config.get("simulated") or not config.get("openagents", {}).get("workspace_agents_enabled"):
                raise AssertionError("This smoke requires a mock company with Workspace-agent mode enabled")
            roster = get(company + "/api/agents?include_retired=true", headers=company_headers).json()["agents"]
            if any(a["model"]["provider"] not in {"inherit", "mock", "offline", "deterministic"} for a in roster):
                raise AssertionError("Agent-specific real models are not permitted in this smoke")
            response = client.post(company + "/api/ceo/document", headers=company_headers,
                                   files={"file": ("founder-live.txt", text.encode(), "text/plain")})
            response.raise_for_status()
            body = response.json()
            project_id = body["project"]["project_id"]
            if body["execution_mode"] != "workspace_agents_preview" or body["run"]["status"] != "running":
                raise AssertionError("Document did not start an experimental Workspace run")
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                report = get(f"{company}/api/projects/{project_id}/report", headers=company_headers).json()
                project = report["project"]
                running = get(company + "/api/dashboard", headers=company_headers).json().get("running", [])
                if project_id not in running and project["status"] not in {"draft", "planning", "running"}:
                    break
                time.sleep(1)
            else:
                raise AssertionError("Project did not finish before the smoke deadline")

            metadata = project["metadata"]
            runtime, staffing = metadata["workspace_runtime"], metadata["ceo_staffing"]
            reflection = metadata["reflection"]
            assert runtime["acceptance_verified"] is False
            assert staffing["simulated"] and len(staffing["created"]) + len(staffing["reused"]) == 1
            assert (staffing["created"] + staffing["reused"])[0] in project["team"]
            assert "ceo" in reflection["attempted"]
            assert report["evolution"] and all(record["simulated"] for record in report["evolution"])
            assert any(record["agent_id"] == "ceo" for record in report["evolution"])
            assert any(a["key"] == "founder_document" and a["content"] == text for a in report["artifacts"])

            channel = runtime["channel"]
            channels = get(workspace + "/v1/discover", params={"network": workspace_id},
                           headers=workspace_headers).json()["data"]["channels"]
            actual = next(c for c in channels if c["address"] == "channel/" + channel)
            assert actual["visibility"] == "private" and actual["human_count"] == 1
            files = get(workspace + "/v1/files", params={"network": workspace_id, "channel_name": channel},
                        headers=workspace_headers).json()["data"]["files"]
            artifact_id = body["project"]["metadata"]["ceo_intake"]["artifact_id"]
            found = next(item for item in files if artifact_id in item["filename"])
            assert found["effective_visibility"] == "private"
            content = get(workspace + "/v1/files/" + found["id"], params={"network": workspace_id},
                          headers=workspace_headers).content.decode()
            assert content == text
            events = get(workspace + "/v1/events", params={"network": workspace_id, "channel": channel, "limit": 200},
                         headers=workspace_headers).json()["data"]["events"]
            phases = [(event.get("metadata", {}).get("company_runtime") or {}).get("phase") for event in events]
            assert phases.count("reflection") >= 2  # coordinator request and worker response
            messages = get(f"{company}/api/projects/{project_id}/messages?limit=1000", headers=company_headers).json()["messages"]
            by_id = {message["message_id"]: message for message in messages}
            for record in report["evolution"]:
                for message_id in record["evidence_message_ids"]:
                    assert by_id[message_id]["sender_id"] == record["agent_id"]
                    assert by_id[message_id]["metadata"]["source"] == "workspace_agents_preview"
            success = True
            print(f"PASS: {project_id}; {len(report['reflection_attempts'])} reflection attempts, "
                  f"{phases.count('reflection')} Workspace events, private document retrieved. "
                  "Mock models: this is not real-model acceptance.")
        finally:
            if project_id and not success:
                # Best effort to stop an in-flight test, not a guarantee that
                # remote requests or files have been removed.
                try:
                    dashboard = client.get(company + "/api/dashboard", headers=company_headers)
                    if dashboard.is_success and project_id in dashboard.json().get("running", []):
                        client.post(f"{company}/api/projects/{project_id}/cancel", headers=company_headers)
                except (httpx.HTTPError, ValueError):
                    pass


if __name__ == "__main__":
    main()
