# Current limits and next steps

## What has been demonstrated

- The company control plane provides configurable seed roles, a Persian founder console, tasks, knowledge retrieval, model selection, usage records and founder-authenticated management. Most regression tests use the deterministic mock.
- An official OpenAgents Workspace backend, PostgreSQL, frontend and SDK ran in a local sandbox. Private thread/message/file and canonical reply behavior were checked; a UI patch adds a link to the separate console. A mock pilot displayed a real Workspace thread and replies.
- A real Qwen 1.5B pilot staffed eight CEO-proposed specialists and reached two QA calls and a CEO message in the Workspace, but its messages repeated a financial error, the two artifact versions were identical and both QA approvals lacked valid quotes. The run failed its gate and **did not** demonstrate meaningful peer critique, revision or re-review. Earlier Phi attempts timed out or were cancelled. See [acceptance](acceptance-report.md).

## Important gaps

1. **Real acceptance is unproven.** Model output quality and peer relevance are not guaranteed. `completed` and QA approval are not proof of the full scenario. Some test/demo outputs are explicitly simulated.
2. **Experimental Workspace runtime:** workers are async tasks in one process, share a broad Workspace machine token, use in-memory secrets/deduplication, and do not resume after a crash. The company engine does the CEO plan; the coordinator manages draft/review/finalization. The Workspace UI link is external, without SSO or embedded management. Decisions/approvals/evolution are not feature-complete in this mode.
3. **Trust and isolation:** use a dedicated trusted Workspace and one founder. Machine-supplied names/emails do not prove identity; channel checks have TOCTOU windows; remote writes are not atomic with SQLite. Agent knowledge scopes constrain retrieval, not what shared-thread messages disclose. External content and model results can contain prompt injection and fabricated facts.
4. **Costs and limits:** turns/rounds/tokens/time are bounded where checked, not an absolute guarantee for remote inference or exact billing. There is no enforced monetary cap; unknown model prices are shown as unknown. The system does not implement comprehensive per-agent budgets.
5. **Single process:** no proven multi-process scheduling, distributed event bus, production high availability or crash recovery. SQLite tests cover independent connections in threads; do not infer a multi-process deployment guarantee.
6. **Tools:** read-only HTTP sources are privileged SSRF-capable GETs, not a general integrations platform or safe sandbox. No autonomous arbitrary browser, repository write, payment, or publishing integration is supplied.
7. **Knowledge:** no OCR or automatic re-embedding, no external vector database, and no verified live WeKnora integration. Generic import is not verified against its real export format. Default hashing embeddings are lexical-ish.
8. **Deployment/licences:** Docker/Compose and fresh production deployment were not tested here; dependency ranges are not a fully locked, audited bill of materials. External model weights and their provenance/licences need independent verification.

## Recommended work

- Demonstrate the full acceptance scenario with a sufficiently capable, genuinely self-hosted model and independently inspect all peer messages, versions and reviews. Improve prompts/routing from observed failures, not scripted dialogue.
- Strengthen Workspace identity and per-agent credentials, remove privacy TOCTOU windows where possible, add durable delivery/recovery, then validate process-level concurrency and isolation.
- Implement explicit founder-controlled sensitive-action integrations, monetary accounting and enforceable quotas. Perform an independent security review, egress restrictions and a transitive licence audit.
- Verify clean upstream deployment, container builds, upgrades/backups and real external knowledge compatibility on supported infrastructure.
