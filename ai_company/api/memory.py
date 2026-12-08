"""Founder-controlled local memory-map connector API.

Remote agent connectors can call this API through a private network such as
Tailscale. Company-level writes and curation require founder authentication;
normal agents submit only source-linked project candidates from the runtime.
"""
from __future__ import annotations

import asyncio
import hmac
import json
from typing import Literal, Optional

from fastapi import APIRouter, Body, Header, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from ..core.memory_map import MemoryMapError, MemoryKind


class MemoryWrite(BaseModel):
    kind: MemoryKind
    content: str = Field(min_length=8, max_length=700)
    entity: str = Field(default="", max_length=120)
    scope: Literal["company", "project"] = "company"
    project_id: str = Field(default="", max_length=100)
    source_refs: list[str] = Field(default_factory=list, max_length=12)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class MemoryDecision(BaseModel):
    target_scope: Literal["keep", "company"] = "keep"
    reason: str = Field(default="", max_length=300)


class MemoryRevision(BaseModel):
    content: str = Field(min_length=8, max_length=700)
    source_refs: Optional[list[str]] = Field(default=None, max_length=12)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


def memory_router(service, settings) -> APIRouter:
    router = APIRouter()
    memory = service.engine.memory_map

    def authorize(token: Optional[str]) -> None:
        # The console authenticates with a signed founder session after login,
        # so accept either it or the raw founder token exactly like the rest of
        # the founder API. The restricted connector token is never accepted here.
        service.auth.require_founder_or_session(token)

    @router.get("/api/memory/search", tags=["memory map"])
    async def search_memory(q: str = Query(min_length=2, max_length=1000),
                           project_id: Optional[str] = Query(default=None, max_length=100),
                           agent_id: Optional[str] = Query(default=None, max_length=100),
                           top_k: int = Query(default=8, ge=1, le=25),
                           x_founder_token: Optional[str] = Header(default=None)):
        authorize(x_founder_token)
        if agent_id:
            agent = service.directory.try_get(agent_id)
            if not agent:
                raise HTTPException(status_code=404, detail="Agent not found")
        try:
            items = await asyncio.to_thread(memory.search, q, agent_id=agent_id, project_id=project_id,
                                            top_k=top_k, include_candidates=True)
        except MemoryMapError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"query": q, "items": items}

    @router.get("/api/memory/pending", tags=["memory map"])
    async def pending_memory(project_id: Optional[str] = Query(default=None, max_length=100),
                             limit: int = Query(default=100, ge=1, le=500),
                             x_founder_token: Optional[str] = Header(default=None)):
        authorize(x_founder_token)
        return {"items": await asyncio.to_thread(memory.pending, project_id=project_id, limit=limit)}

    @router.post("/api/memory/points", tags=["memory map"])
    async def add_memory(payload: MemoryWrite, x_founder_token: Optional[str] = Header(default=None)):
        authorize(x_founder_token)
        scope = "company"
        if payload.scope == "project":
            try:
                scope = memory.project_scope(payload.project_id)
                memory._project_access(payload.project_id, None)
            except MemoryMapError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        try:
            item = await asyncio.to_thread(memory.add, kind=payload.kind, content=payload.content,
                entity=payload.entity, scope=scope, source_refs=payload.source_refs,
                confidence=payload.confidence, created_by="founder", status="active")
        except MemoryMapError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"item": item}

    @router.post("/api/memory/points/{memory_id}/approve", tags=["memory map"])
    async def approve_memory(memory_id: str, payload: MemoryDecision,
                             x_founder_token: Optional[str] = Header(default=None)):
        authorize(x_founder_token)
        target_scope = "company" if payload.target_scope == "company" else None
        try:
            item = await asyncio.to_thread(memory.approve, memory_id, actor_id="founder", target_scope=target_scope)
        except MemoryMapError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"item": item}

    @router.post("/api/memory/points/{memory_id}/reject", tags=["memory map"])
    async def reject_memory(memory_id: str, payload: MemoryDecision,
                            x_founder_token: Optional[str] = Header(default=None)):
        authorize(x_founder_token)
        try:
            item = await asyncio.to_thread(memory.reject, memory_id, actor_id="founder", reason=payload.reason)
        except MemoryMapError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"item": item}

    @router.post("/api/memory/points/{memory_id}/revise", tags=["memory map"])
    async def revise_memory(memory_id: str, payload: MemoryRevision,
                            x_founder_token: Optional[str] = Header(default=None)):
        authorize(x_founder_token)
        try:
            item = await asyncio.to_thread(memory.revise, memory_id, content=payload.content,
                                           actor_id="founder", source_refs=payload.source_refs,
                                           confidence=payload.confidence)
        except MemoryMapError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"item": item}

    @router.get("/api/memory/points/{memory_id}/history", tags=["memory map"])
    async def memory_history(memory_id: str, x_founder_token: Optional[str] = Header(default=None)):
        authorize(x_founder_token)
        history = await asyncio.to_thread(memory.history, memory_id)
        if not history:
            raise HTTPException(status_code=404, detail="Memory point not found")
        return {"history": history}

    # Stateless MCP over Streamable HTTP: private-network agent clients share
    # this provider-independent memory map and the existing document vault.
    # Tool access is deliberately narrower than founder curation: agents may
    # search and propose source-backed project points, never approve/promote.
    mcp_tools = [
        {"name": "memory_search", "description": "Retrieve cited company and project memory points.",
         "inputSchema": {"type": "object", "properties": {
             "query": {"type": "string", "minLength": 2}, "agent_id": {"type": "string"},
             "project_id": {"type": "string"}, "top_k": {"type": "integer", "minimum": 1, "maximum": 12}},
             "required": ["query", "agent_id"], "additionalProperties": False}},
        {"name": "vault_search", "description": "Search the full source-document vault and return exact cited excerpts.",
         "inputSchema": {"type": "object", "properties": {
             "query": {"type": "string", "minLength": 2}, "agent_id": {"type": "string"},
             "project_id": {"type": "string"}, "top_k": {"type": "integer", "minimum": 1, "maximum": 12}},
             "required": ["query", "agent_id"], "additionalProperties": False}},
        {"name": "memory_propose", "description": "Store an evidence-linked project memory candidate for team and founder review.",
         "inputSchema": {"type": "object", "properties": {
             "agent_id": {"type": "string"}, "project_id": {"type": "string"},
             "kind": {"type": "string", "enum": ["preference", "goal", "decision", "policy", "entity", "project_status", "procedure", "risk", "metric"]},
             "entity": {"type": "string", "maxLength": 120}, "content": {"type": "string", "minLength": 8, "maxLength": 700},
             "source_refs": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 12},
             "confidence": {"type": "number", "minimum": 0, "maximum": 1}},
             "required": ["agent_id", "project_id", "kind", "content", "source_refs"], "additionalProperties": False}},
    ]

    def mcp_reply(request_id, result):
        return JSONResponse({"jsonrpc": "2.0", "id": request_id, "result": result},
                            headers={"MCP-Protocol-Version": "2025-03-26"})

    def mcp_tool_result(data, *, is_error=False):
        text = json.dumps(data, ensure_ascii=False)
        return {"content": [{"type": "text", "text": text}], "structuredContent": data,
                "isError": is_error}

    @router.post("/mcp", tags=["memory connector"])
    async def mcp_endpoint(payload: dict = Body(...), authorization: Optional[str] = Header(default=None),
                           x_founder_token: Optional[str] = Header(default=None)):
        token = x_founder_token
        if authorization and authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
        founder_access = service.auth.is_founder_or_session(token)
        connector_access = bool(settings.memory_connector_token and token and
                                hmac.compare_digest(token.encode("utf-8"), settings.memory_connector_token.encode("utf-8")))
        if not founder_access and not connector_access:
            return JSONResponse({"jsonrpc": "2.0", "id": payload.get("id"), "error": {
                "code": -32001, "message": "Memory connector authentication required"}}, status_code=401)
        request_id = payload.get("id")
        method = payload.get("method")
        params = payload.get("params") or {}
        if not isinstance(method, str) or not isinstance(params, dict):
            return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {
                "code": -32600, "message": "Invalid JSON-RPC request"}}, status_code=400)
        if method == "notifications/initialized":
            return Response(status_code=202)
        if method == "initialize":
            return mcp_reply(request_id, {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                "serverInfo": {"name": "ravinqa-shared-memory", "version": "1.0"},
                "instructions": "Use memory_search for compact shared points and vault_search for cited original sources. Store reusable project facts with memory_propose; company promotion is founder-only."})
        if method == "ping":
            return mcp_reply(request_id, {})
        if method == "tools/list":
            return mcp_reply(request_id, {"tools": mcp_tools})
        if method != "tools/call":
            return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {
                "code": -32601, "message": "Unsupported memory connector method"}}, status_code=404)
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if name not in {tool["name"] for tool in mcp_tools} or not isinstance(arguments, dict):
            return mcp_reply(request_id, mcp_tool_result({"error": "Unknown tool or invalid arguments"}, is_error=True))
        try:
            agent_id = str(arguments.get("agent_id") or "")
            agent = service.directory.try_get(agent_id)
            if not agent or agent.status.value != "active":
                raise MemoryMapError("Agent not found or inactive")
            if name == "memory_search":
                data = {"items": await asyncio.to_thread(memory.search, str(arguments.get("query") or ""),
                    agent_id=agent_id, project_id=arguments.get("project_id"),
                    top_k=int(arguments.get("top_k", 8)), include_candidates=True)}
            elif name == "vault_search":
                data = await asyncio.to_thread(service.knowledge.answer_context,
                    str(arguments.get("query") or ""), agent_id=agent_id,
                    project_id=arguments.get("project_id"), top_k=int(arguments.get("top_k", 4)))
            else:
                project_id = str(arguments.get("project_id") or "")
                if not project_id:
                    raise MemoryMapError("Project scope is required for agent memory proposals")
                item = await asyncio.to_thread(memory.add, kind=arguments.get("kind"),
                    content=arguments.get("content", ""), entity=arguments.get("entity", ""),
                    scope=memory.project_scope(project_id), source_refs=arguments.get("source_refs", []),
                    confidence=arguments.get("confidence", 0.5), created_by=agent_id,
                    status="candidate", agent_id=agent_id)
                data = {"item": item, "note": "Candidate saved; founder approval is required for company-wide promotion."}
            return mcp_reply(request_id, mcp_tool_result(data))
        except (MemoryMapError, ValueError, TypeError) as exc:
            return mcp_reply(request_id, mcp_tool_result({"error": str(exc)}, is_error=True))
        except Exception:
            return mcp_reply(request_id, mcp_tool_result({"error": "Memory connector operation failed"}, is_error=True))

    return router
