# Roadmap and honest limits

## What works today (verified)

- 13-agent company with a chaired, multi-round collaboration engine; disagreement, critique,
  revision, votes, conflict detection, quality gate, budget enforcement.
- Self-improvement with versioned, rollback-able changes written back to `agents/*.yaml`.
- Knowledge base with 12 seeded documents, uploads (PDF/DOCX/MD/CSV), scopes, ACL, hybrid retrieval
  and citations attached to messages.
- Founder console (dashboard, org chart, live room, agents, projects, knowledge, decisions,
  approvals, evolution) and a complete REST + SSE API.
- OpenAgents workspace generation + a bridge mod running inside a real OpenAgents network, in both
  directions.
- Docker/Compose, CI workflow, 32 tests.

## Limits (stated plainly)

1. **The default model is a deterministic offline engine.** It exercises the full pipeline but its
   prose is template-shaped. Real writing quality requires a real model (Ollama/vLLM/hosted).
   There is no fine-tuning: "self-improvement" changes the agent *definition*, not the weights.
2. **Retrieval embeddings are lexical-ish by default.** Configure `COMPANY_EMBEDDING_PROVIDER=openai`
   for semantic quality.
3. **Single-tenant, single-process.** sqlite + in-process bus. Fine for one company; scaling out
   needs Postgres and an external broker (the interfaces exist, the adapters do not).
4. **The OpenAgents side is a bridge, not a re-implementation.** Agents in Studio need their own
   LLM key; the bridge does not impersonate them because upstream validates message secrets.
5. **No OCR, no video/audio ingestion.**
6. **Long projects.** Budgets stop runaway loops, but a 48-turn project on a slow local model takes
   minutes; the UI streams progress, and runs continue in the background.
7. **Auth is a single founder token.** Sufficient for self-hosting behind a proxy; not a
   multi-tenant user system.

## Next steps

- Postgres + Redis/NATS adapters; per-department budget policies.
- A cross-project "retrospective" where agents negotiate shared lessons.
- Real tool execution (repo, browser, spreadsheet) behind the approval gate.
- Semantic re-ranker for RAG; vector store adapter (pgvector/Qdrant).
- Optional gRPC bridge transport and A2A endpoint exposure.
