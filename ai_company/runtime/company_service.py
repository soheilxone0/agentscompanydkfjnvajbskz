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
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from ..core.activity import track_operation
from ..core.bus import get_bus
from ..core.collaboration import (UNLIMITED, BudgetState, CollaborationEngine, GuardrailError,
                                  ModelRunError, get_engine)
from ..core.config import Settings, get_settings
from ..core.db import Database, get_db
from ..core.knowledge import get_knowledge
from ..core.llm import MAX_LLM_CALL_SECONDS
from ..core.security import AccessDenied, AgentGuard, FounderAuth
from ..models import (
    AgentProfile, AgentStatus, ApprovalRequest, Decision, DecisionStatus, Message, ModelConfig, Project,
    ProjectStatus, Room, Stance, Task, TaskStatus, now_ts,
)
from ..org.directory import AgentDirectory, DirectoryError, get_directory
from ..org.evolution import EvolutionEngine

logger = logging.getLogger(__name__)


class RunHandle(BaseModel):
    project_id: str
    status: str = "scheduled"
    started_at: int = Field(default_factory=now_ts)


class ProjectRunningError(RuntimeError):
    """A project already has an in-process execution."""


class ProjectConfigurationError(ValueError):
    """An explicitly safe configuration or lifecycle conflict for a new run."""


class ProjectExecutionError(RuntimeError):
    """A sanitized execution failure that may be returned to the founder."""


def _public_execution_error(exc: Exception) -> str:
    # Only our own explicitly sanitized errors may cross the API/history
    # boundary. Arbitrary adapter, filesystem or provider exception text may
    # contain credentials, private paths, or untrusted response bodies.
    from ..core.vault import VaultError
    from .workspace_agents import WorkspaceAgentsError
    from .workspace_bridge import WorkspaceBridgeError
    if isinstance(exc, (GuardrailError, ModelRunError, VaultError, WorkspaceAgentsError, WorkspaceBridgeError)):
        return str(exc)[:300]
    return f"Unexpected execution error ({type(exc).__name__})"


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
        from ..core.resource_limits import ResourceController
        self.resources = ResourceController(self.db, self.settings)
        # Every model adapter built with this DB uses the same cooperative gate.
        self.db.resource_controller = self.resources
        self.auth = FounderAuth(self.settings)
        from ..core.activity import get_activity_tracker
        self.activity_tracker = get_activity_tracker()
        self.guard = AgentGuard(self.settings)
        self.evolution = self.engine.evolution
        # Project intake and the explicit study UI share the same durable
        # cursor/ownership records and in-process task registry.
        from ..core.document_study import DocumentStudy
        self.document_study = DocumentStudy(self, self.settings)
        self.engine.document_study = self.document_study
        self._runs: Dict[str, asyncio.Task] = {}
        self._budgets: Dict[str, Any] = {}
        self._workspace_runtimes: Dict[str, Any] = {}

    # ================================================================= projects
    def create_project(self, *, goal: str, name: Optional[str] = None,
                       constraints: Optional[List[str]] = None,
                       team: Optional[List[str]] = None,
                       goals: Optional[List[Any]] = None,
                       execution_mode: str = "local", workflow_mode: str = "flat", persist: bool = True,
                       budget: Optional[Dict[str, Any]] = None,
                       metadata: Optional[Dict[str, Any]] = None) -> Project:
        if not goal or not goal.strip():
            raise ValueError("goal is required")
        from ..core.evaluation import normalize_goals
        from .workspace_agents import MODE
        if execution_mode not in {"local", MODE}:
            raise ValueError("Unsupported project execution mode")
        if workflow_mode not in {"flat", "departmental"}:
            raise ValueError("Unsupported workflow mode")
        if workflow_mode == "departmental" and execution_mode != "local":
            raise ValueError("Departmental workflows currently require the local runtime")
        selected = list(dict.fromkeys(team or []))
        for agent_id in selected:
            agent = self.directory.try_get(agent_id)
            if not agent or agent.is_ceo or agent.status != AgentStatus.ACTIVE:
                raise ValueError(f"Team member '{agent_id}' is not an active specialist")
        project = Project(
            name=(name or "").strip(),
            goal=goal.strip(),
            constraints=constraints or [],
            team=selected, goals=normalize_goals(goals or []),
            metadata={**(metadata or {}),
                      "execution_mode": execution_mode, "workflow_mode": workflow_mode},
            budget=self._project_budget_override(budget),
        )
        if persist:
            self.db.save_project(project)
        return project

    def list_projects(self) -> List[Project]:
        return [Project(**row) for row in self.db.list_projects()]

    def get_project(self, project_id: str) -> Project:
        row = self.db.get_project(project_id)
        if not row:
            raise KeyError(f"Unknown project {project_id}")
        return Project(**row)

    def pause_project(self, project_id: str) -> Project:
        if not self.is_running(project_id):
            raise ValueError("Project has no active run to pause")
        project = Project(**self.db.pause_project(project_id, now_ts()))
        budget = self._budgets.get(project_id)
        if budget is not None:
            budget.pause()
        return project

    def resume_project(self, project_id: str) -> Project:
        if not self.is_running(project_id):
            raise ValueError("The paused run is no longer active in this server process")
        project = Project(**self.db.resume_project(project_id, now_ts()))
        budget = self._budgets.get(project_id)
        if budget is not None:
            budget.resume()
        return project

    def cancel_project(self, project_id: str, *, active_only: bool = False) -> Project:
        # Cancellation is terminal; unlike pause it also tears down the worker.
        project = Project(**self.db.cancel_project(project_id, now_ts(), active_only=active_only))
        task = self._runs.get(project_id)
        if task and not task.done():
            task.cancel()
        return project

    # A project that stopped for founder attention must be closable by that
    # founder. Without this, REVIEW and AWAITING_APPROVAL were dead ends: the
    # run had finished, /resume only accepts a paused live run, and no endpoint
    # could record the founder's decision, so the work sat there forever.
    _FOUNDER_CLOSEABLE = {ProjectStatus.REVIEW, ProjectStatus.AWAITING_APPROVAL}

    def record_founder_decision(self, project_id: str, *, approve: bool, note: str = "") -> Project:
        """Close a project that stopped waiting for the founder.

        Approving records COMPLETED; rejecting records FAILED. Both keep the
        report, the artifacts and the stop reason intact, and the decision is
        written into the project so the record shows who closed it and why.
        """
        try:
            project = self.get_project(project_id)
        except KeyError:
            raise
        if project.status not in self._FOUNDER_CLOSEABLE:
            raise ValueError(
                f"Project is {project.status.value}; only a project waiting for the founder "
                f"({', '.join(sorted(s.value for s in self._FOUNDER_CLOSEABLE))}) can be closed this way")
        if self.is_running(project_id):
            raise ValueError("The project is still running; pause or cancel it first")
        clean_note = (note or "").strip()[:500]
        project.status = ProjectStatus.COMPLETED if approve else ProjectStatus.FAILED
        project.metadata["founder_decision"] = {
            "approve": bool(approve), "note": clean_note, "at": now_ts(),
            "was": project.stop_reason or "",
        }
        project.updated_at = now_ts()
        project.stop_reason = (
            f"Founder accepted the delivered work. {clean_note}".strip() if approve
            else f"Founder rejected the delivered work. {clean_note}".strip()
        )[:300]
        if not self.db.save_project(project):
            raise ValueError("The project changed while the decision was being recorded")
        return project

    # ==================================================================== runs
    def _project_budget_override(self, requested: Optional[Dict[str, Any]]) -> Dict[str, int]:
        """The four caps a project starts with.

        A founder asking for an open-ended run sends ``-1`` (UNLIMITED) for the
        dimensions they do not want bounded. Anything omitted keeps the server
        default, and a zero is rejected here rather than silently becoming a
        default that hides a typo.
        """
        caps = dict(self.resources.project_budget())
        for key in ("max_rounds", "max_turns", "max_seconds", "max_tokens"):
            if not requested or key not in requested or requested[key] is None:
                continue
            value = int(requested[key])
            if value == 0:
                raise ValueError(f"{key}=0 means no work at all; use -1 for no limit")
            if value < UNLIMITED:
                raise ValueError(f"{key} cannot be less than {UNLIMITED}")
            caps[key] = value
        # No dimension is forced to stay bounded: a founder who asks for an
        # entirely open-ended run gets one. Cancel, pause and the founder's own
        # stop action are the boundary, and none of them depends on these caps.
        return caps

    def budget_for(self, project: Project) -> BudgetState:
        budget = project.budget or {}
        def limit(key: str, default: int) -> int:
            # A deliberate zero must not silently become the server default.
            value = budget.get(key)
            return int(default if value is None else value)
        return BudgetState(
            max_rounds=limit("max_rounds", self.settings.max_rounds),
            max_turns=limit("max_turns", self.settings.max_turns),
            max_seconds=limit("max_seconds", self.settings.max_seconds),
            max_tokens=limit("max_tokens", self.settings.max_tokens_budget),
        )

    def _claim_workspace_run(self, project: Project) -> Optional[str]:
        from .workspace_agents import MODE, configuration_error
        if project.metadata.get("execution_mode") != MODE:
            return None
        error = configuration_error(self.settings, self.db)
        if error:
            raise ProjectConfigurationError(error)
        if project.status != ProjectStatus.DRAFT:
            raise ProjectConfigurationError("Create a new project for each experimental Workspace run")
        run_id = uuid.uuid4().hex
        cursor = self.db.execute(
            "INSERT INTO workspace_agent_runs(project_id,run_id,state,started_at,finished_at) "
            "SELECT ?,?,'running',?,NULL WHERE EXISTS "
            "(SELECT 1 FROM projects WHERE project_id=? AND status='draft') "
            "ON CONFLICT(project_id) DO UPDATE SET run_id=excluded.run_id,state='running',started_at=excluded.started_at,finished_at=NULL "
            "WHERE workspace_agent_runs.state != 'running'", (project.project_id, run_id, now_ts(), project.project_id))
        if cursor.rowcount != 1:
            latest = self.db.get_project(project.project_id)
            if not latest or latest.get("status") != ProjectStatus.DRAFT.value:
                raise ProjectConfigurationError("Create a new project for each experimental Workspace run")
            raise ProjectRunningError("Workspace run already claimed; cancel an interrupted run before starting another")
        return run_id

    def _finish_workspace_claim(self, project_id: str, run_id: Optional[str], state: str) -> None:
        if run_id:
            self.db.execute("UPDATE workspace_agent_runs SET state=?, finished_at=? "
                            "WHERE project_id=? AND run_id=? AND state='running'",
                            (state, now_ts(), project_id, run_id))

    @staticmethod
    def _require_fresh_document_run(project: Project) -> None:
        if ((project.metadata.get("ceo_intake") or {}).get("document_id")
                and project.status != ProjectStatus.DRAFT):
            raise ProjectConfigurationError(
                "Document intake was already started; inspect its report and use explicit continuation only when eligible")

    # Bounded retries for a project that stopped only because a wall-clock
    # or turn limit ran out. Unlimited runs still need an escape hatch: a
    # provider that is down must not be retried for a day.
    AUTO_CONTINUE_ATTEMPTS = 6
    AUTO_CONTINUE_BACKOFF = 5.0

    def _renewed_budget(self, project: Project, previous: BudgetState) -> BudgetState:
        """A fresh allowance for the next pass of an open-ended run.

        Counters restart because the previous pass ended; the unlimited
        dimensions stay unlimited, and a bounded dimension keeps its original
        value so the founder's cap still means something across passes.
        """
        fresh = self.budget_for(project)
        fresh.rounds = previous.rounds
        fresh.turns = previous.turns
        fresh.tokens = previous.tokens
        fresh.uncertain_reserved_tokens = previous.uncertain_reserved_tokens
        for name in ("max_turns", "max_seconds", "max_tokens"):
            if getattr(previous, name) == UNLIMITED:
                setattr(fresh, name, UNLIMITED)
        return fresh

    def _should_auto_continue(self, project: Project, budget: BudgetState) -> bool:
        """Resume automatically only when the *system* stopped a healthy run.

        A failure (provider error, guardrail, configuration) is never retried
        this way: silently repeating a failing call would bill the founder for
        something that did not work.
        """
        if not getattr(self.settings, "auto_continue", True):
            return False
        reason = (project.stop_reason or "").lower()
        if not any(marker in reason for marker in (
                "budget exhausted", "round budget", "turn budget", "time budget", "token budget")):
            return False
        if project.status not in {ProjectStatus.REVIEW, ProjectStatus.FAILED}:
            return False
        # Departmental stages save approved artifacts and reviewer state, but
        # they are intentionally not replayable. A budget stop must stay an
        # incomplete review rather than restarting the entire workflow.
        if project.metadata.get("workflow_mode") == "departmental":
            return False
        # A prompt that cannot fit the next model input is a context/input-size
        # failure, not a cumulative project allowance that a fresh pass can fix.
        if "token budget insufficient for the next model input" in reason:
            return False
        # Continue only when the dimension that actually stopped the run was
        # explicitly unlimited. Checking whether *any* cap was unlimited let a
        # 350k-token departmental job restart merely because its time/turn caps
        # were open-ended, then fail with "departmental runs are not replayed".
        if "token budget" in reason:
            return budget.max_tokens == UNLIMITED
        if "turn budget" in reason:
            return budget.max_turns == UNLIMITED
        if "time budget" in reason:
            return budget.max_seconds == UNLIMITED
        if "round budget" in reason:
            return budget.max_rounds == UNLIMITED
        # An unclassified "budget exhausted" message does not identify which
        # allowance ended, so it is not safe to renew automatically.
        return False

    async def run_project_async(self, project: Project, request_text: Optional[str] = None,
                                plan: Optional[Dict[str, Any]] = None,
                                workspace_run_id: Optional[str] = None) -> Project:
        from .workspace_agents import MODE, WorkspaceAgentRun
        # Document work is either an initial draft or a separately authorized
        # pre-plan continuation that has been reset to draft. In particular a
        # flat project awaiting approval must never re-enter planning through
        # this general execution path. Check the stored status as well as the
        # caller's snapshot before doing anything that could mutate the project.
        if (project.metadata.get("ceo_intake") or {}).get("document_id"):
            self._require_fresh_document_run(project)
            self._require_fresh_document_run(self.get_project(project.project_id))
        budget = self.budget_for(project)
        self._budgets[project.project_id] = budget
        if (self.db.get_project(project.project_id) or {}).get("status") == ProjectStatus.PAUSED.value:
            budget.pause()
        request_text = request_text or project.goal
        if project.metadata.get("execution_mode") == MODE and workspace_run_id is None:
            workspace_run_id = self._claim_workspace_run(project)
        claim_state = "failed"
        try:
            # Zero fails closed (no allowance at all). UNLIMITED (-1) is the
            # founder's explicit open-ended run and is allowed on turns, time
            # and tokens. A negative value other than the sentinel is a mistake.
            caps = {"max_rounds": budget.max_rounds, "max_turns": budget.max_turns,
                    "max_seconds": budget.max_seconds, "max_tokens": budget.max_tokens}
            for name, value in caps.items():
                if value < 0 and value != UNLIMITED:
                    raise GuardrailError(f"Project budget {name} cannot be negative")
                if value == 0:
                    raise GuardrailError("Project budgets must all be positive; use -1 for no limit")

            if plan is not None and (project.metadata.get("ceo_intake") or {}).get("document_id"):
                raise GuardrailError("A supplied plan cannot bypass founder document processing")
            try:
                async with track_operation(
                        "wait_for_model_capacity", project_id=project.project_id,
                        timeout_seconds=MAX_LLM_CALL_SECONDS):
                    await budget.wait_for(self.resources.wait_for_capacity(), timeout=MAX_LLM_CALL_SECONDS)
            except asyncio.TimeoutError as exc:
                if budget.seconds_left() <= 0:
                    reason = "Resource limits blocked the project until its time budget expired"
                else:
                    reason = (f"Resource limits blocked the project for {MAX_LLM_CALL_SECONDS:g}s; "
                              "no model request was sent")
                raise GuardrailError(reason) from exc
            if workspace_run_id:
                runtime = WorkspaceAgentRun(self, project, budget, workspace_run_id)
                self._workspace_runtimes[project.project_id] = runtime
                try:
                    # Pause time is excluded from the shared execution deadline.
                    result = await budget.wait_for(runtime.run(request_text, supplied_plan=plan))
                except asyncio.TimeoutError as exc:
                    budget.stop_reason = f"time budget exhausted ({budget.max_seconds}s)"
                    raise GuardrailError(budget.stop_reason) from exc
            elif project.metadata.get("workflow_mode") == "departmental":
                from .departmental import DepartmentalRun
                result = await DepartmentalRun(self, project, budget).run(request_text, plan=plan)
            else:
                result = await self.engine.run_project(project, request_text, plan=plan, budget=budget)
            # An open-ended run that stopped on a wall-clock or turn limit is
            # continued, not failed. Each attempt gets a fresh allowance, so a
            # 24-hour job can finish however many passes it needs; the number of
            # automatic resumes is bounded so a broken provider is not retried
            # forever, and only exhaustion (never an error) reaches this path.
            continues = 0
            while (self._should_auto_continue(result, budget)
                   and continues < self.AUTO_CONTINUE_ATTEMPTS):
                continues += 1
                await get_bus().publish(
                    "project.continuing", project_id=project.project_id,
                    message=f"Continuing without limits (pass {continues + 1}) after: {result.stop_reason}"[:300])
                await asyncio.sleep(min(60.0, self.AUTO_CONTINUE_BACKOFF * continues))
                budget = self._renewed_budget(project, budget)
                self._budgets[project.project_id] = budget
                current = self.get_project(project.project_id)
                current.status = ProjectStatus.RUNNING
                current.stop_reason = ""
                current.metadata.setdefault("auto_continue", []).append(
                    {"pass": continues + 1, "after": result.stop_reason[:200], "at": now_ts()})
                self.db.save_project(current)
                project = current
                if plan is not None and project.metadata.get("execution_mode") == MODE:
                    runtime = WorkspaceAgentRun(self, project, budget, workspace_run_id or "")
                    self._workspace_runtimes[project.project_id] = runtime
                    result = await runtime.run(request_text, supplied_plan=plan)
                elif project.metadata.get("workflow_mode") == "departmental":
                    from .departmental import DepartmentalRun
                    result = await DepartmentalRun(self, project, budget).run(request_text, plan=plan)
                else:
                    result = await self.engine.run_project(project, request_text, plan=plan, budget=budget)
            if result.status not in {ProjectStatus.PLANNING, ProjectStatus.RUNNING}:
                self.db.finish_paused_project(result)
            claim_state = "completed" if result.status == ProjectStatus.COMPLETED else "failed"
            return result
        except asyncio.CancelledError:
            claim_state = "cancelled"
            current = self.get_project(project.project_id)
            if current.status != ProjectStatus.CANCELLED:
                self.db.cancel_project(project.project_id, now_ts(), reason="cancelled")
            raise
        except Exception as exc:
            failed = self.get_project(project.project_id)
            if failed.status == ProjectStatus.CANCELLED:
                claim_state = "cancelled"
                raise asyncio.CancelledError from exc
            was_paused = failed.status == ProjectStatus.PAUSED
            failed.status = ProjectStatus.FAILED
            failed.metadata.pop("pause_resume_status", None)
            public_error = _public_execution_error(exc)
            failed.stop_reason = f"error: {public_error}"[:300]
            failed.usage = budget.snapshot()
            failed.updated_at = now_ts()
            if workspace_run_id:
                saved = (self.db.finish_paused_project(failed) if was_paused
                         else self.db.save_claimed_project(failed, workspace_run_id))
                if not saved:
                    if self.get_project(project.project_id).status == ProjectStatus.CANCELLED:
                        claim_state = "cancelled"
                        raise asyncio.CancelledError from exc
                    raise ProjectExecutionError("Workspace run claim was lost; failure could not be saved") from None
            else:
                saved = self.db.finish_paused_project(failed) if was_paused else self.db.save_project(failed)
                if not saved:
                    claim_state = "cancelled"
                    raise asyncio.CancelledError from exc
            await get_bus().publish("project.failed", project_id=project.project_id,
                                    message=failed.stop_reason)
            raise ProjectExecutionError(public_error) from None
        finally:
            self._workspace_runtimes.pop(project.project_id, None)
            self._budgets.pop(project.project_id, None)
            self._finish_workspace_claim(project.project_id, workspace_run_id, claim_state)

    def start_project(self, project_id: str, request_text: Optional[str] = None) -> RunHandle:
        """Launch a project run in the background (non-blocking for the UI)."""
        project = self.get_project(project_id)
        if project.status == ProjectStatus.CANCELLED:
            raise ProjectConfigurationError("Cancelled projects cannot be restarted; create a new project")
        if self.is_running(project_id):
            return RunHandle(project_id=project_id, status="already_running")
        if project.status == ProjectStatus.PAUSED:
            raise ProjectRunningError("Project is paused; use the explicit resume action")
        self._require_fresh_document_run(project)
        if project.status in {ProjectStatus.RUNNING, ProjectStatus.PLANNING}:
            return RunHandle(project_id=project_id, status="already_running")
        workspace_run_id = self._claim_workspace_run(project)

        async def _runner():
            try:
                await self.run_project_async(project, request_text, workspace_run_id=workspace_run_id)
            except asyncio.CancelledError:
                logger.info("Project %s cancelled", project_id)
                raise
            except Exception as exc:  # already recorded by run_project_async
                logger.error("Project %s failed (%s)", project_id, type(exc).__name__)

        task = asyncio.create_task(_runner())
        self._runs[project_id] = task

        def _cleanup(finished: asyncio.Task) -> None:
            # A task cancelled before its coroutine first runs never enters its
            # try/finally. A done callback also releases that run's claim and
            # must not remove a newer task for the same project.
            try:
                self._finish_workspace_claim(project_id, workspace_run_id, "cancelled")
            except Exception as exc:
                logger.error("Project cleanup failed (%s)", type(exc).__name__)
            finally:
                if self._runs.get(project_id) is finished:
                    self._runs.pop(project_id, None)

        task.add_done_callback(_cleanup)
        return RunHandle(project_id=project_id, status="running")

    async def run_project_blocking(self, project_id: str, request_text: Optional[str] = None,
                                   plan: Optional[Dict[str, Any]] = None) -> Project:
        project = self.get_project(project_id)
        if project.status == ProjectStatus.CANCELLED:
            raise ProjectConfigurationError("Cancelled projects cannot be restarted; create a new project")
        if self.is_running(project_id):
            raise ProjectRunningError("Project is already running")
        if project.status == ProjectStatus.PAUSED:
            raise ProjectRunningError("Project is paused; use the explicit resume action")
        self._require_fresh_document_run(project)
        if project.status in {ProjectStatus.RUNNING, ProjectStatus.PLANNING}:
            raise ProjectRunningError("Project is already running")
        workspace_run_id = self._claim_workspace_run(project)
        task = asyncio.current_task()
        if task:
            self._runs[project_id] = task
        try:
            return await self.run_project_async(project, request_text, plan=plan,
                                                workspace_run_id=workspace_run_id)
        finally:
            self._finish_workspace_claim(project_id, workspace_run_id, "cancelled")
            if self._runs.get(project_id) is task:
                self._runs.pop(project_id, None)

    def is_running(self, project_id: str) -> bool:
        task = self._runs.get(project_id)
        return bool(task and not task.done())

    def running_projects(self) -> List[str]:
        return [pid for pid, task in self._runs.items() if not task.done()]

    def activity_snapshot(self, project_id: Optional[str] = None) -> Dict[str, Any]:
        """Current local calls plus durable progress; never infer a busy agent."""
        ids = [project_id] if project_id else self.running_projects()
        if not project_id:
            # Keep a bounded stream of the latest persisted statuses visible,
            # including completed/cancelled work after its task disappears.
            # This is status history, not a claim that terminal work is active.
            recent = self.db.query(
                "SELECT project_id FROM projects ORDER BY updated_at DESC LIMIT 20")
            ids.extend(row["project_id"] for row in recent if row["project_id"] not in ids)
        projects = []
        for pid in ids:
            try:
                project = self.get_project(pid)
            except KeyError:
                # An unscoped dashboard snapshot can race project removal; an
                # explicitly requested unknown project is still a 404.
                if project_id:
                    raise
                continue
            processing = project.metadata.get("ceo_document_processing") or {}
            intake = project.metadata.get("ceo_intake") or {}
            study = None
            if intake.get("document_id"):
                rows = self.db.query(
                    "SELECT s.study_id FROM document_studies s LEFT JOIN knowledge_docs d ON d.doc_id=s.doc_id "
                    "WHERE s.doc_id=? AND s.project_id=? AND s.agent_id=? "
                    "ORDER BY (s.index_generation=d.index_generation) DESC,s.rowid DESC LIMIT 1",
                    (intake["document_id"], pid, self.directory.get_ceo().agent_id))
                if rows:
                    saved = self.document_study.get(rows[0]["study_id"], include_batches=False)
                    study = {key: saved.get(key) for key in ("status", "cursor", "total_chunks", "batches",
                              "index_current", "retry_state", "retry_reason", "automatic_retries", "last_error")}
                else:
                    doc = self.db.get_knowledge_doc(intake["document_id"]) or {}
                    study = {"status": "not_started", "cursor": 0, "total_chunks": doc.get("chunks", 0),
                             "batches": 0}
            projects.append({"project_id": pid, "name": project.name, "status": project.status.value,
                             "running": self.is_running(pid), "phase": processing.get("phase"),
                             "stop_reason": project.stop_reason, "study": study,
                             "synthesis": {"level": processing.get("synthesis_level"),
                                           "group": processing.get("synthesis_group"),
                                           "groups": processing.get("synthesis_groups"),
                                           "retry": processing.get("synthesis_retry")}})
        return {"active": self.activity_tracker.snapshot(project_id), "projects": projects,
                "sampled_at": now_ts()}


    def clear_interrupted_document_permissions(self) -> int:
        """Revoke one-run retry consent at startup; a restart needs fresh consent."""
        cleared = 0
        with self.db.transaction() as conn:
            rows = conn.execute("SELECT project_id,data FROM projects").fetchall()
            for row in rows:
                project = Project(**json.loads(row["data"]))
                processing = project.metadata.get("ceo_document_processing") or {}
                if "auto_retry_once" not in processing:
                    continue
                processing.pop("auto_retry_once", None)
                project.metadata["ceo_document_processing"] = processing
                project.updated_at = now_ts()
                conn.execute("UPDATE projects SET data=?,updated_at=? WHERE project_id=?",
                             (self.db.dump(project), project.updated_at, project.project_id))
                cleared += 1
        return cleared

    def document_resume_problem(self, project: Project) -> str:
        """Only resume local intake before any potentially billable plan/work.

        This is deliberately not a general project replay mechanism. A crash
        after planning began remains ambiguous and requires a new project.
        """
        intake = project.metadata.get("ceo_intake") or {}
        if not intake.get("document_id") or project.metadata.get("execution_mode") != "local":
            return "Only local founder-document intake can be continued here"
        if project.status not in {ProjectStatus.FAILED, ProjectStatus.PLANNING}:
            return "Only failed or interrupted document intake can be continued"
        if self.is_running(project.project_id):
            return "Project is still running"
        phase = (project.metadata.get("ceo_document_processing") or {}).get("phase")
        if phase == "queued" and not intake.get("full_text_workflow_version"):
            phase = None  # legacy records carry no durable evidence about the new pre-plan phase
        if phase is None and not intake.get("full_text_workflow_version"):
            # Older builds did not persist the pre-call phase. Only their
            # explicit readiness/startup failures demonstrate that planning
            # was not reached; absence of a usage record alone proves nothing.
            known_early_stop = (project.status == ProjectStatus.FAILED and
                                ("readiness" in project.stop_reason.lower() or
                                 "project could not be started" in project.stop_reason.lower()))
            if not known_early_stop:
                return "Planning state of this older project is uncertain; create a new project rather than replay it"
        if phase not in {None, "queued", "studying", "synthesizing", "ready_to_plan", "resume_requested"}:
            return "Planning or later work already began; create a new project rather than replay it"
        if project.metadata.get("ceo_staffing") or self.db.list_tasks(project.project_id):
            return "Planning or staffing already began; create a new project rather than replay it"
        if self.db.query("SELECT 1 FROM usage WHERE project_id=? AND json_extract(data,'$.kind') IN ('plan','workspace_plan') LIMIT 1",
                         (project.project_id,)):
            return "A planning call was already recorded; create a new project rather than replay it"
        if self.db.query("SELECT 1 FROM messages WHERE project_id=? AND json_extract(data,'$.sender_kind')='agent' LIMIT 1",
                         (project.project_id,)):
            return "Agent work already began; create a new project rather than replay it"
        if self.db.query("SELECT 1 FROM document_studies WHERE project_id=? AND doc_id=? AND status='running' LIMIT 1",
                         (project.project_id, intake["document_id"])):
            return "Document study is still running"
        ceo = self.directory.get_ceo()
        from ..core.document_study import StudyError
        try:
            self.document_study._authorize(intake["document_id"], ceo.agent_id, project.project_id)
        except StudyError:
            return "The saved document or active CEO is unavailable; inspect the project and document"
        state = self.engine.readiness.status(ceo)
        if state["status"] == "running":
            return "CEO readiness assessment is still running; inspect its recovery deadline"
        if self.engine.readiness._requires_explicit_retry(state.get("latest") or {}):
            return "Inspect and explicitly retry CEO readiness before continuing this project"
        return ""

    def resume_document_project(self, project_id: str, *, use_current_budget: bool = False,
                                auto_retry: bool = False) -> RunHandle:
        """Explicitly start a new bounded intake run using the saved source.

        Completed study batches and synthesis steps are retained. An uncertain
        last call may have been billed and is repeated only after this action.
        """
        current_budget = self.resources.project_budget() if use_current_budget else None
        with self.db.transaction() as conn:
            row = conn.execute("SELECT data,status FROM projects WHERE project_id=?", (project_id,)).fetchone()
            if not row:
                raise KeyError(f"Unknown project {project_id}")
            project = Project(**json.loads(row["data"]))
            problem = self.document_resume_problem(project)
            if problem:
                raise ProjectConfigurationError(problem)
            project.status = ProjectStatus.DRAFT
            project.stop_reason = ""
            project.updated_at = now_ts()
            project.metadata.setdefault("ceo_document_processing", {}).update(
                phase="resume_requested", explicit_resume=True, auto_retry_once=bool(auto_retry))
            if current_budget is not None:
                project.budget = current_budget
            conn.execute("UPDATE projects SET data=?,status=?,updated_at=? WHERE project_id=? AND status=?",
                         (self.db.dump(project), project.status.value, project.updated_at, project_id, row["status"]))
        try:
            return self.start_project(project_id)
        except BaseException:
            # Keep the saved document recoverable if scheduling itself fails.
            project.status = ProjectStatus.FAILED
            project.stop_reason = "Could not schedule document continuation; inspect and retry explicitly"
            project.metadata["ceo_document_processing"].pop("explicit_resume", None)
            project.updated_at = now_ts()
            self.db.execute("UPDATE projects SET data=?,status='failed',updated_at=? WHERE project_id=? AND status='draft'",
                            (self.db.dump(project), project.updated_at, project_id))
            raise

    # ============================================================== discussion
    async def _safe_turn(self, *args, **kwargs):
        try:
            return await self.engine.run_turn(*args, **kwargs)
        except Exception as exc:
            raise ProjectExecutionError(_public_execution_error(exc)) from None

    @staticmethod
    def _founder_targets(mentions: Optional[List[str]], eligible: set[str], default: str) -> List[str]:
        targets = list(dict.fromkeys(mentions or []))
        if any(agent_id not in eligible for agent_id in targets):
            raise ValueError("A mentioned agent is not a member of this room or project")
        return targets or [default]

    async def _respond_to_founder(self, project: Project, room: Room, message: Message,
                                  targets: List[str], text: str) -> None:
        # Follow-ups have their own budget so a finished project's exhausted
        # budget doesn't lock its room. Every mentioned member can be tried,
        # but explicit server turn/time limits and the configured direct token
        # budget apply (60k by default, subject to the server ceiling).
        # Cold assessments consume part of this same budget (up to two calls
        # per recipient); none of those costs are hidden from accounting.
        budget = BudgetState(max_rounds=1, max_turns=max(0, min(3 * len(targets), self.settings.max_turns)),
                             max_seconds=max(0, min(120, self.settings.max_seconds)),
                             max_tokens=self.resources.direct_token_budget(60_000))
        for index, agent_id in enumerate(targets):
            stop = budget.check()
            if stop:
                skipped = targets[index:]
                notice = f"No response was generated for {', '.join(skipped)}: {stop}."
                self.engine._system_message(room.room_id, notice, project_id=project.project_id,
                    metadata={"kind": "founder_reply_notice", "requested_agents": skipped,
                              "founder_message_id": message.message_id})
                await get_bus().publish("agent.unavailable", room_id=room.room_id,
                                        project_id=project.project_id, message=notice)
                break
            agent = self.directory.try_get(agent_id)
            if not agent or agent.status != AgentStatus.ACTIVE:
                notice = f"{agent_id} is unavailable or paused; no response was generated."
                self.engine._system_message(room.room_id, notice, project_id=project.project_id,
                    metadata={"kind": "founder_reply_notice", "requested_agents": [agent_id],
                              "founder_message_id": message.message_id})
                await get_bus().publish("agent.unavailable", room_id=room.room_id,
                                        project_id=project.project_id, message=notice)
                continue
            try:
                await self.engine.run_turn(
                    agent, project, room, instructions=text,
                    round_no=int((project.usage or {}).get("rounds", 0)) + 1,
                    budget=budget, purpose="turn", reply_to=message.message_id, update_project=False,
                )
            except Exception as exc:
                logger.warning("founder message turn failed for %s (%s)", agent_id, type(exc).__name__)
                notice = f"{agent_id} could not respond: {_public_execution_error(exc)}"
                self.engine._system_message(room.room_id, notice, project_id=project.project_id,
                    metadata={"kind": "founder_reply_notice", "requested_agents": [agent_id],
                              "founder_message_id": message.message_id})
                await get_bus().publish("agent.error", room_id=room.room_id,
                                        project_id=project.project_id, message=notice)

    async def founder_message(self, project_id: str, text: str,
                              mentions: Optional[List[str]] = None) -> Message:
        project = self.get_project(project_id)
        if project.status == ProjectStatus.CANCELLED:
            raise ValueError("Project is cancelled; create a new project to continue")
        if project.status == ProjectStatus.PAUSED:
            raise ValueError("Project is paused; resume it before sending messages")
        from .workspace_agents import MODE, WorkspaceAgentsError
        if project.metadata.get("execution_mode") == MODE:
            runtime = self._workspace_runtimes.get(project_id)
            if not runtime:
                raise ValueError("Workspace agents are not running; start a new project to continue")
            try:
                return await runtime.post_founder_message(text, mentions or [])
            except WorkspaceAgentsError as exc:
                raise ValueError(str(exc)) from exc
        targets = self._founder_targets(mentions, set(project.team) | {project.ceo_id or "ceo"},
                                        project.ceo_id or "ceo")
        if not project.room_id:
            room = Room(name=f"Room · {project.name}", kind="channel", project_id=project_id,
                        topic=project.goal, members=list(dict.fromkeys(project.team + [project.ceo_id or "ceo"])))
            self.db.save_room(room)
            project.room_id = room.room_id
            if not self.db.save_project(project):
                raise ValueError("Project is cancelled; create a new project to continue")
        message = await self.engine.post_human_message(project.room_id, text, "founder", project_id, mentions)
        room = Room(**self.db.get_room(project.room_id))
        await self._respond_to_founder(project, room, message, targets, text)
        return message

    async def founder_room_message(self, project_id: str, room_id: str, text: str,
                                   mentions: Optional[List[str]] = None) -> Message:
        """Enter one project's departmental/board room and address its members."""
        project = self.get_project(project_id)
        if project.status == ProjectStatus.CANCELLED:
            raise ValueError("Project is cancelled; create a new project to continue")
        if project.status == ProjectStatus.PAUSED:
            raise ValueError("Project is paused; resume it before sending messages")
        row = self.db.get_room(room_id)
        if not row or row.get("project_id") != project_id:
            raise KeyError("Room not found in this project")
        from .workspace_agents import MODE
        if project.metadata.get("execution_mode") == MODE:
            # The console posts to the room-specific endpoint. Relaying the
            # Workspace room through the local engine would create an invisible
            # parallel conversation and bypass the run's shared budget.
            if room_id != project.room_id:
                raise ValueError("Only the active Workspace project room can relay founder messages")
            return await self.founder_message(project_id, text, mentions)
        room = Room(**row)
        stage = next((s for s in (project.metadata.get("departmental") or {}).get("stages", [])
                      if s.get("room_id") == room_id), {})
        targets = self._founder_targets(mentions, set(room.members) & (set(project.team) | {project.ceo_id or "ceo"}),
                                        stage.get("manager") or project.ceo_id or "ceo")
        message = await self.engine.post_human_message(room_id, text, "founder", project_id, mentions)
        # Founder conversation does not alter a completed unit's review status.
        await self._respond_to_founder(project, room, message, targets, text)
        return message

    def transcript(self, project_id: str, limit: int = 200) -> List[Message]:
        project = self.get_project(project_id)
        if not project.room_id:
            return []
        return self.engine.room_transcript(project.room_id, limit=limit)

    async def ask_agent(self, project_id: str, agent_id: str, question: str) -> Message:
        """Founder asks a specific agent a question inside the project room."""
        project = self.get_project(project_id)
        if project.status == ProjectStatus.CANCELLED:
            raise ValueError("Project is cancelled; create a new project to continue")
        if project.status == ProjectStatus.PAUSED:
            raise ValueError("Project is paused; resume it before sending messages")
        from .workspace_agents import MODE
        if project.metadata.get("execution_mode") == MODE:
            raise ValueError("Use the project message endpoint with a mention for Workspace agent runs")
        if agent_id not in project.team:
            raise ValueError("Agent is not a member of this project")
        agent = self.directory.get(agent_id)
        if not project.room_id:
            raise ValueError("Project has no collaboration room yet")
        room = Room(**self.db.get_room(project.room_id))
        question_message = await self.engine.post_human_message(room.room_id, f"@{agent_id} {question}", "founder", project_id)
        # Each founder follow-up has a fresh, small budget; the finished project's
        # budget must not make its room permanently unusable.
        budget = BudgetState(max_rounds=1, max_turns=max(0, min(3, self.settings.max_turns)),
                             max_seconds=max(0, min(120, self.settings.max_seconds)),
                             max_tokens=self.resources.direct_token_budget(20_000))
        outcome = await self._safe_turn(
            agent, project, room, instructions=question,
            round_no=int((project.usage or {}).get("rounds", 0)) + 1, budget=budget,
            purpose="turn", reply_to=question_message.message_id, update_project=False,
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

        message = MessageModel(room_id=room_id, sender_id=sender, sender_kind="external",
                               text=text, intent="interject", metadata={"source": "openagents", "untrusted": True})
        self.db.save_message(message)
        return message

    async def consult_in_room(self, agent_id: str, room: Room, question: str,
                              project_id: Optional[str] = None) -> Message:
        """One agent answer inside an existing room (used by the OpenAgents bridge)."""
        agent = self.directory.get(agent_id)
        budget = BudgetState(max_rounds=1, max_turns=max(0, min(3, self.settings.max_turns)),
                             max_seconds=max(0, min(180, self.settings.max_seconds)),
                             max_tokens=self.resources.direct_token_budget(30_000))
        project = Project(project_id=project_id or f"room_{room.room_id}", name=room.name,
                          goal=(room.topic or question)[:400], team=[agent_id],
                          room_id=room.room_id)
        outcome = await self._safe_turn(
            agent, project, room, instructions=question, round_no=1, budget=budget, purpose="turn",
        )
        return outcome.message

    async def consult(self, agent_id: str, question: str) -> Message:
        """A one-off question to one agent, no project required."""
        agent = self.directory.get(agent_id)
        # Use a separate kind and per-agent history: the untrusted legacy
        # OpenAgents event sink can create lab channels, but cannot inject into
        # these consultation rooms by guessing a channel name.
        name = f"Consultation · {agent_id}"
        row = next((r for r in self.db.list_rooms() if r.get("kind") == "dm" and r.get("name") == name), None)
        room = Room(**row) if row else Room(name=name, kind="dm", members=[agent_id])
        if not row:
            self.db.save_room(room)
        budget = BudgetState(
            max_rounds=1, max_turns=max(0, min(3, self.settings.max_turns)),
            max_seconds=max(0, min(120, self.settings.max_seconds)),
            max_tokens=self.resources.direct_token_budget(20_000),
        )
        project = Project(project_id=f"consult_{agent_id}", name="Consultation",
                          goal=question[:400], team=[agent_id], room_id=room.room_id)
        human = await self.engine.post_human_message(room.room_id, question, "founder")
        outcome = await self._safe_turn(
            agent, project, room, instructions=question, round_no=1, budget=budget, purpose="turn",
            reply_to=human.message_id,
        )
        return outcome.message

    # ================================================================ approval
    def request_approval(self, project_id: str, *, action: str, summary: str,
                         requested_by: str = "ceo", payload: Optional[Dict[str, Any]] = None) -> ApprovalRequest:
        project = self.get_project(project_id)
        if project.status == ProjectStatus.CANCELLED:
            raise ProjectConfigurationError("Cannot request an approval for a cancelled project")
        approval = ApprovalRequest(
            project_id=project_id, action=action, summary=summary, requested_by=requested_by,
            payload=payload or {},
        )
        if not self.db.save_approval(approval):
            raise ProjectConfigurationError("Cannot request an approval for a cancelled project")
        project.status = ProjectStatus.AWAITING_APPROVAL
        project.updated_at = now_ts()
        if not self.db.save_project(project):
            raise ProjectConfigurationError("Project was cancelled while the approval was requested")
        return approval

    def list_approvals(self, status: Optional[str] = None) -> List[ApprovalRequest]:
        return [ApprovalRequest(**row) for row in self.db.list_approvals(status)]

    def decide_approval(self, approval_id: str, *, approve: bool, note: str = "",
                        founder_token: Optional[str] = None) -> ApprovalRequest:
        self.auth.require_founder_or_session(founder_token)
        row = self.db.get_approval(approval_id)
        if not row:
            raise KeyError(f"Unknown approval {approval_id}")
        approval = ApprovalRequest(**row)
        project = self.get_project(approval.project_id)
        if project.status == ProjectStatus.CANCELLED:
            raise ProjectConfigurationError("Cannot decide an approval for a cancelled project")
        approval.status = "approved" if approve else "rejected"
        approval.decided_by = "founder"
        approval.note = note
        approval.decided_at = now_ts()
        if not self.db.save_approval(approval):
            raise ProjectConfigurationError("Cannot decide an approval for a cancelled project")

        decision_id = approval.payload.get("decision_id")
        decision_row = self.db.get_decision(decision_id) if decision_id else None
        if decision_row:
            decision = Decision(**decision_row)
            decision.status = DecisionStatus.APPROVED if approve else DecisionStatus.REJECTED
            decision.founder_decision = note
            self.db.save_decision(decision)
        if project.status == ProjectStatus.AWAITING_APPROVAL:
            pending = [a for a in self.list_approvals("pending") if a.project_id == project.project_id]
            approved_task = any(t.get("status") == TaskStatus.APPROVED.value for t in self.db.list_tasks(project.project_id))
            rejected = any(a.project_id == project.project_id for a in self.list_approvals("rejected"))
            if not pending:
                project.status = ProjectStatus.COMPLETED if not rejected and approved_task else ProjectStatus.REVIEW
        project.updated_at = now_ts()
        if not self.db.save_project(project):
            raise ProjectConfigurationError("Project was cancelled while the approval was decided")
        return approval

    # ================================================================= agents
    async def ensure_direct_agent(self, agent_id: str, project_id: Optional[str] = None) -> Dict[str, Any]:
        """Gate a founder-initiated model operation with its own bounded budget."""
        agent = self.directory.get(agent_id)
        project = self.get_project(project_id) if project_id else Project(
            project_id=f"readiness_{agent_id}", name="Readiness", goal=agent.mission or agent.role, team=[agent_id])
        budget = BudgetState(max_rounds=1, max_turns=max(0, min(2, self.settings.max_turns)),
                             max_seconds=max(0, min(120, self.settings.max_seconds)),
                             max_tokens=self.resources.direct_token_budget(30_000))
        return await self.engine.ensure_ready(agent_id, project, budget, record_project=False)

    def agent_detail(self, agent_id: str) -> Dict[str, Any]:
        agent = self.directory.get(agent_id)
        history = self.evolution.history(agent_id)
        intents = self.engine.tracker.agent_summary(agent_id)
        recent = [
            m for m in (Message(**row) for row in self.db.list_messages_by_sender(agent_id, limit=20))
        ]
        company = self.db.get_company() or {}
        from ..core.llm import resolve_model_config
        effective = resolve_model_config(self.settings, agent.model, company)
        return {
            "agent": agent.model_dump(),
            "effective_model": effective.model_dump(),
            "effective_output_tokens": effective.max_tokens or self.settings.llm_max_tokens,
            "shared_model_for_all": company.get("shared_model_for_all") is True,
            "readiness": self.engine.readiness.status(agent),
            "readiness_history": self.engine.readiness.history(agent_id),
            "intents": intents,
            "evolution": [h.model_dump() for h in history],
            "reflection_attempts": self.db.list_evolution_attempts(agent_id=agent_id),
            "recent_messages": [m.model_dump() for m in recent],
            "usage": self.db.agent_usage_totals(agent_id).get(agent_id, {"tokens_in": 0, "tokens_out": 0, "cost_usd": 0, "calls": 0}),
            "evaluations": self.db.list_evaluations(agent_id=agent_id),
            "knowledge": [d.model_dump() for d in self.knowledge.list_docs()
                          if d.scope in set(agent.knowledge_scopes) | {"shared", f"agent:{agent_id}"}
                          and (not d.allowed_agents or agent_id in d.allowed_agents)],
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
            "agent_usage": self.db.agent_usage_totals(),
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
        usage_totals = self.db.usage_totals(project_id=project_id)
        assessments = {aid: self.engine.readiness.get(assessment_id)
                       for aid, assessment_id in (project.metadata.get("readiness") or {}).items()}
        assessment_attempts = [json.loads(row["data"]) for row in self.db.query(
            "SELECT data FROM readiness_assessments WHERE project_id=? ORDER BY rowid DESC LIMIT 200", (project_id,))]
        intake = project.metadata.get("ceo_intake") or {}
        founder_study = None
        resume_problem = None
        ceo_readiness = None
        if intake.get("document_id"):
            ceo = self.directory.get_ceo()
            rows = self.db.query("SELECT s.study_id FROM document_studies s LEFT JOIN knowledge_docs d ON d.doc_id=s.doc_id "
                "WHERE s.doc_id=? AND s.agent_id=? AND s.project_id=? "
                "ORDER BY (s.index_generation=d.index_generation) DESC,s.rowid DESC LIMIT 1",
                (intake["document_id"], ceo.agent_id, project_id))
            if rows:
                founder_study = self.document_study.get(rows[0]["study_id"], include_batches=False)
            else:
                doc = self.db.get_knowledge_doc(intake["document_id"]) or {}
                founder_study = {"status": "not_started", "cursor": 0, "total_chunks": doc.get("chunks", 0),
                                 "batches": 0, "pages_without_text": doc.get("pages_without_text") or []}
            if project.status in {ProjectStatus.FAILED, ProjectStatus.PLANNING}:
                resume_problem = self.document_resume_problem(project)
            ceo_readiness = self.engine.readiness.status(ceo)
        outputs = {}
        for aid in dict.fromkeys(project.team):
            messages = self.db.list_project_agent_messages(project_id, aid, limit=20)
            count = self.db.query("SELECT COUNT(*) AS n FROM messages WHERE project_id=? AND sender_id=? "
                                  "AND json_extract(data,'$.sender_kind')='agent'", (project_id, aid))[0]["n"]
            outputs[aid] = {"count": int(count), "messages": messages,
                            "truncated": int(count) > len(messages),
                            "artifact_ids": [a["artifact_id"] for a in artifacts if a.get("author") == aid]}
        return {
            "project": project.model_dump(),
            "tasks": [t.model_dump() for t in tasks],
            "decisions": [d.model_dump() for d in decisions],
            "artifacts": artifacts,
            "evaluations": self.db.list_evaluations(project_id=project_id),
            "events": self.db.list_events(project_id, limit=200),
            "intents": self.engine.tracker.project_summary(project_id),
            "usage": {"records": usage, **usage_totals,
                      "records_truncated": usage_totals["calls"] > len(usage)},
            "agent_usage": self.db.agent_usage_totals(project_id=project_id),
            "network": self.db.network_totals(project_id=project_id),
            "readiness": assessments,
            "readiness_attempts": assessment_attempts,
            "ceo_current_readiness": ceo_readiness,
            "founder_document_study": founder_study,
            "document_resume": ({"available": not resume_problem, "reason": resume_problem}
                                if resume_problem is not None else None),
            "outputs_by_agent": outputs,
            "management_attempt": next((json.loads(row["data"]) for row in self.db.query(
                "SELECT data FROM management_attempts WHERE project_id=?", (project_id,))), None),
            "evolution": [json.loads(row["data"]) for row in self.db.query(
                "SELECT data FROM evolutions WHERE json_extract(data,'$.project_id')=? ORDER BY rowid DESC",
                (project_id,))],
            "reflection_attempts": self.db.list_evolution_attempts(project_id=project_id),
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
