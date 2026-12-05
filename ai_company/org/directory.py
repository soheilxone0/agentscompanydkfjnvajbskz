"""Agent directory: CRUD for AI employees, seeding, YAML import/export.

The directory is the single place that knows how to create, pause, edit and
retire agents - the API, the CLI and the collaboration engine all go through it.
"""

from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from ..core.config import get_settings
from ..core.db import Database, get_db
from ..models import AgentProfile, AgentStatus, CompanyProfile, ModelConfig, Skill, now_ts
from .roster import DEPARTMENTS, ROLE_LABELS, build_roster

logger = logging.getLogger(__name__)


class DirectoryError(ValueError):
    pass


class AgentDirectory:
    def __init__(self, db: Optional[Database] = None):
        self.db = db or get_db()

    # ------------------------------------------------------------------ seeding
    def seed_if_empty(self) -> int:
        """Create the founding roster and company profile if the DB is empty."""
        existing = self.db.list_agents()
        if existing:
            return 0
        return self.reset_roster()

    def reset_roster(self) -> int:
        """Wipe and recreate the founding roster (keeps projects/messages)."""
        roster = build_roster()
        for agent in roster:
            self.save(agent)
        if not self.db.get_company():
            company = CompanyProfile()
            self.db.save_company(company)
        logger.info("Seeded %s founding agents", len(roster))
        return len(roster)

    # --------------------------------------------------------------------- read
    def list(self, include_retired: bool = False) -> List[AgentProfile]:
        agents = [AgentProfile(**row) for row in self.db.list_agents()]
        if not include_retired:
            agents = [a for a in agents if a.status != AgentStatus.RETIRED]
        return agents

    def get(self, agent_id: str) -> AgentProfile:
        row = self.db.get_agent(agent_id)
        if not row:
            raise DirectoryError(f"Agent '{agent_id}' does not exist")
        return AgentProfile(**row)

    def try_get(self, agent_id: str) -> Optional[AgentProfile]:
        try:
            return self.get(agent_id)
        except DirectoryError:
            return None

    def get_ceo(self) -> AgentProfile:
        for agent in self.list():
            if agent.is_ceo:
                return agent
        raise DirectoryError("No CEO configured - seed the roster first")

    def by_role(self, role_key: str) -> Optional[AgentProfile]:
        for agent in self.list():
            if agent.agent_id == role_key:
                return agent
        return None

    def departments(self) -> Dict[str, List[Dict[str, Any]]]:
        """Organisation chart: department -> members (with reporting lines)."""
        agents = self.list()
        chart: Dict[str, List[Dict[str, Any]]] = {}
        for agent in agents:
            chart.setdefault(agent.department, []).append({
                "agent_id": agent.agent_id,
                "name": agent.name,
                "role": agent.role,
                "emoji": agent.emoji,
                "reports_to": agent.reports_to,
                "status": agent.status.value if hasattr(agent.status, "value") else agent.status,
            })
        for member_list in chart.values():
            member_list.sort(key=lambda m: m["agent_id"])
        return dict(sorted(chart.items(), key=lambda kv: (kv[0] != "Executive", kv[0])))

    def load(self) -> Dict[str, AgentProfile]:
        return {agent.agent_id: agent for agent in self.list()}

    # -------------------------------------------------------------------- write
    def save(self, agent: AgentProfile) -> AgentProfile:
        """Persist to the database and mirror the definition to ``agents/<id>.yaml``."""
        self._validate_id(agent.agent_id)
        agent.updated_at = now_ts()
        self.db.save_agent(agent)
        self._write_yaml(agent)
        return agent

    @staticmethod
    def _validate_id(agent_id: str) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]{0,63}", agent_id or ""):
            raise DirectoryError("Agent ID must contain only letters, numbers, underscores or hyphens")

    @staticmethod
    def _validate_model_ref(agent_id: str, model: ModelConfig) -> None:
        if model.api_key_ref and model.api_key_ref not in {"company", f"agent:{agent_id}"}:
            raise DirectoryError("An agent may only use its own or the shared model credential")

    def _write_yaml(self, agent: AgentProfile) -> None:
        try:
            path = Path(get_settings().yaml_agents_dir) / f"{agent.agent_id}.yaml"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.to_yaml(agent), encoding="utf-8")
        except Exception as exc:  # never fail a save because the disk is read-only
            logger.warning("could not mirror %s.yaml (%s)", agent.agent_id, type(exc).__name__)

    def create(
        self,
        *,
        agent_id: Optional[str] = None,
        name: str,
        role: str,
        department: str = "General",
        persona: str = "",
        mission: str = "",
        instruction: str = "",
        workflow: Optional[List[str]] = None,
        capabilities: Optional[List[str]] = None,
        tools: Optional[List[str]] = None,
        knowledge_scopes: Optional[List[str]] = None,
        reports_to: str = "ceo",
        emoji: str = "🤖",
        color: str = "#6C8CFF",
        model: Optional[Dict[str, Any]] = None,
        creativity: float = 0.5,
        goals: Optional[List[Dict[str, Any]]] = None,
    ) -> AgentProfile:
        from .roster import COMMON_RULES
        from ..core.evaluation import normalize_goals

        if agent_id:
            agent_id = agent_id.strip().lower().replace("-", "_")
        else:
            candidate = re.sub(r"[^a-z0-9_]+", "_", (name or role).strip().lower()).strip("_")
            agent_id = candidate[:50] if candidate else "role_" + uuid.uuid4().hex[:10]
        self._validate_id(agent_id)
        if self.db.get_agent(agent_id):
            raise DirectoryError(f"Agent '{agent_id}' already exists")
        profile = AgentProfile(
            agent_id=agent_id, name=name or agent_id, role=role, department=department,
            persona=persona or f"A {role.lower()} focused on measurable outcomes.",
            mission=mission or f"Own {role.lower()} outcomes for the company.",
            instruction=(instruction or "").strip() or COMMON_RULES,
            workflow=[str(step).strip()[:300] for step in (workflow or []) if str(step).strip()][:40],
            capabilities=capabilities or [role.lower().replace(" ", "_")],
            tools=tools or ["search_knowledge", "write_artifact", "flag_risk"],
            knowledge_scopes=knowledge_scopes or ["shared"],
            reports_to=reports_to, emoji=emoji, color=color,
            model=ModelConfig(**(model or {})), creativity=creativity, goals=normalize_goals(goals or []),
            skills=[Skill(name=c.replace(" ", "_"), level=1, rationale="initial definition")
                    for c in (capabilities or [role])],
        )
        self._validate_model_ref(agent_id, profile.model)
        self.save(profile)
        logger.info("Created agent %s (%s)", profile.agent_id, profile.role)
        return profile

    def update(self, agent_id: str, patch: Dict[str, Any]) -> AgentProfile:
        agent = self.get(agent_id)
        allowed = {
            "name", "role", "department", "emoji", "color", "persona", "mission", "instruction",
            "capabilities", "tools", "knowledge_scopes", "reports_to", "status", "model", "creativity", "goals",
            "workflow",
        }
        unknown = set(patch) - allowed
        if unknown:
            raise DirectoryError(f"Cannot update fields: {sorted(unknown)}")
        for field, value in patch.items():
            if field == "model":
                agent.model = ModelConfig(**value) if isinstance(value, dict) else value
                self._validate_model_ref(agent_id, agent.model)
            elif field == "goals":
                from ..core.evaluation import normalize_goals
                agent.goals = normalize_goals(value)
            elif field == "workflow":
                if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
                    raise DirectoryError("A workflow is an ordered list of text steps")
                agent.workflow = [str(step).strip()[:300] for step in value if str(step).strip()][:40]
            elif field == "status":
                if agent.is_ceo and value == AgentStatus.RETIRED.value:
                    raise DirectoryError("The CEO cannot be retired")
                agent.status = AgentStatus(value)
            else:
                setattr(agent, field, value)
        try:
            agent = AgentProfile.model_validate(agent.model_dump())
        except ValueError as exc:
            raise DirectoryError(str(exc)) from exc
        return self.save(agent)

    def set_status(self, agent_id: str, status: AgentStatus | str) -> AgentProfile:
        agent = self.get(agent_id)
        # Compare the plain value, never str(status): AgentStatus is a str
        # Enum, so str(AgentStatus.RETIRED) is "AgentStatus.RETIRED" and the
        # guard silently let the CEO be retired.
        wanted = status.value if isinstance(status, AgentStatus) else str(status)
        if agent.is_ceo and wanted == AgentStatus.RETIRED.value:
            raise DirectoryError("The CEO cannot be retired - reassign the CEO role first")
        agent.status = AgentStatus(wanted)
        return self.save(agent)

    def retire(self, agent_id: str) -> AgentProfile:
        """Soft delete: keeps history intact (audit requirement)."""
        return self.set_status(agent_id, AgentStatus.RETIRED)

    def delete_hard(self, agent_id: str) -> None:
        agent = self.get(agent_id)
        if agent.is_ceo:
            raise DirectoryError("The CEO cannot be deleted")
        self.db.delete_agent(agent_id)

    # ----------------------------------------------------------- yaml import/export
    def to_yaml(self, agent: AgentProfile) -> str:
        payload = {
            "agent_id": agent.agent_id,
            "name": agent.name,
            "role": agent.role,
            "department": agent.department,
            "emoji": agent.emoji,
            "color": agent.color,
            "reports_to": agent.reports_to,
            "model": agent.model.model_dump(),
            "persona": agent.persona,
            "mission": agent.mission,
            "instruction": agent.instruction,
            "workflow": agent.workflow,
            "capabilities": agent.capabilities,
            "tools": agent.tools,
            "knowledge_scopes": agent.knowledge_scopes,
            "creativity": agent.creativity,
            "goals": agent.goals,
            "learned_notes": agent.learned_notes,
            "learning_strategies": agent.learning_strategies,
            "creation_source": agent.creation_source,
            "source_project_id": agent.source_project_id,
            "version": agent.version,
        }
        return yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)

    def export_all(self, directory: Path) -> List[str]:
        directory.mkdir(parents=True, exist_ok=True)
        written = []
        for agent in self.list(include_retired=True):
            path = directory / f"{agent.agent_id}.yaml"
            path.write_text(self.to_yaml(agent), encoding="utf-8")
            written.append(str(path))
        return written

    def import_yaml(self, path: Path, overwrite: bool = False) -> AgentProfile:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        agent_id = data.get("agent_id")
        if not agent_id:
            raise DirectoryError(f"{path} has no agent_id")
        if self.db.get_agent(agent_id) and not overwrite:
            raise DirectoryError(f"Agent '{agent_id}' exists - pass overwrite=True")
        existing = self.try_get(agent_id)
        profile = AgentProfile(
            **{
                **data,
                "created_at": existing.created_at if existing else now_ts(),
                "metrics": existing.metrics.model_dump() if existing else {},
                "skills": existing.skills if existing else [],
            }
        )
        return self.save(profile)

    # ---------------------------------------------------------------- organisation
    def org_summary(self) -> Dict[str, Any]:
        agents = self.list(include_retired=True)
        company = self.db.get_company() or {}
        return {
            "company": company,
            "founder": {
                "name": company.get("founder", "Founder"),
                "role": "Founder & Owner",
                "authority": "final approval on publish / spend / legal / delete",
            },
            "departments": self.departments(),
            "roles": ROLE_LABELS,
            "departments_index": DEPARTMENTS,
            "counts": {
                "agents": len([a for a in agents if a.status != AgentStatus.RETIRED]),
                "retired": len([a for a in agents if a.status == AgentStatus.RETIRED]),
            },
            "reporting_lines": {
                a.agent_id: a.reports_to for a in agents if a.status != AgentStatus.RETIRED
            },
        }


_directory: Optional[AgentDirectory] = None


def get_directory() -> AgentDirectory:
    global _directory
    if _directory is None:
        _directory = AgentDirectory()
        _directory.seed_if_empty()
    return _directory


def reset_directory() -> None:
    global _directory
    _directory = None
