# Company API

Base URL `http://localhost:8088`; interactive OpenAPI documentation at `/docs`. With default authentication enabled, all `/api/*` company data reads, streams and mutations require `X-Founder-Token`, except public `/api/health`, `/api/config` and `/api/auth/session`. The session POST still requires the founder token and issues an expiring HMAC-signed founder session accepted in the same header. A separately configured restricted token can only POST to legacy untrusted event sinks. This is not a multi-user RBAC API.

## System and organization

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health`, `/api/config`, `/api/dashboard`, `/api/company`, `/api/organization` | Status and organization |
| PATCH | `/api/company` | Company name, mission, default model, policy |
| POST | `/api/ceo/document` | One multipart document; authorizes bounded virtual-role creation and starts a project |
| POST | `/api/company/propose` | Advanced: ask CEO model for a draft organization/workflow; does not create roles |
| POST | `/api/company/apply-proposal` | Founder explicitly applies selected roles |
| GET/POST | `/api/agents` | List/create profiles |
| GET/PATCH/DELETE | `/api/agents/{id}` | Inspect/update/retire an agent |
| PATCH | `/api/agents/{id}/settings` | Model, credential, creativity, instruction, goals |
| POST | `/api/agents/{id}/pause`, `/resume`, `/rollback/{evolution_id}` | Lifecycle |
| GET | `/api/agents/{id}/yaml`, `/evolution` | Profile export and history |
| GET/POST | `/api/agents/{id}/readiness`, `/api/agents/{id}/readiness/retry` | Current model-scored readiness and history / explicit bounded retry |

## Projects

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/projects` | `{goal, name?, constraints?, goals?, team?, execution_mode?, run?}`; mode `local` or `workspace_agents_preview` |
| GET | `/api/projects`, `/api/projects/{id}`, `/api/projects/{id}/report` | List/report, including QA and usage |
| POST | `/api/projects/{id}/run?background=true`, `/cancel` | Start or cancel; cancellation is terminal and pending approvals are cancelled |
| GET/POST | `/api/projects/{id}/messages` | Transcript / authenticated founder message |
| POST | `/api/projects/{id}/ask` | Ask a team member; preview routing is subject to live-run limits |
| GET | `/api/projects/{id}/artifacts/{artifact_id}` | Artifact |
| GET | `/api/decisions`, `/api/approvals`, `/api/evaluations`, `/api/events`, `/api/evolution` | Decision, approval, review and audit records |
| POST | `/api/approvals/{id}/decision` | Founder approves/rejects a request |
| GET | `/api/stream?project_id=` | In-process SSE with header authentication |

## Models, knowledge and integrations

| Method | Path | Purpose |
|---|---|---|
| GET/PUT | `/api/model/shared` | Shared model and encrypted key |
| POST | `/api/model/test` | Real connection check; `simulated` marks mock |
| GET/POST | `/api/model/presets`, `/api/model/discover` | Presets and bounded `/models` lookup for the saved or explicitly previewed shared/agent destination; auth required. A 404 triggers up to two corrected paths on the **same host**; the working one is returned as `corrected_base_url` with a `note` |
| GET | `/api/model/local` | Founder-only detection of model servers on this machine. Probes loopback only (11434, 1234, 8080, 8000, 5000), returns `{servers, found, hint}` with each server's `models`; a closed port is silence, not an error |
| POST | `/api/tools/github/search`, `/api/tools/github/inspect` | Founder-initiated public repository search and selected-agent README assessment; no install or execution |
| GET/PUT | `/api/native-apps`, `/api/native-apps/{app_id}` | List and founder-register a trusted executable with explicit per-agent grants |
| POST | `/api/native-apps/blender/install`, `/api/native-apps/blender/prepare` | Explicitly confirmed pinned Blender install, or agent's bounded scene proposal |
| GET/POST | `/api/native-apps/jobs`, `/api/native-apps/jobs/{id}`, `/api/native-apps/jobs/{id}/run` | Native job history and explicit one-time execution confirmation |
| GET | `/api/native-apps/jobs/{id}/files/{filename}` | Authenticated download of allowlisted finished Blender outputs |
| GET | `/api/media`, `/api/media/probe` | Studio status/config and a real ComfyUI reachability + GPU probe (no generation) |
| GET/POST | `/api/media/jobs`, `/api/media/jobs/propose` | List media jobs; the founder files a brief or asks an agent's model for a prompt/spec (JSON only) |
| GET | `/api/media/jobs/{id}` | One job: status, spec, provider/model, files, error, elapsed seconds |
| POST | `/api/media/jobs/{id}/start` | Founder approval; requires `{"confirmed": true}`. Re-checks readiness, membership and enablement |
| POST | `/api/media/jobs/{id}/cancel` | Stop a running job: interrupt its ComfyUI prompt, then mark it cancelled (permanent) |
| GET | `/api/media/jobs/{id}/file/{filename}` | Authenticated download of the generated image or animated WebP |
| GET | `/api/usage/agents`, `/api/usage/overview` | Recorded per-agent/total chat tokens, known-cost subtotal and partial HTTP-body traffic |
| GET/PUT | `/api/resources`, `/api/resources/limits` | Process-tree resource snapshot and persistent founder-selected policy |
| GET/POST | `/api/knowledge`, `/api/knowledge/text`, `/upload`, `/search`, `/import`, `/seed` | Ingest and retrieve; see [knowledge](knowledge.md) |
| DELETE | `/api/knowledge/{id}` | Delete a knowledge record |
| GET/POST | `/api/integrations` | Founder-configured, read-only HTTP sources; SSRF-capable |
| POST/DELETE | `/api/integrations/{id}/test`, `/api/integrations/{id}` | Check/remove integration |
| GET | `/api/openagents/workspace/status`, `/api/openagents/status`, `/api/openagents/bundle` | Workspace, legacy SDK network and bundle |
| POST | `/api/projects/{id}/workspace/sync` | Mirror a local project, not a preview-agent run |
| POST | `/api/admin/backup` | WAL-safe SQLite snapshot; not a full system backup |

Native installation, registration and execution require founder authentication and `COMPANY_NATIVE_APPS_ENABLED=true`. An agent may propose a small scene only when explicitly granted Blender access and already a member of the chosen project; a separate `{"confirmed":true}` request runs it. Unity registration is not Unity project execution. Native applications are host processes, not a sandbox. The installer and real Blender/Windows/GB10 operation have not been proven here. See [native applications](native-apps.md). Model discovery and GitHub research also require founder authentication and may send data outside the server; they are not part of the project execution budget. Free pricing is provider-reported, not guaranteed.

`POST /api/model/discover` accepts e.g. `{"provider":"tokenrouter-com","api_key":"<key>"}` or an `agent_id` with `provider: "inherit"`; a model name and prior save are not required. With no provider it uses the saved settings. The optional `network_route` previews `auto`, `direct`, `inherit` or a local proxy URL. On discovery failure its local 502 preserves the string `detail` and adds `code` plus nullable `upstream_status`: e.g. `{"detail":"Model list returned HTTP 401","code":"upstream_http","upstream_status":401}`. Other fixed codes include `timeout`, `tls_error`, `dns_error`, `proxy_error`, `connection_error`, `invalid_response`, `response_too_large`, and `simulator`. Timeouts also include `phase` (`connect`, `read`, `write`, `pool`, `overall`, or `unknown`). Discovery has a 90-second overall deadline in addition to its HTTPX per-operation timeouts. Connection/timeout failures include sanitized `diagnostics` from the actual attempt; classification is best-effort, and a status may originate from a proxy. No upstream response body, raw exception, URL, or key is returned. Configuration errors remain 400.

`POST /api/model/connection-check` requires founder authentication and accepts `provider`, `base_url`, `agent_id`, and `network_route` with the same unsaved-preview semantics. It never reads or sends a model credential, does not follow redirects, and reads no response body. For example, `{"provider":"tokenrouter-com","network_route":"direct"}` returns `{"reached":true,"code":"http_response","phase":null,"upstream_status":401,"elapsed_ms":...,"diagnostics":{...}}` if an HTTP service answers 401; a 200 API response with `reached:false` represents a sanitized connection failure. Neither outcome validates a key or model. A proxy may itself have produced the status. An overall 20-second deadline bounds the request, while a subsequent separate DNS probe and cleanup may add time.

`diagnostics` includes `peer` (`destination`, `proxy`, or `unknown`), `tcp`, `proxy`, `tls`, `http`, `http_body`, nullable `http_status` and `proxy_http_status`, a fixed `failure_reason`, elapsed milliseconds, `trace_observed`, and Windows proxy-setting booleans when available. The `tcp` connection operation encompasses DNS and TCP; on a timeout it does not establish which part failed. `dns_probe` is a **separate later** lookup of only the observed first peer, returns its scope/result and IP families, and can differ from the original attempt. It does not disclose resolved addresses or look up the target on behalf of a proxy. Trace events can be missing, and Windows flags neither evaluate PAC nor determine browser/extension behavior. There is no hostname, IP, port, proxy/PAC URL, exception text, request headers, credentials or response body in the report. A reason is an allowlisted OS/TLS observation, not a definitive root-cause finding.

This is a privileged server-side fetch and also requires founder authentication to be enabled. The saved shared and agent model settings accept `network_route`, which applies to both discovery and inference; omitted fields retain existing settings. Local proxies must be HTTP or SOCKS5 on loopback with a port and no credentials. See [models](models.md) for inheritance, TLS, key normalization and limitations.

## One-document example

```bash
curl -fsS -X POST http://localhost:8088/api/ceo/document \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN" -F 'file=@brief.pdf'
# Copy project.project_id from the response; the work is running in the background.
curl -fsS http://localhost:8088/api/projects/PROJECT_ID/report \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN"
curl -N http://localhost:8088/api/stream -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN"
```

The multipart `execution_mode` defaults to `auto`: it selects `workspace_agents_preview` when that mode is enabled, otherwise `local`. A configured but invalid Workspace fails with HTTP 409 instead of silently downgrading. Clients can explicitly send `execution_mode=local` or `workspace_agents_preview`. The response includes `project`, `document`, `run` and the chosen `execution_mode`. If scheduling fails after the atomic intake was stored, the returned `run.status` is `failed` and identifies the saved project; inspect it instead of blindly submitting the document again. Every submission otherwise creates a new project.

The founder submission grants authority to create selected virtual roles without a fixed staffing cap. Configured model output/context size, project budgets and host resources still apply; malformed or known-truncated plans fail rather than silently omitting roles. The CEO must return valid structured output; a malformed or known-truncated plan fails rather than fabricating a team. Exact normalized role titles are reused, but paused/retired matches are blocked. The role creation, its project metadata and a durable staffing event are one SQLite transaction; generated YAML, model calls and Workspace exports are not. `metadata.ceo_staffing` records selected proposals, mappings, blocked roles, provider/model and `simulated`. Generated role descriptions and source text are not a prompt-injection security boundary.

Allowed extensions are TXT, Markdown, PDF, DOCX, CSV, JSON, YAML, RST and HTML; plain text must be UTF-8. The upload byte cap is `COMPANY_MAX_UPLOAD_BYTES` (default 20 MiB, max 50 MiB); `COMPANY_MAX_DOCUMENT_CHARS` defaults to 20 million extracted characters. For text above 12,000 **characters**, the goal remains a labelled beginning/end excerpt. In new document runs the CEO first sends all indexed chunks in bounded calls, then all recorded notes are folded into a bounded, lossy digest for the planner and authorized members; planning stops if coverage or synthesis is incomplete. The report's `founder_document_study`, `metadata.ceo_document_processing`, saved batch notes and digest show what was recorded; this is not proof of understanding, completeness of extraction or correct output. Project turn/token/time budgets can stop the process and calls can be expensive. PDF/DOCX extraction can omit images, scanned content and complex layouts; there is no OCR. The raw file is not retained; extracted text is saved as project-scoped knowledge and a `founder_document` artifact. Models, project participants and, in preview mode, the private Workspace may receive source details. Generated role titles and missions persist in the global roster and may repeat document details in later project prompts; review them. The same database transaction saves the project, extracted knowledge/chunks and artifact after embeddings are prepared. External embedding providers receive the text before that transaction.

Authenticated `POST /api/projects/{id}/resume-document` explicitly continues a **local** document intake stopped before planning/staffing/work, using the already saved source and committed batches. Its optional body `{"use_current_budget":true}` replaces the saved per-run budget with current project defaults; otherwise the original per-run limits apply anew. Previous uncertain calls may have been billed. Failed readiness must first be explicitly retried; planning-started, ambiguous older, cancelled and experimental Workspace runs cannot be resumed through this endpoint. The report's `document_resume` explains eligibility. See [knowledge](knowledge.md#long-founder-documents-and-study).

The report includes per-agent `reflection_attempts` and `evolution` records; `metadata.reflection` lists attempted/updated/skipped participants. `POST /api/agents/{id}/rollback/{evolution_id}` returns 404 for a different agent and 409 for out-of-order, mismatched or legacy records. Rollback restores only the exact prior working-practice list, not external effects. See [self-improvement](self-improvement.md).

Cancelled projects cannot be restarted, messaged, or have pending approvals decided; create a new project instead. The console uses `POST /api/projects/{id}/cancel?active_only=true` to atomically reject a stale stop with 409 when the project has already completed or failed; an already-cancelled project returns success. The legacy default without this parameter still allows cancellation of terminal projects. The project button does not itself cancel a separately managed document study or guarantee that a remote model, founder follow-up or other already-started side effect has stopped. See [operations](operations.md#cancellation).

An explicit `POST /api/agents/{id}/readiness/retry` may include `{"model_timeout_seconds":180, "split_questions":true}`. The optional timeout is 10–300 seconds; split mode explicitly authorizes up to six smaller calls instead of two, using the same questions, validation and scoring thresholds. Both options apply only to that retry; total time, turns and direct-token budget remain server-bounded. Every model request also has a hard 300-second ceiling even when the project's total time or `COMPANY_LLM_TIMEOUT` is set to unlimited. New readiness histories expose sanitized stage, requested output cap and response-usage metadata, not definitive proof of provider receipt or billing; older records may lack it. `POST /api/model/test` returns a safe `error_code` only for four allowlisted Arena HTTP 402 funding codes, or an empty string; it never exposes arbitrary provider error bodies in that field. See [readiness](readiness.md) and [models](models.md#arena-api).

Workspace preview requires the separate patched Workspace and configuration in [openagents-integration.md](openagents-integration.md). New evaluations expose normalized `model_verdict`, effective gate `verdict`, and `gate_reasons` (validation reasons, not a second QA review); older records may lack these fields. In either mode QA is supplied at most 6,000 deliverable characters; if the artifact is longer, the gate requests changes rather than approving an unseen remainder. Revision and summary prompts can use labelled excerpts.

Model messages may include `metadata.output_truncated` (`true`, `false`, or `null` for unknown), based on recognized provider stop reasons. In Workspace mode this also detects the 8,000-character message cap, and `output_truncation_sources` identifies known limits. Local messages expose `raw_response_record_truncated` when their recorded raw response exceeds 16,000 characters; a cut-off QA record cannot pass the gate. A known truncated deliverable or review fails the gate; a known truncated CEO summary prevents completion. Providers may omit or misreport stop reasons.

Workspace projects record `revision_exact_text_changed` when there is a second version: a textual difference does not establish a meaningful revision, and identical versions are explicitly flagged.

Project reports include readiness links and attempts, `management_attempt`, per-agent recorded usage and a limited set of outputs, plus attributed HTTP traffic. A readiness pass is a model judgment, not certification; failures/errors/interruption require explicit retry. Project assessments share the work budget; see [readiness](readiness.md). The CEO may select bounded, evidence-linked catalogue changes for eligible reporting subordinates; see [self-improvement](self-improvement.md).

Project usage aggregates all **recorded** attempts; `records` is limited to the latest 200 and `records_truncated` marks pagination. `unknown_cost_calls` and `incomplete_calls` are warnings, not zero-cost claims: interruptions and old records can have unknown billable usage, and unrecorded calls cannot be ruled out. HTTP figures cover only instrumented bodies, not total network use or a bill. See [models](models.md) and [operations](operations.md#limits-and-monitoring). API errors use `{"detail":"…"}`. A quality gate passing or a `completed` status is not proof that the full real-agent acceptance scenario occurred.

`PUT /api/resources/limits` accepts `cpu_percent` (1–100), either `memory_mib` (at least 128) or `memory_percent` (1–100), `hard_enabled`, `disk_min_free_mib`, `network_24h_mib`, and optional `project_max_rounds`, `project_max_turns`, `project_max_tokens`, `project_max_seconds`. Omitted/null thresholds are cleared; `{}` removes additional thresholds and project defaults. Settings are persisted and application of hard limits is attempted on startup. A 200 response **does not mean a hard limit was applied**: check `hard.cpu.active`, `hard.memory.active` and `hard.message`. `blocked`/`blocked_reasons` describe cooperative admission, not guaranteed OS enforcement. CPU/RAM cover the Ravinqa process tree only; independent services remain outside. See [operations](operations.md#resource-settings-and-scope) for OS delegation, risks and scope.

## Local departmental workflow and document study

- `POST /api/ceo/document` accepts `workflow_mode=departmental` and `execution_mode=local` (the UI defaults to both); departmental mode is not the separate experimental Workspace runtime. `GET /api/projects/{id}/report` includes stages, reviews and project-specific reporting lines; `GET /api/projects/{id}/rooms` lists rooms. `POST /api/projects/{id}/rooms/{room_id}/messages` posts founder messages. Each distinct, valid mentioned member can respond with a separate model call; unknown/non-member mentions are rejected. Local room-message follow-ups have a separate budget bounded by the server turn limit, 120 seconds and 60,000 tokens (or lower server limits); the legacy single-agent `/ask` path has a 20,000-token ceiling. Skipped or unavailable members are recorded in the room. With no mention, the unit manager or CEO is addressed. Workspace messages instead use the active run's shared discussion budget and only work while discussion is open; acceptance does not guarantee remote delivery or a reply.
- `GET /api/agents/{id}/consultation` lists the agent's isolated founder discussion; `POST /api/consult` makes an authenticated bounded consultation. Private document scopes constrain retrieval, not disclosure in shared output.
- `POST /api/document-studies` accepts `{"doc_id":"...","agent_id":"...","project_id":"..."}` (`project_id` optional for non-project scopes). `POST /api/document-studies/{id}/advance` accepts `max_calls`; `POST /api/document-studies/{id}/cancel` stops a running study and the operator must explicitly resume paused/interrupted work. `GET /api/document-studies/{id}` returns cursor, page gaps and persisted batch results; `GET /api/agents/{id}/document-studies` lists summaries. Calls require founder access. Concurrency, per-advance budgets and the SQLite index-generation token are checked (the token is not a cryptographic fingerprint); completed chunks mean model input sent, not proof of understanding or OCR.

Media endpoints return 403 with the relevant variable name when the studio is disabled or the token is missing. `propose` returns 422 if the model's answer is truncated or unusable rather than inventing a prompt, and the reply records `simulated: true` for a mock provider. A prepared job is inert: nothing is sent to ComfyUI until `start` is called, and only one media job may run at a time. Output is an animated WebP for videos, not MP4.

The native install endpoint also requires a CEO-model approval of the pinned Blender manifest plus founder confirmation; this is not an independent security review and is not a general download policy. See [native apps](native-apps.md).
