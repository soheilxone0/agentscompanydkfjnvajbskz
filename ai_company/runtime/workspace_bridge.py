"""Opt-in bridge to the *current* OpenAgents Workspace ONM HTTP API.

This is distinct from the older SDK network bridge. Company orchestration and
its SQLite log remain local; this adapter projects project messages and
artifacts into private Workspace threads and imports external chat messages.
It does not run Workspace agents or enforce budgets on those external agents.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

import httpx

from ..core.bus import get_bus
from ..core.config import Settings
from ..core.db import Database
from ..models import Message, Project
from ..core.tls import client_options

logger = logging.getLogger(__name__)
SOURCE = "system:company-bridge"
ORIGIN = "openagents_workspace"


class WorkspaceBridgeError(RuntimeError):
    pass


class WorkspaceBridge:
    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db
        self._locks: Dict[str, asyncio.Lock] = {}

    def configuration_error(self) -> str:
        if not self.settings.workspace_enabled:
            return "Workspace bridge is disabled"
        if not self.settings.require_founder_token:
            return "Enable founder authentication before connecting a Workspace"
        url = self.settings.workspace_url
        try:
            parts = urlsplit(url)
            if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username
                    or parts.password or parts.query or parts.fragment or parts.path not in {"", "/"}):
                raise ValueError
            _ = parts.port
        except ValueError:
            return "Set a valid Workspace URL without credentials, query, or fragment"
        if not self.settings.workspace_id or not self.settings.workspace_token:
            return "Set the Workspace ID and token"
        email = self.settings.workspace_owner_email.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+", email):
            return "Set the Workspace owner's email; verify the identity separately before using private threads"
        return ""

    @property
    def workspace_id(self) -> str:
        return self.settings.workspace_id

    @property
    def owner(self) -> str:
        return self.settings.workspace_owner_email.strip().lower()

    def _client(self) -> httpx.AsyncClient:
        from ..core.traffic import async_hooks
        return httpx.AsyncClient(**client_options({"base_url": self.settings.workspace_url.rstrip("/"), "timeout": 12.0, "event_hooks": async_hooks("workspace_bridge", self.db), "follow_redirects": False, "trust_env": False, "headers": {"X-Workspace-Token": self.settings.workspace_token}}))

    async def _request(self, client: httpx.AsyncClient, method: str, path: str, **kwargs) -> Any:
        try:
            response = await client.request(method, path, **kwargs)
            if response.status_code != 200:
                raise WorkspaceBridgeError(f"Workspace request rejected (HTTP {response.status_code})")
            body = response.json()
            if not isinstance(body, dict) or body.get("code") != 0 or "data" not in body:
                raise WorkspaceBridgeError("Workspace returned an unsuccessful response")
            return body["data"]
        except WorkspaceBridgeError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            # Never include token-bearing request details in API responses or logs.
            raise WorkspaceBridgeError(f"Workspace connection failed ({type(exc).__name__})") from exc

    async def status(self) -> Dict[str, Any]:
        error = self.configuration_error()
        result: Dict[str, Any] = {"enabled": self.settings.workspace_enabled,
                                  "configured": not bool(error), "reachable": False,
                                  "workspace_id": self.workspace_id if not error else None,
                                  "error": error}
        if error:
            return result
        try:
            async with self._client() as client:
                await self._request(client, "GET", "/v1/discover", params={"network": self.workspace_id})
            result["reachable"] = True
        except WorkspaceBridgeError as exc:
            result["error"] = str(exc)
        return result

    @staticmethod
    def channel_name(project: Project) -> str:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", project.project_id):
            raise WorkspaceBridgeError("Invalid project ID")
        return "company-" + project.project_id.replace("_", "-").lower()

    async def _ensure_channel(self, client: httpx.AsyncClient, project: Project) -> tuple[str, Optional[str]]:
        name = self.channel_name(project)
        rows = self.db.query(
            "SELECT channel, owner_email, cursor FROM workspace_channels WHERE workspace_id=? AND project_id=?",
            (self.workspace_id, project.project_id),
        )
        if rows and (rows[0]["channel"] != name or rows[0]["owner_email"] != self.owner):
            raise WorkspaceBridgeError("The project was linked to a different Workspace owner or channel")
        discover = await self._request(client, "GET", "/v1/discover", params={"network": self.workspace_id})
        channels = discover.get("channels", []) if isinstance(discover, dict) else []
        found = next((c for c in channels if isinstance(c, dict) and c.get("address") == f"channel/{name}"), None)
        if found is None:
            data = await self._request(client, "POST", "/v1/events", json={
                "network": self.workspace_id, "type": "network.channel.create",
                "source": SOURCE, "target": "core",
                "payload": {"name": name, "title": project.name[:200], "visibility": "private",
                            "owner_email": self.owner, "human_participants": [self.owner], "participants": []},
            })
            metadata = data.get("metadata", {}) if isinstance(data, dict) else {}
            if metadata.get("visibility") != "private" or str(metadata.get("owner_email") or "").lower() != self.owner:
                raise WorkspaceBridgeError("Workspace did not create the requested private thread")
            # Re-read the actual channel before sending any project data; a
            # concurrent creator may have won the name race.
            discover = await self._request(client, "GET", "/v1/discover", params={"network": self.workspace_id})
            channels = discover.get("channels", []) if isinstance(discover, dict) else []
            found = next((c for c in channels if isinstance(c, dict) and c.get("address") == f"channel/{name}"), None)
        if (not found or found.get("created_by") != SOURCE or found.get("visibility") != "private" or
                str(found.get("owner_email") or "").lower() != self.owner):
            raise WorkspaceBridgeError("Workspace thread ownership or privacy does not match; refusing to sync")
        if found.get("workflow_id") or found.get("orchestration_mode") == "workflow":
            raise WorkspaceBridgeError("Workspace workflows are not supported on mirrored project threads")
        if found.get("participants") or int(found.get("human_count") or 0) > 1:
            raise WorkspaceBridgeError("A mirrored project thread has additional participants; refusing to sync")
        self.db.execute(
            "INSERT OR IGNORE INTO workspace_channels (workspace_id, project_id, channel, owner_email, cursor) "
            "VALUES (?,?,?,?,NULL)", (self.workspace_id, project.project_id, name, self.owner),
        )
        return name, rows[0]["cursor"] if rows else None

    async def _import_events(self, client: httpx.AsyncClient, project: Project, channel: str,
                             cursor: Optional[str]) -> int:
        params: Dict[str, Any] = {"network": self.workspace_id, "channel": channel,
                                  "type": "workspace.message.posted", "sort": "asc", "limit": 100}
        if cursor:
            params["after"] = cursor
        page = await self._request(client, "GET", "/v1/events", params=params)
        events = page.get("events", []) if isinstance(page, dict) else []
        imported = 0
        for event in events:
            if not isinstance(event, dict) or not event.get("id"):
                continue
            event_id = str(event["id"])
            source = str(event.get("source") or "")
            metadata = event.get("metadata") or {}
            payload = event.get("payload") or {}
            if not isinstance(metadata, dict) or not isinstance(payload, dict):
                continue
            # Skip our own exported messages. Event IDs are deterministic locally
            # so replay after a crash cannot duplicate an imported message.
            if event.get("type") == "workspace.message.posted" and source != SOURCE:
                content = payload.get("content")
                kind = "human" if source.startswith("human:") else "agent" if source.startswith("openagents:") else None
                if kind and isinstance(content, str) and content.strip() and payload.get("message_type", "chat") == "chat":
                    local_id = "ws_" + uuid.uuid5(uuid.NAMESPACE_URL, f"{self.workspace_id}:{event_id}").hex
                    if not self.db.get_message(local_id):
                        sender = source.split(":", 1)[1][:100] or "workspace"
                        msg = Message(message_id=local_id, room_id=project.room_id, sender_id=sender,
                                      sender_kind="external", text=content[:8000], intent="interject",
                                      metadata={"source": ORIGIN, "workspace_event_id": event_id,
                                                "workspace_channel": channel, "original_kind": kind,
                                                "untrusted": True})
                        self.db.save_message(msg, project_id=project.project_id)
                        await get_bus().publish("openagents.workspace.message", project_id=project.project_id,
                                                room_id=project.room_id, agent_id=sender,
                                                message=f"{sender}: {content[:160]}",
                                                payload={"message_id": local_id, "channel": channel})
                        imported += 1
            self.db.execute("UPDATE workspace_channels SET cursor=? WHERE workspace_id=? AND project_id=?",
                            (event_id, self.workspace_id, project.project_id))
        return imported

    async def _export_messages(self, client: httpx.AsyncClient, project: Project, channel: str) -> int:
        rows = self.db.query(
            "SELECT m.data FROM messages m WHERE m.project_id=? AND m.room_id=? "
            "AND LENGTH(TRIM(COALESCE(json_extract(m.data, '$.text'), ''))) > 0 "
            "AND COALESCE(json_extract(m.data, '$.metadata.source'),'') != ? "
            "AND NOT EXISTS (SELECT 1 FROM workspace_exports e WHERE e.workspace_id=? AND e.message_id=m.message_id) "
            "ORDER BY m.created_at, m.rowid LIMIT 25",
            (project.project_id, project.room_id, ORIGIN, self.workspace_id),
        )
        for row in rows:
            message = json.loads(row["data"])
            sender = str(message.get("sender_id") or "unknown")[:100]
            text = str(message.get("text") or "")[:8000]
            if not text:
                continue
            message_id = message["message_id"]
            key = str(uuid.uuid5(uuid.NAMESPACE_URL, f"company-os:{self.workspace_id}:{project.project_id}:{message_id}"))
            source_meta = message.get("metadata") or {}
            data = await self._request(client, "POST", "/v1/events", json={
                "network": self.workspace_id, "type": "workspace.message.posted",
                "source": SOURCE, "target": f"channel/{channel}", "idempotency_key": key,
                "payload": {"content": f"[{sender}] {text}", "message_type": "chat"},
                # These messages are a projection, not Workspace agent identities;
                # do not automatically wake another agent for each exported turn.
                "metadata": {"target_agents": ["__no_response__"], "company_project_id": project.project_id,
                             "company_message_id": message_id, "company_sender": sender,
                             "simulated": source_meta.get("provider") == "mock"},
            })
            if not isinstance(data, dict) or not data.get("id"):
                raise WorkspaceBridgeError("Workspace did not return an event ID")
            self.db.execute("INSERT OR IGNORE INTO workspace_exports (workspace_id,message_id,event_id) VALUES (?,?,?)",
                            (self.workspace_id, message_id, str(data["id"])))
        return len(rows)

    async def _export_artifacts(self, client: httpx.AsyncClient, project: Project, channel: str) -> int:
        sent = 0
        for artifact in self.db.list_artifacts(project.project_id):
            artifact_id = str(artifact.get("artifact_id") or "")
            version = int(artifact.get("version") or 1)
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", artifact_id):
                continue
            if self.db.query("SELECT 1 FROM workspace_artifacts WHERE workspace_id=? AND artifact_id=? AND version=?",
                             (self.workspace_id, artifact_id, version)):
                continue
            content = str(artifact.get("content") or "").encode("utf-8")
            if len(content) > 2_000_000:
                raise WorkspaceBridgeError("Artifact is larger than the 2 MB Workspace bridge limit")
            filename = f"company-artifacts/{project.project_id}/{artifact_id}-v{version}.md"
            # Reconcile a completed upload whose response was lost before retrying.
            offset, existing_id = 0, None
            while True:
                listing = await self._request(client, "GET", "/v1/files", params={
                    "network": self.workspace_id, "channel_name": channel, "uploaded_by": SOURCE,
                    "limit": 200, "offset": offset,
                })
                files = listing.get("files", []) if isinstance(listing, dict) else []
                match = next((f for f in files if f.get("filename") == filename), None)
                if match:
                    if match.get("effective_visibility") != "private":
                        raise WorkspaceBridgeError("Workspace artifact is not private; inspect it before retrying")
                    existing_id = match.get("id")
                    break
                offset += len(files)
                if not files or offset >= listing.get("total", 0):
                    break
            if existing_id:
                file_id = str(existing_id)
            else:
                data = await self._request(client, "POST", "/v1/files",
                    data={"network": self.workspace_id, "channel_name": channel,
                          "source": SOURCE, "visibility": "inherit"},
                    files={"file": (filename, content, "text/markdown")})
                if not isinstance(data, dict) or not data.get("id"):
                    raise WorkspaceBridgeError("Workspace did not return a file ID")
                if data.get("effective_visibility") != "private":
                    raise WorkspaceBridgeError("Uploaded Workspace artifact is not private; inspect it immediately")
                file_id = str(data["id"])
            self.db.execute("INSERT OR IGNORE INTO workspace_artifacts (workspace_id,artifact_id,version,file_id) "
                            "VALUES (?,?,?,?)", (self.workspace_id, artifact_id, version, file_id))
            sent += 1
            if sent >= 5:
                break
        return sent

    async def sync_project(self, project: Project) -> Dict[str, Any]:
        error = self.configuration_error()
        if error:
            raise WorkspaceBridgeError(error)
        if not project.room_id:
            raise WorkspaceBridgeError("Project has no room yet")
        lock = self._locks.setdefault(project.project_id, asyncio.Lock())
        async with lock:
            async with self._client() as client:
                channel, cursor = await self._ensure_channel(client, project)
                imported = await self._import_events(client, project, channel, cursor)
                exported = await self._export_messages(client, project, channel)
                files = await self._export_artifacts(client, project, channel)
        return {"channel": channel, "imported": imported, "exported": exported, "files": files}
