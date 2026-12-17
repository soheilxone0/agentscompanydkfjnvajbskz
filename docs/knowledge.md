# Knowledge, scopes and retrieval

The built-in open-source knowledge layer stores documents, chunks and vectors in company SQLite. Twelve seed documents cover `shared` and departmental scopes. It is not a deployed WeKnora instance.

## Ingest and search

There is no extension allowlist and no "this kind is supported, that kind is not" filter. Every upload is inspected for its real type and sent to a single extractor, `ai_company/core/document_extract.py`, which either returns readable text or says precisely why it could not. The founder console accepts pasted text and any file whose bytes it can read as text or parse as a known container.

| What you upload | How it is read |
| --- | --- |
| PDF | `pypdfium2` per page; pages with no text layer are rendered and OCR'd |
| DOCX | WordprocessingML body text, tables, headers/footers |
| XLSX / XLSM | `openpyxl` read-only, every sheet and its name. Formula results are used when the file stores them; a file written by a script has none, so the formula text is kept and counted in the warnings instead of leaving a silent blank |
| PPTX | `python-pptx`, every slide, shape and table text |
| Images (PNG, JPEG, WebP, GIF, BMP, TIFF) | OCR when a provider is configured; otherwise metadata and a clear warning |
| Audio / video | Container metadata via `mutagen` (duration, bitrate, sample rate, tags). **Audio is transcribed** when a speech-to-text backend is configured; for video, only the audio track is transcribed (extracted with `ffmpeg` when installed) and frames are never described |
| ZIP and other archives | Every member is parsed with this same extractor, so an archived `.docx`, `.xlsx`, `.pdf` or a nested ZIP is read, not merely listed |
| EML | Headers, the plain body, **and the contents of every attachment** (each attachment goes through the same extractor) |
| IPYNB | Code and markdown cells |
| CSV / TSV / JSON / YAML / XML / HTML / MD / TXT / RST | Decoded as text (UTF-8 strict, UTF-16 only with a BOM) |
| Legacy `.doc` / `.xls` / `.ppt` | Rejected with an explicit "re-save as the OOXML format" message rather than silent garbage |

Binary detection is not a guess by filename: replacement characters above about 10% or C0 control characters above 2% mark a file as binary, so a random `.bin` renamed to `.txt` is refused instead of being indexed as noise.

The upload limit defaults to 20 MiB and is configurable within 1 KiB–50 MiB. PDF page/extracted-text limits and DOCX/ZIP expanded-size limits reduce resource risk; they do not make arbitrary files safe. Extracted text over `COMPANY_MAX_DOCUMENT_CHARS` is truncated and the response says so with HTTP 413 instead of quietly storing a partial document. Text is chunked and indexed; filenames and data can be sensitive.

### OCR

OCR is off by default because it needs an engine on the host. `COMPANY_OCR_PROVIDER` accepts `auto` (use Tesseract if the binary is found, otherwise the configured model), `tesseract` (set `COMPANY_OCR_TESSERACT_PATH` if it is not on `PATH`), `local` / `openai-compatible` (a vision model at `COMPANY_OCR_BASE_URL`), or `off`. `COMPANY_OCR_LANGUAGES` defaults to `eng`; use `fas+eng` for Persian mixed with Latin text. Scanned PDF pages and image uploads are OCR'd page by page, and `metadata.ocr_pages` in the upload response lists exactly which pages were read that way. OCR output is inherently lossy: review it, and remember a page counted as OCR'd is not proof the reading was correct.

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

### Speech-to-text

Recordings are unreadable to an index until they become text. `COMPANY_TRANSCRIBE_PROVIDER` accepts `auto` (a local `whisper` binary if found, else a configured endpoint), `local` / `whisper`, `openai-compatible`, or `off`. Point `COMPANY_TRANSCRIBE_BASE_URL` at anything that speaks `POST /audio/transcriptions` in the OpenAI shape — whisper.cpp server, faster-whisper-server, Ollama, Groq — and set `COMPANY_TRANSCRIBE_MODEL`. A local `whisper` CLI is used through `COMPANY_WHISPER_PATH` when it is not on `PATH`. Nothing is installed or downloaded automatically.

Only the soundtrack is sent for video: whole videos would be far too large, and describing frames is a different model that this program does not run. When no backend is configured, audio and video are catalogued by metadata and the upload report says plainly that they were **not** transcribed, so a recording is never silently treated as empty. `/api/config` reports the probed backend, and the knowledge panel shows it.

## Retrieval and limits

The default hashing embedder is local and lexical-oriented. The hybrid scorer combines vector cosine with weighted lexical overlap; an optional OpenAI-compatible embedding endpoint can be configured separately ([models](models.md)). Search results include document and chunk IDs, title, scope, score and snippets; some agent messages and artifacts record these as citations. A citation shows what was retrieved, **not** proof that a claim is supported or factually true. Automated QA's evidence checks and model instructions cannot guarantee source correctness.

Knowledge documents and HTTP responses are untrusted model inputs: malicious text may contain prompt injection, and agents can repeat private excerpts in a shared thread. Per-agent retrieval restrictions are not end-to-end output confidentiality. Local models, Workspace, remote model and embedding services all need appropriate trust and data handling. There is no semantic reranker, external vector DB, automatic re-embedding on model changes, or verified compatibility with an external knowledge product.

## Long founder documents and study

`COMPANY_MAX_DOCUMENT_CHARS` defaults to 20,000,000 extracted characters (minimum 10,000); `COMPANY_MAX_UPLOAD_BYTES` defaults to 20 MiB and is clamped to 1 KiB–50 MiB. These are resource limits, not a promise of unlimited processing. PDF chunks retain page numbers, and pages without extractable text are reported (and OCR'd when an engine is configured) so a blank page is visible rather than silently missing. The founder report can show and download the **entire extracted text**; compare it with the original. Extraction can omit or misorder content, image-internal text, complex tables and handwriting; OCR reduces but does not remove that risk. If an upload response is lost, inspect existing projects and knowledge before uploading again.

For a new CEO document project, after readiness passes and **before planning**, the CEO's model receives every indexed text chunk in sequential bounded batches. Each successful batch persists its ordered chunk IDs, page references, note, provider and model. Planning stops if the study is partial or a response is empty, known-truncated, overlong or erroneous. All notes are then joined or combined in a bounded, persisted synthesis tree, and its final digest is sent to the CEO planner and authorized project members. Each synthesis receives every input note in its group; the digest is **lossy model output**, can omit important details and is not proof of comprehension, factual accuracy or full extraction. Consult the saved per-batch notes and original document. The goal itself still contains only the labelled beginning/end excerpt when extracted text exceeds **12,000 characters**, but this is no longer the only basis of planning for a new document run. Existing projects are not silently reprocessed by an update. `model_read_all_pages` remains false because coverage cannot prove page comprehension.

The map phase uses at most 6,000 source characters per model call (plus labels/instructions); model notes above 16,000 characters are not credited. Synthesis calls use at most 18,000 input characters and require a nonempty, nontruncated response of at most 6,000 characters; the final planning digest is at most 8,000 characters. These are per-call/context windows, not document-size limits; a provider can have stricter limits. All these calls share the project's turn, token and time budgets. A large document can require many calls, multiple explicitly continued runs, time and significant charges; no enforced dollar cap or unlimited service capacity is implied. The report shows actual saved coverage and synthesis phase, page gaps and incomplete work. Mock notes are explicitly simulated.

A failed or interrupted **local** document project may be explicitly continued from its report only if it stopped before a planning call, staffing or other agent work. For a readiness error, inspect and explicitly retry the CEO's readiness first. The continuation starts a fresh bounded run, optionally using current project defaults, and reuses committed batches and matching synthesis steps. A previous in-flight request may already have been billed and can be repeated only after explicit continuation. A cancelled project, a project with an uncertain/started plan, or experimental Workspace run is not resumed this way. Old projects with no phase history are eligible only for a known readiness/start failure, not merely because a usage row is missing. Completed or failed projects are never silently replayed.

Independent studies are still available for an authorized agent: the founder creates one and explicitly advances a bounded number of calls. Each run has its own budget and its own stop control; it is not started concurrently with a running project. A SQLite generation token changes when source metadata or chunks are modified; it is a version marker, not a cryptographic fingerprint. `complete_with_gaps` means extractable chunks were sent but blank/image-only pages remain. Index changes invalidate the earlier coverage. The counter means saved model calls, **not** that the model understood them or that unextractable content was read. See [API](api.md).

Deleting a knowledge document deletes its SQLite index and associated study notes and synthesis steps. It does **not** erase project artifacts, project metadata/digests, consultation messages, backups, generic raw uploads under `data/uploads/`, Workspace files, or data already sent to remote services. Review and remove those copies separately according to your retention policy; an in-flight remote call may still finish or be billed.
