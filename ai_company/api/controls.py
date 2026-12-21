"""Company setup, model configuration and read-only app connectors."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr

from ..core.bus import get_bus
from ..core.evaluation import normalize_goals
from ..core.integrations import Integrations, validate_app_url
from ..core.llm import (ModelCallTimeout, build_llm, call_llm, model_credential_audience, model_output_truncated,
                        normalize_model_api_key, parse_json, resolve_model_config, safe_model_error,
                        safe_model_error_code, validate_base_url)
from ..core.resource_limits import ResourcePolicy
from ..core.vault import Vault, VaultError
from ..models import AppConnection, CompanyProfile, ModelConfig, new_id
from ..org.directory import DirectoryError
from ..org.roster import COMMON_RULES


class ProposalRequest(BaseModel):
    description: str = Field(min_length=10, max_length=12000)


class ApplyProposal(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    mission: str = Field(min_length=1, max_length=12000)
    roles: List[Dict[str, Any]] = Field(default_factory=list)
    # The founder reviewed this sequence in the proposal; keep it instead of
    # discarding it when the roles are created.
    workflow: List[str] = Field(default_factory=list)


class SharedModelSettings(BaseModel):
    provider: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=160)
    base_url: Optional[str] = Field(default=None, max_length=1000)
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    max_tokens: Optional[int] = Field(default=None, ge=1, le=131072)
    context_window: Optional[int] = Field(default=None, ge=256, le=2_000_000)
    network_route: Optional[str] = None
    api_key: Optional[SecretStr] = None
    clear_api_key: bool = False
    # Saving a shared model applies it to the whole company unless the founder
    # deliberately enables the legacy per-member override mode.
    apply_to_all: bool = True


class ModelTest(BaseModel):
    agent_id: Optional[str] = None


class ModelDiscovery(BaseModel):
    agent_id: Optional[str] = Field(default=None, max_length=100)
    free_only: bool = False
    # Omitted provider retains the original saved-settings API. Supplying a
    # provider previews that form destination without persisting any changes.
    provider: Optional[str] = Field(default=None, max_length=80)
    base_url: Optional[str] = Field(default=None, max_length=1000)
    network_route: Optional[str] = None
    api_key: Optional[SecretStr] = None
    clear_api_key: bool = False


class ModelConnectionCheck(BaseModel):
    """No API-key field: this probe never loads a saved credential."""
    agent_id: Optional[str] = Field(default=None, max_length=100)
    provider: Optional[str] = Field(default=None, max_length=80)
    base_url: Optional[str] = Field(default=None, max_length=1000)
    network_route: Optional[str] = None


class IntegrationIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=2000)
    description: str = Field(default="", max_length=500)
    allowed_agents: List[str] = Field(default_factory=list)
    enabled: bool = True
    api_key: Optional[SecretStr] = None


def control_router(service, settings) -> APIRouter:
    router = APIRouter()
    vault = Vault(settings, service.db)

    @router.post("/api/company/propose", tags=["setup"])
    async def propose_company(payload: ProposalRequest, x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        ceo = service.directory.get_ceo()
        if ceo.status.value != "active":
            raise HTTPException(status_code=409, detail="Resume the CEO before requesting a proposal")
        from ..core.collaboration import GuardrailError
        from ..org.readiness import ReadinessError
        try:
            ready = await service.ensure_direct_agent(ceo.agent_id)
            ceo = service.directory.get_ceo()
            service.engine.readiness.assert_ready(ceo.agent_id, ready["assessment_id"])
        except (GuardrailError, ReadinessError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        roster = [{"id": a.agent_id, "role": a.role, "department": a.department} for a in service.directory.list()]
        prompt = f'''Analyse this company and propose a lean team and a concrete operating workflow.
COMPANY DESCRIPTION: {payload.description}
Current roster (can be reused): {json.dumps(roster, ensure_ascii=False)}
Reply in the language used in the company description. Return ONLY JSON: {{"name":"...", "mission":"...", "analysis":"...",
 "roles":[{{"name":"...", "role":"...", "department":"...", "mission":"...", "instruction":"..."}}],
 "workflow":["ordered step"], "goals":["measurable success criterion"]}}.
Recommend missing roles only; do not claim they have been hired. The founder must approve any creation.
[[TASK:company_proposal]]'''
        try:
            cfg = service.engine._model_config(ceo)
            llm = build_llm(settings, cfg, db=service.db)
            def preflight():
                service.auth.require_founder_or_session(x_founder_token)
                try:
                    service.engine.readiness.assert_ready(ceo.agent_id, ready["assessment_id"])
                except ReadinessError as exc:
                    raise HTTPException(status_code=409, detail=str(exc)) from exc
            result = await call_llm(llm, [{"role": "system", "content": ceo.system_prompt},
                                          {"role": "user", "content": prompt}],
                                    temperature=cfg.temperature if cfg.temperature is not None else ceo.creativity * 2,
                                    max_tokens=cfg.max_tokens or settings.llm_max_tokens, json_mode=True, agent_id=ceo.agent_id,
                                    kind="company_proposal", retries=0, preflight=preflight)
            preflight()
        except ModelCallTimeout as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except (ValueError, VaultError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if result.error:
            raise HTTPException(status_code=502, detail=f"Model connection failed: {safe_model_error(result.error)}")
        if model_output_truncated(result) is True:
            raise HTTPException(status_code=502, detail="The model proposal was truncated; no roles were created")
        data = parse_json(result.text, {})
        if not isinstance(data, dict):
            raise HTTPException(status_code=502, detail="The model did not return a valid proposal")
        roles = data.get("roles")
        if not isinstance(roles, list) or not roles:
            raise HTTPException(status_code=502, detail="The model did not return a valid proposal. Try another model.")
        clean_roles = []
        for role in roles:
            if not isinstance(role, dict) or not str(role.get("role") or role.get("name") or "").strip():
                raise HTTPException(status_code=502, detail="The proposal contains an invalid role; no roles were created")
            clean_roles.append({k: str(role.get(k) or "")[:1500] for k in ("name", "role", "department", "mission", "instruction")})
        return {"proposal": {"name": str(data.get("name") or "New company")[:120],
                              "mission": str(data.get("mission") or payload.description)[:12000],
                              "analysis": str(data.get("analysis") or "")[:4000], "roles": clean_roles,
                              "workflow": data.get("workflow") if isinstance(data.get("workflow"), list) else [],
                              "goals": data.get("goals") if isinstance(data.get("goals"), list) else []},
                "provider": result.provider, "model": result.model,
                "simulated": result.provider.lower() in {"mock", "offline", "deterministic"}}

    @router.post("/api/company/apply-proposal", tags=["setup"])
    async def apply_proposal(payload: ApplyProposal, x_founder_token: Optional[str] = Header(default=None)):
        """Founder explicitly selects which proposed roles to create; never auto-hire."""
        service.auth.require_founder_or_session(x_founder_token)
        profile = CompanyProfile(**(service.db.get_company() or {}))
        profile.name, profile.mission = payload.name, payload.mission
        if any(not str(role.get("role") or role.get("name") or "").strip() for role in payload.roles):
            raise HTTPException(status_code=400, detail="Every selected role needs a title")
        company_steps = [str(step).strip()[:300] for step in payload.workflow if str(step).strip()]
        created = []
        for role in payload.roles:
            title = str(role.get("role") or role.get("name") or "").strip()[:160]
            if not title:
                raise HTTPException(status_code=400, detail="Every selected role needs a title")
            name = str(role.get("name") or title).strip()[:120]
            extra = str(role.get("instruction") or "").strip()[:1500]
            # A role may name its own sequence; otherwise it inherits the
            # company-wide one the founder just approved.
            own = role.get("workflow")
            steps = ([str(x).strip()[:300] for x in own if str(x).strip()]
                     if isinstance(own, list) and own else company_steps)
            try:
                agent = service.directory.create(agent_id=new_id("role"), name=name, role=title,
                    department=str(role.get("department") or "General")[:120],
                    mission=str(role.get("mission") or "")[:1500],
                    instruction=COMMON_RULES + ("\n\n" + extra if extra else ""),
                    workflow=steps)
            except DirectoryError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            created.append(agent.model_dump())
        service.db.save_company(profile)
        await get_bus().publish("company.configured", message=f"Founder configured {profile.name} and created {len(created)} roles")
        return {"company": profile.model_dump(), "agents": created}

    @router.get("/api/model/presets", tags=["models"])
    async def model_presets():
        from ..core.providers import PRESETS
        return {"providers": PRESETS}

    @router.get("/api/model/local", tags=["models"])
    async def local_models(x_founder_token: Optional[str] = Header(default=None)):
        """Detect model servers running on this computer.

        Loopback only (never the LAN or the internet), short timeout, and
        one click for the console: if something is listening, the founder can
        select its models instead of typing a URL from memory.
        """
        service.auth.require_founder_or_session(x_founder_token)
        from ..core.providers import probe_local_models
        servers = await probe_local_models()
        return {"servers": servers, "found": bool(servers),
                "hint": "" if servers else
                "No local model server answered. Start Ollama (or LM Studio) and retry; "
                "local models run on this computer and need no API key."}

    def preview_model_config(payload, *, clear_key: bool = False):
        """Resolve an unsaved form without loading any model credential."""
        from ..core.model_network import validate_model_network_route
        agent = service.directory.get(payload.agent_id) if payload.agent_id else None
        company = service.db.get_company() or {}
        if payload.provider is None:
            if payload.base_url is not None or payload.network_route is not None or clear_key:
                raise ValueError("Select a provider when supplying temporary model settings")
            return resolve_model_config(settings, agent.model if agent else None, company)
        provider = payload.provider.strip().lower()
        if not provider or (provider == "inherit" and not agent):
            raise ValueError("Select a model provider")
        base_url = (payload.base_url or "").strip() or None
        if base_url:
            validate_base_url(base_url)
        changes = {"provider": provider, "base_url": base_url}
        if payload.network_route is not None:
            # model_copy(update=...) does not itself validate Pydantic fields.
            changes["network_route"] = validate_model_network_route(payload.network_route)
        if clear_key:
            changes["api_key_ref"] = None
        if agent:
            proposed = agent.model.model_copy(update=changes)
            # An explicit unsaved member destination is a preview, not the
            # active company-wide setting. Bind typed keys to the form.
            return resolve_model_config(settings, proposed, company, preview_agent_override=True)
        saved = ModelConfig(**(company.get("default_model") or {}))
        proposed = saved.model_copy(update=changes)
        return resolve_model_config(settings, None, {**company, "default_model": proposed.model_dump()})

    @router.post("/api/model/connection-check", tags=["models"])
    async def model_connection_check(payload: ModelConnectionCheck, x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        if not settings.require_founder_token:
            raise HTTPException(status_code=403, detail="Enable founder authentication before checking a model connection")
        from ..core.providers import check_model_connection, default_base_url
        try:
            cfg = preview_model_config(payload)
            if cfg.provider in {"mock", "offline", "deterministic"}:
                raise ValueError("Model connection check is not available for the simulator")
            base_url = cfg.base_url or default_base_url(cfg.provider)
            if not base_url:
                raise ValueError("Set a model base URL for this provider")
            validate_base_url(base_url)
            result = await check_model_connection(base_url, cfg.network_route)
            return JSONResponse(headers={"Cache-Control": "no-store"}, content=result)
        except (DirectoryError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/model/discover", tags=["models"])
    async def model_discovery(payload: ModelDiscovery, x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        # A founder-selected URL can target a local/private service. Never
        # enable a server-side fetch on an unauthenticated network demo.
        if not settings.require_founder_token:
            raise HTTPException(status_code=403, detail="Enable founder authentication before discovering models")
        from ..core.providers import DiscoveryError, discover_models
        try:
            key = payload.api_key.get_secret_value() if payload.api_key else None
            key = key or None
            if payload.clear_api_key and key:
                raise ValueError("Choose either a new API key or removal of the saved key")
            if payload.provider is None and payload.api_key is not None:
                raise ValueError("Select a provider when supplying temporary model settings")
            cfg = preview_model_config(payload, clear_key=payload.clear_api_key)
            # Explicitly typed keys override only this lookup; no setting or
            # credential is written until a separate founder save. Without a
            # key, build_llm enforces existing provider/URL bindings.
            llm = build_llm(settings, cfg, db=service.db, temporary_api_key=key)
            try:
                return await discover_models(llm, free_only=payload.free_only)
            except DiscoveryError as exc:
                # A 404 usually means the pasted URL ends in /models or
                # /chat/completions, or the /v1 segment was dropped. Retry the
                # same host with the corrected path and tell the founder which
                # URL actually worked, instead of making them guess.
                if exc.code != "upstream_http" or exc.upstream_status != 404:
                    raise
                from ..core.providers import base_url_suggestions
                for candidate in base_url_suggestions(llm.base_url):
                    try:
                        guessed = build_llm(settings, cfg.model_copy(update={"base_url": candidate}),
                                            db=service.db, temporary_api_key=key)
                        result = await discover_models(guessed, free_only=payload.free_only)
                    except (DiscoveryError, ValueError):
                        continue
                    result["corrected_base_url"] = candidate
                    result["note"] = (
                        f"The address you entered returned HTTP 404, so "
                        f"{candidate} was used instead. Save the model with this "
                        f"address: the working URL is {candidate}")
                    return result
                raise
        except DiscoveryError as exc:
            # The local 502 is not necessarily the provider's HTTP status.
            # Keep the old string detail for API clients, and expose only a
            # fixed category and optional status, never upstream error bodies.
            content = {"detail": str(exc), "code": exc.code, "upstream_status": exc.upstream_status}
            if exc.phase:
                content["phase"] = exc.phase
            if exc.diagnostics:
                content["diagnostics"] = exc.diagnostics
            return JSONResponse(status_code=502, headers={"Cache-Control": "no-store"}, content=content)
        except (DirectoryError, ValueError, VaultError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/model/shared", tags=["models"])
    async def read_shared_model():
        profile = service.db.get_company() or {}
        raw = ModelConfig(**(profile.get("default_model") or {}))
        effective = resolve_model_config(settings, None, profile)
        return {"configured": raw.model_dump(), "effective": effective.model_dump(),
                "effective_output_tokens": effective.max_tokens or settings.llm_max_tokens,
                "shared_model_for_all": profile.get("shared_model_for_all"),
                "has_shared_key": vault.has("company") or bool(settings.llm_api_key),
                "simulated": effective.provider in {"mock", "offline", "deterministic"},
                "authentication_enabled": settings.require_founder_token}

    @router.put("/api/model/shared", tags=["models"])
    async def save_shared_model(payload: SharedModelSettings, x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        if not payload.provider.strip() or not payload.model.strip():
            raise HTTPException(status_code=400, detail="Provider and model must not be blank")
        base_url = (payload.base_url or "").strip() or None
        if base_url:
            try:
                validate_base_url(base_url)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        profile = CompanyProfile(**(service.db.get_company() or {}))
        updates = {"provider": payload.provider.strip().lower(), "model": payload.model.strip(), "base_url": base_url}
        # Omitted optional settings keep their value; explicit null returns to
        # per-agent creativity or the environment's output-token default.
        for field in ("temperature", "max_tokens", "context_window"):
            if field in payload.model_fields_set:
                updates[field] = getattr(payload, field)
        if "network_route" in payload.model_fields_set:
            from ..core.model_network import validate_model_network_route
            try:
                updates["network_route"] = validate_model_network_route(
                    "inherit" if payload.network_route is None else payload.network_route)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        previous = profile.default_model
        destination_changed = (updates["provider"] != previous.provider or updates["model"] != previous.model
                               or (updates["base_url"] or "").rstrip("/") != (previous.base_url or "").rstrip("/"))
        if destination_changed and "context_window" not in payload.model_fields_set:
            updates["context_window"] = None
        cfg = profile.default_model.model_copy(update=updates)
        if payload.api_key and payload.api_key.get_secret_value() and not settings.require_founder_token:
            raise HTTPException(status_code=403, detail="Enable founder authentication before saving API keys")
        try:
            if payload.clear_api_key:
                vault.delete("company")
                cfg.api_key_ref = None
            elif payload.api_key and payload.api_key.get_secret_value():
                secret = normalize_model_api_key(payload.api_key.get_secret_value())
                effective = resolve_model_config(settings, None, {"default_model": cfg.model_dump()})
                vault.put("company", secret,
                          audience=model_credential_audience(effective.provider, effective.base_url))
                cfg.api_key_ref = "company"
        except (ValueError, VaultError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        profile.default_model = cfg
        profile.shared_model_for_all = payload.apply_to_all
        service.db.save_company(profile)
        return {"model": cfg.model_dump(), "shared_model_for_all": profile.shared_model_for_all,
                "has_shared_key": vault.has("company") or bool(settings.llm_api_key)}

    @router.post("/api/model/test", tags=["models"])
    async def test_model(payload: ModelTest, x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        try:
            agent = service.directory.get(payload.agent_id) if payload.agent_id else None
            cfg = resolve_model_config(settings, agent.model if agent else None, service.db.get_company())
            llm = build_llm(settings, cfg, db=service.db)
            limit = cfg.max_tokens or settings.llm_max_tokens
            result = await call_llm(llm, [{"role": "user", "content": "Reply with a short greeting."}],
                                    max_tokens=limit, agent_id=payload.agent_id, kind="connection_test", retries=0)
        except ModelCallTimeout as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except (DirectoryError, ValueError, VaultError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # Judged by the endpoint's finish reason and an empty answer, not by
        # the wording of the error -- a clearer message must not change the
        # category a caller sees.
        http_failure = bool(result.error) and result.error.startswith("HTTP ")
        truncated = (not http_failure and model_output_truncated(result) is True
                     and not result.text.strip())
        error = "Model test output was truncated" if truncated else safe_model_error(result.error) if result.error else ""
        return {"ok": not bool(error), "provider": result.provider, "model": result.model,
                "response": result.text[:600] if not error else "",
                "error": error, "output_truncated": truncated, "max_output_tokens": limit,
                "error_code": safe_model_error_code(result),
                "simulated": result.provider == "mock"}

    @router.get("/api/resources", tags=["resources"])
    async def resources():
        return await asyncio.to_thread(service.resources.snapshot)

    @router.put("/api/resources/limits", tags=["resources"])
    async def set_resource_limits(payload: ResourcePolicy, x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        return await asyncio.to_thread(service.resources.update, payload)

    @router.get("/api/usage/overview", tags=["models"])
    async def usage_overview():
        return {"tokens": service.db.usage_totals(), "agents": service.db.agent_usage_totals(),
                "network": service.db.network_totals(),
                "note": "Token counts are for recorded chat-model calls, not embeddings or external services. "
                        "Counts and prices are best-effort; failures and old records can be incomplete. "
                        "Network totals count only HTTP body bytes on instrumented clients since tracking began, "
                        "including local connections; browser/SDK/native-process traffic, headers and failed connections "
                        "without response headers are excluded. This is not an ISP or billing total."}

    @router.get("/api/usage/agents", tags=["models"])
    async def per_agent_usage():
        return {"agents": service.db.agent_usage_totals(),
                "note": "Tokens and known prices may be estimated; unknown costs are excluded. "
                        "Incomplete, interrupted and legacy calls may have unknown billable usage."}

    @router.get("/api/evaluations", tags=["quality"])
    async def evaluations(project_id: Optional[str] = None, agent_id: Optional[str] = None):
        return {"evaluations": service.db.list_evaluations(project_id, agent_id)}

    @router.get("/api/integrations", tags=["integrations"])
    async def list_integrations():
        return {"integrations": [{**row, "has_key": vault.has(row["credential_ref"]) if row.get("credential_ref") else False}
                                 for row in service.db.list_integrations()]}

    @router.post("/api/integrations", tags=["integrations"])
    async def create_integration(payload: IntegrationIn, x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        # Arbitrary server-side GETs are privileged even without an API key.
        if not settings.require_founder_token:
            raise HTTPException(status_code=403, detail="Enable founder authentication before configuring HTTP integrations")
        try:
            validate_app_url(payload.url)
            for agent_id in payload.allowed_agents:
                service.directory.get(agent_id)
        except (ValueError, DirectoryError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        app = AppConnection(name=payload.name, url=payload.url, description=payload.description,
                            allowed_agents=list(dict.fromkeys(payload.allowed_agents)), enabled=payload.enabled)
        if payload.api_key and payload.api_key.get_secret_value() and not settings.require_founder_token:
            raise HTTPException(status_code=403, detail="Enable founder authentication before saving API keys")
        if payload.api_key and payload.api_key.get_secret_value():
            app.credential_ref = f"app:{app.app_id}"
            try:
                vault.put(app.credential_ref, payload.api_key.get_secret_value())
            except VaultError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        service.db.save_integration(app)
        return {"integration": app.model_dump(), "has_key": bool(app.credential_ref)}

    @router.post("/api/integrations/{app_id}/test", tags=["integrations"])
    async def test_integration(app_id: str, x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        data = service.db.get_integration(app_id)
        if not data:
            raise HTTPException(status_code=404, detail="Integration not found")
        return await Integrations(settings, service.db).read(AppConnection(**data))

    @router.delete("/api/integrations/{app_id}", tags=["integrations"])
    async def delete_integration(app_id: str, x_founder_token: Optional[str] = Header(default=None)):
        service.auth.require_founder_or_session(x_founder_token)
        data = service.db.get_integration(app_id)
        if not data:
            raise HTTPException(status_code=404, detail="Integration not found")
        if data.get("credential_ref"):
            vault.delete(data["credential_ref"])
        service.db.delete_integration(app_id)
        return {"deleted": app_id}

    return router
