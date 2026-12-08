# Agent configuration

The founder can inspect and change the CEO and twelve seeded specialists, add roles, and pause or retire specialists via the console or authenticated API. The CEO cannot be retired, deleted, or moved out of the active state by any route (`retire`, `set_status`, `update` with a status patch); reassign the CEO role first. This was enforced for `update()` but not for `retire()` until the str-Enum comparison was fixed, so the console's pause action could retire the CEO; every route is now covered by a test. A profile includes name, role, mission, persona, instruction, its own `workflow`, capabilities, tool labels, knowledge scopes, reporting line, creativity, goals and model settings.

`workflow` is an ordered list of steps for that one employee. Set it when creating a role from a company proposal (the proposal's `workflow` is kept, and a role may override it), on creation, or later with `PATCH /api/agents/{id}`. Each step is capped at 300 characters and the list at 40, so one profile cannot inflate every prompt it touches. The rendered system prompt names it *your workflow for your own work, in order* and states that the founder's rules and the current assignment take precedence, because a founder-authored sequence is not a licence to skip safety rules. An empty list adds nothing to the prompt, so existing profiles are unchanged. The list is mirrored into the agent YAML and restored by `import_yaml`. This is one workflow per employee: it does not create per-agent graphs, branching, or independent step execution, and it does not change the project-level `workflow_mode` (flat vs departmental), which is a separate setting.

```bash
curl -fsS -X PATCH http://localhost:8088/api/agents/researcher \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN" -H 'Content-Type: application/json' \
  -d '{"workflow":["Open the primary source first","Quote the exact sentence","Label what remains a hypothesis"]}'
``` The CEO planner considers active profiles; QA and finance can be added by policy. You may also specify a team explicitly.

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

`GET /api/agents/{id}/yaml` exports a definition. Profile changes may be mirrored into the configured `COMPANY_AGENTS_DIR` as YAML; model secrets are not exported. Before committing any learned profile, review it for sensitive generated text. The API can pause/resume, retire and inspect agent history. A founder-only rollback endpoint exists for new local and Workspace reflection records.

The `tools` field describes capabilities to the prompting/orchestration layer; it does not magically grant arbitrary shell, browser, spending or repository access. Read-only HTTP source access is separately configured by the founder and assigned to specific agent IDs. Knowledge retrieval limits departmental and private scopes and checks persisted project membership, but an agent can still reveal a retrieved snippet in a shared message. All participants and configured model providers must be trusted with the conversation.

Model fields normally inherit from the company then environment; explicit endpoint/provider changes do not inherit unrelated shared secrets. Vault keys are bound to the destination; re-enter a key after changing its provider or URL. See [models](models.md).

Submitting one founder document authorizes the CEO to create missing virtual roles; no fixed staffing cap is imposed. Model output/context size, time, turns, tokens and server resources are practical limits and known-truncated plans fail. New profiles inherit the shared model and get only default shared/project knowledge and tool labels; generated tool/credential/instruction fields are ignored. Exact-title matches to paused/retired profiles are not recreated. Role and mission text is model-generated and still requires review.

Before gated work, an active agent needs a current role-specific readiness assessment. The system automatically asks three questions and separately scores the answers; a founder can inspect sources, answers and scores, and explicitly retry failures. Assessment model calls use the applicable budget and are not independent certification. See [readiness](readiness.md).

In local and experimental Workspace runs, eligible participants can select bounded predefined working practices after a project when budget remains. The CEO can also direct a bounded management review: for up to eight eligible reporting subordinates it may propose at most three evidence-linked catalogue changes in total, at most one per subordinate, each citing that subordinate's own message ID (see [self-improvement](self-improvement.md) for the exact limits). Workspace requests use the same SDK workers and private channel. The selection, source message IDs and attempts are recorded; the founder can roll back the latest applied practice list. This does not fine-tune weights or prove improvement. Legacy generated notes and refinement-marker text remain stored but are no longer included in prompts. See [self-improvement](self-improvement.md). Instructions, model-generated role text and stored data are not a security boundary: review outputs, changes and sensitive actions yourself.

## Departmental assignments and individual desks

The local departmental runner groups roles by heuristic department/role names, assigns a manager and records project-specific reporting lines, QA and leadership handoffs. These project assignments do not rewrite global agent profiles. The founder should inspect assignments and reports; manager and review judgments are model outputs, not independent verification. Unit rooms are founder-visible; founder messages, private consultations, scoped knowledge uploads and per-agent reports are available. Each consultation has its own bounded model call; shared providers can receive the text. Private knowledge is a retrieval ACL, not a guarantee against disclosure by an agent in a shared room.
