"""HTTP API for AI Company OS (FastAPI).

Endpoints are grouped by the sections the founder asked for:
Dashboard, Organization, Workspace, Agents, Projects, Knowledge, Decisions,
Approvals, Evolution, plus an SSE live feed and the OpenAgents bridge status.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Body, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..core.bus import get_bus
from ..core.config import get_settings
from ..core.security import AccessDenied, ensure_safe_path, redact
from ..models import AgentStatus, FounderRequest, ModelConfig
from ..org.directory import DirectoryError
from ..runtime.company_service import get_service
from ..runtime.openagents_bridge import OpenAgentsBridge

logger = logging.getLogger(__name__)
UI_DIR = Path(__file__).resolve().parent.parent / "ui"


class ProjectCreate(BaseModel):
    goal: str = Field(..., min_length=3)
    name: Optional[str] = None
    constraints: List[str] = Field(default_factory=list)
    team: List[str] = Field(default_factory=list)
    run: bool = True


class AgentPatch(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    department: Optional[str] = None
    emoji: Optional[str] = None
    color: Optional[str] = None
    persona: Optional[str] = None
    mission: Optional[str] = None
    instruction: Optional[str] = None
    capabilities: Optional[List[str]] = None
    tools: Optional[List[str]] = None
    knowledge_scopes: Optional[List[str]] = None
    reports_to: Optional[str] = None
    status: Optional[str] = None
    model: Optional[Dict[str, Any]] = None


class AgentCreate(BaseModel):
    agent_id: Optional[str] = None
    name: str
    role: str
    department: str = "General"
    persona: str = ""
    mission: str = ""
    instruction: str = ""
    capabilities: List[str] = Field(default_factory=list)
    tools: List[str] = Field(default_factory=list)
    knowledge_scopes: List[str] = Field(default_factory=lambda: ["shared"])
    reports_to: Optional[str] = "ceo"
    emoji: str = "🤖"
    color: str = "#6C8CFF"
    model: Optional[Dict[str, Any]] = None


class MessageIn(BaseModel):
    text: str = Field(..., min_length=1)
    mentions: List[str] = Field(default_factory=list)


class AskIn(BaseModel):
    agent_id: str
    question: str


class ApprovalDecision(BaseModel):
    approve: bool
    note: str = ""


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
    policies: Optional[Dict[str, Any]] = None


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="AI Company OS",
        description="Autonomous AI company with a CEO, 12 specialists, self-improving agents, "
                    "real agent-to-agent collaboration and RAG knowledge, built on OpenAgents.",
        version="1.0.0",
    )
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins or ["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    service = get_service()
    bridge = OpenAgentsBridge(settings=settings, service=service)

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

    @app.get("/api/config", tags=["system"])
    async def config() -> Dict[str, Any]:
        return {
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "base_url": settings.llm_base_url or None,
            "embedding": settings.embedding_provider,
            "evolution": settings.evolution_enabled,
            "budgets": {
                "max_rounds": settings.max_rounds, "max_turns": settings.max_turns,
                "max_seconds": settings.max_seconds, "max_tokens": settings.max_tokens_budget,
            },
            "openagents": {"enabled": settings.openagents_enabled, "base_url": settings.openagents_base_url},
            "requires_founder_token": settings.require_founder_token,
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
            profile.default_model = ModelConfig(**patch.default_model)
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

    @app.patch("/api/agents/{agent_id}", tags=["agents"])
    async def patch_agent(agent_id: str, patch: AgentPatch,
                          x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        data = {k: v for k, v in patch.model_dump().items() if v is not None}
        try:
            agent = service.directory.update(agent_id, data)
        except DirectoryError as exc:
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
        patch: Dict[str, Any] = {}
        if "model" in payload or {"provider", "model", "base_url"} & set(payload):
            merge_keys = {"provider", "model", "base_url", "temperature", "max_tokens"}
            patch["model"] = {k: payload[k] for k in merge_keys if k in payload}
        if payload.get("instruction"):
            patch["instruction"] = str(payload["instruction"])
        if payload.get("persona"):
            patch["persona"] = str(payload["persona"])
        if not patch:
            raise HTTPException(status_code=400, detail="nothing to update")
        try:
            agent = service.directory.update(agent_id, patch)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"agent": agent.model_dump()}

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
            "skills": [s.model_dump() for s in agent.skills],
            "metrics": agent.metrics.model_dump(),
            "history": [h.model_dump() for h in service.evolution.history(agent_id)],
        }

    @app.post("/api/agents/{agent_id}/rollback/{evolution_id}", tags=["agents", "evolution"])
    async def rollback(agent_id: str, evolution_id: str,
                       x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            agent = service.evolution.rollback(evolution_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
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

    @app.post("/api/projects", tags=["projects"])
    async def create_project(payload: ProjectCreate,
                             x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        project = service.create_project(goal=payload.goal, name=payload.name,
                                         constraints=payload.constraints, team=payload.team)
        await get_bus().publish("project.created", project_id=project.project_id,
                                message=f"Founder request received: {payload.goal[:160]}")
        handle = None
        if payload.run:
            handle = service.start_project(project.project_id, payload.goal)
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
            handle = service.start_project(project_id)
            return {"run": handle.model_dump()}
        updated = await service.run_project_blocking(project_id)
        return {"project": updated.model_dump()}

    @app.post("/api/projects/{project_id}/cancel", tags=["projects"])
    async def cancel_project(project_id: str, x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            project = service.cancel_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"project": project.model_dump()}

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
        doc = service.knowledge.add_document(
            title=payload.title, text=payload.text, scope=payload.scope,
            tags=payload.tags, allowed_agents=payload.allowed_agents,
        )
        await get_bus().publish("knowledge.ingested", message=f"{doc.title} ({doc.chunks} chunks)")
        return {"document": doc.model_dump()}

    @app.post("/api/knowledge/upload", tags=["knowledge"])
    async def knowledge_upload(file: UploadFile = File(...), scope: str = Form(default="shared"),
                               title: Optional[str] = Form(default=None),
                               x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        safe_name = Path(file.filename or "upload.txt").name
        target = ensure_safe_path(service.knowledge.settings.uploads_dir, safe_name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(await file.read())
        try:
            doc = service.knowledge.add_file(target, scope=scope, title=title)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await get_bus().publish("knowledge.ingested", message=f"{doc.title} ({doc.chunks} chunks)")
        return {"document": doc.model_dump()}

    @app.get("/api/knowledge/search", tags=["knowledge"])
    async def knowledge_search(q: str, scope: Optional[str] = None,
                               agent_id: Optional[str] = None, top_k: int = 5) -> Dict[str, Any]:
        scopes = [scope] if scope else None
        hits = service.knowledge.search(q, scopes=scopes, agent_id=agent_id, top_k=top_k)
        return {"query": q, "hits": [h.model_dump() for h in hits]}

    @app.delete("/api/knowledge/{doc_id}", tags=["knowledge"])
    async def knowledge_delete(doc_id: str, x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        try:
            service.knowledge.delete(doc_id)
        except Exception as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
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
        docs: List[Dict[str, Any]] = []
        if isinstance(payload.get("documents"), list):
            docs.extend(payload["documents"])
        for kb in payload.get("knowledge_bases") or []:
            scope = (kb.get("name") or "shared").strip().lower().replace(" ", "_")
            for doc in kb.get("documents") or []:
                docs.append({**doc, "scope": doc.get("scope") or scope})
        ingested = []
        for doc in docs[:500]:
            title = str(doc.get("title") or doc.get("name") or "Imported document")[:200]
            text = str(doc.get("content") or doc.get("text") or doc.get("body") or "")
            if not text.strip():
                continue
            record = service.knowledge.add_document(
                title=title, text=text, scope=str(doc.get("scope") or "shared"),
                tags=[str(t) for t in (doc.get("tags") or [])],
                allowed_agents=[str(a) for a in (doc.get("allowed_agents") or [])] or None,
            )
            ingested.append(record.doc_id)
        return {"imported": len(ingested), "doc_ids": ingested,
                "stats": service.knowledge.stats()}

    @app.post("/api/knowledge/seed", tags=["knowledge"])
    async def knowledge_seed(x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        service.auth.require_founder_or_session(x_founder_token)
        count = service.knowledge.seed_from_repo()
        return {"ingested": count, "stats": service.knowledge.stats()}

    # ---------------------------------------------------------------- evolution
    @app.get("/api/evolution", tags=["evolution"])
    async def evolution(agent_id: Optional[str] = None) -> Dict[str, Any]:
        records = service.evolution.history(agent_id)
        return {"records": [r.model_dump() for r in records], "count": len(records)}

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
        # let the CEO (office director) respond to the room, like a real colleague would
        response = None
        agent = service.directory.try_get(sender)
        if agent and agent.agent_id != "ceo" and agent.status.value == "active":
            try:
                response = await service.consult_in_room(agent.agent_id, room, text)
            except Exception as exc:  # never fail the bridge
                logger.warning("agent-work consult failed: %s", exc)
        return {"ok": True, "message": message.model_dump(),
                "reply": response.model_dump() if response else None}

    @app.post("/api/openagents/report", tags=["openagents"])
    async def openagents_report(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        summary = str(payload.get("summary") or "")[:4000]
        if not summary:
            raise HTTPException(status_code=400, detail="summary is required")
        await get_bus().publish(f"openagents.{payload.get('kind') or 'finding'}",
                                agent_id=payload.get("agent_id") or "openagents",
                                message=summary[:300])
        return {"ok": True}

    @app.post("/api/consult", tags=["workspace"])
    async def consult(payload: AskIn, x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """Ask any agent a question outside a project (ad-hoc consultation room)."""
        service.auth.require_founder_or_session(x_founder_token)
        try:
            message = await service.consult(payload.agent_id, payload.question)
        except (DirectoryError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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

    # --------------------------------------------------------------------- UI
    if UI_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")

        @app.get("/", response_class=HTMLResponse, include_in_schema=False)
        async def index() -> Any:
            index_file = UI_DIR / "index.html"
            if index_file.exists():
                return FileResponse(str(index_file))
            return HTMLResponse("<h1>AI Company OS</h1><p>UI not found.</p>")

        @app.get("/ui/{path:path}", response_class=HTMLResponse, include_in_schema=False)
        async def ui_files(path: str) -> Any:
            target = ensure_safe_path(UI_DIR, path)
            if target.is_file():
                return FileResponse(str(target))
            raise HTTPException(status_code=404, detail="not found")

    return app


app = create_app()
