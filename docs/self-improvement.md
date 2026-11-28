# Self-improvement: a seed definition the agent upgrades over time

The brief asked for agents that start from an initial definition and **improve themselves over
time**. That is `ai_company/org/evolution.py`.

## 1. When it runs

After every project closes (quality gate passed, decisions settled, or budget exhausted), each
participant reflects on **its own behaviour in that project** — not on general knowledge.

Skipped if the agent produced fewer than `COMPANY_EVOLUTION_MIN_MESSAGES` messages (default 2), so a
silent attendee does not "learn" from nothing.

## 2. What it looks at (evidence, not vibes)

| Signal | Source |
|---|---|
| turns, critiques given/received, revisions, approvals, knowledge hits | `AgentMetrics` |
| intent mix (propose / critique / support / question / warn / refine / synthesize) | `IntentTracker` |
| contested decisions it took a stance on | `Decision.stances` + `conflict` |
| the actual messages it wrote | room transcript |
| whether it revised after being criticised | revision counter |

From these, `score_agent()` computes an explainable 0–10 quality score
(rewards critique, revision, evidence use, questions, warnings, participation in contested
decisions; penalises monologue).

## 3. What it changes (bounded)

1. **Lessons** — 1–3 specific, durable sentences, deduplicated, capped at
   `COMPANY_MAX_NOTES` (default 24). Injected into the system prompt (last 12 shown).
2. **Skills** — the named skill level +1 (max 10), with rationale.
3. **Prompt patch** — one sentence appended to the agent's *own* instruction under
   `Learned refinements:` (max 6 lines). The seed instruction and the safety rules are never
   rewritten; patches mentioning founder-approval bypasses are rejected.
4. **Version bump** — `version += 1`, and the agent is written back to `agents/<id>.yaml`, so the
   repository's git history is the history of the organisation.
5. **Immutable record** — an `EvolutionRecord` stores from/to version, reason, lessons, skill
   changes, prompt patch, metrics before/after, project id and status.

## 4. Rollback

```bash
GET  /api/agents/{id}/evolution              # full history
GET  /api/evolution                          # all records
POST /api/agents/{id}/rollback/{evolution_id}  # reverse that change
```

Rollback removes the lessons and patch introduced by that record, decrements the touched skill,
bumps the version again and marks the record `rolled_back`. Nothing is silently forgotten.

## 5. Disable it

```bash
export COMPANY_EVOLUTION=false
```

## 6. What it cannot do (honest)

- It does not fine-tune weights. The "model" does not change; the *agent definition* does
  (instructions, lessons, skills, model choice).
- It does not edit code or its own tools. Tool use is bounded by the definition and the engine.
- Bad lessons are possible; that is why every change is versioned, visible in the UI
  (*Evolution* tab) and reversible with one call.
- With `COMPANY_LLM_PROVIDER=mock` the reflections come from the deterministic engine (useful for
  tests); with a real model the lessons reflect the actual transcript.
