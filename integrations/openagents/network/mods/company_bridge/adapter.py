"""Agent-side adapter for the company bridge.

Gives every OpenAgents agent three tools that keep it aligned with the company:

* ``company_state``     - read the company dashboard (projects, tasks, decisions)
* ``report_to_company`` - report a finding back into the company event log
* ``ask_colleague``     - send a message to another company agent through the
                          company API (so the two systems share one transcript)
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

from openagents.models.tool import AgentTool
from openagents.sdk.base_mod_adapter import BaseModAdapter


class AgentAdapter(BaseModAdapter):
    """Agent adapter for the company bridge mod."""

    def __init__(self, mod_name: str = "./company_bridge", config: Dict[str, Any] | None = None):
        super().__init__(mod_name=mod_name)
        self.config = config or {}
        self.company_api_url = str(
            self.config.get("company_api_url")
            or os.getenv("COMPANY_API_URL", "http://localhost:8088")
        ).rstrip("/")

    # ------------------------------------------------------------ auto-start
    def on_connect(self) -> None:  # type: ignore[override]
        """Announce the agent into the company as soon as it joins the network."""
        try:
            import asyncio

            asyncio.create_task(self.auto_join_company())
        except RuntimeError:  # pragma: no cover - no loop in unit tests
            pass

    async def auto_join_company(self) -> None:
        data = await self._request("POST", "/api/openagents/agent-work", {
            "agent_id": self.agent_id,
            "event": "agent.joined",
            "channel": "board-room",
            "text": f"{self.agent_id} connected to the OpenAgents workspace.",
        })
        logger.info("auto-join company result: %s", str(data)[:200])

    # ------------------------------------------------------------------- tools
    def get_tools(self) -> List[AgentTool]:
        return [
            AgentTool(
                name="company_state",
                description="Read the AI company dashboard: active projects, tasks, decisions, agents.",
                input_schema={"type": "object", "properties": {}},
                func=self.company_state,
            ),
            AgentTool(
                name="report_to_company",
                description="Report a finding, blocker or decision to the AI company control plane.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "summary": {"type": "string", "description": "What happened"},
                        "kind": {"type": "string", "description": "finding | blocker | decision"},
                    },
                    "required": ["summary"],
                },
                func=self.report_to_company,
            ),
            AgentTool(
                name="ask_colleague",
                description="Ask another AI company agent a question and get their answer.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "agent_id": {"type": "string", "description": "Colleague agent id"},
                        "question": {"type": "string", "description": "The question"},
                        "project_id": {"type": "string", "description": "Project context (optional)"},
                    },
                    "required": ["agent_id", "question"],
                },
                func=self.ask_colleague,
            ),
        ]

    # ------------------------------------------------------------- http helpers
    async def _request(self, method: str, path: str, payload: Dict[str, Any] | None = None):
        import aiohttp

        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                async with session.request(method, f"{self.company_api_url}{path}", json=payload) as resp:
                    text = await resp.text()
                    try:
                        return json.loads(text)
                    except json.JSONDecodeError:
                        return {"error": text[:500], "status": resp.status}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    # -------------------------------------------------------------------- tools
    async def company_state(self) -> str:
        data = await self._request("GET", "/api/dashboard")
        counts = (data or {}).get("counts", {})
        projects = [
            f"- {p.get('name')} [{p.get('status')}]" for p in (data or {}).get("projects", [])[:5]
        ]
        return json.dumps({
            "counts": counts,
            "projects": projects,
            "approvals_pending": counts.get("pending_approvals", 0),
        }, ensure_ascii=False)

    async def report_to_company(self, summary: str, kind: str = "finding") -> str:
        data = await self._request("POST", "/api/openagents/report", {
            "agent_id": self.agent_id, "summary": summary, "kind": kind,
        })
        return json.dumps(data or {"ok": False}, ensure_ascii=False)

    async def ask_colleague(self, agent_id: str, question: str, project_id: str = "") -> str:
        if project_id:
            data = await self._request("POST", f"/api/projects/{project_id}/ask", {
                "agent_id": agent_id, "question": question,
            })
        else:
            data = await self._request("POST", "/api/consult", {
                "agent_id": agent_id, "question": question,
            })
        message = (data or {}).get("message") or {}
        return message.get("text") or json.dumps(data or {"ok": False}, ensure_ascii=False)
