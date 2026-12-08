#!/usr/bin/env python3
"""Run a *real-model* Workspace pilot through the authenticated company API.

The script submits a founder request without selecting the team and records the
actual transcript and report. It does not generate, alter, or judge agent
messages. A human must check disagreement, peer response, revision, re-review,
and truthfulness; structural counts alone are not acceptance.

Set COMPANY_FOUNDER_TOKEN and configure the running company server and its
experimental OpenAgents Workspace runtime first. See docs/openagents-integration.md.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import httpx

DEFAULT_GOAL = (
    "Design a lean online English-learning business for adult professionals. "
    "Propose a specific customer, offer, pricing, and cost model. Challenge "
    "assumptions with arithmetic, discuss disagreements directly, revise a "
    "criticised draft, and have QA recheck it before the CEO reports. "
    "Treat unverified numbers as hypotheses; do not publish or spend."
)
GOALS = [
    "Identify a specific customer, offer and proposed monthly price",
    "Estimate costs and calculate monthly contribution per customer",
    "Describe a measurable validation experiment and an owner",
]


def provenance_summary(report: dict[str, Any], messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Check necessary recorded conditions; counts never prove complete provenance or quality."""
    project = report.get("project") or {}
    usage = report.get("usage") or {}
    calls, simulated, unknown, incomplete = (usage.get(key) for key in
        ("calls", "simulated_calls", "unknown_provider_calls", "incomplete_calls"))
    numbers_known = all(isinstance(n, int) and not isinstance(n, bool) and n >= 0
                        for n in (calls, simulated, unknown, incomplete))
    turns = (project.get("usage") or {}).get("turns")
    turns_known = isinstance(turns, int) and not isinstance(turns, bool) and turns > 0
    # A necessary consistency check only: retries or extra calls can hide a
    # missing record, and recorded provider labels cannot prove authenticity.
    consistent = bool(numbers_known and turns_known and calls >= turns and simulated <= calls
                      and unknown == 0 and incomplete == 0)
    metadata = project.get("metadata") or {}
    workspace = metadata.get("workspace_runtime") or {}
    plan_flag = workspace.get("simulated_plan")
    simulated_plan = plan_flag if isinstance(plan_flag, bool) else None
    workspace_recorded = bool(metadata.get("execution_mode") == "workspace_agents_preview"
                              and workspace.get("channel") and workspace.get("run_id"))
    team = project.get("team") if isinstance(project.get("team"), list) else []
    proposed = metadata.get("ceo_proposed_team") if isinstance(metadata.get("ceo_proposed_team"), list) else []
    selected = sorted({a for a in proposed if isinstance(a, str) and a != "ceo" and a in team})
    staffing = metadata.get("team_selection_source") == "ceo" and len(selected) >= 5
    agent_messages = [m for m in messages if m.get("sender_kind") == "agent"]
    speakers = sorted({m["sender_id"] for m in agent_messages if m.get("sender_id")})
    participants = {a for a in speakers if a in team and a != "ceo"}
    simulated_messages = 0
    unknown_messages = 0
    for message in agent_messages:
        meta = message.get("metadata") if isinstance(message.get("metadata"), dict) else {}
        provider = meta.get("provider")
        flag = meta.get("simulated")
        if flag is True or (isinstance(provider, str) and provider.strip().lower() in {"mock", "offline", "deterministic"}):
            simulated_messages += 1
        if not isinstance(flag, bool) or not isinstance(provider, str) or not provider.strip() or meta.get("source") != "workspace_agents_preview":
            unknown_messages += 1
    summary = {
        "agent_speakers": speakers,
        "ceo_selected_specialists": selected,
        "ceo_staffing_minimum_met": staffing,
        "five_specialists_spoke": len(participants) >= 5,
        "workspace_runtime_recorded": workspace_recorded,
        "simulated_usage_records": simulated if numbers_known else None,
        "incomplete_usage_records": incomplete if numbers_known else None,
        "simulated_messages": simulated_messages,
        "unknown_provenance_messages": unknown_messages,
        "simulated_plan": simulated_plan,
        "recorded_usage_consistent": consistent,
        "acceptance_requires_human_review": True,
    }
    summary["necessary_recorded_checks_passed"] = bool(
        staffing and summary["five_specialists_spoke"] and workspace_recorded and simulated_plan is False
        and consistent and simulated == 0 and simulated_messages == 0 and unknown_messages == 0)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default=os.getenv("COMPANY_API_URL", "http://127.0.0.1:8088"))
    parser.add_argument("--goal", default=DEFAULT_GOAL)
    parser.add_argument("--project-id", help="Observe an existing project instead of creating a new one")
    parser.add_argument("--wait-seconds", type=int, default=2400)
    parser.add_argument("--output", type=Path, help="Write actual project report and messages to this private file")
    args = parser.parse_args()
    token = os.getenv("COMPANY_FOUNDER_TOKEN", "")
    if not token:
        parser.error("Set COMPANY_FOUNDER_TOKEN in the environment, not on the command line")
    if args.wait_seconds < 1:
        parser.error("--wait-seconds must be positive")
    # Project IDs are placed into API paths. Reject malformed values before
    # doing any network work, and never treat an empty ID as a request to create.
    if args.project_id is not None and not re.fullmatch(r"proj_[a-f0-9]{10}", args.project_id):
        parser.error("--project-id must be a project ID returned by this service")
    headers = {"X-Founder-Token": token}
    with httpx.Client(base_url=args.api.rstrip("/"), headers=headers, timeout=30) as client:
        config = client.get("/api/config")
        config.raise_for_status()
        config = config.json()
        if config.get("simulated"):
            raise RuntimeError("The shared model is simulated. Configure a real provider before this pilot.")
        status = client.get("/api/openagents/workspace/status")
        status.raise_for_status()
        if not status.json().get("autonomous_workspace_agents"):
            raise RuntimeError("The experimental OpenAgents Workspace runtime is not ready")
        if args.project_id is not None:
            project_id = args.project_id
            print(f"Project {project_id}: observing the existing run", flush=True)
        else:
            response = client.post("/api/projects", json={
                "name": "Real-model Workspace pilot", "goal": args.goal,
                "goals": GOALS, "execution_mode": "workspace_agents_preview", "run": True,
                # Deliberately omit team: the CEO plans it (policy additions are recorded).
            })
            response.raise_for_status()
            project_id = response.json()["project"]["project_id"]
            print(f"Project {project_id}: submitted to CEO; waiting for the bounded run", flush=True)
        deadline = time.monotonic() + args.wait_seconds
        last = None
        report: dict[str, Any] = {}
        timed_out = False
        while time.monotonic() < deadline:
            response = client.get(f"/api/projects/{project_id}")
            response.raise_for_status()
            report = response.json()
            project = report["project"]
            marker = (project.get("status"), (project.get("usage") or {}).get("turns"))
            if marker != last:
                print(f"  status={marker[0]} turns={marker[1]}", flush=True)
                last = marker
            if marker[0] in {"completed", "failed", "cancelled", "awaiting_approval"}:
                break
            time.sleep(5)
        else:
            timed_out = True
            print(f"Timed out observing {project_id}; the server may still be running it. Cancel via the UI/API if desired.", file=sys.stderr)
            # Capture a fresh partial report rather than discarding useful
            # evidence. This does not cancel a run on the founder's behalf.
            response = client.get(f"/api/projects/{project_id}")
            response.raise_for_status()
            report = response.json()
            project = report["project"]
        messages_response = client.get(f"/api/projects/{project_id}/messages", params={"limit": 1000})
        messages_response.raise_for_status()
        messages = messages_response.json().get("messages", [])
        summary = provenance_summary(report, messages)
        summary["observation_timed_out"] = timed_out
        result = {"report": report, "messages": messages, "structural_summary": summary}
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            # Reports can contain private model outputs. Do not place them in a public path without review.
            fd = os.open(args.output, os.O_CREAT | os.O_TRUNC | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump(result, output, ensure_ascii=False, indent=2)
            print(f"Evidence written to {args.output}", flush=True)
        print(json.dumps({"project_id": project_id, "status": project.get("status"),
                          "reason": project.get("stop_reason"), "usage": project.get("usage"),
                          "workspace": project.get("metadata", {}).get("workspace_runtime"),
                          **result["structural_summary"]}, ensure_ascii=False, indent=2))
        print("Inspect the actual transcript, artifacts and QA reviews; these counts do not prove acceptance.")
        if timed_out:
            return 2
        return 1 if project.get("status") != "completed" or not summary["necessary_recorded_checks_passed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
