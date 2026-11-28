# Company API

Base URL `http://localhost:8088`; interactive OpenAPI documentation at `/docs`. With default authentication enabled, all `/api/*` company data reads, streams and mutations require `X-Founder-Token`, except public `/api/health`, `/api/config` and `/api/auth/session`. The session POST still requires the founder token and issues an expiring HMAC-signed founder session accepted in the same header. A separately configured restricted token can only POST to legacy untrusted event sinks. This is not a multi-user RBAC API.

## System and organization

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health`, `/api/config`, `/api/dashboard`, `/api/company`, `/api/organization` | Status and organization |
| PATCH | `/api/company` | Company name, mission, default model, policy |
| POST | `/api/company/propose` | Ask CEO model for a draft organization/workflow; does not hire |
| POST | `/api/company/apply-proposal` | Founder explicitly applies selected roles |
| GET/POST | `/api/agents` | List/create profiles |
| GET/PATCH/DELETE | `/api/agents/{id}` | Inspect/update/retire an agent |
| PATCH | `/api/agents/{id}/settings` | Model, credential, creativity, instruction, goals |
| POST | `/api/agents/{id}/pause`, `/resume`, `/rollback/{evolution_id}` | Lifecycle |
| GET | `/api/agents/{id}/yaml`, `/evolution` | Profile export and history |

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
| GET | `/api/usage/agents` | Per-agent tokens and known-cost subtotal |
| GET/POST | `/api/knowledge`, `/api/knowledge/text`, `/upload`, `/search`, `/import`, `/seed` | Ingest and retrieve; see [knowledge](knowledge.md) |
| DELETE | `/api/knowledge/{id}` | Delete a knowledge record |
| GET/POST | `/api/integrations` | Founder-configured, read-only HTTP sources; SSRF-capable |
| POST/DELETE | `/api/integrations/{id}/test`, `/api/integrations/{id}` | Check/remove integration |
| GET | `/api/openagents/workspace/status`, `/api/openagents/status`, `/api/openagents/bundle` | Workspace, legacy SDK network and bundle |
| POST | `/api/projects/{id}/workspace/sync` | Mirror a local project, not a preview-agent run |
| POST | `/api/admin/backup` | WAL-safe SQLite snapshot; not a full system backup |

## Example

```bash
curl -fsS -X POST http://localhost:8088/api/projects \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN" -H 'Content-Type: application/json' \
  -d '{"goal":"Design a small online service","execution_mode":"workspace_agents_preview","run":true}'
# Copy the returned project_id locally; then:
curl -fsS http://localhost:8088/api/projects/PROJECT_ID/messages \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN"
curl -N http://localhost:8088/api/stream -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN"
```

Cancelled projects cannot be restarted, messaged, or have pending approvals decided; create a new project instead. Cancellation does not guarantee that a remote model or other already-started side effect has stopped. See [operations](operations.md#cancellation).

Workspace preview requires the separate patched Workspace and configuration in [openagents-integration.md](openagents-integration.md). New evaluations expose normalized `model_verdict`, effective gate `verdict`, and `gate_reasons` (validation reasons, not a second QA review); older records may lack these fields. In either mode QA is supplied at most 6,000 deliverable characters; if the artifact is longer, the gate requests changes rather than approving an unseen remainder. Revision and summary prompts can use labelled excerpts.

Model messages may include `metadata.output_truncated` (`true`, `false`, or `null` for unknown), based on recognized provider stop reasons. In Workspace mode this also detects the 8,000-character message cap, and `output_truncation_sources` identifies known limits. Local messages expose `raw_response_record_truncated` when their recorded raw response exceeds 16,000 characters; a cut-off QA record cannot pass the gate. A known truncated deliverable or review fails the gate; a known truncated CEO summary prevents completion. Providers may omit or misreport stop reasons.

Workspace projects record `revision_exact_text_changed` when there is a second version: a textual difference does not establish a meaningful revision, and identical versions are explicitly flagged.

Project usage aggregates all **recorded** attempts; `records` is limited to the latest 200 and `records_truncated` marks pagination. `unknown_cost_calls` and `incomplete_calls` are warnings, not zero-cost claims: interruptions and old records can have unknown billable usage, and unrecorded calls cannot be ruled out. See [models](models.md). API errors use `{"detail":"…"}`. A quality gate passing or a `completed` status is not proof that the full real-agent acceptance scenario occurred.
