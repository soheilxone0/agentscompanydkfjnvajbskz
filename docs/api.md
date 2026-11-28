# API reference

Base URL `http://localhost:8088`. JSON in/out. Sensitive mutations accept `X-Founder-Token`.
Interactive docs: `/docs` (OpenAPI).

## Auth

| Method | Path | Notes |
|---|---|---|
| POST | `/api/auth/session` | `{hours}` + founder token → signed, expiring session token |
| GET | `/api/auth/session` | validates a token: `{valid, session}` |

Any founder-gated endpoint accepts either the static token (`COMPANY_FOUNDER_TOKEN`) or a session
token issued here; sessions are HMAC-signed and stateless.

## System

| Method | Path | Notes |
|---|---|---|
| GET | `/api/health` | status, provider, counts |
| GET | `/api/config` | provider, budgets, evolution flag, OpenAgents config |
| GET | `/api/dashboard` | counts, usage, projects, agents, tasks, decisions, approvals, events, intents |
| GET | `/api/company` | org summary (founder, departments, reporting lines) |
| PATCH | `/api/company` | name, mission, default_model, policies |
| GET | `/api/stream` | **SSE** live events (`?project_id=` to filter) |

## Agents

| Method | Path |
|---|---|
| GET | `/api/agents?include_retired=false` |
| POST | `/api/agents` |
| GET | `/api/agents/{id}` (profile + intents + evolution + recent messages + knowledge) |
| PATCH | `/api/agents/{id}` |
| PATCH | `/api/agents/{id}/settings` | swap model/temperature/max tokens/system prompt for one agent |
| POST | `/api/agents/{id}/pause` · `/resume` |
| DELETE | `/api/agents/{id}?hard=false` |
| GET | `/api/agents/{id}/yaml` |
| GET | `/api/agents/{id}/evolution` |
| POST | `/api/agents/{id}/rollback/{evolution_id}` |
| POST | `/api/agents/reset-roster` |

## Projects and workspace

| Method | Path | Notes |
|---|---|---|
| GET | `/api/projects` | list |
| POST | `/api/projects` | `{goal, name?, constraints?, team?, run=true}` → creates + starts |
| GET | `/api/projects/{id}` | full report (tasks, decisions, artifacts, events, usage, conflicts) |
| POST | `/api/projects/{id}/run?background=true` | (re)start a run |
| POST | `/api/projects/{id}/cancel` | cancel a running project |
| GET | `/api/projects/{id}/messages?limit=300` | transcript |
| POST | `/api/projects/{id}/messages` | founder message `{text, mentions?}` |
| POST | `/api/projects/{id}/ask` | `{agent_id, question}` → that agent answers in the room |
| GET | `/api/projects/{id}/report` | report JSON |
| GET | `/api/projects/{id}/artifacts/{artifact_id}` | artifact content |

## Knowledge

| Method | Path |
|---|---|
| GET | `/api/knowledge?scope=` |
| POST | `/api/knowledge/text` `{title, text, scope, tags?, allowed_agents?}` |
| POST | `/api/knowledge/upload` (multipart: `file`, `scope`, `title?`) |
| GET | `/api/knowledge/search?q=&scope=&agent_id=&top_k=` |
| DELETE | `/api/knowledge/{doc_id}` |
| POST | `/api/knowledge/seed` |
| POST | `/api/knowledge/import` | import a WeKnora / RAGFlow / plain JSON export (`{documents:[...]}` or `{knowledge_bases:[...]}`) |

## Decisions, approvals, evolution, events

| Method | Path |
|---|---|
| GET | `/api/decisions?project_id=` |
| GET | `/api/approvals?status=pending` |
| POST | `/api/approvals/{id}/decision` `{approve, note}` |
| GET | `/api/evolution?agent_id=` |
| GET | `/api/events?project_id=&limit=` | includes `agent.handoff` (peer requests) |

## OpenAgents bridge

| Method | Path | Notes |
|---|---|---|
| GET | `/api/openagents/status` | reachability + network info |
| POST | `/api/openagents/sync` | push company state to the network |
| GET | `/api/openagents/bundle` | generated `network.yaml`, agent files, mod files |
| POST | `/api/openagents/events` | receive a mirrored channel message |
| POST | `/api/openagents/report` | receive a finding from an OpenAgents agent |
| POST | `/api/openagents/agent-work` | an agent reports work → recorded + room reply |
| POST | `/api/consult` | ad-hoc question to any agent (no project) |

## Admin

| Method | Path | Notes |
|---|---|---|
| POST | `/api/admin/backup` | copy the sqlite database |

## Examples

```bash
# create and run a project, then read the transcript
curl -s -X POST localhost:8088/api/projects -H 'content-type: application/json' \
  -d '{"goal":"Design a new online business"}' | jq -r '.project.project_id' > /tmp/pid
sleep 20
curl -s localhost:8088/api/projects/$(cat /tmp/pid)/messages | jq -r '.messages[] | "\(.sender_id)\t\(.intent)\t\(.text[0:90])"'

# live feed in a terminal
curl -N localhost:8088/api/stream

# ask finance a direct question inside the project
curl -s -X POST localhost:8088/api/projects/$(cat /tmp/pid)/ask -H 'content-type: application/json' \
  -d '{"agent_id":"financial_analyst","question":"Quote the break-even in units."}' | jq -r '.message.text'
```

## Error format

`4xx`/`5xx` return `{"detail": "…"}`. `403` means the founder token is required or wrong.
