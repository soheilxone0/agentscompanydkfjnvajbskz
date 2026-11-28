# AI Company OS

> An autonomous AI company: one **AI CEO**, twelve **specialist employees** who talk to each other,
> disagree, critique each other's work, revise it, run their own quality gate — and **upgrade
> themselves** after every project. Built on top of **[OpenAgents](https://github.com/openagents-org/openagents)**.

<!-- badges: keep them factual -->
![license](https://img.shields.io/badge/license-Apache%202.0-green)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![tests](https://img.shields.io/badge/tests-44%20passed-brightgreen)
![services](https://img.shields.io/badge/external%20services-none-brightgreen)

---

## What this is (and what it is not)

**This is** a working, self-hosted company operating system:

- you give the CEO one sentence (“design a new online business”),
- the CEO plans the project, staffs 5–8 specialists, opens a shared room and chairs the debate,
- the specialists **argue with each other** (direct replies, objections, warnings),
- the analyst / QA / legal agents **critique** the work produced by others,
- the criticised agent **answers and revises its position**,
- QA holds a **quality gate** on the actual deliverable,
- the CEO records the decisions, the remaining dissent and a founder-ready plan,
- every agent **evolves itself** (lessons, skills, prompt refinements, version bump) from the evidence of the run.

**This is not** a demo with canned messages, and it is not a from-scratch reimplementation of
OpenAgents. OpenAgents is the collaboration runtime; this repository adds the *company* on top
(organisation, room orchestration, budgets, knowledge, evolution, approvals, UI) as a modular layer.

---

## Quick start (2 commands, no API key)

```bash
pip install -r requirements.txt
python -m ai_company.server         # http://localhost:8088
```

Open <http://localhost:8088>. The founding roster (13 agents) and 12 knowledge documents are
seeded automatically. Click **+ New request**, type e.g. *“Design a new online business”*, and watch
the room fill with real agent-to-agent discussion.

The default model provider is `mock`: a deterministic offline engine that exercises the **entire**
orchestration pipeline (planning, rounds, critique, revision, votes, QA gate, evolution) with
zero cost and zero network calls. Point it at a real model whenever you want:

```bash
# any OpenAI-compatible endpoint: OpenAI, Ollama, vLLM, LM Studio, OpenRouter, Groq, Together…
export COMPANY_LLM_PROVIDER=openai-compatible
export COMPANY_LLM_BASE_URL=http://localhost:11434/v1     # Ollama
export COMPANY_LLM_MODEL=llama3.1:8b
export COMPANY_LLM_API_KEY=ollama                          # ignored by local servers
python -m ai_company.server
```

Layout of the repository:

| Path | Contents |
|---|---|
| `ai_company/core/` | config, sqlite persistence, event bus, LLM layer, knowledge/RAG, security, collaboration engine |
| `ai_company/org/` | roster (the 13 seed definitions), directory (CRUD), evolution (self-improvement) |
| `ai_company/runtime/` | company service (orchestration façade) + OpenAgents bridge |
| `ai_company/api/` | FastAPI app (REST + SSE live feed) |
| `ai_company/ui/` | founder console (vanilla JS, no build step) |
| `agents/` | the living YAML definition of every agent (rewritten as they evolve) |
| `knowledge/seed/` | per-scope knowledge of the company (RAG corpus) |
| `integrations/openagents/network/mods/company_bridge/` | OpenAgents network mod + agent adapter |
| `scripts/demo_company.py` | runs the acceptance scenario in a terminal |
| `tests/` | 44 tests, including the full acceptance scenario |
| `docs/` | architecture, operations, self-hosting, licences, test report |

---

## The organisation

| Agent | Role | Owns |
|---|---|---|
| 👑 **Ava** | Chief Executive Officer | planning, staffing, chaired debate, final decision, budget |
| 🧭 **Nadia** | Business Strategist | wedge, positioning, business model, sequencing |
| 🔬 **Kian** | Researcher | evidence quality, benchmarks, source citation |
| 🧩 **Sara** | Product Manager | scope, acceptance criteria, prioritisation |
| 🎨 **Mina** | UX/UI Designer | journeys, first-run experience, accessibility |
| 🏛️ **Reza** | Software Architect | boundaries, failure modes, non-functional requirements |
| 🛠️ **Amir** | Developer | vertical slices, tests, code review |
| ✍️ **Laleh** | Copywriter | messaging, proof lines, voice |
| 📣 **Omid** | Marketing Specialist | channels, experiments, launch |
| 📊 **Sharareh** | Financial Analyst | unit economics, break-even, payback |
| 🔍 **Parisa** | QA / Critical Reviewer | contradiction hunting, go/no-go |
| 🗂️ **Farid** | Project Manager | sequence, dependencies, risk register |
| ⚖️ **Behnam** | Legal & Risk Analyst | compliance, data protection, claim substantiation |

The **Founder (you)** sits above all of them: final approval on publish / spend / legal / delete.

---

## Features → where they live

| Requirement | Implementation |
|---|---|
| Real agent-to-agent collaboration | `ai_company/core/collaboration.py` — round-based engine, `reply_to` links, critique pairs, stance votes |
| Disagreement + revision | stances (`support`/`object`) per decision, critique → answer → revision loop, conflict flag |
| Persistent, auditable history | every message, task, decision, artifact, event, usage and evolution row in sqlite |
| Budgets that actually stop loops | `BudgetState` enforced before every model call (turns, rounds, seconds, tokens) |
| Self-improving agents | `ai_company/org/evolution.py` — reflection → lessons → skills → prompt patch → version bump, with rollback |
| Per-agent definition and model | YAML in `agents/`, live editable via API/UI, model can be overridden per agent |
| Knowledge / RAG per agent | `ai_company/core/knowledge.py` — PDF/DOCX/MD/CSV ingest, chunking, hybrid vector+lexical search, scoped access, citations |
| Founder control & approvals | `ai_company/core/security.py`, approval gate in the service and API |
| Company dashboard, org, workspace, agents, projects, knowledge, decisions | `ai_company/api/app.py` + `ai_company/ui/` |
| OpenAgents as the base | `ai_company/runtime/openagents_bridge.py` + `integrations/openagents/.../company_bridge` |

---

## Documentation

| Document | What it covers |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Components, data flow, round lifecycle, budgets, security model |
| [docs/openagents-integration.md](docs/openagents-integration.md) | How OpenAgents is used (and verified), the bridge mod, Studio |
| [docs/agents.md](docs/agents.md) | Create/edit/remove agents, YAML format, per-agent models, tools, knowledge scopes |
| [docs/self-improvement.md](docs/self-improvement.md) | How evolution works, guardrails, rollback, what it can and cannot do |
| [docs/knowledge.md](docs/knowledge.md) | Knowledge base, uploads, scopes, retrieval, citations, access control |
| [docs/models.md](docs/models.md) | Local models (Ollama/vLLM), hosted providers, embeddings, cost metering |
| [docs/operations.md](docs/operations.md) | Self-hosting, Docker, backups, monitoring, security checklist |
| [docs/api.md](docs/api.md) | REST + SSE reference with curl examples |
| [docs/testing.md](docs/testing.md) | What was executed, real output, coverage of the acceptance scenario |
| [docs/licenses.md](docs/licenses.md) | Licence audit of every dependency |
| [docs/roadmap-and-limits.md](docs/roadmap-and-limits.md) | Honest list of current limits and the next steps |
| [docs/README.fa.md](docs/README.fa.md) | راهنمای فارسی: اجرای سریع، ساختار گفت‌وگو، محدودیت‌ها |
| [docs/acceptance-report.md](docs/acceptance-report.md) | The brief's acceptance scenario, item by item, with the evidence |

---

## Verify it yourself

```bash
python -m pytest tests -q          # 44 passed
```

The acceptance test (`tests/test_collaboration.py::test_acceptance_scenario_full_collaboration`)
asserts exactly what the brief demands: ≥5 specialists staffed, ≥5 distinct agent speakers,
direct agent-to-agent replies, critiques that target another agent, conflicting stances recorded,
a revision after critique, a QA verdict on the deliverable, a CEO summary and a recorded budget.

## Licence

Apache-2.0 — same family as OpenAgents (Apache-2.0). See [docs/licenses.md](docs/licenses.md).
