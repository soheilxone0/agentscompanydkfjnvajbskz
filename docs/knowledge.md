# Knowledge and RAG

## 1. Structure

- One **scope** per department (`strategy`, `research`, `product`, `design`, `engineering`,
  `copywriting`, `marketing`, `finance`, `qa`, `pm`, `legal`) plus `shared` for the whole company.
- Each agent declares `knowledge_scopes`; retrieval always includes `shared` and only the scopes the
  agent owns.
- Optional per-document allow-list (`allowed_agents`) for restricted material.

## 2. Ingest

Supported: **PDF** (pypdf), **DOCX** (python-docx), **MD/TXT/CSV/JSON/YAML/HTML/RST**, and any file
that decodes as text. Pipeline: extract → normalise → chunk (≈900 chars, 120 overlap, paragraph
aware) → embed → store (documents + chunks + vectors in sqlite).

**UI**: *Knowledge* tab — paste text or upload a file, choose the scope, press *Load shipped seeds*
to ingest `knowledge/seed/`.

**API**:

```bash
curl -X POST localhost:8088/api/knowledge/upload -F file=@handbook.pdf -F scope=shared
curl -X POST localhost:8088/api/knowledge/text -H 'content-type: application/json' \
  -d '{"title":"Pricing rule","text":"Never publish a price without a paid pilot.","scope":"finance"}'
curl -X POST localhost:8088/api/knowledge/seed          # ingest knowledge/seed/**
curl "localhost:8088/api/knowledge/search?q=break-even+units&scope=finance"
curl -X DELETE localhost:8088/api/knowledge/{doc_id}
```

## 3. Importing an external knowledge store (WeKnora and friends)

The brief suggested WeKnora as an optional knowledge layer. Rather than shipping a second service,
the knowledge layer accepts its exports:

- `POST /api/knowledge/import` with either
  `{"documents": [{"title","content","scope","tags","allowed_agents"}]}` or a WeKnora-style
  `{"knowledge_bases": [{"name": "growth", "documents": [...]}]}` (the knowledge-base name becomes
  the scope).
- Every document is chunked, embedded and searchable immediately; `stats` is returned.
- WeKnora itself is written in Go and is not embedded here: if you prefer running it, export its
  documents as JSON and POST them to this endpoint. Nothing else in the system depends on it.

## 4. Retrieval

Hybrid scoring per chunk: `0.6 * cosine(query, chunk) + 0.4 * IDF-weighted lexical overlap`, so a
rare term ("break-even") outranks a common one ("customer") in a short query.
Two embedders:

- `hashing` (default) — deterministic, offline, zero cost. Stable and fast; good for lexical-heavy
  technical corpora. `COMPANY_EMBEDDING_DIM` controls the dimension (default 512).
- `openai` — any `/embeddings` endpoint (`COMPANY_EMBEDDING_PROVIDER=openai`): much better semantic
  recall, requires a key.

Results are returned as **citations**: `doc_id`, `title`, `scope`, `chunk_id`, `score`, `snippet`.
They are attached to the agent message (`metadata.citations`) and stored on the artifact, so every
claim in a deliverable can be traced back to a document.

## 5. How it reaches the model

For each turn the engine builds an `EVIDENCE FROM YOUR KNOWLEDGE BASE` block from the agent's scopes,
with numbered citations, plus an explicit instruction: *if nothing matches, say so instead of
inventing sources.* The evaluator/QA agent is told the same rule, and the quality gate rejects
deliverables whose claims are neither sourced nor labelled as hypotheses.

## 6. Access control

```python
kb.add_document(title="Board numbers", text="…", scope="shared", allowed_agents=["ceo"])
```

`search(..., agent_id="developer")` will not return that document. Without an `agent_id` (e.g. an
admin search), restricted documents are excluded as well.

## 7. Limits (honest)

- The offline `hashing` embedder is lexical-ish; for strong semantic behaviour configure a real
  embedding endpoint.
- No OCR: scanned PDFs without a text layer will be skipped with an error.
- No re-ranking model; `top_k` (default 3–5) is a simple cut.
- Vectors live in sqlite; at tens of thousands of chunks an external vector store would be the next
  step (the `KnowledgeBase` interface is the seam).
