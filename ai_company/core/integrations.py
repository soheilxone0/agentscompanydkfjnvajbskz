"""Founder-authorized read-only HTTP sources used as context by agents.

This deliberately does not claim to support arbitrary APIs, OAuth, writes or
MCP tools.  The owner configures an exact endpoint and assigns its readers.
Remote data is untrusted and bounded before it enters a prompt.
"""
from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import urlsplit

import httpx

from ..models import AppConnection
from .config import Settings
from .db import Database
from .security import redact
from .vault import Vault
from ..core.tls import client_options


def validate_app_url(url: str) -> None:
    try:
        parts = urlsplit(url)
        if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment):
            raise ValueError
    except ValueError as exc:
        raise ValueError("App URL must be http(s), without embedded credentials, query or fragment") from exc


class Integrations:
    def __init__(self, settings: Settings, db: Database):
        self.settings, self.db = settings, db

    async def read(self, app: AppConnection) -> Dict[str, Any]:
        if not app.enabled:
            return {"ok": False, "error": "Integration is disabled", "text": ""}
        validate_app_url(app.url)
        key = Vault(self.settings, self.db).get(app.credential_ref) if app.credential_ref else None
        if app.credential_ref and key is None:
            return {"ok": False, "error": "Integration credential is missing", "text": ""}
        headers = {"Accept": "application/json, text/plain, text/*"}
        if key:
            headers["Authorization"] = "Bearer " + key
        try:
            from .traffic import async_hooks
            async with httpx.AsyncClient(**client_options({"timeout": 8, "follow_redirects": False, "event_hooks": async_hooks("integrations", self.db)})) as client:
                async with client.stream("GET", app.url, headers=headers) as response:
                    if response.status_code != 200:
                        return {"ok": False, "error": f"HTTP {response.status_code}", "text": ""}
                    raw = bytearray()
                    async for part in response.aiter_bytes():
                        raw.extend(part[:max(0, 8192 - len(raw))])
                        if len(raw) >= 8192:
                            break
            text = raw.decode("utf-8", "replace")[:6000]
            if key:
                text = text.replace(key, "[REDACTED]")
            return {"ok": True, "error": "", "text": redact(text)}
        except Exception as exc:
            # Do not echo a URL, request headers or a server exception containing a secret.
            return {"ok": False, "error": f"Connection failed ({type(exc).__name__})", "text": ""}

    async def context_for_agent(self, agent_id: str, project_id: str | None = None) -> List[Dict[str, Any]]:
        from .traffic import traffic_scope
        apps = [AppConnection(**row) for row in self.db.list_integrations()]
        results = []
        for app in apps:
            if app.enabled and agent_id in app.allowed_agents:
                with traffic_scope(agent_id=agent_id, project_id=project_id, kind="integration"):
                    result = await self.read(app)
                results.append({"app_id": app.app_id, "name": app.name, **result})
        return results
