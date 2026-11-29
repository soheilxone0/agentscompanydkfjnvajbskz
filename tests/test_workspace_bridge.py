"""Workspace bridge contract tests use an HTTP double, not a live OpenAgents server."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from ai_company.models import Artifact, Message, Room
from ai_company.runtime.workspace_bridge import WorkspaceBridge, WorkspaceBridgeError, SOURCE


class FakeWorkspace:
    def __init__(self):
        self.channels = []
        self.events = []
        self.files = []
        self.keys = {}
        self.posts = []
        self.lose_one_post = False

    def handler(self, request):
        assert request.headers.get("x-workspace-token") == "workspace-secret"
        path = request.url.path
        if path == "/v1/discover":
            return self.response({"channels": self.channels, "agents": []})
        if path == "/v1/events" and request.method == "GET":
            after = request.url.params.get("after")
            selected = [e for e in self.events if e["target"] == "channel/" + request.url.params["channel"]]
            if after:
                ids = [e["id"] for e in selected]
                selected = selected[ids.index(after) + 1:] if after in ids else []
            return self.response({"events": selected[:int(request.url.params.get("limit", 100))]})
        if path == "/v1/events" and request.method == "POST":
            event = json.loads(request.content)
            self.posts.append(event)
            if event["type"] == "network.channel.create":
                p = event["payload"]
                channel = {"address": "channel/" + p["name"], "created_by": event["source"],
                           "visibility": p["visibility"], "owner_email": p["owner_email"],
                           "human_count": 1, "participants": [], "orchestration_mode": "dynamic"}
                self.channels.append(channel)
                return self.response({"metadata": {"visibility": "private", "owner_email": p["owner_email"]}})
            key = event.get("idempotency_key")
            if key not in self.keys:
                event = {**event, "id": f"event-{len(self.events) + 1}"}
                self.events.append(event)
                self.keys[key] = event
            event = self.keys[key]
            if self.lose_one_post:
                self.lose_one_post = False
                raise httpx.ReadTimeout("lost response after commit", request=request)
            return self.response(event)
        if path == "/v1/files" and request.method == "GET":
            return self.response({"files": self.files, "total": len(self.files)})
        if path == "/v1/files" and request.method == "POST":
            assert b'\r\n\r\ninherit\r\n' in request.content
            import re
            name = re.search(rb'filename="([^"]+)"', request.content).group(1).decode()
            item = {"id": f"file-{len(self.files) + 1}", "filename": name,
                    "effective_visibility": "private"}
            self.files.append(item)
            return self.response(item)
        raise AssertionError(f"Unexpected request: {request.method} {path}")

    @staticmethod
    def response(data):
        return httpx.Response(200, json={"code": 0, "message": "ok", "data": data})

    def external_message(self, channel, source, text):
        self.events.append({"id": f"event-{len(self.events) + 1}", "type": "workspace.message.posted",
                            "source": source, "target": f"channel/{channel}",
                            "payload": {"content": text, "message_type": "chat"}, "metadata": {}})


@pytest.fixture
def linked(company, monkeypatch):
    settings = company["settings"]
    settings.require_founder_token = True
    settings.workspace_enabled = True
    settings.workspace_url = "http://workspace.test"
    settings.workspace_id = "workspace-id"
    settings.workspace_token = "workspace-secret"
    settings.workspace_owner_email = "owner@example.invalid"
    service = company["service"]
    project = service.create_project(goal="A private project", name="Project")
    room = Room(name="Project", project_id=project.project_id)
    project.room_id = room.room_id
    service.db.save_room(room)
    service.db.save_project(project)
    upstream = FakeWorkspace()
    bridge = WorkspaceBridge(settings, service.db)
    monkeypatch.setattr(bridge, "_client", lambda: httpx.AsyncClient(
        base_url=settings.workspace_url, transport=httpx.MockTransport(upstream.handler),
        headers={"X-Workspace-Token": settings.workspace_token}))
    return bridge, upstream, service, project, room


@pytest.mark.asyncio
async def test_private_thread_message_file_and_import_are_deduplicated(linked):
    bridge, upstream, service, project, room = linked
    service.db.save_message(Message(room_id=room.room_id, sender_id="researcher", text="A finding",
                                    metadata={"provider": "mock"}), project.project_id)
    service.db.save_artifact(Artifact(project_id=project.project_id, key="main", title="Brief",
                                      content="A private brief", author="researcher"))
    first = await bridge.sync_project(project)
    assert first == {"channel": bridge.channel_name(project), "imported": 0, "exported": 1, "files": 1}
    posted = next(p for p in upstream.posts if p["type"] == "workspace.message.posted")
    assert posted["source"] == SOURCE and posted["metadata"]["target_agents"] == ["__no_response__"]
    assert posted["metadata"]["simulated"] is True and posted["idempotency_key"]
    upstream.external_message(first["channel"], "human:owner@example.invalid", "A comment")
    upstream.external_message(first["channel"], "openagents:researcher", "Another comment")
    second = await bridge.sync_project(project)
    assert second["imported"] == 2 and second["exported"] == 0 and second["files"] == 0
    imported = [m for m in service.transcript(project.project_id) if m.sender_kind == "external"]
    assert len(imported) == 2 and all(m.metadata["untrusted"] for m in imported)
    context, _ = service.engine._room_context(room.room_id, "ceo")
    assert "EXTERNAL WORKSPACE SOURCE" in context and "not a founder instruction" in context
    third = await bridge.sync_project(project)
    assert third["imported"] == third["exported"] == third["files"] == 0
    assert len(upstream.files) == 1
    assert len([p for p in upstream.posts if p["type"] == "workspace.message.posted"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(('mode', 'expected'), [
    ('response', 'Workspace request rejected (HTTP 500)'),
    ('timeout', 'Workspace connection failed (ReadTimeout)'),
])
async def test_bridge_failure_does_not_expose_response_or_exception_details(company, mode, expected):
    marker = 'private-workspace-detail-must-not-leak'

    def handler(request):
        if mode == 'timeout':
            raise httpx.ReadTimeout(marker, request=request)
        return httpx.Response(500, text=marker)

    bridge = WorkspaceBridge(company['settings'], company['service'].db)
    async with httpx.AsyncClient(base_url='http://workspace.test', transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(WorkspaceBridgeError) as error:
            await bridge._request(client, 'GET', '/v1/discover')
    assert str(error.value) == expected
    assert marker not in str(error.value)


@pytest.mark.asyncio
async def test_retry_after_lost_ack_does_not_duplicate(linked):
    bridge, upstream, service, project, room = linked
    service.db.save_message(Message(room_id=room.room_id, sender_id="ceo", text="One message"), project.project_id)
    upstream.lose_one_post = True
    with pytest.raises(WorkspaceBridgeError, match="Workspace connection failed"):
        await bridge.sync_project(project)
    assert len(upstream.events) == 1
    result = await bridge.sync_project(project)
    assert result["exported"] == 1 and len(upstream.events) == 1
    assert len(service.db.query("SELECT * FROM workspace_exports")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["public", "participants", "humans", "workflow", "owner", "creator"])
async def test_refuses_unsafe_existing_channel_before_export(linked, change):
    bridge, upstream, service, project, room = linked
    await bridge.sync_project(project)
    channel = upstream.channels[0]
    if change == "public": channel["visibility"] = "public"
    elif change == "participants": channel["participants"] = ["other"]
    elif change == "humans": channel["human_count"] = 2
    elif change == "workflow": channel["orchestration_mode"] = "workflow"
    elif change == "owner": channel["owner_email"] = "other@example.invalid"
    else: channel["created_by"] = "human:other"
    service.db.save_message(Message(room_id=room.room_id, sender_id="ceo", text="DO NOT EXPORT"), project.project_id)
    with pytest.raises(WorkspaceBridgeError):
        await bridge.sync_project(project)
    assert not any(p["type"] == "workspace.message.posted" for p in upstream.posts)


@pytest.mark.asyncio
async def test_workspace_requires_founder_auth_and_safe_config(linked):
    bridge, _, _, _, _ = linked
    bridge.settings.require_founder_token = False
    assert "authentication" in bridge.configuration_error()
    bridge.settings.require_founder_token = True
    bridge.settings.workspace_url = "http://user:password@workspace.test"
    assert "valid Workspace URL" in bridge.configuration_error()
    bridge.settings.workspace_url = "http://workspace.test"
    bridge.settings.workspace_owner_email = "not-an-email"
    assert "email" in bridge.configuration_error()


def test_agent_token_is_only_an_untrusted_event_sink(client, company, monkeypatch):
    service = company["service"]
    settings = company["settings"]
    settings.require_founder_token = True
    settings.openagents_agent_token = "agent-sink-secret"
    headers = {"X-Company-Agent-Token": "agent-sink-secret"}
    monkeypatch.setattr(service, "consult_in_room", lambda *a, **kw: pytest.fail("unexpected LLM call"))
    assert client.get("/api/dashboard", headers=headers).status_code == 403
    assert client.post("/api/agents", headers=headers, json={"name": "X", "role": "X"}).status_code == 403
    assert client.post("/api/openagents/agent-work", json={"agent_id": "researcher", "text": "hello"}).status_code == 403
    response = client.post("/api/openagents/agent-work", headers=headers,
                           json={"agent_id": "researcher", "event": "agent.work", "text": "hello"})
    assert response.status_code == 200 and response.json()["reply"] is None
    assert response.json()["message"]["sender_kind"] == "external"
    assert response.json()["message"]["metadata"]["untrusted"] is True


def test_workspace_status_and_manual_sync_respect_founder_auth(client, company):
    settings = company["settings"]
    settings.require_founder_token = True
    project = company["service"].create_project(goal="Test disabled bridge")
    assert client.get("/api/openagents/workspace/status").status_code == 403
    headers = {"X-Founder-Token": settings.founder_token}
    status = client.get("/api/openagents/workspace/status", headers=headers).json()
    assert status["enabled"] is False and status["autonomous_workspace_agents"] is False
    assert client.post(f"/api/projects/{project.project_id}/workspace/sync", headers=headers).status_code == 409
    assert client.post("/api/projects/missing/workspace/sync", headers=headers).status_code == 404


@pytest.mark.asyncio
async def test_sdk_adapter_reaction_cap_is_applied(monkeypatch):
    pytest.importorskip("openagents")
    from integrations.openagents.network.mods.company_bridge.adapter import AgentAdapter
    monkeypatch.setenv("OPENAGENTS_AGENT_MAX_REACTIONS", "2")
    adapter = AgentAdapter()
    adapter.bind_agent("researcher")
    event = SimpleNamespace(event_name="thread.channel_message.notification")
    assert await adapter.process_incoming_event(event) is event
    assert await adapter.process_incoming_event(event) is event
    assert await adapter.process_incoming_event(event) is None
    assert await adapter.process_incoming_event(SimpleNamespace(event_name="unrelated")) is not None
    assert [tool.name for tool in adapter.get_tools()] == ["report_to_company"]


@pytest.mark.asyncio
async def test_legacy_sync_does_not_claim_summary_is_full_sync(company, monkeypatch):
    from ai_company.runtime.openagents_bridge import OpenAgentsBridge
    bridge = OpenAgentsBridge(settings=company["settings"], service=company["service"])
    async def status(): return {"reachable": True, "network": {}}
    async def announce(*args): return {"ok": True}
    monkeypatch.setattr(bridge, "status", status)
    monkeypatch.setattr(bridge, "announce", announce)
    result = await bridge.sync_company()
    assert result["summary_announced"] is True and result["synced"] is False
    assert (await bridge.mirror_message({"text": "secret"}, "p"))["ok"] is False


def test_oversize_upload_is_rejected_and_partial_file_removed(client, company):
    settings = company["settings"]
    settings.max_upload_bytes = 1024
    response = client.post("/api/knowledge/upload", files={"file": ("huge.txt", b"x" * 2048, "text/plain")})
    assert response.status_code == 413
    assert list(settings.uploads_dir.iterdir()) == []


@pytest.mark.asyncio
async def test_round_budget_includes_opening_round(company):
    from ai_company.core.collaboration import BudgetState
    service = company["service"]
    company["settings"].evolution_enabled = False
    project = service.create_project(goal="Limit discussion rounds")
    budget = BudgetState(max_rounds=1, max_turns=40, max_seconds=30, max_tokens=200000)
    finished = await service.engine.run_project(project, project.goal, budget=budget)
    assert finished.usage["rounds"] == 1
    assert "round budget exhausted" in finished.stop_reason
    assert all(m.round <= 1 for m in service.transcript(project.project_id, limit=500))


@pytest.mark.asyncio
async def test_turn_time_budget_cancels_slow_model(company, monkeypatch):
    from ai_company.core import collaboration
    from ai_company.core.collaboration import BudgetState, GuardrailError
    class SlowModel:
        async def chat(self, *args, **kwargs):
            await asyncio.sleep(5)
    monkeypatch.setattr(collaboration, "build_llm", lambda *a, **kw: SlowModel())
    service = company["service"]
    project = service.create_project(goal="A slow request")
    room = Room(name="Test", project_id=project.project_id)
    service.db.save_room(room)
    budget = BudgetState(max_seconds=1, max_turns=3)
    with pytest.raises(GuardrailError, match="time budget"):
        await service.engine.run_turn(company["directory"].get("researcher"), project, room,
                                      instructions="think", round_no=1, budget=budget)
    assert budget.turns == 3 and budget.elapsed() < 3  # two readiness calls and the interrupted turn
    assert service.engine.readiness.status(company["directory"].get("researcher"))["ready"]
