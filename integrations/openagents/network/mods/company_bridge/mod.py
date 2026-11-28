"""NetworkMod: the OpenAgents <-> AI Company OS bridge.

It attaches extra HTTP endpoints to the network's own aiohttp app and translates
between OpenAgents events and the company API:

* GET  /company/state      - company status snapshot (proxied from the company API)
* GET  /company/agents     - the roster mirrored into this workspace
* POST /company/announce   - post a company update into a channel
* event ``company.*``      - handled here; broadcast to the room

Everything is defensive: if the company API is down the network keeps working.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

from openagents.models.event import Event
from openagents.models.event_response import EventResponse
from openagents.sdk.base_mod import BaseMod, mod_event_handler

try:  # aiohttp's new-style middleware decorator (version tag = 1)
    from aiohttp.web_middlewares import middleware
except Exception:  # pragma: no cover - aiohttp always ships it
    def middleware(fn):
        return fn

logger = logging.getLogger(__name__)


class NetworkMod(BaseMod):
    """Company bridge network mod."""

    def __init__(self, mod_name: str = "./company_bridge"):
        super().__init__(mod_name)
        self.company_api_url = os.getenv("COMPANY_API_URL", "http://localhost:8088").rstrip("/")
        if self.config.get("company_api_url"):
            self.company_api_url = str(self.config["company_api_url"]).rstrip("/")
        self._http_attached = False

    # ------------------------------------------------------------------ wiring
    def bind_network(self, network):  # type: ignore[override]
        ok = super().bind_network(network)
        logger.info("company_bridge bound to network %s (company api: %s)",
                    getattr(network, "network_id", "?"), self.company_api_url)
        # Transports are created later, during network.initialize(), so attach lazily.
        import asyncio

        try:
            self._attach_task = asyncio.create_task(self._attach_when_ready())
        except RuntimeError:  # no running loop (unit tests)
            self._attach_http_routes()
        return ok

    async def _attach_when_ready(self, timeout: float = 60.0) -> None:
        """Wait for the HTTP transport to exist, then mount the company routes."""
        import asyncio

        deadline = asyncio.get_event_loop().time() + timeout
        while not self._http_attached and asyncio.get_event_loop().time() < deadline:
            self._attach_http_routes()
            if self._http_attached:
                break
            await asyncio.sleep(1.0)
        if self._http_attached:
            logger.info("company_bridge HTTP routes are live on the network app")

    def _http_routes(self):
        from aiohttp import web

        async def state(_request):
            data = await self._proxy_get("/api/dashboard")
            return web.json_response(data or {"reachable": False})

        async def agents(_request):
            data = await self._proxy_get("/api/agents")
            return web.json_response(data or {"agents": [], "reachable": False})

        async def announce(request):
            body = await request.json()
            text = (body or {}).get("text", "")
            channel = (body or {}).get("channel", "board-room")
            if not text:
                return web.json_response({"ok": False, "error": "text is required"}, status=400)
            # NOTE: OpenAgents skips the mod that *sourced* an event
            # (sdk/event_processor.py: "Skip processing if this mod is the source"),
            # so the announce must not be sourced by this mod - otherwise its own
            # company.* handler would never run and nothing reaches the company API.
            # OpenAgents skips the mod that *sourced* an event
            # (sdk/event_processor.py: "Skip processing if this mod is the source")
            # and mods bypass authentication only via network.process_event, so the
            # announce is delivered internally first and then mirrored to the channel.
            # 1) the company must always learn about it (direct, not bus-dependent)
            relayed = await self._relay_to_company(text, channel, "openagents")
            # 2) and the network's messaging mod should carry it to channel members
            delivered = False
            try:
                response = await self.network.process_event(Event(
                    event_name="company.announce",
                    source_id="company-os",
                    destination_id="channel:" + channel,
                    payload={"text": text, "channel": channel},
                ))
                delivered = bool(getattr(response, "success", False))
                logger.info("company.announce dispatched: %s", getattr(response, "message", response))
            except Exception as exc:  # pragma: no cover - diagnostics
                logger.warning("company.announce dispatch failed: %s", exc)
            # Also publish it as a thread message on the OpenAgents bus, so agents that
            # listen to channel traffic (Studio, external adapters) actually see it.
            posted = False
            try:
                await self.network.process_event(Event(
                    event_name="thread.channel_message.post",
                    source_id="company_bridge",
                    destination_id=f"channel:{channel}",
                    payload={
                        "channel": channel,
                        "content": text,
                        "text": text,
                        "sender_id": "company_bridge",
                        "message_type": "chat",
                    },
                ))
                posted = True
            except Exception as exc:  # pragma: no cover - transport dependent
                logger.debug("channel mirror failed: %s", exc)
            return web.json_response({"ok": True, "channel": channel, "mirrored": posted,
                                      "relayed_to_company": relayed, "delivered": delivered})

        async def agent_message(request):
            """Call any company agent (CEO = office director) by HTTP."""
            body = await request.json()
            agent_id = (body or {}).get("agent_id", "ceo")
            text = (body or {}).get("text", "")
            project_id = (body or {}).get("project_id")
            if not text:
                return web.json_response({"ok": False, "error": "text is required"}, status=400)
            if project_id:
                path = f"/api/projects/{project_id}/ask"
                payload = {"agent_id": agent_id, "question": text}
            else:
                path = "/api/consult"
                payload = {"agent_id": agent_id, "question": text}
            data = await self._proxy_post(path, payload)
            return web.json_response(data or {"ok": False, "error": "company api unreachable"})

        return [
            ("GET", "/company/state", state),
            ("GET", "/company/agents", agents),
            ("POST", "/company/announce", announce),
            ("POST", "/company/agent_message", agent_message),
        ]

    def _attach_http_routes(self) -> None:
        """Mount company routes on the network's HTTP app.

        OpenAgents freezes its aiohttp router once the app starts, so routes must
        be registered *before* startup.  If that ship has sailed we fall back to
        an aiohttp application middleware, which aiohttp applies at request time
        and therefore still works on a running network.
        """
        if self._http_attached:
            return
        try:
            from openagents.models.transport import TransportType

            topology = getattr(self.network, "topology", None)
            http = None
            if topology is not None:
                http = getattr(topology, "transports", {}).get(TransportType.HTTP)
            if http is None or not hasattr(http, "app"):
                logger.info("HTTP transport not ready yet - company routes pending")
                return

            routes = self._http_routes()
            app = http.app
            try:
                for method, path, handler in routes:
                    app.router.add_route(method, path, handler)
                self._http_attached = True
                logger.info("company_bridge routes registered: %s",
                            ", ".join(f"{m} {p}" for m, p, _ in routes))
                return
            except RuntimeError as exc:
                logger.info("Router is frozen (%s) - installing middleware fallback", exc)

            # -------------------------------------------------- middleware mode
            table = {(method.upper(), path): handler for method, path, handler in routes}

            @middleware
            async def company_routes(request, handler):
                from aiohttp import web

                matched = table.get((request.method.upper(), request.path))
                if matched is None:
                    return await handler(request)
                try:
                    return await matched(request)
                except Exception as exc:  # pragma: no cover - defensive
                    logger.warning("company route %s failed: %s", request.path, exc)
                    return web.json_response({"ok": False, "error": str(exc)}, status=500)

            # aiohttp froze the middleware list at freeze(); rebuild it in place.
            middlewares = type(app._middlewares)(list(app._middlewares))
            middlewares.append(company_routes)
            app._middlewares = middlewares
            app._middlewares_handlers = tuple(app._prepare_middleware())
            app._has_legacy_middlewares = any(
                not new_style for _, new_style in app._middlewares_handlers
            )
            app._run_middlewares = True
            self._http_attached = True
            logger.info(
                "company_bridge routes installed via middleware: %s",
                ", ".join(f"{m} {p}" for m, p, _ in routes),
            )
        except Exception as exc:  # pragma: no cover - must never break the network
            logger.warning("Could not attach company routes: %s", exc)

    # ------------------------------------------------------------------ events
    async def _relay_to_company(self, text: str, channel: str, source: str = "openagents") -> bool:
        """POST an announcement into the company API so the round trip is observable."""
        if not text:
            return False
        try:
            import aiohttp

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                async with session.post(
                    f"{self.company_api_url}/api/openagents/events",
                    json={
                        "event_type": "company.announce",
                        "channel": channel,
                        "agent_id": source,
                        "text": text,
                        "payload": {"source": "openagents_bus"},
                    },
                ) as resp:
                    logger.info("announce relayed to company api: HTTP %s", resp.status)
                    return resp.status == 200
        except Exception as exc:  # pragma: no cover - optional bridge
            logger.debug("could not relay announce: %s", exc)
            return False

    @mod_event_handler("company.*")
    async def handle_company_event(self, event: Event) -> Optional[EventResponse]:
        payload = event.payload or {}
        logger.info("company_bridge received %s from %s", event.event_name, event.source_id)
        await self._relay_to_company(
            str(payload.get("text") or ""),
            str(payload.get("channel") or "board-room"),
            str(event.source_id or "openagents"),
        )
        return EventResponse(
            success=True,
            message=f"company_bridge handled {event.event_name}",
            data={"event": event.event_name, "payload": payload},
        )

    @mod_event_handler("thread.channel_message.post")
    async def mirror_channel_message(self, event: Event) -> Optional[EventResponse]:
        """Mirror board-room messages into the company API (best effort)."""
        try:
            if event.source_id and (
                str(event.source_id).startswith("mod:") or str(event.source_id) == "company-os"
            ):
                return None
            channel = (event.payload or {}).get("channel")
            if channel != "board-room":
                return None
            text = ((event.payload or {}).get("content") or {}).get("text", "")
            if not text:
                return None
            import aiohttp

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as session:
                await session.post(
                    f"{self.company_api_url}/api/openagents/events",
                    json={"event_name": event.event_name, "source_id": event.source_id, "text": text,
                          "channel": channel},
                )
        except Exception as exc:  # pragma: no cover
            logger.debug("mirror failed: %s", exc)
        return None

    # ----------------------------------------------------------------- helpers
    @mod_event_handler("company.announce")
    async def handle_announce(self, event: Event) -> Optional[EventResponse]:
        """Broadcast a company announcement into a channel of this workspace."""
        payload = event.payload or {}
        channel = payload.get("channel") or "board-room"
        text = payload.get("text") or ""
        if not text:
            return EventResponse(success=False, message="text is required")
        broadcast = Event(
            event_name="thread.channel_message.post",
            source_id="mod:./company_bridge",
            destination_id=f"channel:{channel}",
            payload={
                "message_type": "channel_message",
                "channel": channel,
                "content": {"text": text},
                "source_id": "company-os",
            },
        )
        await self.send_event(broadcast)
        return EventResponse(success=True, message=f"announced in #{channel}",
                             data={"channel": channel})

    async def _proxy_post(self, path: str, payload: dict):
        try:
            import aiohttp

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as session:
                async with session.post(f"{self.company_api_url}{path}", json=payload) as resp:
                    if resp.status == 200:
                        return await resp.json()
                    return {"ok": False, "status": resp.status, "error": await resp.text()}
        except Exception as exc:  # pragma: no cover
            logger.debug("company api unreachable (%s): %s", path, exc)
        return None

    async def _proxy_get(self, path: str):
        try:
            import aiohttp

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
                async with session.get(f"{self.company_api_url}{path}") as resp:
                    if resp.status == 200:
                        return await resp.json()
        except Exception as exc:  # pragma: no cover
            logger.debug("company api unreachable (%s): %s", path, exc)
        return None

    def get_state(self):
        return {
            "company_api_url": self.company_api_url,
            "routes_attached": self._http_attached,
        }
