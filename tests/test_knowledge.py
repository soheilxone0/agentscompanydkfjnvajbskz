"""Knowledge base: ingestion, chunking, scoped retrieval with citations, RAG."""

import pytest

from ai_company.core.knowledge import chunk_text


def test_seed_documents_are_ingested_with_scopes(company):
    kb = company["knowledge"]
    stats = kb.stats()
    assert stats["documents"] >= 10
    assert stats["chunks"] >= stats["documents"]
    assert "shared" in stats["scopes"]


def test_chunking_respects_size_and_overlap():
    text = "\n\n".join(f"Paragraph {i} " + "word " * 60 for i in range(6))
    chunks = chunk_text(text, size=400, overlap=80)
    assert len(chunks) > 1
    assert all(len(c) <= 520 for c in chunks)


def test_scoped_search_returns_citations(company):
    kb = company["knowledge"]
    hits = kb.search("break-even units contribution margin", scopes=["finance"], top_k=3)
    assert hits, "no finance hits"
    assert all(h.scope == "finance" for h in hits)
    assert hits[0].score > 0
    assert hits[0].snippet
    assert hits[0].doc_id


def test_agents_only_see_their_scopes_plus_shared(company):
    kb = company["knowledge"]
    engineering_only = kb.search("gross margin payback", scopes=["engineering"], agent_id="developer", top_k=5)
    assert all(h.scope in {"engineering", "shared"} for h in engineering_only)


def test_restricted_document_access(company):
    kb = company["knowledge"]
    doc = kb.add_document(
        title="Board-only numbers", text="Board confidential: runway is 14 months and ARR is 1.2M.",
        scope="shared", allowed_agents=["ceo"],
    )
    as_ceo = kb.search("runway ARR board confidential", agent_id="ceo", top_k=5)
    as_dev = kb.search("runway ARR board confidential", agent_id="developer", top_k=5)
    assert any(h.doc_id == doc.doc_id for h in as_ceo)
    assert not any(h.doc_id == doc.doc_id for h in as_dev)


def test_upload_and_delete_document(company, tmp_path):
    kb = company["knowledge"]
    path = tmp_path / "pricing_notes.md"
    path.write_text("# Pricing\nA fixed pilot fee of 9k validates willingness to pay.", encoding="utf-8")
    doc = kb.add_file(path, scope="finance")
    assert doc.chunks >= 1
    assert kb.search("pilot fee willingness to pay", scopes=["finance"])
    kb.delete(doc.doc_id)
    assert not any(d.doc_id == doc.doc_id for d in kb.list_docs())


@pytest.mark.asyncio
async def test_rag_context_is_injected_into_agent_prompt(company):
    engine = company["engine"]
    service = company["service"]
    company["knowledge"].add_document(
        title="Founder pricing rule",
        text="Pricing rule: never publish a price without a paid pilot proving willingness to pay.",
        scope="shared",
    )
    project = service.create_project(goal="Set our pricing", name="Pricing")
    updated = await service.run_project_async(project, "Set our pricing for the analytics product")
    messages = engine.room_transcript(updated.room_id)
    assert any(m.metadata.get("citations") for m in messages if m.sender_kind == "agent")
