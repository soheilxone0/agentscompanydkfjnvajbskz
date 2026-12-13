"""Founder-authorized creation of virtual roles for a document.

The CEO may select existing roles and propose missing ones. This module gives
new roles no agent-specific credentials, integrations, private scopes, or
arbitrary tool grants. They use the inherited company model configuration.
Creating a software profile is not hiring a person or authorizing external acts.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Dict, List, Optional

from ..models import AgentProfile, AgentStatus, EventRecord, Project, Skill, new_id, now_ts
from .directory import AgentDirectory
from .roster import COMMON_RULES

# No fixed role-count ceiling: an organization is constrained by available
# compute, model context and explicit project budgets, not an arbitrary roster
# or per-project count. A truncated/invalid plan must fail visibly.
_KEY = re.compile(r"new_[a-z0-9_]{1,40}\Z")
_PLAIN_KEY = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")


def _key_of(value: Any) -> str:
    """The role key, with the required prefix supplied if the model omitted it.

    The contract asks for keys like new_level_designer. A model that writes
    level_designer has named a perfectly valid specialty and only missed a
    naming convention; rejecting the whole plan over that wastes a good team.
    Only the mechanical prefix is added -- nothing here invents a specialty,
    and any other deviation is still refused.
    """
    key = value.strip() if isinstance(value, str) else ""
    if not key:
        return ""
    if _KEY.fullmatch(key):
        return key
    if _PLAIN_KEY.fullmatch(key):
        candidate = f"new_{key}"
        return candidate if _KEY.fullmatch(candidate) else ""
    return ""


class StaffingConflict(ValueError):
    """The founder's authority or the project's active claim is missing."""


def _plain(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value.replace("\x00", " ")).strip()[:limit]


def role_key(value: str) -> str:
    """Only exact normalized titles are deduplicated, not guessed synonyms."""
    return re.sub(r"[\W_]+", " ", value.casefold()).strip()


def proposed_roles(value: Any) -> Dict[str, Dict[str, str]]:
    """Accept only the declarative role fields from the model's output."""
    if not isinstance(value, list):
        return {}
    out: Dict[str, Dict[str, str]] = {}
    for row in value:
        if not isinstance(row, dict):
            continue
        key, title = _key_of(_plain(row.get("key"), 44)), _plain(row.get("role"), 120)
        if not key or not title or key in out:
            continue
        if role_key(title) in {"ceo", "chief executive officer", "founder", "owner"}:
            continue
        out[key] = {"key": key, "role": title, "department": _plain(row.get("department"), 80) or "General",
                    "mission": _plain(row.get("mission"), 500)}
    return out


def apply_document_staffing(directory: AgentDirectory, project_id: str,
                            proposals: Dict[str, Dict[str, str]], selected: List[str], *,
                            provider: str, model: str, run_id: Optional[str] = None) -> Dict[str, Any]:
    """Deduplicate, create and audit selected roles in one SQLite transaction.

    A prior result is returned on replay. The active project and, when present,
    its Workspace claim are checked in the same write transaction. YAML mirrors
    and later Workspace operations cannot participate in this transaction.
    """
    db = directory.db
    if any(key not in proposals for key in selected):
        raise StaffingConflict("A selected role is missing from the CEO proposal")
    selected = list(dict.fromkeys(selected))
    created: List[str] = []
    with db.transaction() as conn:
        row = conn.execute("SELECT data,status FROM projects WHERE project_id=?", (project_id,)).fetchone()
        if not row or row["status"] == "cancelled":
            raise asyncio.CancelledError("Project was cancelled before roles could be created")
        project = Project(**json.loads(row["data"]))
        intake = project.metadata.get("ceo_intake") or {}
        if not isinstance(intake, dict) or intake.get("autonomous_roles_authorized") is not True:
            raise StaffingConflict("A founder document must authorize virtual role creation")
        if run_id and not conn.execute(
            "SELECT 1 FROM workspace_agent_runs WHERE project_id=? AND run_id=? AND state='running'",
            (project_id, run_id),
        ).fetchone():
            raise StaffingConflict("Workspace run claim was lost before staffing")
        existing_result = project.metadata.get("ceo_staffing")
        if isinstance(existing_result, dict) and existing_result.get("applied") is True:
            return existing_result

        agents = [AgentProfile(**json.loads(r["data"])) for r in conn.execute("SELECT data FROM agents")]
        mapping: Dict[str, str] = {}
        reused: List[str] = []
        blocked: List[Dict[str, str]] = []
        for key in selected:
            spec = proposals[key]
            matching = [a for a in agents if role_key(a.role) == role_key(spec["role"])]
            active = [a for a in matching if not a.is_ceo and a.status == AgentStatus.ACTIVE]
            if len(active) == 1:
                mapping[key] = active[0].agent_id
                reused.append(active[0].agent_id)
                continue
            if matching:
                blocked.append({"key": key, "reason": "matching role is paused, retired, executive, or ambiguous"})
                continue
            agent_id = new_id("auto")
            while any(a.agent_id == agent_id for a in agents):
                agent_id = new_id("auto")
            title = spec["role"]
            agent = AgentProfile(
                agent_id=agent_id, name=title, role=title, department=spec["department"],
                persona="A specialist who works with the company team and marks uncertain claims.",
                mission=spec["mission"] or f"Contribute {title} expertise to the founder's project.",
                instruction=COMMON_RULES, capabilities=[title],
                tools=["search_knowledge", "write_artifact", "flag_risk"], knowledge_scopes=["shared"],
                reports_to="ceo", creation_source="ceo_document", source_project_id=project_id,
                skills=[Skill(name="role_expertise", level=1, rationale="initial role definition")],
            )
            conn.execute("INSERT INTO agents (agent_id,data,status,is_ceo,updated_at) VALUES (?,?,?,?,?)",
                         (agent.agent_id, db.dump(agent), agent.status.value, 0, agent.updated_at))
            agents.append(agent)
            created.append(agent_id)
            mapping[key] = agent_id

        result: Dict[str, Any] = {
            "applied": True, "authorized_by": "founder_document_submission", "provider": provider,
            "model": model, "simulated": provider.lower() in {"mock", "offline", "deterministic"},
            "selected_proposals": [proposals[key] for key in selected],
            "role_mappings": mapping, "created": created, "reused": list(dict.fromkeys(reused)),
            "blocked": blocked, "fixed_role_limit": None,
        }
        project.metadata["ceo_staffing"] = result
        project.updated_at = now_ts()
        conn.execute("UPDATE projects SET data=?,updated_at=? WHERE project_id=?",
                     (db.dump(project), project.updated_at, project_id))
        event = EventRecord(type="ceo.roles_defined", project_id=project_id, agent_id="ceo",
                            message=f"CEO virtual staffing: {len(created)} created, {len(reused)} reused, {len(blocked)} blocked",
                            payload={"created": created, "reused": reused, "blocked": blocked,
                                     "provider": provider, "simulated": result["simulated"]})
        conn.execute("INSERT INTO events (event_id,type,project_id,agent_id,data,created_at) VALUES (?,?,?,?,?,?)",
                     (event.event_id, event.type, project_id, event.agent_id, db.dump(event), event.created_at))

    # Best effort only: SQLite is authoritative, mirrors may lag after a crash.
    for agent_id in created:
        directory._write_yaml(directory.get(agent_id))
    return result
