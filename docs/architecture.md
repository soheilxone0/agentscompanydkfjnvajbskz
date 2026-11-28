# Architecture

## 1. Big picture

```
                       ┌───────────────────────────────────────────┐
   Founder (browser)   │  ai_company/ui  (vanilla JS console)      │
        │              └───────────────────────────────────────────┘
        │ REST + SSE                     ▲
        ▼                                │
   ┌─────────────────────────────────────┴──────────────────────────────┐
   │ ai_company/api/app.py  (FastAPI: dashboard, agents, projects,      │
   │ workspace, knowledge, decisions, approvals, evolution, stream)     │
   └───────────────┬────────────────────────────────────────────────────┘
                   ▼
   ┌────────────────────────────────────────────────────────────────────┐
   │ runtime/company_service.py   orchestration façade                  │
   │  • founder request → project        • approval gate                │
   │  • background runs (asyncio task)   • dashboard/report aggregation  │
   │  • ad-hoc consultations             • backup/restore               │
   └───────────┬───────────────────────────────┬────────────────────────┘
               ▼                               ▼
   ┌───────────────────────────────┐   ┌────────────────────────────────┐
   │ core/collaboration.py         │   │ org/evolution.py               │
   │  the multi-agent engine       │◄──┤  post-project self-improvement │
   │  plan → rounds → critique →   │   └────────────────────────────────┘
   │  answer → vote → QA → close   │
   └───┬──────────┬────────────────┘
       │          │
       ▼          ▼
 ┌──────────┐ ┌──────────────┐   ┌──────────────────────────────────────┐
 │ core/llm │ │ core/knowledge│  │ core/db (sqlite: single file, WAL)   │
 │ provider │ │ RAG + scopes  │  │ agents, projects, tasks, decisions,  │
 │ layer    │ │ citations     │  │ messages, artifacts, events, usage,  │
 └────┬─────┘ └──────────────┘  │ knowledge, evolutions, approvals     │
      │                          └──────────────────────────────────────┘
      ├── mock (offline, deterministic, CI)
      ├── OpenAI-compatible (Ollama / vLLM / LM Studio / OpenAI / Groq…)
      └── Anthropic

 ┌──────────────────────────────────────────────────────────────────────┐
 │ OpenAgents (upstream, Apache-2.0)                                    │
 │  network.yaml + agents/*.yaml + mods/company_bridge                  │
 │  Studio UI · event bus · gRPC/HTTP transports · messaging/project mods│
 └──────────────────────────────────────────────────────────────────────┘
```

## 2. The collaboration engine

A project run is a sequence of **rounds** with hard budgets.

```
plan(CEO)                     → team, tasks, decision topics, success criteria
room created                  → founder request posted as the first message
round 1  kick-off (CEO)       → "the one assumption this dies without"
round 1  positions            → each specialist replies to a named teammate
round N  critique exchange    → QA/finance/architect/legal reviews a specific claim
round N  direct answer        → the criticised agent answers and revises
round N  stance vote          → support/object + rationale per decision
round N  CEO resolution       → decision recorded, dissent preserved
round N  deliverable + gate   → artifact written, QA verdict (approve/request_changes)
finish   CEO synthesis        → founder summary + final report
         evolution            → per-agent reflection, lessons, skills, patch, version bump
```

Design decisions that matter:

- **Direct links, not a hub.** Every agent message stores `reply_to` pointing at the message it
  answers. The engine asserts (in tests) that an agent replies to *another agent*, not only to the CEO.
- **Stances are data.** Decisions carry `{agent: {stance, rationale, confidence}}`; a divergence
  sets `conflict = true` and is shown in the UI. Nothing is smoothed over.
- **The quality gate is adversarial.** QA sees the actual artifact text and must return
  `approve` or `request_changes` with a concrete list; `request_changes` reopens the task and the
  owner gets a revision turn.
- **Budgets are code, not prompts.** `BudgetState.check()` runs *before* every model call:
  `max_turns`, `max_rounds`, `max_seconds`, `max_tokens`. The stop reason is stored on the project.
- **Event-sourced.** All state transitions publish an event (`project.created`, `agent.turn`,
  `collaboration.critique`, `decision.resolved`, `quality.review`, `agent.evolved` …) which is
  persisted, streamed to the UI over SSE and replayable via `/api/events`.

## 3. Data model (sqlite)

| Table | Contents |
|---|---|
| `agents` | profile, persona, instruction, model, skills, lessons, metrics, version |
| `projects` | goal, constraints, team, budget, usage, stop reason, summary, final report |
| `tasks` | title, description, assignee, status, review notes |
| `decisions` | topic, stances, conflict flag, resolution, founder approval flag |
| `messages` | the collaboration transcript (`reply_to`, `intent`, `round`, metadata) |
| `artifacts` | versioned deliverables (+ Markdown copies under `data/artifacts/`) |
| `events` | audit log of everything (`type`, `project_id`, `agent_id`, payload) |
| `usage` | per-call tokens, latency, cost, provider, agent (budget + dashboards) |
| `knowledge_docs` / `knowledge_chunks` | documents and embedded chunks (scopes, ACL) |
| `evolutions` | immutable record of every self-modification (rollback-able) |
| `approvals` | founder gate for publish / spend / delete / legal |

Backup = copy `data/company.db` (the API exposes `POST /api/admin/backup`).

## 4. LLM layer

One interface, three backends (`core/llm.py`):

- `mock` — deterministic, role-aware, offline. Used by CI and by default, so the whole pipeline is
  testable and demoable at zero cost. It reads the rendered prompt (role, quoted teammate claim,
  task tag) and returns schema-compliant JSON — it *cannot* invent evidence, and it intentionally
  produces genuine disagreement so the critique loop is exercised.
- `openai-compatible` — any `/chat/completions` endpoint (Ollama, vLLM, LM Studio, OpenAI,
  OpenRouter, Groq, Together, DeepSeek…). Chosen per agent via `model` in the agent definition.
- `anthropic` — Messages API.

Every call is metered into `usage` (tokens in/out, latency, cost when a price is known), which feeds
the dashboard and the per-project budget.

## 5. Security model

- **Founder gate.** `COMPANY_REQUIRE_FOUNDER_TOKEN=true` makes sensitive mutations
  (agents, projects, approvals, knowledge writes, backups) require `X-Founder-Token`.
- **Agent guard.** `core/security.AgentGuard` refuses publish/spend/delete/legal actions unless a
  founder approval is recorded, at both the service and API layers (prompt injection cannot escalate).
- **Path safety.** Uploads and UI file serving are resolved through `ensure_safe_path`.
- **Secret hygiene.** `redact()` strips API-key patterns from logs and API output.
- **Project isolation.** Knowledge scopes (`shared` + department scopes) and optional per-document
  `allowed_agents` restrict retrieval to what an agent is entitled to see.
- **Soft deletion.** Agents are retired, not deleted, so history stays intact.

## 6. Why sqlite + in-process bus

The company is a single-tenant, self-hosted appliance: one file to back up, no broker to operate,
no external vector database. Everything that could need to scale is behind an interface
(`Database`, `EventBus`, `llm`, embedder), so replacing sqlite with Postgres or the bus with
Redis/NATS is a contained change.
