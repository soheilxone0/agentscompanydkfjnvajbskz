"""Company service: the orchestration façade used by the API, CLI and OpenAgents bridge.

Responsibilities that do not belong in the pure collaboration engine:

* founder request -> project (create, staff, run in the background)
* approval workflow for sensitive actions
* dashboard / reporting aggregation
* budget enforcement at the project level (cancel, stop)
* backup & restore of the whole company database
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from ..core.bus import get_bus
from ..core.collaboration import BudgetState, CollaborationEngine, GuardrailError, get_engine
from ..core.config import Settings, get_settings
from ..core.db import Database, get_db
from ..core.knowledge import get_knowledge
from ..core.security import AccessDenied, AgentGuard, FounderAuth
from ..models import (
    AgentProfile, ApprovalRequest, Decision, DecisionStatus, Message, ModelConfig, Project,
    ProjectStatus, Room, Stance, Task, TaskStatus, now_ts,
)
from ..org.directory import AgentDirectory, DirectoryError, get_directory
from ..org.evolution import EvolutionEngine

logger = logging.getLogger(__name__)


class RunHandle(BaseModel):
    project_id: str
    status: str = "scheduled"
    started_at: int = Field(default_factory=now_ts)


class CompanyService:
    def __init__(
        self,
        *,
        settings: Optional[Settings] = None,
        db: Optional[Database] = None,
        directory: Optional[AgentDirectory] = None,
        engine: Optional[CollaborationEngine] = None,
    ):
        self.settings = settings or get_settings()
        self.db = db or get_db()
        self.directory = directory or get_directory()
        self.engine = engine or get_engine()
        self.knowledge = get_knowledge()
        self.auth = FounderAuth(self.settings)
        self.guard = AgentGuard(self.settings)
        self.evolution = self.engine.evolution
        self._runs: Dict[str, asyncio.Task] = {}
        self._cancelled: set[str] = set()

    # ================================================================= projects
    def create_project(self, *, goal: str, name: Optional[str] = None,
                       constraints: Optional[List[str]] = None,
                       team: Optional[List[str]] = None) -> Project:
        if not goal or not goal.strip():
            raise ValueError("goal is required")
        project = Project(
            name=(name or "").strip(),
            goal=goal.strip(),
            constraints=constraints or [],
            team=team or [],
            budget={
                "max_rounds": self.settings.max_rounds,
                "max_turns": self.settings.max_turns,
                "max_seconds": self.settings.max_seconds,
                "max_tokens": self.settings.max_tokens_budget,
            },
        )
        self.db.save_project(project)
        return project

    def list_projects(self) -> List[Project]:
        return [Project(**row) for row in self.db.list_projects()]

    def get_project(self, project_id: str) -> Project:
        row = self.db.get_project(project_id)
        if not row:
            raise KeyError(f"Unknown project {project_id}")
        return Project(**row)

    def cancel_project(self, project_id: str) -> Project:
        project = self.get_project(project_id)
        project.status = ProjectStatus.CANCELLED
        project.stop_reason = "cancelled by founder"
        project.updated_at = now_ts()
        self.db.save_project(project)
        self._cancelled.add(project_id)
        task = self._runs.get(project_id)
        if task and not task.done():
            task.cancel()
        return project

    # ==================================================================== runs
    def budget_for(self, project: Project) -> BudgetState:
        budget = project.budget or {}
        return BudgetState(
            max_rounds=int(budget.get("max_rounds") or self.settings.max_rounds),
            max_turns=int(budget.get("max_turns") or self.settings.max_turns),
            max_seconds=int(budget.get("max_seconds") or self.settings.max_seconds),
            max_tokens=int(budget.get("max_tokens") or self.settings.max_tokens_budget),
        )

    async def run_project_async(self, project: Project, request_text: Optional[str] = None,
                                plan: Optional[Dict[str, Any]] = None) -> Project:
        budget = self.budget_for(project)
        request_text = request_text or project.goal
        try:
            return await self.engine.run_project(project, request_text, plan=plan, budget=budget)
        except asyncio.CancelledError:
            project.status = ProjectStatus.CANCELLED
            project.stop_reason = "cancelled"
            project.usage = budget.snapshot()
            project.updated_at = now_ts()
            self.db.save_project(project)
            raise

    def start_project(self, project_id: str, request_text: Optional[str] = None) -> RunHandle:
        """Launch a project run in the background (non-blocking for the UI)."""
        project = self.get_project(project_id)
        if project.status in {ProjectStatus.RUNNING, ProjectStatus.PLANNING}:
            return RunHandle(project_id=project_id, status="already_running")
        self._cancelled.discard(project_id)

        async def _runner():
            try:
                await self.run_project_async(project, request_text)
            except asyncio.CancelledError:
                logger.info("Project %s cancelled", project_id)
                raise
            except Exception as exc:  # pragma: no cover - surfaced to the UI
                logger.exception("Project %s failed: %s", project_id, exc)
                failed = self.get_project(project_id)
                failed.status = ProjectStatus.FAILED
                failed.stop_reason = f"error: {exc}"[:300]
                self.db.save_project(failed)
                await get_bus().publish("project.failed", project_id=project_id,
                                        message=f"Project failed: {exc}"[:300])
            finally:
                self._runs.pop(project_id, None)

        task = asyncio.create_task(_runner())
        self._runs[project_id] = task
        return RunHandle(project_id=project_id, status="running")

    async def run_project_blocking(self, project_id: str, request_text: Optional[str] = None) -> Project:
        project = self.get_project(project_id)
        return await self.run_project_async(project, request_text)

    def is_running(self, project_id: str) -> bool:
        task = self._runs.get(project_id)
        return bool(task and not task.done())

    def running_projects(self) -> List[str]:
        return [pid for pid, task in self._runs.items() if not task.done()]

    # ============================================================== discussion
    async def founder_message(self, project_id: str, text: str,
                              mentions: Optional[List[str]] = None) -> Message:
        project = self.get_project(project_id)
        if not project.room_id:
            room = Room(name=f"Room · {project.name}", kind="channel", project_id=project_id,
                        topic=project.goal, members=project.team + ["ceo"])
            self.db.save_room(room)
            project.room_id = room.room_id
            self.db.save_project(project)
        message = await self.engine.post_human_message(project.room_id, text, "founder", project_id, mentions)
        # Autonomous participation: a founder message wakes the mentioned agents
        # (or the CEO when nobody is addressed), instead of waiting for the next round.
        targets = [m for m in (mentions or []) if m in project.team]
        if not targets:
            targets = [project.ceo_id or "ceo"]
        room = Room(**self.db.get_room(project.room_id))
        budget = self.budget_for(project)
        budget.turns = int((project.usage or {}).get("turns", 0))
        for agent_id in targets[:3]:
            agent = self.directory.try_get(agent_id)
            if not agent or agent.status.value != "active":
                continue
            try:
                await self.engine.run_turn(
                    agent, project, room, instructions=text,
                    round_no=int((project.usage or {}).get("rounds", 0)) + 1,
                    budget=budget, purpose="turn",
                )
            except Exception as exc:  # a founder message must never 500
                logger.warning("founder message turn failed for %s: %s", agent_id, exc)
        return message

    def transcript(self, project_id: str, limit: int = 200) -> List[Message]:
        project = self.get_project(project_id)
        if not project.room_id:
            return []
        return self.engine.room_transcript(project.room_id, limit=limit)

    async def ask_agent(self, project_id: str, agent_id: str, question: str) -> Message:
        """Founder asks a specific agent a question inside the project room."""
        project = self.get_project(project_id)
        agent = self.directory.get(agent_id)
        if not project.room_id:
            raise ValueError("Project has no collaboration room yet")
        room = Room(**self.db.get_room(project.room_id))
        await self.engine.post_human_message(room.room_id, f"@{agent_id} {question}", "founder", project_id)
        budget = self.budget_for(project)
        budget.turns = int((project.usage or {}).get("turns", 0))
        outcome = await self.engine.run_turn(
            agent, project, room, instructions=question,
            round_no=int((project.usage or {}).get("rounds", 0)) + 1, budget=budget,
            purpose="turn",
        )
        return outcome.message

    # ============================================================ ad-hoc rooms
    def board_room(self, channel: str = "board-room") -> Room:
        """Get (or create) a company room that mirrors an OpenAgents channel."""
        rooms = [Room(**row) for row in self.db.list_rooms() if row.get("kind") == "lab"]
        for room in rooms:
            if room.name == f"#{channel}":
                return room
        room = Room(name=f"#{channel}", kind="lab", topic="Mirrored from OpenAgents workspace",
                    members=["ceo"] + [a.agent_id for a in self.directory.list()])
        self.db.save_room(room)
        return room

    def record_external_message(self, room_id: str, sender: str, text: str) -> Message:
        from ..models import Message as MessageModel

        message = MessageModel(room_id=room_id, sender_id=sender, sender_kind="agent",
                               text=text, intent="interject", metadata={"source": "openagents"})
        self.db.save_message(message)
        return message

    async def consult_in_room(self, agent_id: str, room: Room, question: str,
                              project_id: Optional[str] = None) -> Message:
        """One agent answer inside an existing room (used by the OpenAgents bridge)."""
        agent = self.directory.get(agent_id)
        budget = BudgetState(max_rounds=1, max_turns=2, max_seconds=180, max_tokens=30000)
        project = Project(project_id=project_id or f"room_{room.room_id}", name=room.name,
                          goal=(room.topic or question)[:400], team=[agent_id],
                          room_id=room.room_id)
        outcome = await self.engine.run_turn(
            agent, project, room, instructions=question, round_no=1, budget=budget, purpose="turn",
        )
        return outcome.message

    async def consult(self, agent_id: str, question: str) -> Message:
        """A one-off question to one agent, no project required."""
        agent = self.directory.get(agent_id)
        room = self.board_room("consultations")
        budget = BudgetState(
            max_rounds=1, max_turns=2, max_seconds=120, max_tokens=20000,
        )
        project = Project(project_id=f"consult_{agent_id}", name="Consultation",
                          goal=question[:400], team=[agent_id], room_id=room.room_id)
        outcome = await self.engine.run_turn(
            agent, project, room, instructions=question, round_no=1, budget=budget, purpose="turn",
        )
        return outcome.message

    # ================================================================ approval
    def request_approval(self, project_id: str, *, action: str, summary: str,
                         requested_by: str = "ceo", payload: Optional[Dict[str, Any]] = None) -> ApprovalRequest:
        approval = ApprovalRequest(
            project_id=project_id, action=action, summary=summary, requested_by=requested_by,
            payload=payload or {},
        )
        self.db.save_approval(approval)
        project = self.get_project(project_id)
        project.status = ProjectStatus.AWAITING_APPROVAL
        project.updated_at = now_ts()
        self.db.save_project(project)
        return approval

    def list_approvals(self, status: Optional[str] = None) -> List[ApprovalRequest]:
        return [ApprovalRequest(**row) for row in self.db.list_approvals(status)]

    def decide_approval(self, approval_id: str, *, approve: bool, note: str = "",
                        founder_token: Optional[str] = None) -> ApprovalRequest:
        self.auth.require_founder(founder_token)
        row = self.db.get_approval(approval_id)
        if not row:
            raise KeyError(f"Unknown approval {approval_id}")
        approval = ApprovalRequest(**row)
        approval.status = "approved" if approve else "rejected"
        approval.decided_by = "founder"
        approval.note = note
        approval.decided_at = now_ts()
        self.db.save_approval(approval)

        project = self.get_project(approval.project_id)
        if approve and project.status == ProjectStatus.AWAITING_APPROVAL:
            project.status = ProjectStatus.COMPLETED
        project.updated_at = now_ts()
        self.db.save_project(project)
        return approval

    # ================================================================= agents
    def agent_detail(self, agent_id: str) -> Dict[str, Any]:
        agent = self.directory.get(agent_id)
        history = self.evolution.history(agent_id)
        intents = self.engine.tracker.agent_summary(agent_id)
        recent = [
            m for m in (Message(**row) for row in self.db.list_messages_by_sender(agent_id, limit=20))
        ]
        return {
            "agent": agent.model_dump(),
            "intents": intents,
            "evolution": [h.model_dump() for h in history],
            "recent_messages": [m.model_dump() for m in recent],
            "usage": self.db.list_usage(limit=50),
            "knowledge": [d.model_dump() for d in self.knowledge.list_docs()
                          if d.scope in agent.knowledge_scopes][:50],
        }

    # ============================================================== dashboard
    def dashboard(self) -> Dict[str, Any]:
        projects = self.list_projects()
        agents = self.directory.list(include_retired=True)
        tasks = [Task(**row) for row in self.db.list_tasks()]
        decisions = [Decision(**row) for row in self.db.list_decisions()]
        approvals = self.list_approvals("pending")
        events = self.db.list_events(limit=25)
        usage = self.db.usage_totals()
        artifacts = self.db.list_artifacts()
        # errors and warnings surfaced on the dashboard (the brief asks for them explicitly)
        problems = [
            e for e in self.db.list_events(limit=200)
            if str(e.get("type") or "").endswith((".failed", ".error"))
            or "error" in str(e.get("message") or "").lower()
            or "traceback" in str(e.get("message") or "").lower()
        ][:10]
        return {
            "company": self.db.get_company() or {},
            "counts": {
                "agents": len([a for a in agents if a.status != "retired"]),
                "active_agents": len([a for a in agents if a.status == "active"]),
                "projects": len(projects),
                "running_projects": len([p for p in projects if p.status == ProjectStatus.RUNNING]),
                "completed_projects": len([p for p in projects if p.status == ProjectStatus.COMPLETED]),
                "tasks": len(tasks),
                "tasks_in_progress": len([t for t in tasks if t.status == TaskStatus.IN_PROGRESS]),
                "tasks_needing_revision": len([t for t in tasks if t.status == TaskStatus.NEEDS_REVISION]),
                "decisions": len(decisions),
                "decisions_with_conflict": len([d for d in decisions if d.conflict]),
                "pending_approvals": len(approvals),
                "evolutions": len(self.db.list_evolutions(limit=1000)),
                "messages": self.db.stats().get("messages", 0),
                "artifacts": len(artifacts),
                "handoffs": len([e for e in self.db.list_events(limit=500) if e.get("type") == "agent.handoff"]),
            },
            "usage": usage,
            "projects": [p.model_dump() for p in projects[:12]],
            "agents": [
                {
                    "agent_id": a.agent_id, "name": a.name, "role": a.role, "department": a.department,
                    "emoji": a.emoji, "color": a.color, "status": a.status, "version": a.version,
                    "score": a.metrics.score, "turns": a.metrics.turns, "lessons": len(a.learned_notes),
                    "is_ceo": a.is_ceo,
                }
                for a in agents
            ],
            "tasks": [t.model_dump() for t in tasks[:20]],
            "decisions": [d.model_dump() for d in decisions[:10]],
            "approvals": [a.model_dump() for a in approvals],
            "events": events,
            "artifacts": artifacts[:10],
            "errors": problems,
            "warnings": [
                {"type": "quality.review", "decision_id": d.decision_id, "topic": d.topic}
                for d in decisions if d.conflict
            ][:10],
            "intents": {
                p.project_id: self.engine.tracker.project_summary(p.project_id) for p in projects[:8]
            },
            "running": self.running_projects(),
        }

    # ================================================================ reports
    def project_report(self, project_id: str) -> Dict[str, Any]:
        project = self.get_project(project_id)
        tasks = [Task(**row) for row in self.db.list_tasks(project_id)]
        decisions = [Decision(**row) for row in self.db.list_decisions(project_id)]
        artifacts = self.db.list_artifacts(project_id)
        usage = self.db.list_usage(project_id=project_id, limit=200)
        return {
            "project": project.model_dump(),
            "tasks": [t.model_dump() for t in tasks],
            "decisions": [d.model_dump() for d in decisions],
            "artifacts": artifacts,
            "events": self.db.list_events(project_id, limit=200),
            "intents": self.engine.tracker.project_summary(project_id),
            "usage": {
                "records": usage,
                "tokens_in": sum(u.get("tokens_in", 0) for u in usage),
                "tokens_out": sum(u.get("tokens_out", 0) for u in usage),
                "cost_usd": round(sum(u.get("cost_usd", 0.0) for u in usage), 6),
            },
            "evolution": [e.model_dump() for e in self.evolution.history()
                          if e.project_id == project_id],
            "conflicts": [
                {"decision_id": d.decision_id, "topic": d.topic,
                 "stances": d.stances, "resolution": d.resolution}
                for d in decisions if d.conflict
            ],
        }

    # ============================================================== backups
    def backup(self, target: Optional[Path] = None) -> Path:
        target = target or (self.settings.data_dir / "backups" /
                            f"company-{time.strftime('%Y%m%d-%H%M%S')}.db")
        return self.db.backup_to(target)

    def restore(self, source: Path) -> None:
        """Restore a backup snapshot into the running company."""
        self.db.restore_from(Path(source))


_service: Optional[CompanyService] = None


def get_service() -> CompanyService:
    global _service
    if _service is None:
        _service = CompanyService()
    return _service


def reset_service() -> None:
    global _service
    _service = None
