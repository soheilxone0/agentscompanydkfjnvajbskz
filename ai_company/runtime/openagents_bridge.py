"""Bridge to OpenAgents (the real, upstream project).

OpenAgents is used as the *collaboration transport*: the company roster is
exported into a genuine OpenAgents workspace (``network.yaml`` +
``agents/*.yaml`` + the ``company_bridge`` network mod) so the same AI employees
can also talk over OpenAgents' gRPC/HTTP event bus, show up in OpenAgents
Studio, and be observed by the company.

Nothing here re-implements OpenAgents: the bundle is generated with the official
config schema, installed into an OpenAgents workspace directory and started with
the official CLI (``openagents network start``).  The bridge only talks to it
over its public HTTP API (``/api/health``, ``/api/send_event``, ``/api/events``).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import yaml

from ..core.config import Settings, get_settings
from ..models import AgentProfile, Project
from ..org.roster import ROLE_LABELS

logger = logging.getLogger(__name__)

MOD_DIR_NAME = "company_bridge"


class OpenAgentsBridge:
    def __init__(self, *, settings: Optional[Settings] = None, service: Any = None):
        self.settings = settings or get_settings()
        self.service = service

    # ------------------------------------------------------------------ status
    async def status(self) -> Dict[str, Any]:
        base = self.settings.openagents_base_url.rstrip("/")
        result: Dict[str, Any] = {"enabled": self.settings.openagents_enabled, "base_url": base,
                                  "reachable": False, "network": None, "error": ""}
        if not self.settings.openagents_enabled:
            return result
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                health = await client.get(f"{base}/api/health")
                if health.status_code == 200:
                    data = health.json()
                    result["reachable"] = True
                    result["network"] = data.get("data") or data
                else:
                    result["error"] = f"HTTP {health.status_code}"
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        return result

    # ------------------------------------------------------------------ bundle
    def build_bundle(self) -> Dict[str, Any]:
        """Generate a complete, runnable OpenAgents workspace from the company."""
        if self.service is None:
            raise RuntimeError("OpenAgentsBridge needs a CompanyService to read the roster")
        agents: List[AgentProfile] = self.service.directory.list()
        company = self.service.db.get_company() or {}
        network = {
            "network": {
                "name": company.get("name") or "AI Company",
                "mode": "centralized",
                "node_id": "ai-company-1",
                "initialized": True,
                "transports": [
                    {"type": "http", "config": {"port": 8700, "serve_studio": True, "serve_mcp": True}},
                    {"type": "grpc", "config": {"port": 8600, "max_message_size": 104857600,
                                                "compression": "gzip", "keepalive_time": 60000}},
                ],
                "manifest_transport": "http",
                "recommended_transport": "grpc",
                "encryption_enabled": False,
                "discovery_enabled": True,
                "max_connections": 100,
                "agent_timeout": 300,
                "requires_password": False,
                "mods": [
                    {"name": "./company_bridge", "enabled": True,
                     "config": {"company_api_url": self.settings.api_base_url,
                                "auto_intro": True}},
                    {"name": "openagents.mods.workspace.default", "enabled": True,
                     "config": {"custom_events_enabled": True}},
                    {"name": "openagents.mods.workspace.messaging", "enabled": True,
                     "config": {"default_channels": [
                         {"name": "board-room", "description": "Founder, CEO and department leads"},
                         {"name": "engineering", "description": "Architecture and delivery"},
                         {"name": "go-to-market", "description": "Positioning, copy and launch"},
                         {"name": "quality-gate", "description": "Reviews and go/no-go decisions"},
                     ], "max_thread_depth": 6}},
                    {"name": "openagents.mods.workspace.project", "enabled": True,
                     "config": {"max_concurrent_projects": 10}},
                ],
            },
            "network_profile": {
                "discoverable": False,
                "name": company.get("name") or "AI Company",
                "description": "An autonomous AI company: one CEO plus specialist employees that "
                               "debate, critique and ship together.",
                "tags": ["ai-company", "multi-agent", "office"],
                "categories": ["organization"],
                "required_openagents_version": "0.9.3",
                "capacity": 32,
                "authentication": {"type": "none"},
                "host": "0.0.0.0",
                "port": 8700,
            },
            "log_level": "INFO",
            "data_dir": "./data/openagents",
        }

        agent_files: Dict[str, str] = {}
        for agent in agents:
            if agent.status.value == "retired":
                continue
            agent_files[f"{agent.agent_id}.yaml"] = yaml.safe_dump(
                {
                    "type": "openagents.agents.collaborator_agent.CollaboratorAgent",
                    "agent_id": agent.agent_id,
                    "config": {
                        "model_name": agent.model.model or "auto",
                        "instruction": self._agent_instruction(agent),
                        "react_to_all_messages": False,
                        "max_iterations": 4,
                        "triggers": [
                            {"event": "thread.channel_message.notification",
                             "instruction": self._trigger_instruction(agent)},
                            {"event": "company.task.assigned",
                             "instruction": "A company task was assigned to you. Reply in the "
                                            "board-room channel with your plan and the risk you see."},
                        ],
                    },
                    "mods": [
                        {"name": "./company_bridge", "enabled": True},
                        {"name": "openagents.mods.workspace.messaging", "enabled": True},
                    ],
                    "connection": {"host": "localhost", "port": 8700, "transport": "grpc"},
                },
                allow_unicode=True, sort_keys=False,
            )

        return {
            "network_yaml": yaml.safe_dump(network, allow_unicode=True, sort_keys=False),
            "agent_files": agent_files,
            "mod_files": self._mod_files(),
            "install_hint": (
                "python -m ai_company.runtime.openagents_bridge --install ./openagents_workspace "
                "&& openagents --no-banner network start ./openagents_workspace"
            ),
            "roles": ROLE_LABELS,
        }

    def _agent_instruction(self, agent: AgentProfile) -> str:
        base = agent.system_prompt
        return (
            f"{base}\n\n"
            "You are connected to an OpenAgents workspace that mirrors your company. You speak in "
            "the channels like a colleague: quote the exact claim you respond to, disagree when the "
            "evidence does not support it, and never publish or spend without founder approval."
        )

    def _trigger_instruction(self, agent: AgentProfile) -> str:
        if agent.is_ceo:
            return ("A message arrived in the company workspace. Chair the discussion: restate the "
                    "question, say who must answer whom, and keep the round focused. Use "
                    "send_channel_message to reply in the same channel.")
        return ("A message arrived in the company workspace. Answer it as "
                f"{agent.role}: address a named colleague when you agree or disagree, cite evidence, "
                "and state what you commit to deliver. Use send_channel_message to reply.")

    def _mod_files(self) -> Dict[str, str]:
        mod_dir = Path(__file__).resolve().parents[2] / "integrations" / "openagents" / "network" / "mods" / MOD_DIR_NAME
        files: Dict[str, str] = {}
        for name in ("__init__.py", "mod.py", "adapter.py"):
            path = mod_dir / name
            if path.exists():
                files[name] = path.read_text(encoding="utf-8")
        return files

    # ----------------------------------------------------------------- install
    def install(self, target: Path, overwrite: bool = False) -> Path:
        """Write the generated workspace to disk (usable by the OpenAgents CLI)."""
        target = Path(target)
        target.mkdir(parents=True, exist_ok=True)
        bundle = self.build_bundle()
        network_file = target / "network.yaml"
        if network_file.exists() and not overwrite:
            raise FileExistsError(f"{network_file} already exists (pass overwrite=True)")
        network_file.write_text(bundle["network_yaml"], encoding="utf-8")
        agents_dir = target / "agents"
        agents_dir.mkdir(exist_ok=True)
        for name, content in bundle["agent_files"].items():
            (agents_dir / name).write_text(content, encoding="utf-8")
        mod_dir = target / "mods" / MOD_DIR_NAME
        mod_dir.mkdir(parents=True, exist_ok=True)
        for name, content in bundle["mod_files"].items():
            (mod_dir / name).write_text(content, encoding="utf-8")
        (target / "README.md").write_text(
            "# AI Company · OpenAgents workspace\n\n"
            "Generated by `ai_company.runtime.openagents_bridge`.\n\n"
            "```bash\npip install \"openagents[sdk]\"\n"
            "openagents --no-banner network start .\n```\n\n"
            "Open OpenAgents Studio at http://localhost:8700/studio/ and talk to your staff,\n"
            "or connect them to the company UI (which calls this network over HTTP).\n",
            encoding="utf-8",
        )
        return target

    # -------------------------------------------------------------------- sync
    async def sync_company(self) -> Dict[str, Any]:
        """Push the current company state into the running OpenAgents network."""
        if self.service is None:
            raise RuntimeError("bridge has no service")
        base = self.settings.openagents_base_url.rstrip("/")
        status = await self.status()
        if not status.get("reachable"):
            return {"synced": False, "reason": status.get("error") or "OpenAgents network unreachable"}

        company = self.service.db.get_company() or {}
        summary = (
            f"Company sync · {company.get('name', 'AI Company')} · "
            f"{len(self.service.directory.list())} agents · "
            f"{len(self.service.list_projects())} projects. The control plane is live."
        )
        announced = await self.announce(
            type("P", (), {"project_id": "sync"})(), summary  # lightweight stand-in
        )
        sent, failed = 0, []
        if announced.get("ok"):
            sent += 1
        else:
            failed.append(str(announced))
        async with httpx.AsyncClient(timeout=10.0) as client:
            payload = {
                "event_name": "company.sync",
                "event_id": "sync-" + str(int(asyncio_now())),
                "source_id": "company-os",
                "target_agent_id": "agent:broadcast",
                "payload": {
                    "company": company.get("name"),
                    "agents": [a.model_dump() for a in self.service.directory.list()],
                    "projects": [p.model_dump() for p in self.service.list_projects()[:10]],
                },
            }
            try:
                resp = await client.post(f"{base}/api/send_event", json=payload)
                if resp.status_code == 200 and (resp.json() or {}).get("success"):
                    sent += 1
                else:
                    failed.append(resp.text[:200])
            except Exception as exc:
                failed.append(f"{type(exc).__name__}: {exc}")
        return {"synced": sent > 0, "sent": sent, "failed": failed, "network": status.get("network")}

    async def announce(self, project: Project, text: str) -> Dict[str, Any]:
        """Send one company update into the OpenAgents board-room channel.

        Uses the company_bridge mod endpoint (which posts through OpenAgents'
        internal event bus, so it needs no agent secret).
        """
        base = self.settings.openagents_base_url.rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(f"{base}/company/announce",
                                         json={"channel": "board-room", "text": text[:8000]})
                if resp.status_code == 200:
                    return {"ok": True, "status": 200, "via": "company_bridge"}
                bridge_error = f"HTTP {resp.status_code}"
        except Exception as exc:
            bridge_error = f"{type(exc).__name__}: {exc}"
        payload = {
            "event_name": "thread.channel_message.post",
            "event_id": f"company-{project.project_id}-{int(asyncio_now())}",
            "source_id": "company-os",
            "destination_id": "channel:board-room",
            "payload": {
                "message_type": "channel_message",
                "channel": "board-room",
                "content": {"text": text[:8000]},
                "source_id": "company-os",
            },
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(f"{base}/api/send_event", json=payload)
                return {"ok": resp.status_code == 200, "status": resp.status_code,
                        "via": "send_event", "bridge_error": bridge_error}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "bridge_error": bridge_error}


def asyncio_now() -> float:
    import time

    return time.time()


def main() -> None:  # pragma: no cover - CLI helper
    import argparse

    from ..runtime.company_service import get_service

    parser = argparse.ArgumentParser(description="Generate/install the OpenAgents workspace for the company")
    parser.add_argument("--install", metavar="DIR", help="write the workspace to DIR")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--print", action="store_true", help="print the bundle as JSON")
    args = parser.parse_args()

    bridge = OpenAgentsBridge(service=get_service())
    if args.install:
        path = bridge.install(Path(args.install), overwrite=args.overwrite)
        print(f"OpenAgents workspace written to {path}")
        print("Next: openagents --no-banner network start", path)
    if args.print or not args.install:
        print(json.dumps(bridge.build_bundle(), ensure_ascii=False, indent=2)[:4000])


if __name__ == "__main__":  # pragma: no cover
    main()
