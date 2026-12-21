"""Agent-side adapter for the company bridge.

Gives an SDK worker a restricted ``report_to_company`` tool. Native OpenAgents
messaging tools handle peer communication. A worker never needs the founder or
network control-plane token; its event-sink token cannot invoke founder APIs.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

from openagents.models.tool import AgentTool
from openagents.sdk.base_mod_adapter import BaseModAdapter


class AgentAdapter(BaseModAdapter):
    """Agent adapter for the company bridge mod."""

    def __init__(self, mod_name: str = "./company_bridge", config: Dict[str, Any] | None = None):
        super().__init__(mod_name=mod_name)
        self.config = config or {}
        self.company_api_url = str(
            os.getenv("COMPANY_API_URL")
            or self.config.get("company_api_url") or "http://localhost:8088"
        ).rstrip("/")
        # SDK workers execute outside the company project's budget. Bound their
        # autonomous reactions per process to keep channel feedback finite.
        def limit(name: str, default: int, maximum: int) -> int:
            try:
                return max(0, min(int(os.getenv(name, str(default))), maximum))
            except ValueError:
                return default
        self.max_reactions = limit("OPENAGENTS_AGENT_MAX_REACTIONS", 3, 100)
        self.max_reaction_seconds = limit("OPENAGENTS_AGENT_MAX_SECONDS", 900, 86400)
        self._started_at = time.monotonic()
        self._reactions = 0

    async def process_incoming_event(self, event) -> Optional[Any]:
        if event.event_name in {"thread.channel_message.notification", "company.task.assigned"}:
            if (self._reactions >= self.max_reactions or
                    time.monotonic() - self._started_at >= self.max_reaction_seconds):
                logger.warning("Autonomous SDK reaction limit reached for %s", self.agent_id)
                return None
            self._reactions += 1
        return event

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
        ]

    # ------------------------------------------------------------- http helpers
    async def _request(self, method: str, path: str, payload: Dict[str, Any] | None = None):
        import aiohttp

        try:
            async with aiohttp.ClientSession(headers={"X-Company-Agent-Token": os.getenv("OPENAGENTS_AGENT_TOKEN", "")}, timeout=aiohttp.ClientTimeout(total=20)) as session:
                async with session.request(method, f"{self.company_api_url}{path}", json=payload) as resp:
                    text = await resp.text()
                    try:
                        return json.loads(text)
                    except json.JSONDecodeError:
                        return {"error": text[:500], "status": resp.status}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    # -------------------------------------------------------------------- tools
    async def report_to_company(self, summary: str, kind: str = "finding") -> str:
        data = await self._request("POST", "/api/openagents/report", {
            "agent_id": self.agent_id, "summary": summary, "kind": kind,
        })
        return json.dumps(data or {"ok": False}, ensure_ascii=False)
