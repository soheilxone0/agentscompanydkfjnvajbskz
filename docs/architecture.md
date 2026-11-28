# Architecture

## Components

```text
Founder browser ── TLS/restricted ingress ──> Company FastAPI + Persian console
   (separate login)                              │
                                                 ├─ CompanyService + local engine
                                                 ├─ SQLite: agents, projects, messages,
                                                 │    tasks, artifacts, approvals, usage,
                                                 │    knowledge, evaluations, run claims
                                                 ├─ local/remote model + embedding endpoints
                                                 └─ opt-in OpenAgents integration
                                                      │
                      official Workspace frontend ──> official Workspace backend + PostgreSQL
                          (separate auth)             ONM API, private threads, files, SDK
```

`ai_company/core/` contains persistence, scoped retrieval, model routing, budgets, evaluation and the local round-based engine. `org/` contains the seed directory, profiles and local-engine reflection. `runtime/company_service.py` owns project lifecycle. `api/` serves REST/SSE and the separate `ui/` founder console. Runtime data belongs in `data/`, not Git. Agent YAML profiles are maintained in `agents/` or a configured writable directory; review content before sharing them.

## Execution choices

**Local mode (default):** The company engine calls the CEO to plan a project, selects or uses a team, assigns tasks, records rounds, peer replies/stances, artifacts, QA and a summary in SQLite. A deterministic mock is the default provider. Local mode does not require OpenAgents and by itself does not meet the brief's required Workspace-based acceptance. If the mirror is enabled, its output is projected to OpenAgents afterwards; a mirror does not turn local calls into Workspace agents.

**Workspace-agent preview (explicit opt-in):** The same company planner calls the CEO model; the system can supplement required QA/finance roles, fill an undersized team or missing tasks, and records those policy additions separately from the CEO's proposal and founder selections. `runtime/workspace_agents.py` starts asynchronous per-agent workers in one company process. Each joins and polls the actual official Workspace with its SDK. The runtime creates a private per-run channel, posts signed idempotent targeted ONM events, and workers respond with their configured models; targeted peer replies can trigger other workers. The coordinator requests a deliverable, QA, optional revision/re-review, and a CEO summary. The upstream backend patch validates the same-thread reply citation. Real messages are also recorded locally and artifacts exported to Workspace. This is a preview, not proof that models will collaborate meaningfully; the actual run must be inspected.

The process holds a shared machine token, so workers are not independent security principals. Per-run HMAC and event-id binding stop arbitrary untrusted messages from waking workers, but do not make the Workspace token least-privilege. Founder messages enter from the authenticated company console; machine-supplied Workspace names are not human identity. Only signed same-run events enter worker history. No external untrusted messages are treated as trusted agent work. A single durable SQLite claim prevents concurrent ownership of the same preview run, but in-memory secrets/cursors and workers are lost on restart.

**Legacy SDK network:** The generated `network.yaml`, agent definitions and `company_bridge` mod run inside the older official SDK network. This is not the current PostgreSQL Workspace. Its unauthenticated transport and privileged control mod must be isolated. The legacy shared-room project mirror is disabled because it cannot preserve project isolation.

## Data and control flow

- Company/agent profiles and founder requests persist locally. Agent knowledge retrieval uses scopes, allowlists and persisted project membership. Snippets may then be sent to the configured model and shared with other thread members if an agent repeats them.
- Founder-authorized read-only HTTP integrations can provide bounded context to assigned agents. They are privileged outbound GETs, not a sandbox; remote content is untrusted.
- Model configuration combines agent, company and environment settings. Vault model keys are bound to provider and endpoint. Remote model/embedding endpoints receive the respective prompts or texts.
- Local decisions may carry dissent and a founder approval requirement. The experimental mode records messages, artifacts and model QA but does not implement the complete local decision/evolution flow. No general external write/spend/publish tools are provided.
- Project turns, rounds, elapsed time and token use are checked as work proceeds. The Workspace preview has an outer timeout; an in-flight remote inference may still run or incur cost. There is no dollar cap or comprehensive per-agent quota.
- QA ratings and matching quotes are heuristics. The system records the QA model's verdict separately from the effective gate verdict and explains validation failures; those reasons are not another model review. In both execution modes QA receives at most 6,000 deliverable characters; a longer artifact cannot pass the gate on a partial review. Revision and summary inputs can contain labelled excerpts. Workspace revisions record whether the text changed exactly, not whether the change was meaningful.
- Where a provider explicitly reports an output-limit stop, a potentially truncated deliverable/review is rejected by the gate and a known truncated CEO summary prevents completion. Workspace also detects its 8,000-character message cap; local mode detects truncation of the recorded 16,000-character QA raw response. An absent or misreported provider stop reason remains unknown. Even a passing quote can be irrelevant, and models can fabricate reasoning. The founder remains responsible for review and final decisions.

## Security and failure assumptions

Authentication defaults to a single founder secret and covers company data APIs. Health/config and UI assets are public; CORS is empty by default. A restricted shared event-sink token does not bind sender identity or prevent floods. Workspace machine tokens have broad privileges and require a dedicated trusted Workspace. Channel checks have TOCTOU windows; SQLite, filesystem and remote Workspace operations are not a distributed transaction. Isolation, approvals and prompt instructions are not substitutes for OS/network isolation or independent human review. Run one company process; multi-process scaling and crash recovery are not implemented.

Details: [OpenAgents integration](openagents-integration.md), [operations](operations.md), [knowledge](knowledge.md), [acceptance evidence](acceptance-report.md).
