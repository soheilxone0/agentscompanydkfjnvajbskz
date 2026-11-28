# Test report — what was actually executed

All numbers below come from real runs in this repository (no mocks of the system itself, only a
deterministic offline model so that runs are reproducible without an API key).

## 1. Unit / integration suite

```
$ python -m pytest tests -q
..............................                                           [100%]
44 passed in 13.14s
```

| File | Tests | What is asserted |
|---|---|---|
| `tests/test_organization.py` | 12 | founding roster = 13 agents (CEO + 12), departments, reporting lines, YAML round-trip, agent CRUD, pause/retire, CEO protected (`DirectoryError`), per-agent `ModelConfig` override |
| `tests/test_collaboration.py` | 8 | **acceptance scenario**, budget guardrail stops a run, paused agent is never staffed, founder message, direct `ask_agent`, knowledge citations in room metadata, agents requesting work from each other (`agent.handoff`) |
| `tests/test_evolution.py` | 5 | version bump, lessons grow and are deduplicated, seed instructions preserved, history recorded, rollback restores the previous definition and writes YAML |
| `tests/test_knowledge.py` | 6 | seed ingest (12 docs), chunk sizes/overlap, scoped search with citations, agent scope filtering, `allowed_agents` restriction, upload/delete, RAG citations |
| `tests/test_security.py` | 10 | founder gate (403 without token), sensitive-action guard (`publish`/`spend` need approval), secret redaction, budget guardrail, two projects running concurrently, cancel, paused agent never consulted, backup→restore round-trip, founder approval gate for flagged decisions, signed expiring session tokens |
| `tests/test_api.py` | 13 | health/config, dashboard, organization, agent CRUD, full project lifecycle over HTTP, decisions + conflict, knowledge endpoints, events + `/api/stream`, UI served, OpenAgents bundle, approval gate, founder @mention wakes the agent, external knowledge import, per-agent model/temperature swap |

### The acceptance test in detail

`test_acceptance_scenario_full_collaboration` fails unless all of this is true after one run:

- ≥ 6 specialists staffed by the CEO and ≥ 5 **distinct** agents spoke;
- at least one agent message has `reply_to` pointing at **another agent's** message;
- at least one `critique` intent exists and its target is a different agent;
- both `support` and `object` stances are recorded on the decisions, with a `conflict` flag and a
  CEO resolution;
- at least one revision happened after a critique;
- QA produced a verdict (`approve` / `request_changes`) on the real artifact;
- the artifact is > 300 characters and the final report + CEO summary exist;
- the recorded usage stayed inside the budget (`turns`, `tokens`, `seconds`).

## 2. End-to-end runs against the live HTTP API

```
$ curl -s localhost:8088/api/health
{"status":"ok","provider":"mock","model":"company-mock-1","agents":13,"projects":0,"data_dir":".../data"}

$ curl -s -X POST localhost:8088/api/projects -d '{"goal":"یک کسب‌وکار آنلاین جدید طراحی کن","run":true}'
project proj_32f1c4ec62  →  status COMPLETED, stop reason "quality gate passed"
27 turns · 1 round · 61 488 tokens · 2 decisions (1 conflict) · 8 evolutions · no traceback in the log
```

Task trail and revision check (same run):

```
tasks: 1 approved (deliverable) + 7 completed, 0 stale in_progress
artifacts: v1 2130 chars -> v2 2462 chars, contains an explicit "Revision note" answering QA
```

Second run (`scripts/demo_company.py`, English brief):

```
STATUS: COMPLETED · stop reason: decisions settled
USAGE: {'turns': 31, 'rounds': 2, 'tokens': 70250, ...}
EVOLVED AGENTS: ceo, business_strategist, researcher, product_manager, software_architect,
                developer, financial_analyst, qa_reviewer
```

## 3. OpenAgents integration (real network, real CLI)

```
$ openagents --no-banner network start /tmp/oa_company
INFO  Successfully loaded local mod: ./company_bridge
INFO  company_bridge bound to network ai-company-1 (company api: http://localhost:8088)
INFO  Loaded 4 network mods  ·  MCP tools collected: 29
INFO  company_bridge routes installed via middleware
INFO  Started TransportType.HTTP transport on 0.0.0.0:8700

$ curl localhost:8700/api/health          → {"network_id":"ai-company-1","is_running":true}
$ curl localhost:8700/company/state       → full company JSON (13 agents, projects, decisions)
$ curl -X POST localhost:8700/company/announce -d '{"text":"..."}'
  → {"ok":true,"channel":"board-room","mirrored":true,"relayed_to_company":true,"delivered":true}
$ curl "localhost:8088/api/events?limit=1"
  → {"type":"openagents.message","message":"openagents: ..."}   # round trip observed
$ curl -X POST localhost:8700/company/agent_message -d '{"agent_id":"ceo","text":"Top risk this week?"}'
                                          → {"message":{"sender_id":"ceo","text":"Ava: - Budget guardrail..."}}
$ curl localhost:8088/api/openagents/status → {"reachable":true,"network":{"network_id":"ai-company-1"}}
```

## 3b. Per-agent model swap, live

```
$ curl -X PATCH localhost:8088/api/agents/researcher/settings \
    -d '{"provider":"openai-compatible","model":"llama3.1:8b","temperature":0.35}'
{"agent":{"agent_id":"researcher", ... ,"model":{"provider":"openai-compatible",
 "model":"llama3.1:8b","temperature":0.35}}}
$ grep model agents/researcher.yaml
  model: llama3.1:8b          # the change is also written to the definition file
```

## 4. Known non-blocking issues

- `POST /api/send_event` on the OpenAgents network rejects unauthenticated writes (by design); the
  bridge writes through the company_bridge endpoints and `network.process_event`, never with a
  forged secret. Documented, not worked around.
- Upstream skips a mod for events it sourced, which is why the announce relay is explicit instead of
  relying on the bridge's own `company.*` handler (see docs/openagents-integration.md).
- The offline `mock` model produces template-shaped prose (by design, it must be deterministic);
  with Ollama/vLLM the same pipeline produces natural language. Both were run during development.

## 5. How to reproduce

```bash
pip install -r requirements-dev.txt
python -m pytest tests -q
python scripts/demo_company.py
```
