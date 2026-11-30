# Knowledge, scopes and retrieval

The built-in open-source knowledge layer stores documents, chunks and vectors in company SQLite. Twelve seed documents cover `shared` and departmental scopes. It is not a deployed WeKnora instance.

## Ingest and search

The founder console accepts pasted text or uploads (PDF with a text layer, DOCX, Markdown, text, CSV, JSON, YAML, HTML, RST). The upload limit defaults to 20 MiB and is configurable within 1 KiB–50 MiB. PDF page/extracted-text limits and DOCX expanded-size/entry limits reduce resource risk; they do not make arbitrary files safe. OCR is not provided. Text is chunked and indexed; filenames and data can be sensitive.

```bash
curl -fsS -X POST http://localhost:8088/api/knowledge/upload \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN" -F file=@handbook.pdf -F scope=shared
curl -fsS -X POST http://localhost:8088/api/knowledge/text \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN" -H 'Content-Type: application/json' \
  -d '{"title":"Pricing hypothesis","text":"Validate willingness to pay before launch.","scope":"finance"}'
curl -fsS -G http://localhost:8088/api/knowledge/search \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN" \
  --data-urlencode 'q=pricing hypothesis' --data-urlencode 'agent_id=financial_analyst'
```

Each agent can retrieve `shared`, its permitted departmental scopes and `agent:<id>`; `project:<id>` is added only if that agent belongs to the persisted project. A document may also have an `allowed_agents` list. Agent-facing retrieval intersects requested scopes with the agent's actual privileges; setting another agent's private scope in a profile is not enough. Founder-admin searches without `agent_id` are administrative searches, not an agent ACL test. Project team membership and scopes must be maintained by the trusted founder.

## External sources

`POST /api/knowledge/import` accepts a simple documented JSON shape, such as `{"documents":[{"title":"...","content":"...","scope":"research","allowed_agents":["researcher"]}]}` or `{"knowledge_bases":[{"name":"research","documents":[...]}]}`. This is a generic import adapter **not validated against a live WeKnora deployment or a verified WeKnora export**; transform and test exports yourself. No live WeKnora integration, synchronization, authentication or separate knowledge service is claimed.

The founder may additionally register read-only HTTP sources and explicitly authorize agents to read them. These perform server-side GETs and are SSRF-capable privileged configuration; see [operations](operations.md) before use.

## Retrieval and limits

The default hashing embedder is local and lexical-oriented. The hybrid scorer combines vector cosine with weighted lexical overlap; an optional OpenAI-compatible embedding endpoint can be configured separately ([models](models.md)). Search results include document and chunk IDs, title, scope, score and snippets; some agent messages and artifacts record these as citations. A citation shows what was retrieved, **not** proof that a claim is supported or factually true. Automated QA's evidence checks and model instructions cannot guarantee source correctness.

Knowledge documents and HTTP responses are untrusted model inputs: malicious text may contain prompt injection, and agents can repeat private excerpts in a shared thread. Per-agent retrieval restrictions are not end-to-end output confidentiality. Local models, Workspace, remote model and embedding services all need appropriate trust and data handling. There is no OCR, semantic reranker, external vector DB, automatic re-embedding on model changes, or verified compatibility with an external knowledge product.

## Long founder documents and study

`COMPANY_MAX_DOCUMENT_CHARS` defaults to 20,000,000 extracted characters (minimum 10,000); `COMPANY_MAX_UPLOAD_BYTES` defaults to 20 MiB and is clamped to 1 KiB–50 MiB. These are resource limits, not a promise of unlimited processing. PDF chunks retain page numbers and pages without extractable text are reported. The founder report can show and download the **entire extracted text**; compare it with the original. Extraction can omit or misorder content, images, tables and scanned pages; there is no OCR. If an upload response is lost, inspect existing projects and knowledge before uploading again.

For a new CEO document project, after readiness passes and **before planning**, the CEO's model receives every indexed text chunk in sequential bounded batches. Each successful batch persists its ordered chunk IDs, page references, note, provider and model. Planning stops if the study is partial or a response is empty, known-truncated, overlong or erroneous. All notes are then joined or combined in a bounded, persisted synthesis tree, and its final digest is sent to the CEO planner and authorized project members. Each synthesis receives every input note in its group; the digest is **lossy model output**, can omit important details and is not proof of comprehension, factual accuracy or full extraction. Consult the saved per-batch notes and original document. The goal itself still contains only the labelled beginning/end excerpt when extracted text exceeds **12,000 characters**, but this is no longer the only basis of planning for a new document run. Existing projects are not silently reprocessed by an update. `model_read_all_pages` remains false because coverage cannot prove page comprehension.

The map phase uses at most 6,000 source characters per model call (plus labels/instructions); model notes above 16,000 characters are not credited. Synthesis calls use at most 18,000 input characters and require a nonempty, nontruncated response of at most 6,000 characters; the final planning digest is at most 8,000 characters. These are per-call/context windows, not document-size limits; a provider can have stricter limits. All these calls share the project's turn, token and time budgets. A large document can require many calls, multiple explicitly continued runs, time and significant charges; no enforced dollar cap or unlimited service capacity is implied. The report shows actual saved coverage and synthesis phase, page gaps and incomplete work. Mock notes are explicitly simulated.

A failed or interrupted **local** document project may be explicitly continued from its report only if it stopped before a planning call, staffing or other agent work. For a readiness error, inspect and explicitly retry the CEO's readiness first. The continuation starts a fresh bounded run, optionally using current project defaults, and reuses committed batches and matching synthesis steps. A previous in-flight request may already have been billed and can be repeated only after explicit continuation. A cancelled project, a project with an uncertain/started plan, or experimental Workspace run is not resumed this way. Old projects with no phase history are eligible only for a known readiness/start failure, not merely because a usage row is missing. Completed or failed projects are never silently replayed.

Independent studies are still available for an authorized agent: the founder creates one and explicitly advances a bounded number of calls. Each run has its own budget and its own stop control; it is not started concurrently with a running project. A SQLite generation token changes when source metadata or chunks are modified; it is a version marker, not a cryptographic fingerprint. `complete_with_gaps` means extractable chunks were sent but blank/image-only pages remain. Index changes invalidate the earlier coverage. The counter means saved model calls, **not** that the model understood them or that unextractable content was read. See [API](api.md).

Deleting a knowledge document deletes its SQLite index and associated study notes and synthesis steps. It does **not** erase project artifacts, project metadata/digests, consultation messages, backups, generic raw uploads under `data/uploads/`, Workspace files, or data already sent to remote services. Review and remove those copies separately according to your retention policy; an in-flight remote call may still finish or be billed.
