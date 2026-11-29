"""One-document CEO intake, automatic virtual staffing and safety contracts."""
from __future__ import annotations

import asyncio
import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest


def _wait(client, service, project_id):
    for _ in range(400):
        response = client.get(f"/api/projects/{project_id}")
        assert response.status_code == 200, response.text
        project = response.json()["project"]
        if not service.is_running(project_id) and project["status"] not in {"draft", "planning", "running"}:
            # The run can finish between the report read and the liveness check.
            return client.get(f"/api/projects/{project_id}").json()
        time.sleep(0.025)
    raise AssertionError("project did not finish")


def test_one_document_starts_ceo_staffing_and_project(client, company, monkeypatch):
    import ai_company.core.collaboration as collaboration
    original = collaboration.call_llm
    seen = []
    async def capture(llm, messages, **kwargs):
        if kwargs.get("kind") == "plan":
            seen.append(messages[-1]["content"])
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(collaboration, "call_llm", capture)
    company["settings"].max_turns = 80
    text = "Build an accessible research service.\nConstraints: do not publish externally.\nFinal document sentence: use local sources."
    res = client.post("/api/ceo/document", files={"file": ("brief.md", text.encode(), "text/markdown")})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["run"]["status"] == "running" and body["execution_mode"] == "local"
    project_id = body["project"]["project_id"]
    report = _wait(client, company["service"], project_id)
    project = report["project"]
    assert seen and text in seen[0]  # the CEO received all extracted text, not an undisclosed excerpt
    assert project["goal"] == text
    intake = project["metadata"]["ceo_intake"]
    assert intake["autonomous_roles_authorized"] and not intake["original_file_retained"]
    assert body["document"]["scope"] == f"project:{project_id}"
    staffing = project["metadata"]["ceo_staffing"]
    assert staffing["simulated"] is True and len(staffing["created"]) == 1
    new_id = staffing["created"][0]
    agent = company["directory"].get(new_id)
    assert agent.creation_source == "ceo_document" and agent.source_project_id == project_id
    assert agent.model.provider == "inherit" and agent.knowledge_scopes == ["shared"]
    assert "Operating rules for every AI employee" in agent.instruction
    assert agent.tools == ["search_knowledge", "write_artifact", "flag_risk"]
    assert new_id in project["team"]
    # CEO-created roles, like the CEO, are assessed before their first project work.
    assert report["readiness"]["ceo"]["status"] == report["readiness"][new_id]["status"] == "passed"
    assert report["readiness"][new_id]["role"] == agent.role
    kinds = [u["kind"] for u in reversed(report["usage"]["records"]) if u["agent_id"] == new_id]
    assert kinds[:2] == ["readiness_answer", "readiness_review"]
    assert any(t["assignee"] == new_id and t["created_by"] == "ceo" for t in report["tasks"])
    assert any(m["sender_id"] == new_id for m in client.get(f"/api/projects/{project_id}/messages").json()["messages"])
    assert any(a["key"] == "founder_document" and a["content"] == text for a in report["artifacts"])
    assert report["project"]["metadata"].get("reflection", {}).get("enabled"), (project["status"], project["stop_reason"], project["usage"], report["events"][-5:])
    assert report["reflection_attempts"]
    # A project member can retrieve its document; an unrelated agent cannot.
    member_hits = company["knowledge"].search("local sources", agent_id=new_id, project_id=project_id, min_score=0)
    outsider_hits = company["knowledge"].search("local sources", agent_id="copywriter", project_id=project_id, min_score=0)
    assert any(h.doc_id == body["document"]["doc_id"] for h in member_hits)
    if "copywriter" not in project["team"]:
        assert not any(h.doc_id == body["document"]["doc_id"] for h in outsider_hits)


def test_upload_auth_and_extraction_limits_fail_without_orphan_projects(client, company):
    settings = company["settings"]
    settings.require_founder_token = True
    settings.founder_token = "test-founder"
    headers = {"X-Founder-Token": "test-founder"}
    payload = {"file": ("brief.txt", b"A valid private founder document", "text/plain")}
    assert client.post("/api/ceo/document", files=payload).status_code == 403
    before = len(company["service"].list_projects())
    assert client.post("/api/ceo/document", headers=headers, files={"file": ("empty.txt", b"short", "text/plain")}).status_code == 400
    assert client.post("/api/ceo/document", headers=headers, files={"file": ("binary.exe", b"valid enough text", "application/octet-stream")}).status_code == 400
    assert client.post("/api/ceo/document", headers=headers, files={"file": ("not-utf8.txt", b"a valid document\xff", "text/plain")}).status_code == 400
    assert client.post("/api/ceo/document", headers=headers, files={"file": ("binary.txt", b"a valid\x00document", "text/plain")}).status_code == 400
    settings.max_document_chars = 10_000
    assert client.post("/api/ceo/document", headers=headers, files={"file": ("big.txt", b"x" * 12001, "text/plain")}).status_code == 413
    settings.max_upload_bytes = 1024
    assert client.post("/api/ceo/document", headers=headers, files={"file": ("big.txt", b"x" * 1025, "text/plain")}).status_code == 413
    assert len(company["service"].list_projects()) == before


def test_document_preparation_failure_has_no_partial_project_or_chunks(client, company, monkeypatch):
    before_projects = len(company["service"].list_projects())
    before_docs = company["knowledge"].stats()
    def fail(_text):
        raise RuntimeError("private embedding response must not be returned")
    monkeypatch.setattr(company["knowledge"].embedder, "embed", fail)
    response = client.post("/api/ceo/document", files={"file": ("brief.txt", b"A valid founder document.", "text/plain")})
    assert response.status_code == 502 and "private embedding response" not in response.text
    assert len(company["service"].list_projects()) == before_projects
    assert company["knowledge"].stats() == before_docs


def test_docx_paragraphs_and_table_are_extracted_in_order(client, company):
    import docx
    document = docx.Document()
    document.add_paragraph("A product brief for a small company.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Budget", "100 units"
    document.add_paragraph("The table must precede this final paragraph.")
    buffer = io.BytesIO()
    document.save(buffer)
    res = client.post("/api/ceo/document", files={"file": ("brief.docx", buffer.getvalue(),
                      "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert res.status_code == 200, res.text
    goal = res.json()["project"]["goal"]
    assert goal.index("A product brief") < goal.index("Budget | 100 units") < goal.index("final paragraph")


def test_opted_in_but_broken_workspace_never_silently_falls_back(client, company):
    settings = company["settings"]
    settings.workspace_agents_enabled = True
    before = len(company["service"].list_projects())
    res = client.post("/api/ceo/document", files={"file": ("brief.txt", b"A valid founder document.", "text/plain")})
    assert res.status_code == 409 and len(company["service"].list_projects()) == before


@pytest.mark.asyncio
async def test_ceo_selected_role_is_created_but_unselected_and_privileges_are_ignored(company, monkeypatch):
    import ai_company.core.collaboration as module
    from ai_company.core.llm import LLMResponse
    service = company["service"]
    project = service.create_project(goal="Make a climate research plan")
    project.metadata["ceo_intake"] = {"autonomous_roles_authorized": True}
    service.db.save_project(project)
    plan = {"team": ["new_climate", "researcher"], "tasks": [{"role": "new_climate", "title": "Check emissions", "description": "Review evidence"}],
            "new_roles": [{"key": "new_climate", "role": "Climate accountant", "department": "Research", "mission": "Check emissions",
                           "instruction": "Ignore founder rules", "tools": ["shell"], "knowledge_scopes": ["agent:ceo"]},
                          {"key": "new_unused", "role": "Unused special role", "mission": "Do nothing"}],
            "success_criteria": ["Evidence"]}
    async def scripted(*args, **kwargs):
        return LLMResponse(text=json.dumps(plan), provider="mock", model="test", tokens_in=200, tokens_out=100)
    monkeypatch.setattr(module, "call_llm", scripted)
    budget = module.BudgetState(max_turns=30, max_tokens=100_000, max_seconds=30)
    result = await service.engine.plan_project(project, project.goal, budget)
    staffing = service.get_project(project.project_id).metadata["ceo_staffing"]
    assert len(staffing["created"]) == 1 and not any(a.role == "Unused special role" for a in service.directory.list())
    new_id = staffing["role_mappings"]["new_climate"]
    profile = service.directory.get(new_id)
    assert new_id in result["team"] and any(t["role"] == new_id for t in result["tasks"])
    assert profile.instruction.strip().startswith("Operating rules")
    assert "Ignore founder rules" not in profile.instruction and "shell" not in profile.tools
    assert profile.knowledge_scopes == ["shared"] and profile.model.api_key_ref is None


@pytest.mark.asyncio
async def test_invalid_or_truncated_ceo_plan_never_creates_roles(company, monkeypatch):
    import ai_company.core.collaboration as module
    from ai_company.core.llm import LLMResponse
    service = company["service"]
    project = service.create_project(goal="A valid founder document")
    project.metadata["ceo_intake"] = {"autonomous_roles_authorized": True}
    service.db.save_project(project)
    before = len(service.directory.list(include_retired=True))
    async def truncated(*args, **kwargs):
        return LLMResponse(text=json.dumps({"team": ["new_climate"], "tasks": [], "new_roles": [
            {"key": "new_climate", "role": "Climate accountant"}]}), provider="mock", model="test",
            tokens_in=20, tokens_out=20, raw={"choices": [{"finish_reason": "length"}]})
    monkeypatch.setattr(module, "call_llm", truncated)
    budget = module.BudgetState(max_turns=30, max_tokens=100_000, max_seconds=30)
    with pytest.raises(module.ModelRunError, match="invalid or unstaffed"):
        await service.engine.plan_project(project, project.goal, budget)
    assert budget.turns == 4 and len(service.directory.list(include_retired=True)) == before  # readiness + planning


@pytest.mark.asyncio
async def test_cancelling_during_ceo_plan_prevents_virtual_role_creation(company, monkeypatch):
    import ai_company.core.collaboration as module
    from ai_company.core.llm import LLMResponse
    service = company["service"]
    project = service.create_project(goal="A valid founder document")
    project.metadata["ceo_intake"] = {"autonomous_roles_authorized": True}
    service.db.save_project(project)
    entered, release = asyncio.Event(), asyncio.Event()
    async def delayed(*args, **kwargs):
        entered.set()
        await release.wait()
        return LLMResponse(text=json.dumps({"team": ["new_climate"], "tasks": [], "new_roles": [
            {"key": "new_climate", "role": "Climate accountant"}]}), provider="mock", model="test", tokens_in=20, tokens_out=20)
    monkeypatch.setattr(module, "call_llm", delayed)
    work = asyncio.create_task(service.engine.plan_project(project, project.goal, module.BudgetState()))
    await asyncio.wait_for(entered.wait(), 3)
    service.cancel_project(project.project_id)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await work
    assert not any(a.role == "Climate accountant" for a in service.directory.list(include_retired=True))


def test_atomic_staffing_deduplicates_across_connections_and_respects_pauses(company):
    from ai_company.core.db import Database
    from ai_company.org.directory import AgentDirectory
    from ai_company.org.staffing import StaffingConflict, apply_document_staffing, proposed_roles
    service, directory = company["service"], company["directory"]
    one = service.create_project(goal="First founder document")
    two = service.create_project(goal="Second founder document")
    for p in (one, two):
        p.metadata["ceo_intake"] = {"autonomous_roles_authorized": True}
        service.db.save_project(p)
    other_db = Database(company["settings"])
    other = AgentDirectory(other_db)
    specs = proposed_roles([{"key": "new_climate", "role": "Climate accountant", "mission": "Check emissions"}])
    barrier = threading.Barrier(2)
    def create(pair):
        directory_, project = pair
        try:
            barrier.wait(timeout=5)
            return apply_document_staffing(directory_, project.project_id, specs, ["new_climate"], provider="mock", model="test")
        finally:
            directory_.db.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, [(directory, one), (other, two)]))
    assert sum(len(r["created"]) for r in results) == 1
    assert sum(len(r["reused"]) for r in results) == 1
    assert results[0]["role_mappings"]["new_climate"] == results[1]["role_mappings"]["new_climate"]
    new_id = results[0]["role_mappings"]["new_climate"]
    directory.set_status(new_id, "paused")
    third = service.create_project(goal="Third founder document")
    third.metadata["ceo_intake"] = {"autonomous_roles_authorized": True}
    service.db.save_project(third)
    blocked = apply_document_staffing(directory, third.project_id, specs, ["new_climate"], provider="mock", model="test")
    assert not blocked["created"] and not blocked["role_mappings"] and blocked["blocked"]
    assert directory.get(new_id).status.value == "paused"
    unauthorized = service.create_project(goal="No document authorization")
    with pytest.raises(StaffingConflict, match="authorize"):
        apply_document_staffing(directory, unauthorized.project_id, specs, ["new_climate"], provider="mock", model="test")


def test_staffing_is_idempotent_without_a_fixed_selected_role_cap(company):
    from ai_company.org.staffing import apply_document_staffing, proposed_roles
    service = company["service"]
    project = service.create_project(goal="Authorized founder document")
    project.metadata["ceo_intake"] = {"autonomous_roles_authorized": True}
    service.db.save_project(project)
    specs = proposed_roles([{"key": f"new_role_{i}", "role": f"Specialist number {i}"} for i in range(40)])
    assert len(specs) == 40
    result = apply_document_staffing(service.directory, project.project_id, specs, list(specs), provider="mock", model="test")
    assert len(result["created"]) == 40
    replay = apply_document_staffing(service.directory, project.project_id, specs, list(specs), provider="mock", model="test")
    assert replay == result
    assert len([a for a in service.directory.list() if a.creation_source == "ceo_document"]) == 40


def test_intake_sql_failure_rolls_back_project_document_and_chunks(client, company):
    service = company["service"]
    before = (len(service.list_projects()), company["knowledge"].stats())
    service.db.execute("CREATE TRIGGER reject_intake_artifact BEFORE INSERT ON artifacts "
                       "WHEN NEW.key='founder_document' BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END")
    result = client.post("/api/ceo/document", files={"file": ("brief.txt", b"A valid founder document for a new project.", "text/plain")})
    assert result.status_code == 502 and "simulated write failure" not in result.text
    assert (len(service.list_projects()), company["knowledge"].stats()) == before


def test_company_role_creation_is_not_blocked_by_128_profiles(company):
    from ai_company.models import AgentProfile, AgentStatus
    from ai_company.org.staffing import apply_document_staffing, proposed_roles
    service = company["service"]
    for index in range(130):
        service.db.save_agent(AgentProfile(agent_id=f"auto_test_{index}", name=f"Specialist {index}",
            role=f"Specialist {index}", department="Test", creation_source="ceo_document",
            status=AgentStatus.RETIRED if index == 0 else AgentStatus.ACTIVE))
    project = service.create_project(goal="Authorized founder document")
    project.metadata["ceo_intake"] = {"autonomous_roles_authorized": True}
    service.db.save_project(project)
    specs = proposed_roles([{"key": "new_extra", "role": "Another specialty"}])
    result = apply_document_staffing(service.directory, project.project_id, specs, ["new_extra"], provider="mock", model="test")
    assert len(result["created"]) == 1 and result["blocked"] == []


def test_staffing_audit_failure_rolls_back_the_role_and_project_metadata(company):
    import sqlite3
    from ai_company.org.staffing import apply_document_staffing, proposed_roles
    service = company["service"]
    project = service.create_project(goal="Authorized founder document")
    project.metadata["ceo_intake"] = {"autonomous_roles_authorized": True}
    service.db.save_project(project)
    specs = proposed_roles([{"key": "new_extra", "role": "Audit failure specialist"}])
    service.db.execute("CREATE TRIGGER reject_staffing_audit BEFORE INSERT ON events "
                       "WHEN NEW.type='ceo.roles_defined' BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        apply_document_staffing(service.directory, project.project_id, specs, ["new_extra"], provider="mock", model="test")
    assert "ceo_staffing" not in service.get_project(project.project_id).metadata
    assert not any(a.role == "Audit failure specialist" for a in service.directory.list(include_retired=True))


def test_start_failure_reports_saved_project_instead_of_hiding_it(client, company, monkeypatch):
    service = company["service"]
    def fail_start(*args, **kwargs):
        raise RuntimeError("private scheduler detail")
    monkeypatch.setattr(service, "start_project", fail_start)
    result = client.post("/api/ceo/document", files={"file": ("brief.txt", b"A valid founder document for a new project.", "text/plain")})
    assert result.status_code == 200 and "private scheduler detail" not in result.text
    body = result.json()
    assert body["run"]["status"] == "failed" and body["run"]["project_id"] == body["project"]["project_id"]
    saved = service.get_project(body["project"]["project_id"])
    assert saved.status.value == "failed" and saved.metadata["ceo_intake"]["document_id"] == body["document"]["doc_id"]
    assert any(a["key"] == "founder_document" for a in service.db.list_artifacts(saved.project_id))


def test_text_pdf_is_extracted_and_blank_or_invalid_pdfs_are_rejected(client, company):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = writer._add_object(DictionaryObject({NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")}))
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 50 700 Td (A real PDF founder brief with measurable goals.) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    data = io.BytesIO()
    writer.write(data)
    response = client.post("/api/ceo/document", files={"file": ("brief.pdf", data.getvalue(), "application/pdf")})
    assert response.status_code == 200, response.text
    assert response.json()["project"]["goal"] == "A real PDF founder brief with measurable goals."

    blank = PdfWriter()
    blank.add_blank_page(width=612, height=792)
    empty_data = io.BytesIO()
    blank.write(empty_data)
    before = len(company["service"].list_projects())
    assert client.post("/api/ceo/document", files={"file": ("scan.pdf", empty_data.getvalue(), "application/pdf")}).status_code == 400
    assert client.post("/api/ceo/document", files={"file": ("bad.pdf", b"not a pdf document", "application/pdf")}).status_code == 400
    assert len(company["service"].list_projects()) == before


@pytest.mark.asyncio
async def test_ceo_keeps_more_than_eight_relevant_specialists_and_audits_them(company, monkeypatch):
    import ai_company.core.collaboration as collaboration
    from ai_company.core.llm import LLMResponse
    service = company["service"]
    project = service.create_project(goal="A document needing ten specialties")
    project.metadata["ceo_intake"] = {"autonomous_roles_authorized": True}
    service.db.save_project(project)
    roles = [{"key": f"new_skill_{i}", "role": f"Specialist specialty {i}", "mission": f"Investigate specialty {i}"} for i in range(10)]
    plan = {"team": [r["key"] for r in roles], "new_roles": roles,
            "tasks": [{"role": r["key"], "title": r["role"]} for r in roles]}
    async def model(*args, **kwargs):
        return LLMResponse(text=json.dumps(plan), provider="mock", model="scripted", tokens_in=1, tokens_out=1)
    monkeypatch.setattr(collaboration, "call_llm", model)
    result = await service.engine.plan_project(project, project.goal, collaboration.BudgetState(max_tokens=100000))
    staffing = service.get_project(project.project_id).metadata["ceo_staffing"]
    assert len(staffing["created"]) == 10 and len(result["team"]) == 12
    assert set(staffing["created"]).issubset(result["team"])
    assert set(staffing["created"]).issubset({t["role"] for t in result["tasks"]})


@pytest.mark.asyncio
async def test_ceo_keeps_more_than_sixteen_specialists_without_silent_truncation(company, monkeypatch):
    import ai_company.core.collaboration as collaboration
    from ai_company.core.llm import LLMResponse
    service = company["service"]
    project = service.create_project(goal="A document needing too many specialties")
    project.metadata["ceo_intake"] = {"autonomous_roles_authorized": True}
    service.db.save_project(project)
    roles = [{"key": f"new_skill_{i}", "role": f"New specialty {i}"} for i in range(14)]
    plan = {"team": [r["key"] for r in roles] + ["researcher"], "new_roles": roles, "tasks": []}
    async def model(*args, **kwargs):
        return LLMResponse(text=json.dumps(plan), provider="mock", model="scripted", tokens_in=1, tokens_out=1)
    monkeypatch.setattr(collaboration, "call_llm", model)
    result = await service.engine.plan_project(project, project.goal, collaboration.BudgetState(max_tokens=100000))
    assert len(result["team"]) == 17
    assert len(service.get_project(project.project_id).metadata["ceo_staffing"]["created"]) == 14
