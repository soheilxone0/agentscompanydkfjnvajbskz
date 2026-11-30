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

## Long documents and explicit study

`COMPANY_MAX_DOCUMENT_CHARS` defaults to 20,000,000 extracted characters (minimum 10,000); `COMPANY_MAX_UPLOAD_BYTES` defaults to 20 MiB and is clamped to 1 KiB–50 MiB. PDF chunks retain page numbers and pages without extractable text are reported. The founder console shows per-file outcomes and, for CEO intake, a 1,200-character preview from the persisted extracted-text artifact; compare it against the original. A page counted as having text can still contain damaged, partial or misordered extraction, and the preview covers only the beginning. If a server or network failure hides the upload response, the result is unknown: inspect projects and knowledge before submitting again. If the extracted text exceeds 12,000 characters, CEO intake puts a labelled excerpt of the beginning and end in the planning goal, not the complete indexed text. The report shows whether a planning response is present in the available usage records; those records can be truncated or incomplete. Extraction and indexing are not model study or proof of understanding. Extraction can miss tables, figures and scanned content; no OCR is included.

To send every available chunk to an authorized agent, the founder creates a document study and explicitly advances a bounded number of model calls, repeating until completed. The cursor, source index generation, batch chunk IDs, page references, summaries and model provenance persist, allowing interrupted/paused work to resume. A SQLite generation token changes when source metadata or chunks are modified; it is a version marker, not a cryptographic fingerprint. Any blank PDF pages produce `complete_with_gaps`; the source must be re-indexed and a new study created if its contents change. Per-advance turn, token and time budgets apply. A batch contains at most 6,000 source characters, and a model note over 16,000 characters or a known-truncated response is not credited; the model's configured output-token limit still applies. The founder can stop a running study, but providers may charge failed or interrupted attempts. Mock notes are marked simulated. The coverage counter means chunks sent and accepted for recording, **not** proof that the model understood them, that its notes are accurate, or that unextractable pages were read. See [API](api.md).

Deleting a knowledge document deletes its SQLite index and all associated study notes together. It does **not** erase project artifacts, consultation messages, backups, generic raw uploads under `data/uploads/`, Workspace files, or data already sent to remote services. Review and remove those copies separately according to your retention policy; an in-flight remote call may still finish or be billed.
