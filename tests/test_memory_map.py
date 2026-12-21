from __future__ import annotations

import pytest


def test_memory_map_candidates_are_provenanced_scoped_curated_and_revisable(company):
    service = company["service"]
    db = service.db
    project = service.create_project(goal="Launch the evidence-led service", team=["researcher"])
    other = service.create_project(goal="Separate initiative", team=["researcher"])
    doc = company["knowledge"].add_document(
        title="Founder operating plan",
        text="Protect 82 percent gross margin before expanding the service to another segment.",
        scope=f"project:{project.project_id}")
    chunk = db.query("SELECT chunk_id FROM knowledge_chunks WHERE doc_id=?", (doc.doc_id,))[0]["chunk_id"]
    memory = service.engine.memory_map

    candidate = memory.add(kind="policy", entity="Expansion", content="Do not expand until gross margin reaches 82 percent.",
                           scope=f"project:{project.project_id}", source_refs=[chunk], confidence=0.91,
                           created_by="researcher", status="candidate", agent_id="researcher")
    assert candidate["status"] == "candidate" and candidate["source_refs"] == [chunk]
    assert memory.search("gross margin expansion", agent_id="researcher", project_id=project.project_id)[0]["memory_id"] == candidate["memory_id"]
    assert not memory.search("gross margin expansion", agent_id="researcher", project_id=other.project_id)

    promoted = memory.approve(candidate["memory_id"], target_scope="company")
    assert promoted["status"] == "active" and promoted["scope"] == "company"
    assert memory.search("gross margin expansion", agent_id="researcher", project_id=other.project_id)[0]["memory_id"] == candidate["memory_id"]

    pending_edit = memory.add(kind="goal", entity="Review", content="Review each proposal against a source.",
                              scope=f"project:{project.project_id}", source_refs=[chunk], created_by="researcher",
                              status="candidate", agent_id="researcher")
    pending_revision = memory.revise(pending_edit["memory_id"],
        content="Review every proposal against its cited source before approving.")
    assert pending_revision["status"] == "candidate"
    assert pending_revision["source_refs"] == [chunk]
    assert pending_revision["supersedes_id"] == pending_edit["memory_id"]

    replacement = memory.revise(candidate["memory_id"],
        content="Do not expand until verified gross margin is at least 82 percent for two consecutive months.",
        source_refs=[chunk])
    assert replacement["supersedes_id"] == candidate["memory_id"]
    assert db.query("SELECT status FROM memory_map_items WHERE memory_id=?", (candidate["memory_id"],))[0]["status"] == "superseded"
    assert [event["action"] for event in memory.history(candidate["memory_id"])] == ["proposed", "approved", "superseded"]


def test_memory_map_rejects_unavailable_source_and_agent_company_write(company):
    from ai_company.core.memory_map import MemoryMapError

    project = company["service"].create_project(goal="Evidence first", team=["researcher"])
    memory = company["engine"].memory_map
    with pytest.raises(MemoryMapError, match="source"):
        memory.add(kind="goal", content="Use only source-backed company decisions.",
                   scope=f"project:{project.project_id}", source_refs=["not-a-real-source"],
                   created_by="researcher", status="candidate", agent_id="researcher")
    with pytest.raises(MemoryMapError, match="company-wide"):
        memory.add(kind="policy", content="Never change the company model without evidence.",
                   scope="company", source_refs=["not-a-real-source"], created_by="researcher",
                   status="candidate", agent_id="researcher")


def test_memory_map_api_requires_founder_and_exposes_curated_company_points(client, company):
    settings = company["settings"]
    settings.require_founder_token = True
    denied = client.post("/api/memory/points", json={
        "kind": "preference", "entity": "Planning", "content": "Prefer concise plans with explicit evidence and owners."})
    assert denied.status_code == 403
    headers = {"X-Founder-Token": "test-founder"}
    created = client.post("/api/memory/points", headers=headers, json={
        "kind": "preference", "entity": "Planning", "content": "Prefer concise plans with explicit evidence and owners."})
    assert created.status_code == 200, created.text
    found = client.get("/api/memory/search?q=concise+plans+evidence", headers=headers)
    assert found.status_code == 200 and found.json()["items"][0]["memory_id"] == created.json()["item"]["memory_id"]
    settings.memory_connector_token = "narrow-memory-connector-test-secret"
    mcp = client.post("/mcp", headers={"Authorization": "Bearer narrow-memory-connector-test-secret"},
                      json={"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}})
    assert mcp.status_code == 200 and "memory_propose" in {t["name"] for t in mcp.json()["result"]["tools"]}
    # A signed founder session (what the console actually uses after login)
    # must work too; otherwise the memory panel is unusable in the browser.
    session = client.post("/api/auth/session", headers=headers, json={"hours": 1}).json()["token"]
    session_write = client.post("/api/memory/points", headers={"X-Founder-Token": session}, json={
        "kind": "goal", "entity": "Session", "content": "A founder session can curate the memory map."})
    assert session_write.status_code == 200, session_write.text
    session_search = client.get("/api/memory/search?q=session+curate+memory", headers={"X-Founder-Token": session})
    assert session_search.status_code == 200 and session_search.json()["items"]

    # The limited bearer is not accepted by founder-curation REST routes.
    forbidden = client.post("/api/memory/points", headers={"Authorization": "Bearer narrow-memory-connector-test-secret"},
                            json={"kind": "policy", "content": "Only a founder can write company policy."})
    assert forbidden.status_code == 403


@pytest.mark.asyncio
async def test_agent_turn_writes_only_grounded_memory_candidates(company, monkeypatch):
    import json
    import ai_company.core.collaboration as collab
    from ai_company.core.collaboration import BudgetState
    from ai_company.core.llm import LLMResponse
    from ai_company.models import Room

    service = company["service"]
    project = service.create_project(goal="Maintain 82 percent gross margin before regional expansion", team=["researcher"])
    room = Room(name="Operating plan", project_id=project.project_id, members=["researcher"])
    service.db.save_room(room)
    project.room_id = room.room_id
    service.db.save_project(project)
    doc = company["knowledge"].add_document(title="Company plan",
        text="Regional expansion is blocked until verified gross margin remains above 82 percent.", scope="shared")
    source = service.db.query("SELECT chunk_id FROM knowledge_chunks WHERE doc_id=?", (doc.doc_id,))[0]["chunk_id"]
    captured = []

    async def propose(_llm, messages, **_kwargs):
        captured.append(messages[-1]["content"])
        return LLMResponse(text=json.dumps({
            "content": "Keep expansion blocked until the margin threshold is verified.",
            "intent": "warn", "stance": "object", "confidence": 0.9,
            "memory_candidates": [{"kind": "policy", "entity": "Regional expansion",
                                   "content": "Expansion requires verified gross margin above 82 percent.",
                                   "source_refs": [source], "confidence": 0.9}]}, ensure_ascii=False),
            provider="mock", model="test", tokens_in=10, tokens_out=20)

    monkeypatch.setattr(collab, "call_llm", propose)
    await service.engine.run_turn(service.directory.get("researcher"), project, room,
        instructions="Check the margin threshold before recommending expansion.", round_no=1,
        budget=BudgetState(max_turns=10, max_seconds=60, max_tokens=100_000))
    assert "OPTIONAL SHARED MEMORY WRITE" in captured[0]
    pending = service.engine.memory_map.pending(project.project_id)
    assert len(pending) == 1 and pending[0]["source_refs"] == [source]
    assert pending[0]["status"] == "candidate" and pending[0]["scope"] == f"project:{project.project_id}"


def test_mcp_connector_exposes_search_vault_and_project_proposal_tools(client, company):
    project = company["service"].create_project(goal="Control expansion with measured gross margin", team=["researcher"])
    doc = company["knowledge"].add_document(title="Margin policy",
        text="Do not expand until gross margin is verified above 82 percent.", scope="shared")
    source = company["service"].db.query("SELECT chunk_id FROM knowledge_chunks WHERE doc_id=?", (doc.doc_id,))[0]["chunk_id"]
    initialized = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert initialized.status_code == 200 and initialized.json()["result"]["capabilities"]["tools"] == {}
    listing = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    names = {tool["name"] for tool in listing.json()["result"]["tools"]}
    assert names == {"memory_search", "vault_search", "memory_propose"}
    proposal = client.post("/mcp", json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
        "name": "memory_propose", "arguments": {"agent_id": "researcher", "project_id": project.project_id,
            "kind": "policy", "entity": "Expansion", "content": "Expansion requires verified gross margin above 82 percent.",
            "source_refs": [source], "confidence": 0.88}}})
    result = proposal.json()["result"]["structuredContent"]
    assert result["item"]["status"] == "candidate"
    assert "founder approval" in result["note"]


def test_local_vault_mirrors_original_source_and_memory_markdown(tmp_path, company):
    source = tmp_path / "operating-principles.md"
    original = "Always label assumptions and attach the source for material claims.\n"
    source.write_text(original, encoding="utf-8")
    doc = company["knowledge"].add_file(source, scope="shared")
    mirrored_source = (company["settings"].memory_vault_dir / "documents" / "shared" /
                       f"{doc.doc_id}_operating-principles.md")
    assert mirrored_source.read_text(encoding="utf-8") == original

    point = company["engine"].memory_map.add(kind="preference", entity="Evidence",
        content="Label assumptions and cite sources for material claims.", source_refs=[],
        created_by="founder", scope="company")
    mirrored_point = company["settings"].memory_vault_dir / "memory-map" / "company" / f"{point['memory_id']}.md"
    text = mirrored_point.read_text(encoding="utf-8")
    assert point["memory_id"] in text and "status: \"active\"" in text and point["content"] in text


def test_database_refuses_a_silently_replaced_file(tmp_path):
    """A deleted/replaced SQLite file must fail loudly, not serve empty tables."""
    import sqlite3
    import threading
    from ai_company.core.config import Settings
    from ai_company.core.db import Database

    # Build a private database, not the shared test app, so this check cannot
    # disturb other fixtures. A per-thread connection mirrors real request
    # threads: an existing connection keeps working, a *new* one must not.
    database = Database(Settings(data_dir=tmp_path, seed_knowledge_dir=tmp_path,
                                 yaml_agents_dir=tmp_path))
    assert database.query("SELECT COUNT(*) AS c FROM memory_map_items")[0]["c"] == 0
    outcome = {}

    def other_thread():
        try:
            database.query("SELECT COUNT(*) AS c FROM memory_map_items")
        except RuntimeError as exc:
            outcome["error"] = str(exc)
        else:
            outcome["error"] = ""

    # Simulate an operator deleting or restoring the file under a live service.
    database.path.unlink()
    sqlite3.connect(database.path).close()
    worker = threading.Thread(target=other_thread)
    worker.start()
    worker.join(10)
    assert not worker.is_alive()
    assert "deleted, replaced or restored" in outcome.get("error", "")
