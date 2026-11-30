"""Large, page-cited PDF indexing and atomic knowledge replacement."""
from __future__ import annotations

import io

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def pdf_with_pages(count: int, blank_page: int = 0, filler_words: int = 0) -> bytes:
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")}))
    for index in range(1, count + 1):
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        if index != blank_page:
            stream = DecodedStreamObject()
            text = (f"Page {index}: school planning evidence uniquepage{index} and a separate verified requirement."
                    + " extra" * filler_words)
            stream.set_data(f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode("ascii"))
            page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def test_six_hundred_page_ceo_pdf_is_indexed_with_page_citations(client, company, monkeypatch):
    from ai_company.runtime.company_service import RunHandle
    service = company["service"]
    # Test intake/indexing without claiming that a model has read all pages.
    monkeypatch.setattr(service, "start_project", lambda project_id: RunHandle(project_id=project_id, status="running"))
    response = client.post("/api/ceo/document", data={"execution_mode": "local", "workflow_mode": "departmental"},
        files={"file": ("school.pdf", pdf_with_pages(600, filler_words=600), "application/pdf")})
    assert response.status_code == 200, response.text
    data = response.json()
    document, project = data["document"], data["project"]
    assert document["pages"] == 600 and document["pages_without_text"] == []
    assert document["chunks"] >= 600 and document["size"] > 2_000_000
    assert project["metadata"]["ceo_intake"]["initial_context_excerpt"] is True
    assert project["metadata"]["ceo_intake"]["model_read_all_pages"] is False
    assert "middle omitted" in project["goal"]
    full = service.db.find_artifact(project["project_id"], "founder_document")["content"]
    assert "uniquepage1" in full and "uniquepage300" in full and "uniquepage600" in full
    for page in (1, 300, 600):
        hits = service.knowledge.search(f"uniquepage{page}", agent_id="ceo", project_id=project["project_id"], top_k=3)
        assert hits and hits[0].doc_id == document["doc_id"] and hits[0].page == page
        assert f"uniquepage{page}" in hits[0].snippet
    # Reopen using the stored database without accessing/re-parsing the upload.
    from ai_company.core.knowledge import KnowledgeBase
    reopened = KnowledgeBase(db=service.db, settings=company["settings"])
    assert reopened.search("uniquepage600", agent_id="ceo", project_id=project["project_id"])[0].page == 600


def test_partial_image_or_blank_pdf_page_is_reported_not_silently_claimed(client):
    response = client.post("/api/knowledge/upload", data={"scope": "agent:researcher"},
        files={"file": ("notes.pdf", pdf_with_pages(3, blank_page=2), "application/pdf")})
    assert response.status_code == 200, response.text
    document = response.json()["document"]
    assert document["pages"] == 3 and document["pages_without_text"] == [2]
    search = client.get("/api/knowledge/search", params={"agent_id": "researcher", "q": "uniquepage3"}).json()
    assert search["hits"][0]["page"] == 3
    assert document["doc_id"] not in {x["doc_id"] for x in client.get("/api/knowledge/search", params={
        "agent_id": "copywriter", "q": "uniquepage3", "top_k": 50}).json()["hits"]}
    detail = client.get("/api/agents/researcher").json()
    assert document["doc_id"] in {d["doc_id"] for d in detail["knowledge"]}


def test_partial_pdf_remains_inspectable_when_ceo_readiness_fails(client, company, monkeypatch):
    import time
    import ai_company.org.readiness as readiness
    from ai_company.core.llm import LLMResponse
    calls = []
    async def fail_model(_llm, _messages, *, kind, **_kwargs):
        calls.append(kind)
        return LLMResponse(text="", provider="mock", model="local-test", error="ReadTimeout: private network detail")
    monkeypatch.setattr(readiness, "call_llm", fail_model)
    response = client.post("/api/ceo/document", data={"execution_mode": "local", "workflow_mode": "departmental"},
                           files={"file": ("partial.pdf", pdf_with_pages(3, blank_page=2), "application/pdf")})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["document"]["pages"] == 3 and payload["document"]["pages_without_text"] == [2]
    assert payload["document"]["chunks"] == 2
    project_id = payload["project"]["project_id"]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        report = client.get(f"/api/projects/{project_id}/report").json()
        if report["project"]["status"] == "failed":
            break
        time.sleep(0.05)
    assert report["project"]["status"] == "failed"
    assert report["project"]["metadata"]["ceo_intake"]["pages_without_text"] == [2]
    assert report["project"]["metadata"]["ceo_intake"]["model_read_all_pages"] is False
    artifact = next(a for a in report["artifacts"] if a["key"] == "founder_document")
    assert "uniquepage1" in artifact["content"] and "uniquepage3" in artifact["content"]
    attempt = report["readiness_attempts"][0]
    assert attempt["stage"] == "answer_model" and attempt["status"] == "error"
    assert "ReadTimeout" in attempt["reason"] and "private network detail" not in attempt["reason"]
    assert calls == ["readiness_answer"]  # no planning or document interpretation
    assert not report["readiness"]


def test_embedding_failure_does_not_replace_existing_document(company, monkeypatch):
    kb = company["knowledge"]
    text = "word " * 400
    doc = kb.add_document(title="Atomic", text=text, scope="shared")
    before = [r for r in kb.db.list_chunks(["shared"]) if r["doc_id"] == doc.doc_id]
    embed = kb.embedder.embed
    calls = 0
    def fail_on_second(text):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("private embedding failure")
        return embed(text)
    monkeypatch.setattr(kb.embedder, "embed", fail_on_second)
    with pytest.raises(RuntimeError):
        kb.add_document(title="Atomic", text=text, scope="shared")
    after = [r for r in kb.db.list_chunks(["shared"]) if r["doc_id"] == doc.doc_id]
    assert before == after and len(after) == doc.chunks
