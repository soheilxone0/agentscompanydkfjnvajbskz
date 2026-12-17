"""Founder-initiated coverage of indexed documents by a chosen agent."""
from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from ..core.document_study import DocumentStudy, StudyError


class StudyCreate(BaseModel):
    doc_id: str = Field(min_length=1, max_length=100)
    agent_id: str = Field(min_length=1, max_length=100)
    project_id: Optional[str] = Field(default=None, max_length=100)


class StudyAdvance(BaseModel):
    max_calls: int = Field(default=4, ge=1)


def study_router(manager: DocumentStudy) -> APIRouter:
    router = APIRouter()
    service = manager.service

    @router.post("/api/document-studies", tags=["knowledge"])
    async def create_study(payload: StudyCreate, x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        try:
            return {"study": manager.create(payload.doc_id, payload.agent_id, payload.project_id)}
        except StudyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/document-studies/{study_id}", tags=["knowledge"])
    async def read_study(study_id: str):
        try:
            return {"study": manager.get(study_id)}
        except StudyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/agents/{agent_id}/document-studies", tags=["knowledge", "agents"])
    async def list_agent_studies(agent_id: str):
        if not service.directory.try_get(agent_id):
            raise HTTPException(status_code=404, detail="Agent not found")
        return {"studies": manager.list_for_agent(agent_id)}

    @router.post("/api/document-studies/{study_id}/advance", tags=["knowledge"])
    async def advance_study(study_id: str, payload: StudyAdvance,
                            x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        try:
            return {"study": manager.start(study_id, payload.max_calls)}
        except StudyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/api/document-studies/{study_id}/cancel", tags=["knowledge"])
    async def cancel_study(study_id: str, x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        try:
            return {"study": manager.cancel(study_id)}
        except StudyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    return router
