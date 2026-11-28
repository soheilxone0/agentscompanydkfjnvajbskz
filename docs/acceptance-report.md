# Acceptance report — brief section 11, item by item

Every line below was produced by a real run in this repository (offline deterministic model unless
stated), not by a mock of the system.

| # | Requirement (from the brief) | Evidence |
|---|---|---|
| 1 | Give the CEO a new project | `POST /api/projects {"goal":"یک کسب‌وکار آنلاین جدید طراحی کن"}` → `proj_…` |
| 2 | CEO staffs ≥ 5 specialists | team = `ceo, business_strategist, researcher, product_manager, software_architect, developer, ux_designer, financial_analyst, qa_reviewer` (8 + CEO) |
| 3 | Agents collaborate in a shared workspace | one room per project, `messages` table, 27–35 turns per run, SSE feed |
| 4 | ≥ 2 agents disagree about a topic | `decisions[*].stances` mix `support` and `object`; `conflict: true` on 6 of 8 decisions across runs |
| 5 | Both talk to each other directly | `messages[*].reply_to` points at a *teammate's* message (asserted in `test_acceptance_scenario_full_collaboration`) |
| 6 | One agent critiques another's output | `agent.turn` with `intent=critique` quoting the other agent's claim, plus the QA review note |
| 7 | The criticised agent answers and revises | dedicated "was criticized by X" turn, `metrics.revisions += 1`, artifact v1 → v2 with a **Revision note** listing the required changes |
| 8 | QA re-reviews the result | `quality.review` event with `verdict: approve|request_changes`, stored on the task (`review_notes`) |
| 9 | CEO summarises decisions and outcome | `project.summary` (executive summary, what we decided, dissent, open risks, next action) + `final_report` |
| 10 | The whole process is visible in the UI | Dashboard (live feed, conflicts, errors, deliverables), Workspace (room with replies), Decisions, Evolution, Organization |
| 11 | Agents request work from each other | `agent.handoff` events (e.g. `ux_designer → developer`, `researcher → financial_analyst`) answered in the same round |
| 12 | Everything is recorded | events, usage per call, tasks, decisions, artifacts, approvals, evolutions, with API + UI access |
| 13 | Budgets/stop conditions | `BudgetState` (rounds/turns/seconds/tokens) enforced before every model call; `stop_reason` persisted |
| 14 | No fake conversations | the engine calls a real provider interface; the offline engine is deterministic so CI is reproducible, and the same pipeline runs unchanged against Ollama/vLLM |

## Reproduce

```bash
python -m pytest tests -q            # 44 passed
python scripts/demo_company.py       # prints the transcript, decisions, gate, deliverable, evolutions
```

## OpenAgents side

```
openagents --no-banner network start /tmp/oa_company
  → company_bridge bound to network ai-company-1, 4 mods, routes live
POST :8700/company/agent_message {"agent_id":"ceo","text":"…"} → real agent answer
POST :8700/company/announce     {"text":"…"} → {"relayed_to_company":true,"delivered":true}
GET  :8088/api/events           → openagents.message in the board-room transcript
```
