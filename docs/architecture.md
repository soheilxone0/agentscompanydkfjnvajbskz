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

`ai_company/core/` contains persistence, scoped retrieval, model routing, budgets, evaluation and the local round-based engine. `org/` contains the seed directory, founder-authorized virtual staffing and bounded post-project reflection. `runtime/company_service.py` owns project lifecycle. `api/` serves REST/SSE and the separate `ui/` founder console. Runtime data belongs in `data/`, not Git. Agent YAML profiles are maintained in `agents/` or a configured writable directory; review content before sharing them.

## Execution choices

**Local mode (default):** The company engine calls the CEO to plan a project, selects or uses a team, assigns tasks, records rounds, peer replies/stances, artifacts, QA and a summary in SQLite. A deterministic mock is the default provider. Local mode does not require OpenAgents and by itself does not meet the brief's required Workspace-based acceptance. If the mirror is enabled, its output is projected to OpenAgents afterwards; a mirror does not turn local calls into Workspace agents.

**Workspace-agent preview (explicit opt-in):** The same company planner calls the CEO model; the system can supplement required QA/finance roles, fill an undersized team or missing tasks, and records those policy additions separately from the CEO's proposal and founder selections. `runtime/workspace_agents.py` starts asynchronous per-agent workers in one company process. Each joins and polls the actual official Workspace with its SDK. The runtime creates a private per-run channel, posts signed idempotent targeted ONM events, and workers respond with their configured models; targeted peer replies can trigger other workers. The coordinator requests a deliverable, QA, optional revision/re-review, and a CEO summary. The upstream backend patch validates the same-thread reply citation. Real messages are also recorded locally and artifacts exported to Workspace. This is a preview, not proof that models will collaborate meaningfully; the actual run must be inspected.

The process holds a shared machine token, so workers are not independent security principals. Per-run HMAC and event-id binding stop arbitrary untrusted messages from waking workers, but do not make the Workspace token least-privilege. Founder messages enter from the authenticated company console; machine-supplied Workspace names are not human identity. Only signed same-run events enter worker history. No external untrusted messages are treated as trusted agent work. A single durable SQLite claim prevents concurrent ownership of the same preview run, but in-memory secrets/cursors and workers are lost on restart.

**Legacy SDK network:** The generated `network.yaml`, agent definitions and `company_bridge` mod run inside the older official SDK network. This is not the current PostgreSQL Workspace. Its unauthenticated transport and privileged control mod must be isolated. The legacy shared-room project mirror is disabled because it cannot preserve project isolation.

## Data and control flow

- The one-document intake extracts up to the configurable character limit (default 20 million), atomically stores the project, page-scoped chunks and a text artifact, and plans with the complete text up to 12,000 characters or a labelled beginning/end excerpt for longer text. Submitting authorizes virtual-role creation without a fixed count cap; exact-title deduplication and project/claim checks happen transactionally with the new profiles and staffing audit. The CEO's generated role and mission are not a trusted security boundary. Workspace preview exports the extracted document as a private file. The original upload is not retained.
- Company/agent profiles and founder requests persist locally. Agent knowledge retrieval uses scopes, allowlists and persisted project membership. Snippets may then be sent to the configured model and shared with other thread members if an agent repeats them.
- Before gated work, each active participant needs a current role-specific readiness assessment. Separate answer/scoring model calls and source references are recorded, charged to the applicable budget and invalidated by relevant configuration or source changes. Model-scored readiness is not independent certification; see [readiness](readiness.md).
- After normal finalization, active participants can select predefined working practices against their own project-message IDs when time/token/turn budget remains. A separate bounded CEO review can select catalogue changes for eligible reporting subordinates and rechecks profiles, evidence and reporting chains at commit. Workspace requests use the existing SDK workers and signed thread; local requests use model calls. Atomic records snapshot the practice list, and latest-first founder rollback preserves unrelated profile state. This is not continuous background training or proof of improvement; see [self-improvement](self-improvement.md).
- The resource controller samples the server and descendants, records instrumented HTTP body transfers, and cooperatively gates selected new work against persisted thresholds. Optional Windows Job Object and exclusive delegated Linux cgroup v2 controls attempt OS-enforced CPU/RAM ceilings and expose local readback. Ollama, Workspace and other independent processes are outside this boundary; local readback does not account for stricter ancestors. SQLite stores the policy and Linux's pre-write recovery journal. These controls are not a sandbox or a comprehensive host/billing meter; see [operations](operations.md#limits-and-monitoring).
- Founder-authorized read-only HTTP integrations can provide bounded context to assigned agents. They are privileged outbound GETs, not a sandbox; remote content is untrusted.
- Model configuration combines agent, company and environment settings. Vault model keys are bound to provider and endpoint. Remote model/embedding endpoints receive the respective prompts or texts.
- Local decisions may carry dissent and a founder approval requirement. The experimental mode records messages, artifacts, model QA and bounded reflection but does not implement the complete local decision/approval flow. No general external write/spend/publish tools are provided.
- Project turns, rounds, elapsed time and token use are checked as work proceeds. The Workspace preview has an outer timeout; an in-flight remote inference may still run or incur cost. There is no dollar cap or comprehensive per-agent quota.
- QA ratings and matching quotes are heuristics. The system records the QA model's verdict separately from the effective gate verdict and explains validation failures; those reasons are not another model review. In both execution modes QA receives at most 6,000 deliverable characters; a longer artifact cannot pass the gate on a partial review. Revision and summary inputs can contain labelled excerpts. Workspace revisions record whether the text changed exactly, not whether the change was meaningful.
- Where a provider explicitly reports an output-limit stop, a potentially truncated deliverable/review is rejected by the gate and a known truncated CEO summary prevents completion. Workspace also detects its 8,000-character message cap; local mode detects truncation of the recorded 16,000-character QA raw response. An absent or misreported provider stop reason remains unknown. Even a passing quote can be irrelevant, and models can fabricate reasoning. The founder remains responsible for review and final decisions.

## Security and failure assumptions

Authentication defaults to a single founder secret and covers company data APIs. Health/config and UI assets are public; CORS is empty by default. A restricted shared event-sink token does not bind sender identity or prevent floods. Workspace machine tokens have broad privileges and require a dedicated trusted Workspace. Channel checks have TOCTOU windows; SQLite, filesystem and remote Workspace operations are not a distributed transaction. Isolation, approvals and prompt instructions are not substitutes for OS/network isolation or independent human review. Run one company process; multi-process scaling and crash recovery are not implemented.

Details: [OpenAgents integration](openagents-integration.md), [operations](operations.md), [knowledge](knowledge.md), [acceptance evidence](acceptance-report.md).

## Local departmental and study paths

The opt-in `workflow_mode=departmental` runs locally and sequentially, separate from the experimental Workspace coordinator. It persists strategy, research, other and content stages, project-specific management relationships, room membership and artifacts. Quality specialists, the unit manager and a distinct board reviewer must approve a version before its handoff. If no other manager is eligible, a visibly labelled peer can review; if no independent reviewer is available, handoff is blocked; a failed or incomplete gate stops or allows bounded revision. Role grouping is heuristic. Founder messages can trigger bounded replies from named participants. Model reviews and founder-visible rooms do not provide independent truth or process isolation.

Founder-initiated document studies persist a cursor, random index generation and per-batch notes; each advance is separately bounded by configured budgets. A changed SQLite index generation prevents resumption even when chunk counts match; the token is not a cryptographic content fingerprint. Known-truncated responses do not advance, and stop or restart marks unfinished work interrupted. Batch coverage is a record of extracted chunks sent, not comprehension, factual verification or OCR. Single-process operation is required; provider calls may still be billable after interruption.
