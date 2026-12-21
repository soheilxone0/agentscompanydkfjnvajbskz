"""Explicit model coverage of persisted chunks, with resume and access checks."""
from __future__ import annotations

import json
import time

from test_large_documents import pdf_with_pages


def wait_study(client, study_id, *, limit=500):
    for _ in range(limit):
        response = client.get(f"/api/document-studies/{study_id}")
        assert response.status_code == 200, response.text
        study = response.json()["study"]
        if study["status"] != "running":
            return study
        time.sleep(0.02)
    raise AssertionError("Study did not finish")


def test_resumable_six_hundred_page_study_sends_each_chunk_once(client, company, monkeypatch):
    from ai_company.runtime.company_service import RunHandle
    service = company["service"]
    service.settings.max_turns = 120
    service.settings.max_seconds = 120
    monkeypatch.setattr(service, "start_project", lambda project_id: RunHandle(project_id=project_id, status="running"))
    result = client.post("/api/ceo/document", data={"execution_mode": "local", "workflow_mode": "departmental"},
        files={"file": ("full.pdf", pdf_with_pages(600), "application/pdf")}).json()
    pid, doc_id = result["project"]["project_id"], result["document"]["doc_id"]
    payload = {"doc_id": doc_id, "agent_id": "ceo", "project_id": pid}
    created = client.post("/api/document-studies", json=payload)
    assert created.status_code == 200, created.text
    study_id = created.json()["study"]["study_id"]
    assert client.post("/api/document-studies", json=payload).json()["study"]["study_id"] == study_id
    assert client.post(f"/api/document-studies/{study_id}/advance", json={"max_calls": 2}).status_code == 200
    partial = wait_study(client, study_id)
    assert partial["status"] == "paused" and 0 < partial["cursor"] < partial["total_chunks"] == 600
    assert client.post(f"/api/document-studies/{study_id}/advance", json={"max_calls": 100}).status_code == 200
    complete = wait_study(client, study_id)
    assert complete["status"] == "completed" and complete["cursor"] == 600
    chunk_ids = [chunk for batch in complete["results"] for chunk in batch["chunk_ids"]]
    indexed = [r["chunk_id"] for r in service.db.query(
        "SELECT chunk_id FROM knowledge_chunks WHERE doc_id=? ORDER BY rowid", (doc_id,))]
    assert chunk_ids == indexed and len(set(chunk_ids)) == 600
    pages = {page for batch in complete["results"] for page in batch["pages"]}
    assert pages == set(range(1, 601))
    assert all(batch["simulated"] for batch in complete["results"])
    assert "not proof" in complete["coverage_meaning"]
    assert client.post(f"/api/document-studies/{study_id}/advance", json={"max_calls": 1}).status_code == 409
    assert client.get("/api/agents/ceo/document-studies").json()["studies"][0]["study_id"] == study_id
    # Index and study results are stored; no PDF upload/reparse is needed on resume.


def test_study_private_scope_failures_and_empty_pages_are_explicit(client, company):
    result = client.post("/api/knowledge/upload", data={"scope": "agent:researcher"},
        files={"file": ("notes.pdf", pdf_with_pages(3, blank_page=2), "application/pdf")}).json()
    doc_id = result["document"]["doc_id"]
    assert client.post("/api/document-studies", json={"doc_id": doc_id, "agent_id": "copywriter"}).status_code == 400
    created = client.post("/api/document-studies", json={"doc_id": doc_id, "agent_id": "researcher"})
    study_id = created.json()["study"]["study_id"]
    assert client.post(f"/api/document-studies/{study_id}/advance", json={"max_calls": 2}).status_code == 200
    complete = wait_study(client, study_id)
    assert complete["status"] == "complete_with_gaps" and complete["pages_without_text"] == [2]
    assert {p for batch in complete["results"] for p in batch["pages"]} == {1, 3}


def test_failed_study_does_not_advance_and_can_be_resumed(client, company, monkeypatch):
    import ai_company.core.document_study as module
    from ai_company.core.llm import LLMResponse
    doc = company["knowledge"].add_document(title="Private", text="A detailed research source. " * 100,
                                            scope="agent:researcher", allowed_agents=["researcher"])
    study = client.post("/api/document-studies", json={"doc_id": doc.doc_id, "agent_id": "researcher"}).json()["study"]
    original = module.call_llm
    async def fail(*args, **kwargs):
        return LLMResponse(error="private provider error with secret", provider="mock", model="mock")
    monkeypatch.setattr(module, "call_llm", fail)
    assert client.post(f"/api/document-studies/{study['study_id']}/advance", json={"max_calls": 1}).status_code == 200
    paused = wait_study(client, study["study_id"])
    assert paused["status"] == "paused" and paused["cursor"] == 0 and not paused["results"]
    assert "private provider error with secret" not in paused["last_error"]
    monkeypatch.setattr(module, "call_llm", original)
    assert client.post(f"/api/document-studies/{study['study_id']}/advance", json={"max_calls": 10}).status_code == 200
    complete = wait_study(client, study["study_id"])
    assert complete["status"] == "completed" and complete["cursor"] == complete["total_chunks"]


def make_private_study(company, text=None):
    from ai_company.core.document_study import DocumentStudy
    service = company["service"]
    doc = company["knowledge"].add_document(title="Study source", text=text or ("Long evidence paragraph. " * 900),
                                            scope="agent:researcher", allowed_agents=["researcher"])
    manager = DocumentStudy(service, service.settings)
    study = manager.create(doc.doc_id, "researcher")
    return manager, study, doc


async def finish_task(manager, study_id):
    import asyncio
    task = manager.tasks[study_id]
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0)  # allow the lifecycle cleanup callback to run
    return manager.get(study_id)


import pytest


@pytest.mark.asyncio
async def test_same_count_index_replacement_never_mixes_study_versions(company):
    from ai_company.core.document_study import StudyError
    manager, study, doc = make_private_study(company)
    manager.start(study["study_id"], 1)
    partial = await finish_task(manager, study["study_id"])
    assert 0 < partial["cursor"] < partial["total_chunks"]
    chunk = manager.db.query("SELECT chunk_id FROM knowledge_chunks WHERE doc_id=? ORDER BY rowid LIMIT 1", (doc.doc_id,))[0]
    manager.db.execute("UPDATE knowledge_chunks SET content=? WHERE chunk_id=?", ("Replaced at same index", chunk["chunk_id"]))
    with pytest.raises(StudyError, match="index changed"):
        manager.start(study["study_id"], 1)
    new_study = manager.create(doc.doc_id, "researcher")
    assert new_study["study_id"] != study["study_id"]
    assert new_study["index_generation"] != study["index_generation"]
    assert manager.get(study["study_id"])["cursor"] == partial["cursor"]
    manager.start(new_study["study_id"], 40)
    completed = await finish_task(manager, new_study["study_id"])
    assert completed["status"] == "completed"
    assert len(manager.list_for_agent("researcher")) == 2


@pytest.mark.asyncio
async def test_study_rechecks_each_batch_after_resource_wait(company, monkeypatch):
    import asyncio
    manager, study, _doc = make_private_study(company)
    service = company["service"]
    await service.ensure_direct_agent("researcher")
    before = service.db.usage_totals()["calls"]
    entered, release, gates = asyncio.Event(), asyncio.Event(), 0
    async def wait():
        nonlocal gates
        gates += 1
        if gates == 2:  # the second batch cannot bypass the centralized gate
            entered.set()
            await release.wait()
    monkeypatch.setattr(service.resources, "wait_for_capacity", wait)
    manager.start(study["study_id"], 3)
    await asyncio.wait_for(entered.wait(), 5)
    partial = manager.get(study["study_id"])
    assert partial["cursor"] > 0 and len(partial["results"]) == 1
    company["directory"].update("researcher", {"mission": "Changed mission during capacity wait"})
    release.set()
    result = await finish_task(manager, study["study_id"])
    assert result["status"] == "paused" and result["cursor"] == partial["cursor"]
    assert len(result["results"]) == 1 and service.db.usage_totals()["calls"] == before + 1
    assert "readiness" in result["last_error"].lower()


@pytest.mark.asyncio
async def test_study_does_not_commit_after_agent_changes_during_model_call(company, monkeypatch):
    import asyncio
    import ai_company.core.document_study as module
    from ai_company.core.llm import LLMResponse
    manager, study, _doc = make_private_study(company)
    entered, release = asyncio.Event(), asyncio.Event()
    async def slow(*args, **kwargs):
        entered.set()
        await release.wait()
        return LLMResponse(text="A simulated batch", provider="mock", model="mock", tokens_in=2, tokens_out=2)
    monkeypatch.setattr(module, "call_llm", slow)
    manager.start(study["study_id"], 1)
    await asyncio.wait_for(entered.wait(), 5)
    company["directory"].update("researcher", {"mission": "Changed while model was responding"})
    release.set()
    result = await finish_task(manager, study["study_id"])
    assert result["status"] == "paused" and result["cursor"] == 0 and not result["results"]
    assert "readiness" in result["last_error"].lower()


@pytest.mark.asyncio
async def test_index_change_during_model_call_does_not_commit_batch(company, monkeypatch):
    import asyncio
    import ai_company.core.document_study as module
    from ai_company.core.llm import LLMResponse
    manager, study, doc = make_private_study(company)
    entered, release = asyncio.Event(), asyncio.Event()
    async def slow(*args, **kwargs):
        entered.set()
        await release.wait()
        return LLMResponse(text="A simulated batch", provider="mock", model="mock", tokens_in=2, tokens_out=2)
    monkeypatch.setattr(module, "call_llm", slow)
    manager.start(study["study_id"], 1)
    await asyncio.wait_for(entered.wait(), 5)
    chunk = manager.db.query("SELECT chunk_id FROM knowledge_chunks WHERE doc_id=? ORDER BY rowid LIMIT 1", (doc.doc_id,))[0]
    manager.db.execute("UPDATE knowledge_chunks SET page=123 WHERE chunk_id=?", (chunk["chunk_id"],))
    release.set()
    result = await finish_task(manager, study["study_id"])
    assert result["status"] == "paused" and result["cursor"] == 0 and result["results"] == []
    assert "index changed" in result["last_error"]
    assert manager.create(doc.doc_id, "researcher")["study_id"] != study["study_id"]


@pytest.mark.asyncio
async def test_cancel_concurrency_resume_and_revoked_access(company, monkeypatch):
    import asyncio
    import ai_company.core.document_study as module
    from ai_company.core.document_study import StudyError
    manager, study, doc = make_private_study(company)
    original = module.call_llm
    entered, release = asyncio.Event(), asyncio.Event()
    async def slow(*args, **kwargs):
        entered.set()
        await release.wait()
        return await original(*args, **kwargs)
    monkeypatch.setattr(module, "call_llm", slow)
    manager.start(study["study_id"], 1)
    await asyncio.wait_for(entered.wait(), 5)
    with pytest.raises(StudyError, match="already running"):
        manager.start(study["study_id"], 1)
    interrupted = manager.cancel(study["study_id"])
    assert interrupted["status"] == "interrupted" and "billed" in interrupted["last_error"]
    result = await finish_task(manager, study["study_id"])
    assert result["cursor"] == 0 and not result["results"]
    monkeypatch.setattr(module, "call_llm", original)
    manager.start(study["study_id"], 40)
    assert (await finish_task(manager, study["study_id"]))["status"] == "completed"

    # A revocation made while a call is in flight prevents the response from
    # being stored, though the already-sent source cannot be recalled.
    other = company["knowledge"].add_document(title="Revoked", text="Relevant evidence " * 300,
                                               scope="agent:researcher", allowed_agents=["researcher"])
    other_study = manager.create(other.doc_id, "researcher")
    entered, release = asyncio.Event(), asyncio.Event()
    monkeypatch.setattr(module, "call_llm", slow)
    manager.start(other_study["study_id"], 1)
    await asyncio.wait_for(entered.wait(), 5)
    company["directory"].set_status("researcher", "paused")
    release.set()
    result = await finish_task(manager, other_study["study_id"])
    assert result["status"] == "paused" and result["cursor"] == 0 and not result["results"]
    with pytest.raises(StudyError, match="active agent"):
        manager.start(other_study["study_id"], 1)
    company["directory"].set_status("researcher", "active")
    monkeypatch.setattr(module, "call_llm", original)
    manager.start(other_study["study_id"], 40)
    assert (await finish_task(manager, other_study["study_id"]))["status"] == "completed"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["empty", "truncated", "oversized"])
async def test_bad_model_response_is_not_credited_as_coverage(company, monkeypatch, kind):
    import ai_company.core.document_study as module
    from ai_company.core.llm import LLMResponse
    manager, study, _ = make_private_study(company)
    async def bad(*args, **kwargs):
        return LLMResponse(text={"empty": "", "truncated": "Part only", "oversized": "x" * 16001}[kind],
                           raw={"choices": [{"finish_reason": "length"}]} if kind == "truncated" else {},
                           provider="mock", model="mock", tokens_in=1, tokens_out=1)
    monkeypatch.setattr(module, "call_llm", bad)
    manager.start(study["study_id"], 1)
    result = await finish_task(manager, study["study_id"])
    assert result["status"] == "paused" and result["cursor"] == 0 and not result["results"]
    assert "not advanced" in result["last_error"]


@pytest.mark.asyncio
async def test_study_budget_interruption_and_startup_recovery(company, monkeypatch):
    import asyncio
    import json
    import ai_company.core.document_study as module
    from ai_company.core.document_study import StudyError
    manager, study, _ = make_private_study(company)
    sid = study["study_id"]
    settings = company["settings"]
    with pytest.raises(StudyError, match="turn budget"):
        manager.start(sid, settings.max_turns + 1)
    settings.max_turns = 0
    with pytest.raises(StudyError, match="turn budget"):
        manager.start(sid, 1)
    settings.max_turns = 40
    settings.max_tokens_budget = 5
    async def should_not_call(*args, **kwargs):
        pytest.fail("A model must not be called without enough input budget")
    monkeypatch.setattr(module, "call_llm", should_not_call)
    manager.start(sid, 1)
    paused = await finish_task(manager, sid)
    assert paused["cursor"] == 0 and "Token budget insufficient" in paused["last_error"]
    settings.max_tokens_budget = 240_000
    # Cancellation before the coroutine is first scheduled must not leave a
    # permanently running row, even though its try/finally never executed.
    manager.start(sid, 1)
    manager.tasks[sid].cancel()
    interrupted = await finish_task(manager, sid)
    assert interrupted["status"] == "interrupted"
    interrupted.update(status="running", run_id="lost-run")
    manager.db.execute("UPDATE document_studies SET status='running',data=? WHERE study_id=?",
                       (json.dumps(interrupted), sid))
    manager.recover_interrupted()
    recovered = manager.get(sid)
    assert recovered["status"] == "interrupted" and "billed" in recovered["last_error"]


def test_study_endpoints_require_founder_authentication(client, company):
    settings = company["settings"]
    doc = company["knowledge"].add_document(title="Auth", text="Source with restricted access",
                                            scope="agent:researcher")
    settings.require_founder_token = True
    body = {"doc_id": doc.doc_id, "agent_id": "researcher"}
    assert client.post("/api/document-studies", json=body).status_code == 403
    headers = {"X-Founder-Token": settings.founder_token}
    response = client.post("/api/document-studies", json=body, headers=headers)
    assert response.status_code == 200
    sid = response.json()["study"]["study_id"]
    assert client.get(f"/api/document-studies/{sid}").status_code == 403
    assert client.get("/api/agents/researcher/document-studies").status_code == 403
    assert client.post(f"/api/document-studies/{sid}/advance", json={"max_calls": 1}).status_code == 403
    assert client.post(f"/api/document-studies/{sid}/cancel").status_code == 403
    assert client.get(f"/api/document-studies/{sid}", headers=headers).status_code == 200


def test_unversioned_study_migration_preserves_but_does_not_resume_history(tmp_path):
    import json
    import sqlite3
    from ai_company.core.config import Settings
    from ai_company.core.db import Database
    settings = Settings(data_dir=tmp_path / "data", yaml_agents_dir=tmp_path / "agents")
    settings.ensure_dirs()
    with sqlite3.connect(settings.db_path) as conn:
        conn.executescript("""
            CREATE TABLE knowledge_docs(doc_id TEXT PRIMARY KEY,title TEXT,scope TEXT,data TEXT NOT NULL,created_at INTEGER);
            CREATE TABLE document_studies(study_id TEXT PRIMARY KEY,doc_id TEXT NOT NULL,agent_id TEXT NOT NULL,
                project_id TEXT NOT NULL DEFAULT '',status TEXT NOT NULL,cursor INTEGER NOT NULL DEFAULT 0,
                data TEXT NOT NULL,updated_at INTEGER NOT NULL,UNIQUE(doc_id,agent_id,project_id));
            CREATE TABLE document_study_batches(study_id TEXT NOT NULL,batch_index INTEGER NOT NULL,data TEXT NOT NULL,
                PRIMARY KEY(study_id,batch_index));
        """)
        conn.execute("INSERT INTO knowledge_docs VALUES(?,?,?,?,?)", ("doc-old", "old", "shared", "{}", 0))
        conn.execute("INSERT INTO document_studies VALUES(?,?,?,?,?,?,?,?)", ("study-old", "doc-old", "ceo", "",
            "running", 1, json.dumps({"study_id": "study-old", "cursor": 1, "status": "running", "run_id": "old"}), 0))
        conn.execute("INSERT INTO document_study_batches VALUES(?,?,?)", ("study-old", 0, '{"summary":"preserved"}'))
    db = Database(settings)
    row = db.query("SELECT * FROM document_studies WHERE study_id='study-old'")[0]
    data = json.loads(row["data"])
    assert row["status"] == "invalidated" and row["cursor"] == 1 and data["run_id"] == ""
    assert "no index version" in data["last_error"]
    assert json.loads(db.query("SELECT data FROM document_study_batches WHERE study_id='study-old'")[0]["data"])["summary"] == "preserved"
    assert db.query("SELECT index_generation FROM knowledge_docs WHERE doc_id='doc-old'")[0]["index_generation"]
    # The new uniqueness key allows a new version alongside unversioned history.
    db.execute("INSERT INTO document_studies VALUES(?,?,?,?,?,?,?,?,?)",
               ("study-new", "doc-old", "ceo", "", "new-version", "ready", 0, "{}", 1))
    assert len(db.query("SELECT * FROM document_studies WHERE doc_id='doc-old'")) == 2
    db.close()


@pytest.mark.asyncio
async def test_deleting_source_removes_studies_and_prevents_inflight_results(company, monkeypatch):
    import asyncio
    import ai_company.core.document_study as module
    from ai_company.core.document_study import StudyError
    from ai_company.core.llm import LLMResponse
    manager, study, doc = make_private_study(company)
    entered, release = asyncio.Event(), asyncio.Event()
    async def slow(*args, **kwargs):
        entered.set()
        await release.wait()
        return LLMResponse(text="Sensitive summary", provider="mock", model="mock", tokens_in=1, tokens_out=1)
    monkeypatch.setattr(module, "call_llm", slow)
    manager.start(study["study_id"], 1)
    task = manager.tasks[study["study_id"]]
    await asyncio.wait_for(entered.wait(), 5)
    company["knowledge"].delete(doc.doc_id)
    release.set()
    await asyncio.gather(task, return_exceptions=True)
    with pytest.raises(StudyError, match="not found"):
        manager.get(study["study_id"])
    assert not manager.db.query("SELECT * FROM document_study_batches WHERE study_id=?", (study["study_id"],))
    assert not manager.db.query("SELECT * FROM knowledge_chunks WHERE doc_id=?", (doc.doc_id,))


@pytest.mark.asyncio
async def test_study_uses_configured_model_output_limit_within_budget(company, monkeypatch):
    import ai_company.core.document_study as module
    from ai_company.core.llm import LLMResponse
    manager, study, _ = make_private_study(company)
    company["settings"].llm_max_tokens = 1400
    caps = []
    async def model(*args, **kwargs):
        caps.append(kwargs["max_tokens"])
        return LLMResponse(text="Bounded simulated note", provider="mock", model="mock", tokens_in=1, tokens_out=1)
    monkeypatch.setattr(module, "call_llm", model)
    manager.start(study["study_id"], 1)
    await finish_task(manager, study["study_id"])
    assert caps == [1400]


@pytest.mark.asyncio
async def test_study_backup_restores_index_and_batches_and_resumes_explicitly(company, tmp_path):
    manager, study, _ = make_private_study(company)
    sid = study["study_id"]
    manager.start(sid, 1)
    partial = await finish_task(manager, sid)
    assert partial["status"] == "paused" and 0 < partial["cursor"] < partial["total_chunks"]
    snapshot = company["service"].backup(tmp_path / "study-backup.db")
    manager.start(sid, 40)
    completed = await finish_task(manager, sid)
    assert completed["status"] == "completed"
    # Restore only after all active work has stopped, as the operations guide requires.
    company["service"].restore(snapshot)
    restored = manager.get(sid)
    assert restored["status"] == "paused" and restored["index_current"]
    assert restored["cursor"] == partial["cursor"] and restored["results"] == partial["results"]
    assert restored["index_generation"] == partial["index_generation"]
    assert not manager.tasks
    manager.start(sid, 40)
    resumed = await finish_task(manager, sid)
    assert resumed["status"] == "completed" and resumed["cursor"] == resumed["total_chunks"]
    assert resumed["results"][0] == partial["results"][0]


@pytest.mark.asyncio
async def test_restored_running_study_is_interrupted_at_startup_without_replay(company, tmp_path, monkeypatch):
    import asyncio
    import ai_company.core.document_study as module
    manager, study, _ = make_private_study(company)
    sid = study["study_id"]
    entered = asyncio.Event()
    calls = []
    async def waiting(*args, **kwargs):
        calls.append(1)
        entered.set()
        await asyncio.Event().wait()
    monkeypatch.setattr(module, "call_llm", waiting)
    manager.start(sid, 1)
    await asyncio.wait_for(entered.wait(), 5)
    snapshot = company["service"].backup(tmp_path / "running-study.db")
    manager.cancel(sid)
    await finish_task(manager, sid)
    # This simulates a quiesced restore followed by the application startup hook.
    company["service"].restore(snapshot)
    assert manager.get(sid)["status"] == "running"
    manager.recover_interrupted()
    restored = manager.get(sid)
    assert restored["status"] == "interrupted" and restored["run_id"] == ""
    assert restored["cursor"] == 0 and restored["results"] == []
    assert "resume explicitly" in restored["last_error"]
    await asyncio.sleep(0)
    assert len(calls) == 1 and not manager.tasks


@pytest.mark.asyncio
async def test_reset_roster_preserves_study_and_rechecks_access_on_resume(company):
    from ai_company.core.document_study import StudyError
    manager, study, doc = make_private_study(company)
    sid = study["study_id"]
    manager.start(sid, 1)
    partial = await finish_task(manager, sid)
    company["directory"].reset_roster()
    assert manager.get(sid)["results"] == partial["results"]
    # The current document permission is checked again, even after a roster reset.
    data = manager.db.get_knowledge_doc(doc.doc_id)
    data["allowed_agents"] = ["copywriter"]
    manager.db.execute("UPDATE knowledge_docs SET data=? WHERE doc_id=?",
                       (json.dumps(data), doc.doc_id))
    with pytest.raises(StudyError, match="cannot access"):
        manager.start(sid, 1)
    assert manager.get(sid)["cursor"] == partial["cursor"]
