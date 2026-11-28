# Agent configuration

The founder can inspect and change the CEO and twelve seeded specialists, add roles, and pause or retire specialists via the console or authenticated API. The CEO cannot be retired. A profile includes name, role, mission, persona, instruction, capabilities, tool labels, knowledge scopes, reporting line, creativity, goals and model settings. The CEO planner considers active profiles; QA and finance can be added by policy. You may also specify a team explicitly.

```bash
curl -fsS -X POST http://localhost:8088/api/agents \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN" -H 'Content-Type: application/json' \
  -d '{"agent_id":"growth_hacker","name":"Tara","role":"Growth Hacker",
       "department":"Marketing","mission":"Find a measurable acquisition channel",
       "knowledge_scopes":["shared","marketing"],"reports_to":"ceo"}'

curl -fsS -X PATCH http://localhost:8088/api/agents/developer/settings \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN" -H 'Content-Type: application/json' \
  -d '{"provider":"openai-compatible","model":"your-coder-model",
       "base_url":"http://127.0.0.1:11434/v1","temperature":0.2}'
```

`GET /api/agents/{id}/yaml` exports a definition. Profile changes may be mirrored into the configured `COMPANY_AGENTS_DIR` as YAML; model secrets are not exported. Before committing any learned profile, review it for sensitive generated text. The API can pause/resume, retire and inspect agent history. A founder-only rollback endpoint exists for local-engine evolution records.

The `tools` field describes capabilities to the prompting/orchestration layer; it does not magically grant arbitrary shell, browser, spending or repository access. Read-only HTTP source access is separately configured by the founder and assigned to specific agent IDs. Knowledge retrieval limits departmental and private scopes and checks persisted project membership, but an agent can still reveal a retrieved snippet in a shared message. All participants and configured model providers must be trusted with the conversation.

Model fields normally inherit from the company then environment; explicit endpoint/provider changes do not inherit unrelated shared secrets. Vault keys are bound to the destination; re-enter a key after changing its provider or URL. See [models](models.md).

Local-mode reflection, when enabled, can append bounded learned notes and prompt refinements and persist versioned records. It does not fine-tune weights or guarantee improved quality. The experimental Workspace runtime does **not** currently run the local evolution cycle. See [self-improvement](self-improvement.md). Model instructions and stored lessons are not a security boundary: review outputs, changes and sensitive actions yourself.
