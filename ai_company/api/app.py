"""HTTP API for AI Company OS (FastAPI).

Endpoints are grouped by the sections the founder asked for:
Dashboard, Organization, Workspace, Agents, Projects, Knowledge, Decisions,
Approvals, Evolution, plus an SSE live feed and the OpenAgents bridge status.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import Body, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..core.bus import get_bus
from ..core.config import get_settings
from ..core.db import DatabaseUnavailable
from ..core.security import AccessDenied, ensure_safe_path, redact
from ..core.resource_limits import ResourceCapacityTimeout
from ..models import AgentStatus, FounderRequest, ModelConfig
from ..org.directory import DirectoryError
from ..runtime.company_service import ProjectConfigurationError, ProjectExecutionError, ProjectRunningError, get_service
from ..runtime.openagents_bridge import OpenAgentsBridge
from ..runtime.workspace_bridge import WorkspaceBridge, WorkspaceBridgeError

logger = logging.getLogger(__name__)
UI_DIR = Path(__file__).resolve().parent.parent / "ui"
# Large documents are indexed fully, but only an explicitly labelled excerpt
# can be placed in the initial project goal/model context.
CEO_DOCUMENT_CONTEXT_CHARS = 12_000
# Every ordinary business file, not a hand-picked subset. The extractor decides
# what it can actually read and says so; the extension list only gates the
# request so a .exe or a database file is refused before being parsed.
from ..core.document_extract import (SUPPORTED_EXT as _EXTRACTABLE_EXT, ocr_available,
                                      readable_extensions, usable_extensions)
CEO_DOCUMENT_EXTENSIONS = set(usable_extensions())
# Legacy binary Office formats are listed so the error can explain the fix.
CEO_LEGACY_OFFICE = {".doc", ".xls", ".ppt"}


class UploadLimitError(ValueError):
    """A known, safe upload-size error."""


class ProjectCreate(BaseModel):
    goal: str = Field(..., min_length=3)
    name: Optional[str] = None
    constraints: List[str] = Field(default_factory=list)
    team: List[str] = Field(default_factory=list)
    goals: List[Dict[str, Any] | str] = Field(default_factory=list)
    execution_mode: Literal["local", "workspace_agents_preview"] = "local"
    workflow_mode: Literal["flat", "departmental"] = "flat"
    run: bool = True
    # Omitted caps keep the server default. Send -1 (UNLIMITED) to run without
    # a wall-clock or turn stop; the project then continues itself until the
    # work is approved. This is what a founder means by "let it work overnight".
    budget: Optional[Dict[str, int]] = None
    # A founder-supplied reference image the output is measured against.
    visual_reference: Optional[Dict[str, str]] = None


class ReadinessRetry(BaseModel):
    # Both options apply only to this explicit, potentially billable retry.
    model_timeout_seconds: Optional[int] = Field(default=None, ge=10, le=300)
    split_questions: bool = False


class DocumentProjectResume(BaseModel):
    use_current_budget: bool = False
    auto_retry: bool = False


class AgentPatch(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    department: Optional[str] = None
    emoji: Optional[str] = None
    color: Optional[str] = None
    persona: Optional[str] = None
    mission: Optional[str] = None
    instruction: Optional[str] = None
    workflow: Optional[List[str]] = None
    capabilities: Optional[List[str]] = None
    tools: Optional[List[str]] = None
    knowledge_scopes: Optional[List[str]] = None
    reports_to: Optional[str] = None
    status: Optional[str] = None
    model: Optional[Dict[str, Any]] = None
    creativity: Optional[float] = Field(default=None, ge=0, le=1)
    goals: Optional[List[Dict[str, Any]]] = None


class AgentCreate(BaseModel):
    agent_id: Optional[str] = None
    name: str
    role: str
    department: str = "General"
    persona: str = ""
    mission: str = ""
    instruction: str = ""
    workflow: List[str] = Field(default_factory=list)
    capabilities: List[str] = Field(default_factory=list)
    tools: List[str] = Field(default_factory=list)
    knowledge_scopes: List[str] = Field(default_factory=lambda: ["shared"])
    reports_to: Optional[str] = "ceo"
    emoji: str = "🤖"
    color: str = "#6C8CFF"
    model: Optional[Dict[str, Any]] = None
    creativity: float = Field(default=0.5, ge=0, le=1)
    goals: List[Dict[str, Any]] = Field(default_factory=list)


class MessageIn(BaseModel):
    text: str = Field(..., min_length=1)
    mentions: List[str] = Field(default_factory=list)


class AskIn(BaseModel):
    agent_id: str
    question: str


class ApprovalDecision(BaseModel):
    approve: bool
    note: str = ""


class FounderDecision(BaseModel):
    """The founder's verdict on a project that stopped for their attention."""

    approve: bool
    note: str = Field(default="", max_length=500)


class KnowledgeText(BaseModel):
    title: str
    text: str
    scope: str = "shared"
    tags: List[str] = Field(default_factory=list)
    allowed_agents: List[str] = Field(default_factory=list)


class CompanyPatch(BaseModel):
    name: Optional[str] = None
    mission: Optional[str] = None
    default_model: Optional[Dict[str, Any]] = None
    shared_model_for_all: Optional[bool] = None
    policies: Optional[Dict[str, Any]] = None


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Ravinqa",
        description="AI company control plane with a CEO, extensible specialists and scoped knowledge. "
                    "OpenAgents Workspace agents are experimental; model behavior requires independent review.",
        version="1.0.0",
    )
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        # Same-origin UI needs no CORS allow-list. Cross-origin access must be
        # configured explicitly; do not default sensitive data to wildcard CORS.
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    service = get_service()

    async def wait_for_resource_capacity() -> None:
        try:
            await service.resources.wait_for_capacity()
        except ResourceCapacityTimeout as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    bridge = OpenAgentsBridge(settings=settings, service=service)
    workspace = WorkspaceBridge(settings=settings, db=service.db)
    app.state.workspace_mirror = {"last_error": "", "last_project_id": None, "last_result": None,
                                  "project_errors": {}}

    @app.on_event("startup")
    async def validate_security_configuration():
        if settings.require_founder_token and not settings.founder_token:
            raise RuntimeError("Set COMPANY_FOUNDER_TOKEN to a long random secret before starting the company server")
        if not settings.require_founder_token:
            logger.warning("Founder authentication is disabled; use only on an isolated, trusted test host")
        elif len(settings.founder_token) < 24 or settings.founder_token in {"local-founder", "change-me"}:
            logger.warning("Founder token appears weak; replace it with a long random secret before deployment")
        if settings.openagents_mirror_messages:
            logger.warning("Legacy shared-room project mirroring is disabled: it cannot isolate projects")
        # Reapply persisted limits after a restart; the API reports any failure.
        await asyncio.to_thread(service.resources.apply_saved)

    @app.on_event("startup")
    async def start_workspace_mirror():
        # Explicit opt-in: this projects all company project conversations to
        # a trusted Workspace, not just the currently open UI project.
        if not settings.workspace_enabled:
            return
        error = workspace.configuration_error()
        if error:
            app.state.workspace_mirror["last_error"] = error
            logger.warning("Workspace bridge not started: %s", error)
            return

        async def synchronize():
            position = 0
            while True:
                try:
                    # Experimental agent runs already use their own real
                    # Workspace thread. Never mirror them into a second one.
                    from ..runtime.workspace_agents import MODE
                    projects = [p for p in service.list_projects() if p.room_id
                                and p.metadata.get("execution_mode") != MODE]
                    # Cap each cycle and rotate, so a large backlog cannot
                    # starve later projects. Durable per-message markers allow
                    # safe retry after process or network failure.
                    batch = (projects[position:] + projects[:position])[:8] if projects else []
                    position = (position + len(batch)) % len(projects) if projects else 0
                    for project in batch:
                        try:
                            result = await workspace.sync_project(project)
                            errors = app.state.workspace_mirror["project_errors"]
                            errors.pop(project.project_id, None)
                            app.state.workspace_mirror.update(last_error=next(iter(errors.values()), ""),
                                                              last_project_id=project.project_id, last_result=result)
                        except WorkspaceBridgeError as exc:
                            app.state.workspace_mirror["project_errors"][project.project_id] = str(exc)
                            app.state.workspace_mirror.update(last_error=str(exc), last_project_id=project.project_id)
                            logger.warning("Workspace project sync failed for %s: %s", project.project_id, exc)
                    await asyncio.sleep(settings.workspace_poll_seconds)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    app.state.workspace_mirror["last_error"] = "Unexpected bridge error; see server log"
                    # Workspace replies and adapter exceptions are untrusted and
                    # can contain credentials; never log arbitrary exception text.
                    logger.error("Workspace bridge cycle failed (%s)", type(exc).__name__)
                    await asyncio.sleep(settings.workspace_poll_seconds)

        app.state.workspace_task = asyncio.create_task(synchronize())

    @app.on_event("shutdown")
    async def stop_workspace_mirror():
        task = getattr(app.state, "workspace_task", None)
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    @app.middleware("http")
    async def protect_company_data(request, call_next):
        # When auth is enabled it covers reads and streaming too, not only writes.
        public = {"/api/health", "/api/config", "/api/auth/session"}
        event_sinks = {"/api/openagents/events", "/api/openagents/agent-work", "/api/openagents/report"}
        supplied = request.headers.get("X-Company-Agent-Token", "")
        agent_authorized = bool(
            request.method == "POST" and request.url.path in event_sinks and settings.openagents_agent_token
            and supplied and hmac.compare_digest(supplied.encode(), settings.openagents_agent_token.encode())
        )
        if (settings.require_founder_token and request.method != "OPTIONS"
                and request.url.path.startswith("/api/") and request.url.path not in public
                and not agent_authorized
                and not service.auth.is_founder_or_session(request.headers.get("X-Founder-Token"))):
            return JSONResponse(status_code=403, content={"detail": "Founder authentication required"})
        return await call_next(request)

    # ------------------------------------------------------------------ basics
    @app.get("/api/health", tags=["system"])
    async def health() -> Dict[str, Any]:
        return {
            "status": "ok",
            "version": "1.0.0",
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "data_dir": str(settings.data_dir),
            "agents": len(service.directory.list()),
            "projects": len(service.list_projects()),
        }

    def _speech_state(service_, settings_) -> Dict[str, Any]:
        try:
            return service_.knowledge.transcriber().describe()
        except Exception:  # noqa: BLE001 - a broken backend must not break /config
            return {"backend": "none", "available": False, "reason": "the transcriber could not be built"}

    @app.get("/api/config", tags=["system"])
    async def config() -> Dict[str, Any]:
        from ..core.llm import model_backend_report, resolve_model_config
        company = service.db.get_company() or {}
        effective = resolve_model_config(settings, None, company)
        return {
            "provider": effective.provider,
            "model": effective.model,
            "base_url": effective.base_url,
            "effective_output_tokens": effective.max_tokens or settings.llm_max_tokens,
            "shared_model_for_all": company.get("shared_model_for_all") is True,
            "direct_budget_tokens": service.resources.direct_budgets(),
            "simulated": effective.provider in {"mock", "offline", "deterministic"},
            "backend": model_backend_report(effective),
            "embedding": settings.embedding_provider,
            "evolution": settings.evolution_enabled,
            "budgets": {
                "max_rounds": settings.max_rounds, "max_turns": settings.max_turns,
                "max_seconds": settings.max_seconds, "max_tokens": settings.max_tokens_budget,
            },
            "openagents": {"enabled": settings.openagents_enabled, "base_url": settings.openagents_base_url,
                           "mirror_messages": False,
                           "legacy_mirror_requested": settings.openagents_mirror_messages,
                           "workspace_agents_enabled": settings.workspace_agents_enabled},
            "requires_founder_token": settings.require_founder_token,
            # The picker is generated from the extractor itself, so the console
            # can never advertise less (or more) than the server can read.
            "document_extensions": readable_extensions(),
            "ocr": {"enabled": ocr_available(settings), "provider": settings.ocr_provider,
                    "languages": settings.ocr_languages},
            # Reported truthfully: the backend is probed, not assumed.
            "speech_to_text": _speech_state(service, settings),
        }

    # --------------------------------------------------------------- dashboard
    @app.post("/api/auth/session", tags=["system"])
    async def create_session(body: Optional[Dict[str, Any]] = Body(default=None),
                             x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """Exchange the founder token for a signed, expiring session token."""
        service.auth.require_founder_or_session(x_founder_token)
        hours = int((body or {}).get("hours") or 12)
        ttl = max(1, min(hours, 24 * 30)) * 3600
        token = service.auth.issue_session("founder", ttl)
        return {"token": token, "expires_in": ttl, "scheme": "X-Founder-Token"}

    @app.get("/api/auth/session", tags=["system"])
    async def read_session(x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        payload = service.auth.verify_session(x_founder_token)
        return {"valid": payload is not None, "session": payload}

    @app.get("/api/dashboard", tags=["dashboard"])
    async def dashboard() -> Dict[str, Any]:
        return service.dashboard()

    @app.get("/api/activity", tags=["projects", "agents"])
    async def current_activity(project_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
        """Observed model calls and persisted project/document status."""
        try:
            return service.activity_snapshot(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Project not found") from exc

    @app.get("/api/company", tags=["dashboard"])
    async def get_company() -> Dict[str, Any]:
        return service.directory.org_summary()

    @app.patch("/api/company", tags=["dashboard"])
    async def patch_company(patch: CompanyPatch, x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        from ..models import CompanyProfile

        row = service.db.get_company() or CompanyProfile().model_dump()
        profile = CompanyProfile(**row)
        if patch.name:
            profile.name = patch.name
        if patch.mission:
            profile.mission = patch.mission
        if patch.default_model is not None:
            try:
                cfg = ModelConfig(**patch.default_model)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if cfg.api_key_ref and cfg.api_key_ref != "company":
                raise HTTPException(status_code=400, detail="Company model may only use the shared credential")
            if cfg.base_url:
                from ..core.llm import validate_base_url
                try:
                    validate_base_url(cfg.base_url)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            profile.default_model = cfg
            # Selecting a shared model means all members by default; an
            # explicit false retains the advanced per-member override mode.
            profile.shared_model_for_all = patch.shared_model_for_all if patch.shared_model_for_all is not None else True
        elif patch.shared_model_for_all is not None:
            profile.shared_model_for_all = patch.shared_model_for_all
        if patch.policies is not None:
            profile.policies = patch.policies
        service.db.save_company(profile)
        return {"company": profile.model_dump()}

    # ------------------------------------------------------------ organisation
    @app.get("/api/organization", tags=["organization"])
    async def organization() -> Dict[str, Any]:
        return service.directory.org_summary()

    # ------------------------------------------------------------------ agents
    @app.get("/api/agents", tags=["agents"])
    async def list_agents(include_retired: bool = Query(default=False)) -> Dict[str, Any]:
        agents = service.directory.list(include_retired=include_retired)
        return {"agents": [a.model_dump() for a in agents], "count": len(agents)}

    @app.post("/api/agents", tags=["agents"])
    async def create_agent(payload: AgentCreate, x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            agent = service.directory.create(**payload.model_dump())
        except DirectoryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await get_bus().publish("agent.created", agent_id=agent.agent_id,
                                message=f"{agent.name} joined as {agent.role}")
        return {"agent": agent.model_dump()}

    @app.get("/api/agents/{agent_id}", tags=["agents"])
    async def get_agent(agent_id: str) -> Dict[str, Any]:
        try:
            return service.agent_detail(agent_id)
        except DirectoryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/downloads", tags=["tools"])
    async def list_downloads(x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """Everything the company has fetched, and what it is allowed to do.

        A quarantined file is visible here with its digest and origin. Nothing
        was unpacked or executed; the founder decides.
        """
        service.auth.require_founder_or_session(x_founder_token)
        from ..core.agent_tools import quarantine_rows
        rows = quarantine_rows(service.db)
        return {"downloads": rows, "count": len(rows),
                "note": ("Downloaded files are stored opaquely and are never executed "
                         "or installed automatically. Approving one unpacks it for "
                         "inspection only.")}

    @app.post("/api/downloads/{download_id}/decision", tags=["tools"])
    async def decide_download(download_id: str, payload: Dict[str, Any],
                              x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        from ..core.agent_tools import ResearchError, approve_download
        try:
            record = await approve_download(service.db, download_id,
                                            approve=bool(payload.get("approve")),
                                            note=str(payload.get("note") or ""))
        except ResearchError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await get_bus().publish("download.decided", project_id="",
                                message=f"download {download_id}: {record.get('state')}")
        return {"download": record}

    @app.get("/api/agents/{agent_id}/practices", tags=["agents"])
    async def get_learned_practices(agent_id: str,
                                    x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """What this agent taught itself, where it came from, and how to undo it."""
        service.auth.require_founder_or_session(x_founder_token)
        try:
            service.directory.get(agent_id)
        except DirectoryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        from ..strategies import MAX_LEARNED_PRACTICES, STRATEGIES
        return {"agent_id": agent_id,
                "catalogue": STRATEGIES,
                "limit": MAX_LEARNED_PRACTICES,
                "learned": service.engine.evolution.learned_practices(agent_id),
                "note": ("Learned practices are model-written advice, capped in length and "
                         "stripped of anything that could act as an instruction. Removing one "
                         "takes effect on the next turn.")}

    @app.delete("/api/agents/{agent_id}/practices/{practice_id}", tags=["agents"])
    async def delete_learned_practice(agent_id: str, practice_id: str,
                                      x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        from ..strategies import PracticeRejected, validate_learned_practice  # noqa: F401
        evolution = service.engine.evolution
        rows = evolution.learned_practices(agent_id)
        kept = [row for row in rows if row.get("id") != practice_id]
        if len(kept) == len(rows):
            raise HTTPException(status_code=404, detail="No such learned practice")
        service.db.execute(
            "INSERT INTO company (key, data) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET data=excluded.data",
            (evolution.PRACTICES_KEY,
             __import__("json").dumps({**(service.db.get_company(evolution.PRACTICES_KEY) or {}),
                                       agent_id: kept}, ensure_ascii=False)))
        return {"agent_id": agent_id, "removed": practice_id, "learned": kept}

    @app.patch("/api/agents/{agent_id}", tags=["agents"])
    async def patch_agent(agent_id: str, patch: AgentPatch,
                          x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        data = {k: v for k, v in patch.model_dump().items() if v is not None}
        try:
            agent = service.directory.update(agent_id, data)
        except (ValueError, DirectoryError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"agent": agent.model_dump()}

    @app.patch("/api/agents/{agent_id}/settings", tags=["agents"])
    async def patch_agent_model(agent_id: str, payload: Dict[str, Any] = Body(...),
                                x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """Change an agent's model, temperature, max tokens and system prompt at runtime.

        Changing the model never touches ``instruction`` unless explicitly provided, so
        evolution history stays intact.
        """
        service.auth.require_founder_or_session(x_founder_token)
        from ..core.llm import model_credential_audience, normalize_model_api_key, resolve_model_config, validate_base_url
        from ..core.vault import Vault
        try:
            existing = service.directory.get(agent_id)
            cfg = existing.model.model_dump()
            patch: Dict[str, Any] = {}
            model_fields = {"provider", "model", "base_url", "temperature", "max_tokens", "context_window", "network_route"}
            destination_changed = any(key in payload and payload[key] != cfg.get(key)
                                      for key in ("provider", "model", "base_url"))
            for key in model_fields & set(payload):
                value = payload[key]
                cfg[key] = (None if value == "" and key in {"base_url", "temperature", "max_tokens", "context_window"} else value)
            if destination_changed and "context_window" not in payload:
                cfg["context_window"] = None
            if cfg.get("base_url"):
                validate_base_url(cfg["base_url"])
            if "creativity" in payload:
                patch["creativity"] = float(payload["creativity"])
                if "temperature" not in payload and not (service.db.get_company() or {}).get("shared_model_for_all"):
                    cfg["temperature"] = None
            if "instruction" in payload:
                patch["instruction"] = str(payload["instruction"])
            if "persona" in payload:
                patch["persona"] = str(payload["persona"])
            if "goals" in payload:
                from ..core.evaluation import normalize_goals
                patch["goals"] = normalize_goals(payload["goals"])
            vault = Vault(settings, service.db)
            credential_id = f"agent:{agent_id}"
            clear_key = bool(payload.get("clear_api_key"))
            secret = str(payload.get("api_key") or "")
            if clear_key:
                cfg["api_key_ref"] = None
            elif secret:
                if not settings.require_founder_token:
                    raise HTTPException(status_code=403, detail="Enable founder authentication before saving API keys")
                secret = normalize_model_api_key(secret)
                cfg["api_key_ref"] = credential_id
            if model_fields & set(payload) or {"api_key", "clear_api_key", "creativity"} & set(payload):
                patch["model"] = ModelConfig(**cfg).model_dump()
            if not patch:
                raise HTTPException(status_code=400, detail="nothing to update")
            from ..models import AgentProfile
            AgentProfile.model_validate({**existing.model_dump(), **patch})
            if clear_key:
                vault.delete(credential_id)
            elif secret:
                # A deliberately staged member key is bound to that member's
                # intended endpoint, not the active company-wide destination.
                effective = resolve_model_config(settings, ModelConfig(**cfg), service.db.get_company(),
                                                 preview_agent_override=True)
                vault.put(credential_id, secret,
                          audience=model_credential_audience(effective.provider, effective.base_url))
            agent = service.directory.update(agent_id, patch)
        except HTTPException:
            raise
        except (ValueError, DirectoryError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"agent": agent.model_dump(), "has_agent_key": vault.has(credential_id),
                "model_override_active": not (service.db.get_company() or {}).get("shared_model_for_all")}

    @app.post("/api/agents/{agent_id}/pause", tags=["agents"])
    async def pause_agent(agent_id: str, x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            agent = service.directory.set_status(agent_id, AgentStatus.PAUSED)
        except DirectoryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"agent": agent.model_dump()}

    @app.post("/api/agents/{agent_id}/resume", tags=["agents"])
    async def resume_agent(agent_id: str, x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        agent = service.directory.set_status(agent_id, AgentStatus.ACTIVE)
        return {"agent": agent.model_dump()}

    @app.delete("/api/agents/{agent_id}", tags=["agents"])
    async def retire_agent(agent_id: str, hard: bool = Query(default=False),
                           x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            if hard:
                service.directory.delete_hard(agent_id)
                return {"deleted": agent_id}
            agent = service.directory.retire(agent_id)
            return {"agent": agent.model_dump()}
        except DirectoryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/agents/{agent_id}/yaml", tags=["agents"])
    async def agent_yaml(agent_id: str) -> Dict[str, Any]:
        try:
            agent = service.directory.get(agent_id)
        except DirectoryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"yaml": service.directory.to_yaml(agent)}

    @app.get("/api/agents/{agent_id}/evolution", tags=["agents", "evolution"])
    async def agent_evolution(agent_id: str) -> Dict[str, Any]:
        try:
            agent = service.directory.get(agent_id)
        except DirectoryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "agent_id": agent_id,
            "version": agent.version,
            "learned_notes": agent.learned_notes,
            "learning_strategies": agent.learning_strategies,
            "skills": [s.model_dump() for s in agent.skills],
            "metrics": agent.metrics.model_dump(),
            "history": [h.model_dump() for h in service.evolution.history(agent_id)],
            "attempts": service.db.list_evolution_attempts(agent_id=agent_id),
        }

    @app.get("/api/agents/{agent_id}/readiness", tags=["agents", "readiness"])
    async def agent_readiness(agent_id: str) -> Dict[str, Any]:
        try:
            agent = service.directory.get(agent_id)
        except DirectoryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {**service.engine.readiness.status(agent), "history": service.engine.readiness.history(agent_id),
                "note": "Model-scored readiness is not independent certification or proof of expertise."}

    @app.post("/api/agents/{agent_id}/readiness/retry", tags=["agents", "readiness"])
    async def retry_readiness(agent_id: str, payload: Optional[ReadinessRetry] = Body(default=None),
                              x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        from ..core.collaboration import BudgetState
        from ..org.readiness import ReadinessError
        try:
            service.directory.get(agent_id)
            timeout = payload.model_timeout_seconds if payload else None
            split = bool(payload and payload.split_questions)
            calls = 6 if split else 2
            # A split retry is explicitly authorized; all six calls still share
            # the server's direct-token, turn and time budgets.
            total = max(120, timeout * calls + 30) if timeout is not None else (settings.max_seconds if split else 120)
            budget = BudgetState(max_rounds=1, max_turns=max(0, min(calls, settings.max_turns)),
                                 max_seconds=max(0, min(total, settings.max_seconds)),
                                 max_tokens=service.resources.direct_token_budget(30_000))
            assessment = await service.engine.readiness.ensure(agent_id, budget=budget, force=True,
                                                               model_timeout_seconds=timeout, split_questions=split)
        except DirectoryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ReadinessError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"assessment": assessment, "usage": budget.snapshot()}

    @app.post("/api/agents/{agent_id}/rollback/{evolution_id}", tags=["agents", "evolution"])
    async def rollback(agent_id: str, evolution_id: str,
                       x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        from ..org.evolution import EvolutionConflict, EvolutionNotFound
        try:
            agent = service.evolution.rollback(evolution_id, agent_id=agent_id)
        except EvolutionNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except EvolutionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # Rollback has committed already; events are best-effort and must not
        # make the API report failure after the durable state has changed.
        try:
            await get_bus().publish("agent.evolution_rolled_back", agent_id=agent_id,
                                    message="Founder rolled back an agent's latest practice update",
                                    payload={"evolution_id": evolution_id, "version": agent.version})
        except Exception as exc:
            logger.warning("Could not publish evolution rollback event for %s (%s)", agent_id, type(exc).__name__)
        return {"agent": agent.model_dump()}

    @app.post("/api/agents/reset-roster", tags=["agents"])
    async def reset_roster(x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        count = service.directory.reset_roster()
        return {"seeded": count}

    # ---------------------------------------------------------------- projects
    @app.get("/api/projects", tags=["projects"])
    async def list_projects() -> Dict[str, Any]:
        return {"projects": [p.model_dump() for p in service.list_projects()]}

    @app.post("/api/ceo/document", tags=["setup", "projects"])
    async def send_document_to_ceo(file: UploadFile = File(...), execution_mode: str = Form(default="auto"),
                                   workflow_mode: str = Form(default="flat"), auto_retry: bool = Form(default=False),
                                   x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """One authenticated submission authorizes virtual staffing and starts work."""
        service.auth.require_founder_or_session(x_founder_token)
        await wait_for_resource_capacity()
        from ..core.knowledge import KnowledgeError, _extract_text, _extract_pdf_pages
        from ..models import Artifact, ProjectStatus
        from ..runtime.workspace_agents import MODE, configuration_error

        if execution_mode not in {"auto", "local", MODE}:
            raise HTTPException(status_code=400, detail="Unsupported execution mode")
        if workflow_mode not in {"flat", "departmental"}:
            raise HTTPException(status_code=400, detail="Unsupported workflow mode")
        mode = (MODE if settings.workspace_agents_enabled else "local") if execution_mode == "auto" else execution_mode
        if workflow_mode == "departmental" and mode != "local":
            raise HTTPException(status_code=409, detail="Departmental workflows require execution_mode=local")
        if mode == MODE:
            error = configuration_error(settings, service.db)
            if error:
                # Do not silently downgrade an opted-in but broken Workspace.
                raise HTTPException(status_code=409, detail=error)
        safe_name = Path((file.filename or "document.txt").replace("\\", "/")).name[:180] or "document.txt"
        suffix = Path(safe_name).suffix.lower()
        if "\x00" in safe_name or (suffix not in CEO_DOCUMENT_EXTENSIONS):
            if suffix in CEO_LEGACY_OFFICE:
                raise HTTPException(
                    status_code=400,
                    detail="Old binary Office files (.doc/.xls/.ppt) cannot be read reliably; "
                           "re-save as .docx/.xlsx/.pptx and upload again")
            from ..core.document_extract import SUPPORTED_LABEL
            raise HTTPException(status_code=400, detail=f"Unsupported file type. Supported: {SUPPORTED_LABEL}")
        # The folder is required because the knowledge upload path resolves a
        # relative name against the configured uploads directory.
        try:
            raw = await file.read(settings.max_upload_bytes + 1)
        finally:
            await file.close()
        if len(raw) > settings.max_upload_bytes:
            raise HTTPException(status_code=413, detail="Upload exceeds the configured size limit")
        pages = None
        extraction_warnings = []
        from ..core.document_extract import TEXT_EXT as _TEXT_EXT
        if suffix in _TEXT_EXT:
            # A declared text file must be real text. Silently replacing bad
            # bytes would change legal or financial characters without warning.
            try:
                raw.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise HTTPException(status_code=400, detail="Text documents must be UTF-8") from exc
            if b"\x00" in raw:
                raise HTTPException(status_code=400, detail="Text document contains binary data")
        try:
            extracted = await asyncio.to_thread(
                service.knowledge.extract_file, Path(safe_name), raw)
            text = extracted.text.strip()
            pages = extracted.pages
            extraction_warnings = extracted.warnings
            if pages is not None:
                text = "\n".join(pages).strip()
            if extracted.truncated:
                # Checked after the other fields are read, but outside the try
                # below so the 413 is not re-wrapped as a generic 400.
                truncated = True
            else:
                truncated = False
        except KnowledgeError as exc:
            message = str(exc)
            if "OCR" in message or "no text layer" in message:
                probe = await asyncio.to_thread(lambda: service.knowledge.ocr_engine().probe())
                message = (f"{message} OCR status: {probe.get('backend')}"
                           f"{' — ' + probe['reason'] if probe.get('reason') else ''}")
            raise HTTPException(status_code=400, detail=message) from exc
        except Exception as exc:
            if isinstance(exc, HTTPException):
                raise
            logger.warning("CEO document extraction failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=400, detail="Could not extract the document") from None
        if truncated:
            raise HTTPException(status_code=413,
                                detail="Extracted document exceeds the configured character limit")
        if len(text) < 10:
            raise HTTPException(
                status_code=400,
                detail="The document needs at least 10 extractable characters. "
                       + " ".join(extraction_warnings)[:300])
        if len(text) > settings.max_document_chars:
            raise HTTPException(status_code=413, detail="Extracted document exceeds the configured character limit")

        title = Path(safe_name).stem[:120] or "Founder document"
        long_document = len(text) > CEO_DOCUMENT_CONTEXT_CHARS
        goal = text if not long_document else (
            f"Founder document: {title}. The complete extracted text is indexed in project knowledge; "
            "the following is only an excerpt, not a complete reading. Retrieve evidence before making claims.\n\n"
            f"BEGINNING:\n{text[:8000]}\n\n[... middle omitted from initial context ...]\n\nEND:\n{text[-2000:]}"
        )
        project = service.create_project(goal=goal, name=title, execution_mode=mode, workflow_mode=workflow_mode, persist=False)
        project.brief = ("Full extracted text indexed as project knowledge; initial goal is a labelled excerpt."
                         if long_document else "Founder document; full extracted text is the project goal and project-scoped knowledge.")
        try:
            # Indexing precedes the project run and is not part of its model
            # budget. Attribute any instrumented embedding HTTP to this intake.
            from ..core.traffic import traffic_scope
            with traffic_scope(project_id=project.project_id, kind="ceo_intake_index"):
                doc, chunks = await asyncio.to_thread(
                    service.knowledge.prepare_document, title=title, text=text, scope=f"project:{project.project_id}",
                    source="founder_document", kind=Path(safe_name).suffix.lstrip(".").lower(), tags=["ceo-intake"], pages=pages)
            artifact = Artifact(project_id=project.project_id, key="founder_document", title=f"Founder document · {title}",
                                content=text, author="founder")
            project.metadata["ceo_intake"] = {
                "document_id": doc.doc_id, "artifact_id": artifact.artifact_id, "filename": safe_name,
                "characters": len(text), "upload_sha256": hashlib.sha256(raw).hexdigest(),
                "pages": doc.pages, "pages_without_text": doc.pages_without_text,
                "initial_context_excerpt": long_document,
                "extraction_warnings": extraction_warnings[:10],
                "ocr_pages": extracted.ocr_pages[:200],
                "model_read_all_pages": False,  # indexing is not proof of comprehension or OCR
                "full_text_workflow_version": 1,
                "autonomous_roles_authorized": True, "original_file_retained": False,
            }
            project.metadata["ceo_document_processing"] = {
                "phase": "queued", "auto_retry_once": bool(auto_retry),
            }
            service.db.create_document_project(project, doc, chunks, artifact)
        except KnowledgeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.warning("CEO document preparation failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Could not prepare the document; no project was created") from None
        await get_bus().publish("project.created", project_id=project.project_id,
                                message="Founder sent one document to the CEO",
                                payload={"document_id": doc.doc_id, "execution_mode": mode,
                                         "virtual_role_creation_authorized": True})
        try:
            handle = service.start_project(project.project_id)
            run = handle.model_dump()
        except Exception as exc:
            logger.warning("CEO document project could not start (%s)", type(exc).__name__)
            project.status = ProjectStatus.FAILED
            project.stop_reason = "The document was saved, but the project could not be started"
            service.db.save_project(project)
            run = {"project_id": project.project_id, "status": "failed", "error": project.stop_reason}
        return {"project": project.model_dump(), "document": doc.model_dump(), "run": run,
                "execution_mode": mode}

    @app.post("/api/projects", tags=["projects"])
    async def create_project(payload: ProjectCreate,
                             x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        from ..runtime.workspace_agents import MODE, configuration_error
        if payload.execution_mode == MODE:
            error = configuration_error(settings, service.db)
            if error:
                raise HTTPException(status_code=409, detail=error)
        try:
            project = service.create_project(goal=payload.goal, name=payload.name,
                constraints=payload.constraints, team=payload.team, goals=payload.goals,
                execution_mode=payload.execution_mode, workflow_mode=payload.workflow_mode,
                budget=payload.budget,
                # A reference image is data the founder supplies, measured later
                # by the visual target module; it is never treated as a command.
                metadata=({"visual_reference": payload.visual_reference}
                          if getattr(payload, "visual_reference", None) else None))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # A founder typing a request is the same authority as a founder uploading
        # a document: the CEO may create the roles the request needs. Without it,
        # a game brief ran on a roster with no game designer, graphics engineer or
        # level designer, and every unit wrote around the gap. The grant is
        # written by this founder-authenticated endpoint only -- creating a
        # project object directly still creates no roles, which is the rule the
        # staffing guard exists to enforce.
        intake = project.metadata.get("ceo_intake")
        if not isinstance(intake, dict):
            intake = {"source": "founder_request", "characters": len(payload.goal or "")}
        intake["autonomous_roles_authorized"] = True
        intake.setdefault("original_file_retained", False)
        project.metadata["ceo_intake"] = intake
        service.db.save_project(project)
        await get_bus().publish("project.created", project_id=project.project_id,
                                message=f"Founder request received: {payload.goal[:160]}")
        handle = None
        if payload.run:
            try:
                handle = service.start_project(project.project_id, payload.goal)
            except (ProjectConfigurationError, ProjectRunningError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except Exception as exc:
                logger.error("Project start failed unexpectedly (%s)", type(exc).__name__)
                raise HTTPException(status_code=502, detail="Unexpected project start error") from None
        return {"project": project.model_dump(), "run": handle.model_dump() if handle else None}

    @app.get("/api/projects/{project_id}", tags=["projects"])
    async def get_project(project_id: str) -> Dict[str, Any]:
        try:
            return service.project_report(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/run", tags=["projects"])
    async def run_project(project_id: str, background: bool = Query(default=True),
                          x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            project = service.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if background:
            try:
                handle = service.start_project(project_id)
            except (ProjectRunningError, ProjectConfigurationError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except Exception as exc:
                logger.error("Project start failed unexpectedly (%s)", type(exc).__name__)
                raise HTTPException(status_code=502, detail="Unexpected project start error") from None
            return {"run": handle.model_dump()}
        try:
            updated = await service.run_project_blocking(project_id)
        except (ProjectRunningError, ProjectConfigurationError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProjectExecutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except Exception as exc:
            # Failures while claiming or releasing a run can occur outside the
            # service execution wrapper. Never return arbitrary exception text.
            logger.error("Project execution failed unexpectedly (%s)", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Unexpected project execution error") from None
        return {"project": updated.model_dump()}

    @app.post("/api/projects/{project_id}/resume-document", tags=["projects"])
    async def resume_document_project(project_id: str, payload: Optional[DocumentProjectResume] = Body(default=None),
                                      x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            handle = service.resume_document_project(project_id,
                use_current_budget=bool(payload and payload.use_current_budget),
                auto_retry=bool(payload and payload.auto_retry))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ProjectRunningError, ProjectConfigurationError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:
            logger.error("Document project continuation failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Could not continue the document project") from None
        return {"run": handle.model_dump()}

    @app.post("/api/projects/{project_id}/pause", tags=["projects"])
    async def pause_project(project_id: str,
                            x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            project = service.pause_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            await get_bus().publish("project.paused", project_id=project_id, message="Project paused by founder")
        except Exception as exc:
            logger.warning("Could not publish project pause (%s)", type(exc).__name__)
        return {"project": project.model_dump()}

    @app.post("/api/projects/{project_id}/resume", tags=["projects"])
    async def resume_project(project_id: str,
                             x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            project = service.resume_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            await get_bus().publish("project.resumed", project_id=project_id, message="Project resumed by founder")
        except Exception as exc:
            logger.warning("Could not publish project resume (%s)", type(exc).__name__)
        return {"project": project.model_dump()}

    @app.post("/api/projects/{project_id}/cancel", tags=["projects"])
    async def cancel_project(project_id: str, active_only: bool = Query(default=False),
                             x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            project = service.cancel_project(project_id, active_only=active_only)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # The transaction has committed: a failed notification must not make a
        # successful, irreversible cancellation look like it did not happen.
        try:
            await get_bus().publish("project.cancelled", project_id=project_id, message="Project cancelled by founder")
        except Exception as exc:
            logger.warning("Could not publish project cancellation (%s)", type(exc).__name__)
        return {"project": project.model_dump()}

    @app.post("/api/projects/{project_id}/founder-decision", tags=["projects"])
    async def founder_decision(project_id: str, payload: FounderDecision,
                               x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """Close a project that stopped and is waiting for the founder.

        A run that ends in REVIEW or AWAITING_APPROVAL used to be a dead end:
        nothing could close it. The founder's decision is now recorded on the
        project so the work is either accepted or rejected explicitly.
        """
        service.auth.require_founder_or_session(x_founder_token)
        try:
            project = service.record_founder_decision(project_id, approve=payload.approve,
                                                      note=payload.note)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        await get_bus().publish("project.founder_decision", project_id=project_id,
                                message=f"Founder {'accepted' if payload.approve else 'rejected'} "
                                        f"the delivered work")
        return {"project": project.model_dump()}

    @app.get("/api/projects/{project_id}/rooms", tags=["projects", "workspace"])
    async def project_rooms(project_id: str) -> Dict[str, Any]:
        try:
            service.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"rooms": service.db.list_rooms(project_id)}

    @app.get("/api/projects/{project_id}/rooms/{room_id}/messages", tags=["projects", "workspace"])
    async def room_messages(project_id: str, room_id: str,
                            limit: int = Query(default=300, ge=1, le=1000)) -> Dict[str, Any]:
        room = service.db.get_room(room_id)
        if not room or room.get("project_id") != project_id:
            raise HTTPException(status_code=404, detail="Room not found in this project")
        return {"messages": [m.model_dump() for m in service.engine.room_transcript(room_id, limit=limit)]}

    @app.post("/api/projects/{project_id}/rooms/{room_id}/messages", tags=["projects", "workspace"])
    async def post_room_message(project_id: str, room_id: str, payload: MessageIn,
                                x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            message = await service.founder_room_message(project_id, room_id, payload.text, payload.mentions)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Room or project not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"message": message.model_dump()}

    @app.get("/api/projects/{project_id}/messages", tags=["projects", "workspace"])
    async def project_messages(project_id: str, limit: int = Query(default=300, le=1000)) -> Dict[str, Any]:
        try:
            messages = service.transcript(project_id, limit=limit)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"messages": [m.model_dump() for m in messages]}

    @app.post("/api/projects/{project_id}/messages", tags=["projects", "workspace"])
    async def post_message(project_id: str, payload: MessageIn,
                           x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            message = await service.founder_message(project_id, payload.text, payload.mentions)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"message": message.model_dump()}

    @app.post("/api/projects/{project_id}/ask", tags=["projects", "workspace"])
    async def ask_agent(project_id: str, payload: AskIn,
                        x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            message = await service.ask_agent(project_id, payload.agent_id, payload.question)
        except (KeyError, DirectoryError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"message": message.model_dump()}

    @app.get("/api/projects/{project_id}/report", tags=["projects"])
    async def project_report(project_id: str) -> Dict[str, Any]:
        try:
            return service.project_report(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/projects/{project_id}/artifacts/{artifact_id}", tags=["projects"])
    async def artifact_content(project_id: str, artifact_id: str) -> Dict[str, Any]:
        artifact = service.db.get_artifact(artifact_id)
        if not artifact or artifact["project_id"] != project_id:
            raise HTTPException(status_code=404, detail="artifact not found")
        return artifact

    # --------------------------------------------------------------- decisions
    @app.get("/api/decisions", tags=["decisions"])
    async def list_decisions(project_id: Optional[str] = None) -> Dict[str, Any]:
        return {"decisions": service.db.list_decisions(project_id)}

    # --------------------------------------------------------------- approvals
    @app.get("/api/approvals", tags=["approvals"])
    async def list_approvals(status: Optional[str] = None) -> Dict[str, Any]:
        return {"approvals": [a.model_dump() for a in service.list_approvals(status)]}

    @app.post("/api/approvals/{approval_id}/decision", tags=["approvals"])
    async def decide_approval(approval_id: str, payload: ApprovalDecision,
                              x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        try:
            approval = service.decide_approval(approval_id, approve=payload.approve,
                                               note=payload.note, founder_token=x_founder_token)
        except AccessDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ProjectConfigurationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        await get_bus().publish("approval.decided", project_id=approval.project_id,
                                message=f"Founder {'approved' if payload.approve else 'rejected'} "
                                        f"{approval.action}")
        return {"approval": approval.model_dump()}

    # --------------------------------------------------------------- knowledge
    @app.get("/api/knowledge", tags=["knowledge"])
    async def knowledge_docs(scope: Optional[str] = None) -> Dict[str, Any]:
        return {
            "documents": [d.model_dump() for d in service.knowledge.list_docs(scope)],
            "stats": service.knowledge.stats(),
        }

    @app.post("/api/knowledge/text", tags=["knowledge"])
    async def knowledge_text(payload: KnowledgeText,
                             x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        await wait_for_resource_capacity()
        from ..core.knowledge import KnowledgeError
        try:
            scope = service.knowledge.validate_scope(payload.scope)
        except KnowledgeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            doc = await asyncio.to_thread(service.knowledge.add_document,
                title=payload.title, text=payload.text, scope=scope,
                tags=payload.tags, allowed_agents=([scope.split(":", 1)[1]]
                                                   if scope.startswith("agent:") else payload.allowed_agents))
        except KnowledgeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.warning("Knowledge document processing failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Could not process knowledge document") from None
        await get_bus().publish("knowledge.ingested", message=f"{doc.title} ({doc.chunks} chunks)")
        return {"document": doc.model_dump()}

    @app.post("/api/knowledge/upload", tags=["knowledge"])
    async def knowledge_upload(file: UploadFile = File(...), scope: str = Form(default="shared"),
                               title: Optional[str] = Form(default=None),
                               x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        await wait_for_resource_capacity()
        import uuid
        from ..core.knowledge import KnowledgeError
        try:
            scope = service.knowledge.validate_scope(scope)
        except KnowledgeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        safe_name = Path((file.filename or "upload.txt").replace("\\", "/")).name[:180] or "upload.txt"
        if "\x00" in safe_name:
            raise HTTPException(status_code=400, detail="Invalid file name")
        target = ensure_safe_path(service.knowledge.settings.uploads_dir, uuid.uuid4().hex + "_" + safe_name)
        target.parent.mkdir(parents=True, exist_ok=True)
        def save_upload():
            size = 0
            with target.open("wb") as dest:
                while True:
                    part = file.file.read(1024 * 1024)
                    if not part:
                        break
                    size += len(part)
                    if size > settings.max_upload_bytes:
                        raise UploadLimitError("Upload exceeds the configured size limit")
                    dest.write(part)
        try:
            await asyncio.to_thread(save_upload)
            doc = await asyncio.to_thread(service.knowledge.add_file, target, scope=scope,
                                          title=title or Path(safe_name).stem,
                                          allowed_agents=[scope.split(":", 1)[1]] if scope.startswith("agent:") else None)
        except UploadLimitError as exc:
            target.unlink(missing_ok=True)
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except KnowledgeError as exc:
            target.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            target.unlink(missing_ok=True)
            logger.warning("Knowledge file processing failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=400, detail="Could not process uploaded file") from exc
        await get_bus().publish("knowledge.ingested", message=f"{doc.title} ({doc.chunks} chunks)")
        return {"document": doc.model_dump()}

    @app.get("/api/knowledge/search", tags=["knowledge"])
    async def knowledge_search(q: str, scope: Optional[str] = None,
                               agent_id: Optional[str] = None, project_id: Optional[str] = None,
                               top_k: int = 5) -> Dict[str, Any]:
        await wait_for_resource_capacity()
        scopes = [scope] if scope else None
        hits = await asyncio.to_thread(service.knowledge.search, q, scopes=scopes, agent_id=agent_id,
                                       project_id=project_id, top_k=max(1, min(top_k, 50)))
        return {"query": q, "hits": [h.model_dump() for h in hits]}

    @app.delete("/api/knowledge/{doc_id}", tags=["knowledge"])
    async def knowledge_delete(doc_id: str, x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        from ..core.knowledge import KnowledgeError
        try:
            service.knowledge.delete(doc_id)
        except KnowledgeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            logger.warning("Knowledge deletion failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Could not delete knowledge document") from None
        return {"deleted": doc_id}

    @app.post("/api/knowledge/import", tags=["knowledge"])
    async def knowledge_import(payload: Dict[str, Any] = Body(...),
                               x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """Import knowledge exported by an external store (WeKnora / RAGFlow / plain JSON).

        Accepted shapes:
          {"documents": [{"title", "content"|"text", "scope", "tags", "allowed_agents"}]}
          {"knowledge_bases": [{"name", "documents": [...]}]}     (WeKnora export)
        """
        service.auth.require_founder_or_session(x_founder_token)
        await wait_for_resource_capacity()
        from ..core.knowledge import KnowledgeError
        docs: List[Dict[str, Any]] = []
        if isinstance(payload.get("documents"), list):
            docs.extend(payload["documents"])
        for kb in payload.get("knowledge_bases") or []:
            if not isinstance(kb, dict):
                docs.append(kb)
                continue
            scope = str(kb.get("name") or "shared").strip().lower().replace(" ", "_")
            for doc in kb.get("documents") or []:
                docs.append({**doc, "scope": doc.get("scope") or scope} if isinstance(doc, dict) else doc)
        def ingest_all():
            ingested = []
            failures = []
            for index, doc in enumerate(docs):
                if not isinstance(doc, dict):
                    failures.append({"index": index, "error": "Document must be an object"})
                    continue
                title = str(doc.get("title") or doc.get("name") or "Imported document")[:200]
                text = str(doc.get("content") or doc.get("text") or doc.get("body") or "")
                if not text.strip():
                    failures.append({"index": index, "error": "Document has no text"})
                    continue
                scope = str(doc.get("scope") or "shared")
                allowed = [str(a) for a in (doc.get("allowed_agents") or [])]
                if scope.startswith("agent:"):
                    allowed = [scope.split(":", 1)[1]]
                try:
                    record = service.knowledge.add_document(
                        title=title, text=text, scope=scope,
                        tags=[str(t) for t in (doc.get("tags") or [])],
                        allowed_agents=allowed or None,
                    )
                    ingested.append(record.doc_id)
                except KnowledgeError as exc:
                    failures.append({"index": index, "error": str(exc)})
                except Exception as exc:
                    logger.warning("Knowledge import document failed (%s)", type(exc).__name__)
                    failures.append({"index": index, "error": "Could not process document"})
            return {"imported": len(ingested), "doc_ids": ingested, "failed": failures,
                    "stats": service.knowledge.stats()}
        return await asyncio.to_thread(ingest_all)

    @app.post("/api/knowledge/seed", tags=["knowledge"])
    async def knowledge_seed(x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        await wait_for_resource_capacity()
        count = await asyncio.to_thread(service.knowledge.seed_from_repo)
        return {"ingested": count, "stats": service.knowledge.stats()}

    # ---------------------------------------------------------------- evolution
    @app.get("/api/evolution", tags=["evolution"])
    async def evolution(agent_id: Optional[str] = None) -> Dict[str, Any]:
        records = service.evolution.history(agent_id)
        return {"records": [r.model_dump() for r in records], "count": len(records),
                "attempts": service.db.list_evolution_attempts(agent_id=agent_id)}

    # ---------------------------------------------------------------- events
    @app.get("/api/events", tags=["events"])
    async def events(project_id: Optional[str] = None, limit: int = 100) -> Dict[str, Any]:
        rows = service.db.list_events(project_id, limit=limit)
        return {"events": [{**e, "message": redact(e.get("message", ""))} for e in rows]}

    @app.get("/api/stream", tags=["events"])
    async def stream(project_id: Optional[str] = None):
        """Server-Sent Events: live collaboration feed for the UI."""
        queue = get_bus().subscribe_queue()

        async def generator():
            # replay a little history so a fresh tab is not empty
            for event in reversed(service.db.list_events(project_id, limit=25)):
                if project_id and event.get("project_id") != project_id:
                    continue
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            try:
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=20)
                    except asyncio.TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    payload = event.model_dump()
                    if project_id and payload.get("project_id") != project_id:
                        continue
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            except asyncio.CancelledError:  # client disconnected
                raise
            finally:
                get_bus().unsubscribe_queue(queue)

        return StreamingResponse(generator(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ------------------------------------------------------------- openagents
    @app.get("/api/openagents/status", tags=["openagents"])
    async def openagents_status() -> Dict[str, Any]:
        return await bridge.status()

    @app.get("/api/openagents/workspace/status", tags=["openagents"])
    async def workspace_status() -> Dict[str, Any]:
        from ..runtime.workspace_agents import configuration_error
        task = getattr(app.state, "workspace_task", None)
        agent_error = configuration_error(settings, service.db)
        return {**(await workspace.status()), "mirror": app.state.workspace_mirror,
                "poller_running": bool(task and not task.done()),
                "mode": "project-mirror+experimental-agents" if settings.workspace_agents_enabled else "project-mirror",
                "autonomous_workspace_agents": not bool(agent_error),
                "agents_enabled": settings.workspace_agents_enabled, "agents_error": agent_error,
                "running_agent_projects": list(service._workspace_runtimes)}

    @app.post("/api/projects/{project_id}/workspace/sync", tags=["openagents"])
    async def workspace_sync_project(project_id: str, x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            project = service.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Project not found") from exc
        from ..runtime.workspace_agents import MODE
        if project.metadata.get("execution_mode") == MODE:
            raise HTTPException(status_code=409, detail="Workspace agent runs already use their own project thread")
        try:
            result = await workspace.sync_project(project)
        except WorkspaceBridgeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        errors = app.state.workspace_mirror["project_errors"]
        errors.pop(project_id, None)
        app.state.workspace_mirror.update(last_error=next(iter(errors.values()), ""),
                                          last_project_id=project_id, last_result=result)
        return {"mode": "project-mirror", **result}

    @app.post("/api/openagents/sync", tags=["openagents"])
    async def openagents_sync(x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        return await bridge.sync_company()

    @app.post("/api/openagents/events", tags=["openagents"])
    async def openagents_event(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        """Receive an event mirrored from the OpenAgents workspace."""
        text = str(payload.get("text") or "")[:8000]
        sender = str(payload.get("source_id") or payload.get("agent_id") or "openagents")
        channel = str(payload.get("channel") or "board-room")
        if not text:
            raise HTTPException(status_code=400, detail="text is required")
        room = service.board_room(channel)
        message = service.record_external_message(room.room_id, sender, text)
        await get_bus().publish("openagents.message", room_id=room.room_id, agent_id=sender,
                                message=f"{sender}: {text[:160]}",
                                payload={"channel": channel, "message_id": message.message_id})
        return {"ok": True, "message": message.model_dump()}

    @app.post("/api/openagents/agent-work", tags=["openagents"])
    async def openagents_agent_work(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        """An OpenAgents agent reports work: record it and let the room respond."""
        agent_id = str(payload.get("agent_id") or "")
        text = str(payload.get("text") or "")[:8000]
        channel = str(payload.get("channel") or "board-room")
        event = str(payload.get("event") or "agent.work")
        if not text:
            raise HTTPException(status_code=400, detail="text is required")
        room = service.board_room(channel)
        sender = agent_id or "openagents"
        message = service.record_external_message(room.room_id, sender, text)
        await get_bus().publish("openagents.work", room_id=room.room_id, agent_id=sender,
                                message=f"[{event}] {text[:160]}",
                                payload={"channel": channel, "message_id": message.message_id})
        # External reports are untrusted. Recording one must not implicitly
        # trigger an unmetered company model call or a feedback loop.
        return {"ok": True, "message": message.model_dump(), "reply": None}

    @app.post("/api/openagents/report", tags=["openagents"])
    async def openagents_report(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        summary = str(payload.get("summary") or "")[:4000]
        if not summary:
            raise HTTPException(status_code=400, detail="summary is required")
        kind = str(payload.get("kind") or "finding")
        if kind not in {"finding", "blocker", "decision"}:
            kind = "finding"
        await get_bus().publish(f"openagents.{kind}",
                                agent_id=str(payload.get("agent_id") or "openagents")[:100],
                                message=summary[:300])
        return {"ok": True}

    @app.get("/api/agents/{agent_id}/consultation", tags=["agents", "workspace"])
    async def consultation_history(agent_id: str, limit: int = Query(default=300, ge=1, le=1000)) -> Dict[str, Any]:
        try:
            service.directory.get(agent_id)
        except DirectoryError as exc:
            raise HTTPException(status_code=404, detail="Agent not found") from exc
        name = f"Consultation · {agent_id}"
        room = next((r for r in service.db.list_rooms() if r.get("kind") == "dm" and r.get("name") == name), None)
        return {"room": room, "messages": service.db.list_messages(room["room_id"], limit=limit) if room else []}

    @app.post("/api/consult", tags=["workspace"])
    async def consult(payload: AskIn, x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """Ask any agent a question outside a project (ad-hoc consultation room)."""
        service.auth.require_founder_or_session(x_founder_token)
        try:
            message = await service.consult(payload.agent_id, payload.question)
        except (DirectoryError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ProjectExecutionError as exc:
            status = 409 if "token budget insufficient" in str(exc).lower() else 502
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        return {"message": message.model_dump()}

    @app.get("/api/openagents/bundle", tags=["openagents"])
    async def openagents_bundle() -> Dict[str, Any]:
        """Ready-to-run OpenAgents network + agent definitions generated from the roster."""
        return bridge.build_bundle()

    # ---------------------------------------------------------------- backups
    @app.post("/api/admin/backup", tags=["admin"])
    async def backup(x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        path = service.backup()
        return {"backup": str(path), "size": path.stat().st_size}

    @app.exception_handler(AccessDenied)
    async def access_denied_handler(request, exc):  # pragma: no cover - framework hook
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(ProjectExecutionError)
    async def execution_error_handler(request, exc):
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(DatabaseUnavailable)
    async def database_unavailable_handler(request, exc):  # pragma: no cover - framework hook
        # Refuse to keep serving with a vanished database file. The message is
        # the operator instruction, not a stack trace; no data is returned.
        return JSONResponse(status_code=503, content={
            "detail": str(exc), "code": "database_unavailable"})

    from .controls import control_router
    from .tool_discovery import discovery_router
    from .native_apps import native_router
    from .document_study import study_router
    from .memory import memory_router
    from ..core.native_apps import NativeManager
    from ..core.media_studio import MediaStudio
    from .media import media_router
    native_manager = NativeManager(service, settings)
    media_studio = MediaStudio(service, settings)
    study_manager = service.document_study
    app.state.study_manager = study_manager
    app.state.native_manager = native_manager
    app.state.media_studio = media_studio
    app.router.routes.extend(control_router(service, settings).routes)
    app.router.routes.extend(discovery_router(service, settings).routes)
    app.router.routes.extend(native_router(native_manager).routes)
    app.router.routes.extend(media_router(media_studio).routes)
    app.router.routes.extend(study_router(study_manager).routes)
    app.router.routes.extend(memory_router(service, settings).routes)

    @app.on_event("startup")
    async def recover_native_jobs():
        native_manager.recover_interrupted()
        media_studio.recover_interrupted()
        study_manager.recover_interrupted()
        service.clear_interrupted_document_permissions()

    @app.on_event("shutdown")
    async def stop_native_jobs():
        tasks = (list(native_manager.tasks.values()) + list(media_studio.tasks.values())
                 + list(study_manager.tasks.values()))
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # --------------------------------------------------------------------- UI
    if UI_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")

        @app.get("/", response_class=HTMLResponse, include_in_schema=False)
        async def index() -> Any:
            index_file = UI_DIR / "index.html"
            if index_file.exists():
                return FileResponse(str(index_file))
            return HTMLResponse("<h1>Ravinqa</h1><p>UI not found.</p>")

        @app.get("/ui/{path:path}", response_class=HTMLResponse, include_in_schema=False)
        async def ui_files(path: str) -> Any:
            target = ensure_safe_path(UI_DIR, path)
            if target.is_file():
                return FileResponse(str(target))
            raise HTTPException(status_code=404, detail="not found")

    return app


app = create_app()
