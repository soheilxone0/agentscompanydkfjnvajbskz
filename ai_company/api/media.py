"""Founder-approved image and video generation through a ComfyUI server.

Routes are deliberately shaped like the native-app ones: an explicit founder
confirmation is required for every execution, the employee only proposes a
plain-text specification, and the generated file is served through an
authenticated endpoint. Simulation is labelled, never silently substituted.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..core.llm import (ModelCallTimeout, build_llm, call_llm,
                        effective_llm_timeout, model_output_truncated, parse_json,
                        safe_model_error)
from ..core.media_studio import MediaError, MediaSpec, MediaStudio
from ..models import AgentStatus, ProjectStatus


class MediaRequest(BaseModel):
    agent_id: str = Field(min_length=1, max_length=100)
    project_id: str = Field(min_length=1, max_length=100)
    kind: Literal["image", "video"] = "image"
    brief: str = Field(min_length=3, max_length=2000)
    width: int = Field(default=1024, ge=256, le=2048)
    height: int = Field(default=1024, ge=256, le=2048)
    frames: int = Field(default=33, ge=9, le=161)


class Confirmation(BaseModel):
    confirmed: bool = False


class AgentProposal(BaseModel):
    agent_id: str = Field(min_length=1, max_length=100)
    project_id: str = Field(min_length=1, max_length=100)
    kind: Literal["image", "video"] = "image"
    request: str = Field(min_length=3, max_length=2000)
    width: int = Field(default=1024, ge=256, le=2048)
    height: int = Field(default=1024, ge=256, le=2048)
    frames: int = Field(default=33, ge=9, le=161)


def media_router(studio: MediaStudio) -> APIRouter:
    router = APIRouter()
    service, settings = studio.service, studio.settings

    def guard(token: Optional[str], *, execute: bool = False) -> None:
        service.auth.require_founder_or_session(token)
        if not settings.require_founder_token:
            raise HTTPException(status_code=403, detail="Media generation requires founder authentication")
        if execute and not settings.media_enabled:
            raise HTTPException(
                status_code=403,
                detail="Set COMPANY_MEDIA_ENABLED=true and COMPANY_COMFYUI_BASE_URL on the trusted host, then restart")

    # ------------------------------------------------------------- configuration
    @router.get("/api/media", tags=["media"])
    async def media_status(x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        if not settings.require_founder_token:
            # An isolated demo with authentication turned off never generates
            # media; still report the shape so the UI can explain why.
            return {"enabled": False, "authentication_enabled": False,
                    "config": {**studio.config(), "enabled": False}}
        guard(x_founder_token)
        return {"enabled": settings.media_enabled, "authentication_enabled": True,
                "config": studio.config()}

    @router.get("/api/media/probe", tags=["media"])
    async def media_probe(x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """Check whether the configured ComfyUI host answers. Generates nothing."""
        guard(x_founder_token)
        return await studio.probe()

    # --------------------------------------------------------------------- jobs
    @router.get("/api/media/jobs", tags=["media"])
    async def list_jobs(project_id: Optional[str] = None,
                        x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        guard(x_founder_token)
        return {"jobs": studio.jobs(project_id)}

    @router.post("/api/media/jobs", tags=["media"])
    async def create_job(payload: MediaRequest,
                         x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """Create a *prepared* job from the founder's own brief (still needs approval)."""
        guard(x_founder_token, execute=True)
        spec = MediaSpec(kind=payload.kind, prompt=payload.brief, width=payload.width,
                         height=payload.height, frames=payload.frames,
                         title=payload.brief[:80])
        try:
            job = await asyncio.to_thread(
                studio.create_job, agent_id=payload.agent_id, project_id=payload.project_id, spec=spec,
                provider="founder", model="founder-brief")
        except MediaError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"job": job}

    @router.post("/api/media/jobs/propose", tags=["media"])
    async def propose_from_agent(payload: AgentProposal,
                                 x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        """Ask an active employee's model to turn a request into a media spec.

        The model returns JSON only; it cannot choose a model file, a workflow,
        a path or a command. A truncated or invalid answer creates no job.
        """
        guard(x_founder_token, execute=True)
        try:
            studio.authorize_agent(payload.agent_id, payload.project_id)
        except MediaError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        agent = service.directory.try_get(payload.agent_id)
        if not agent or agent.status != AgentStatus.ACTIVE:
            raise HTTPException(status_code=400, detail="The selected agent is not active")
        cfg = service.engine._model_config(agent, service.get_project(payload.project_id))
        llm = build_llm(settings, cfg, db=service.db)
        aspect = "video" if payload.kind == "video" else "image"
        prompt = (
            "[[TASK:media_spec]]\n"
            f"You are {agent.name}, {agent.role}. Turn the founder's request into one {aspect} generation "
            "specification. Reply with STRICT JSON and nothing else.\n"
            'Schema: {"prompt": "detailed visual description, at most 700 characters", '
            '"negative_prompt": "what to avoid, at most 200 characters", '
            '"steps": 1-80, "cfg": 0-30}\n'
            "Describe only what is visible: subject, style, lighting, camera, composition. "
            "Do not include file paths, model names, commands, code or personal data. "
            "Reply in English; generation models understand English prompts best.\n\n"
            f"FOUNDER REQUEST: {payload.request}"
        )
        try:
            # This endpoint is intentionally shorter than general project calls;
            # apply the cap at the adapter so capacity waits and provider I/O
            # report their true phase instead of being cancelled by an outer timer.
            llm.timeout = min(120.0, effective_llm_timeout(getattr(llm, "timeout", None)))
            response = await call_llm(
                llm, [{"role": "system", "content": agent.system_prompt},
                      {"role": "user", "content": prompt}],
                temperature=0.7, max_tokens=1200, json_mode=True, retries=0,
                agent_id=agent.agent_id, project_id=payload.project_id, kind="media_spec")
        except ModelCallTimeout as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except asyncio.TimeoutError:
            raise HTTPException(
                status_code=504,
                detail="The model operation timed out; provider usage may be unknown") from None
        if response.error:
            raise HTTPException(status_code=502,
                                detail=f"Model failed: {safe_model_error(response.error)}")
        if model_output_truncated(response):
            raise HTTPException(status_code=422, detail="The model's answer was truncated; nothing was prepared")
        plan = parse_json(response.text, {})
        description = str(plan.get("prompt") or "").strip()
        if len(description) < 8:
            raise HTTPException(status_code=422, detail="The model returned no usable prompt; nothing was prepared")
        try:
            steps = int(plan.get("steps") or (24 if payload.kind == "image" else 20))
        except (TypeError, ValueError):
            steps = 24
        try:
            cfg_value = float(plan.get("cfg") or (6.0 if payload.kind == "image" else 5.0))
        except (TypeError, ValueError):
            cfg_value = 6.0
        spec = MediaSpec(kind=payload.kind, prompt=description[:4000],
                         negative_prompt=str(plan.get("negative_prompt") or "")[:1000],
                         width=payload.width, height=payload.height, frames=payload.frames,
                         steps=max(1, min(80, steps)), cfg=max(0.0, min(30.0, cfg_value)),
                         title=payload.request[:80])
        try:
            job = await asyncio.to_thread(
                studio.create_job, agent_id=agent.agent_id, project_id=payload.project_id, spec=spec,
                provider=str(getattr(llm, "provider", "") or ""), model=str(getattr(llm, "model", "") or ""))
        except MediaError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"job": job, "proposal": spec.model_dump()}

    @router.get("/api/media/jobs/{job_id}", tags=["media"])
    async def get_job(job_id: str, x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        guard(x_founder_token)
        job = studio.job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Media job not found")
        return {"job": job}

    @router.post("/api/media/jobs/{job_id}/start", tags=["media"])
    async def start_job(job_id: str, payload: Confirmation,
                        x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        guard(x_founder_token, execute=True)
        if not payload.confirmed:
            raise HTTPException(status_code=400, detail="Explicit founder confirmation is required")
        try:
            job = studio.start(job_id)
        except MediaError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"job": job}

    @router.post("/api/media/jobs/{job_id}/cancel", tags=["media"])
    async def cancel_job(job_id: str,
                         x_founder_token: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        guard(x_founder_token, execute=True)
        try:
            return {"job": await studio.cancel(job_id)}
        except MediaError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/media/jobs/{job_id}/file/{filename}", tags=["media"])
    async def download(job_id: str, filename: str,
                       x_founder_token: Optional[str] = Header(default=None)) -> FileResponse:
        guard(x_founder_token)
        try:
            path = studio.output_path(job_id, filename)
        except MediaError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        media_type = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp",
                      ".mp4": "video/mp4", ".webm": "video/webm"}.get(path.suffix.lower(),
                                                                     "application/octet-stream")
        return FileResponse(path, media_type=media_type, filename=filename)

    return router
