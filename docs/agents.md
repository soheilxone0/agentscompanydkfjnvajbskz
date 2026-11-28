# Agents: create, edit, remove, configure

## 1. Two ways to create an agent

**UI**: *Agents* → (API) or the console. **API**:

```bash
curl -X POST localhost:8088/api/agents -H 'content-type: application/json' -d '{
  "agent_id": "growth_hacker",
  "name": "Tara",
  "role": "Growth Hacker",
  "department": "Marketing",
  "persona": "Runs fast experiments, kills channels without payback.",
  "mission": "Find one repeatable acquisition loop per quarter.",
  "capabilities": ["growth loops", "experiment design"],
  "tools": ["search_knowledge", "write_artifact"],
  "knowledge_scopes": ["shared", "marketing"],
  "reports_to": "ceo",
  "emoji": "🚀",
  "color": "#22c55e",
  "model": {"provider": "openai-compatible", "model": "llama3.1:8b",
            "base_url": "http://localhost:11434/v1", "temperature": 0.4}
}'
```

**YAML import** (the file format is also what the system exports):

```yaml
# agents/growth_hacker.yaml
agent_id: growth_hacker
name: Tara
role: Growth Hacker
department: Marketing
emoji: 🚀
color: '#22c55e'
reports_to: ceo
model: {provider: openai-compatible, model: llama3.1:8b, base_url: 'http://localhost:11434/v1'}
persona: Runs fast experiments, kills channels without payback.
mission: Find one repeatable acquisition loop per quarter.
instruction: |
  You own acquisition loops. Every experiment has one metric and a kill criterion.
capabilities: [growth loops, experiment design]
tools: [search_knowledge, write_artifact]
knowledge_scopes: [shared, marketing]
learned_notes: []
version: 1
```

```python
from pathlib import Path
from ai_company.org.directory import get_directory
get_directory().import_yaml(Path("agents/growth_hacker.yaml"), overwrite=False)
```

## 2. Edit / pause / retire

| Action | API |
|---|---|
| Edit fields | `PATCH /api/agents/{id}` (name, role, department, persona, mission, instruction, capabilities, tools, knowledge_scopes, reports_to, model) |
| Pause (excluded from new teams) | `POST /api/agents/{id}/pause` |
| Resume | `POST /api/agents/{id}/resume` |
| Retire (keeps history) | `DELETE /api/agents/{id}` |
| Hard delete | `DELETE /api/agents/{id}?hard=true` (CEO cannot be deleted) |
| Export YAML | `GET /api/agents/{id}/yaml` |
| Reset the founding roster | `POST /api/agents/reset-roster` |

## 3. Fields that matter

| Field | Effect |
|---|---|
| `instruction` | the **seed** definition. Evolution appends a `Learned refinements:` block; it never rewrites the seed or the safety rules |
| `persona`, `mission` | how the agent is framed in every prompt |
| `capabilities` | drive the initial skills and the CEO's staffing decisions |
| `tools` | capabilities the agent may use in its own reasoning (`search_knowledge`, `write_artifact`, `flag_risk`, `request_review`, `update_task`, `ask_agent`, `request_founder_approval`) |
| `knowledge_scopes` | which knowledge bases it may retrieve from (always plus `shared`) |
| `reports_to` | the org chart / reporting lines |
| `model` | per-agent provider, model, base_url, temperature, max_tokens (`inherit` = company default) |
| `status` | `active` / `paused` / `retired` |

## 4. Per-agent models

```bash
# CEO on a strong hosted model, the rest on a local one
curl -X PATCH localhost:8088/api/agents/ceo/settings -H 'content-type: application/json' \
  -d '{"provider":"openai","model":"gpt-4o","temperature":0.3}'
curl -X PATCH localhost:8088/api/agents/developer/settings -H 'content-type: application/json' \
  -d '{"provider":"openai-compatible","model":"qwen2.5-coder:14b",
       "base_url":"http://localhost:11434/v1","max_tokens":800}'
# or the nested form on the generic endpoint
curl -X PATCH localhost:8088/api/agents/researcher -H 'content-type: application/json' \
  -d '{"model":{"provider":"openai-compatible","model":"llama3.1:8b"}}'
```

## 5. How an agent's prompt is assembled

```
You are {name}, {role} in the {department} department of an AI company.
Mission: {mission}
Persona: {persona}
{instruction}                       ← seed rules + learned refinements
Lessons you learned while working in this company:
- …                                  ← last 12 learned notes (evolution)
```

plus a per-turn user message containing: project objective, constraints, round/turn budget,
teammates it can address, the room transcript (with `[agent::msgid]` references),
knowledge excerpts with citations, the specific instruction for this turn, and the required JSON
schema (`content`, `intent`, `stance`, `confidence`, `open_question`).

## 6. Guardrails that apply to every agent

- no publish / spend / delete / legal commitment without a recorded founder approval;
- one focused contribution per turn; budgets are enforced by the engine;
- it may disagree, and must quote the claim it answers and say what evidence would change its mind;
- every message it sends is stored with `intent`, `stance`, `citations` and cost.
