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


def test_project_knowledge_is_limited_to_members_of_the_current_project(company):
    kb, service, directory = company['knowledge'], company['service'], company['directory']
    first = service.create_project(goal='Project A', team=['developer'])
    second = service.create_project(goal='Project B', team=['developer'])
    first_doc = kb.add_document(title='A private', text='projectsecretalpha customer pricing',
                                scope=f'project:{first.project_id}')
    second_doc = kb.add_document(title='B private', text='projectsecretbeta customer pricing',
                                 scope=f'project:{second.project_id}')
    dev = directory.get('developer')
    # A globally assigned scope cannot smuggle B into A or unrelated consultations.
    dev.knowledge_scopes.append(f'project:{second.project_id}')
    dev.knowledge_scopes.append('agent:researcher')
    directory.save(dev)
    own = kb.search('projectsecretalpha customer pricing', agent_id='developer',
                    scopes=dev.knowledge_scopes, project_id=first.project_id, top_k=50)
    assert first_doc.doc_id in {hit.doc_id for hit in own}
    assert second_doc.doc_id not in {hit.doc_id for hit in own}
    assert not any(h.scope.startswith('project:') for h in kb.search(
        'customer pricing', agent_id='developer', scopes=dev.knowledge_scopes, top_k=50))
    assert not any(h.doc_id == first_doc.doc_id for h in kb.search(
        'projectsecretalpha customer pricing', agent_id='researcher', project_id=first.project_id, top_k=50))
    assert not kb.search('projectsecretalpha', agent_id='not-a-real-agent', project_id=first.project_id)


@pytest.mark.asyncio
async def test_consultations_do_not_share_other_agents_history(company):
    service = company['service']
    first = await service.consult('researcher', 'Private research question: cobalt-863')
    second = await service.consult('developer', 'Separate developer question')
    assert first.room_id != second.room_id
    assert not any('cobalt-863' in m.text for m in service.engine.room_transcript(second.room_id))
    assert service.db.get_room(first.room_id)['members'] == ['researcher']
    assert service.db.get_room(second.room_id)['members'] == ['developer']


def test_embedding_endpoint_does_not_inherit_unrelated_model_key(company):
    from ai_company.core.knowledge import build_embedder, KnowledgeError, OpenAIEmbedder
    s = company['settings']
    s.embedding_provider = 'openai-compatible'
    s.llm_provider = 'anthropic'
    s.llm_base_url = 'https://anthropic.example/v1'
    s.llm_api_key = 'anthropic-secret'
    with pytest.raises(KnowledgeError, match='EMBEDDING_BASE_URL'):
        build_embedder(s)
    s.embedding_base_url = 'https://embeddings.example/v1'
    embedder = build_embedder(s)
    assert isinstance(embedder, OpenAIEmbedder) and embedder.api_key == ''
    s.embedding_api_key = 'embedding-secret'
    assert build_embedder(s).api_key == 'embedding-secret'
    s.embedding_api_key = ''
    s.llm_provider = 'openai-compatible'
    s.llm_base_url = 'https://embeddings.example/v1'
    assert build_embedder(s).api_key == 'anthropic-secret'  # explicitly configured for this same model endpoint
    s.embedding_base_url = 'https://different.example/v1'
    assert build_embedder(s).api_key == ''


@pytest.mark.parametrize('extension', ['pdf', 'docx'])
def test_parser_failure_does_not_disclose_exception_details(company, monkeypatch, extension):
    import io
    import zipfile
    from pathlib import Path
    from ai_company.core.knowledge import KnowledgeError, _extract_text

    def broken(*args, **kwargs):
        raise ValueError('private parser content and path')

    if extension == 'pdf':
        import pypdf
        monkeypatch.setattr(pypdf, 'PdfReader', broken)
        raw = b'not a valid PDF'
    else:
        import docx
        monkeypatch.setattr(docx, 'Document', broken)
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as archive:
            archive.writestr('document.xml', 'test')
        raw = output.getvalue()
    with pytest.raises(KnowledgeError) as exc:
        _extract_text(Path('confidential.' + extension), raw)
    assert str(exc.value) == f'Could not parse {extension.upper()}'
    assert 'private parser content and path' not in str(exc.value)
    assert exc.value.__suppress_context__
