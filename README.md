# AI Company OS

A self-hostable control plane for an AI CEO and twelve configurable specialists, with a Persian founder console, scoped knowledge, projects, model configuration, budgets, audit and review. It integrates the **official [OpenAgents Workspace](https://github.com/openagents-org/openagents)** and its SDK; the repository also contains a separate local collaboration engine and an older SDK-network bridge.

> **Acceptance status: not yet proven.** The requested scenario requires a genuine model to staff at least five specialists, have them meaningfully disagree and directly discuss, respond to a critique, revise, undergo a QA re-review and report to the founder in the actual Workspace UI. In the latest Qwen 1.5B pilot eight CEO-proposed specialists spoke, but repeated an unsupported financial claim; the two artifact versions were identical and QA's approvals lacked valid quotations. The run failed its quality gate. The CEO output was visible in the official UI but repetitive and cut off. Deterministic mock tests are useful engineering tests, **not** evidence of real-model acceptance. See the [acceptance report](docs/acceptance-report.md) and [testing](docs/testing.md) for the actual evidence and limitations.

## Quick start: isolated founder console

Python 3.10+; no paid service is required. The default `mock` model is **simulated**, not an AI model. The console and local engine can run without OpenAgents, so this quick start alone does **not** satisfy the Workspace acceptance criterion.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export COMPANY_FOUNDER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export OPENAGENTS_ENABLED=false
python -m ai_company.server
```

Open <http://localhost:8088> and enter the founder token from your shell (`printf '%s\n' "$COMPANY_FOUNDER_TOKEN"`). The server binds `0.0.0.0` by default: restrict network access and use TLS before using real data. Authentication is on by default and the server refuses to start without a token. Keep the token private. The roster and twelve seed knowledge documents are created on first start.

To use a real local model, install and start an OpenAI-compatible inference server separately, then configure for example:

```bash
export COMPANY_LLM_PROVIDER=openai-compatible
export COMPANY_LLM_MODEL=your-local-model
export COMPANY_LLM_BASE_URL=http://127.0.0.1:11434/v1   # e.g. an Ollama server on this host
# Set COMPANY_LLM_API_KEY only if your model server requires one.
python -m ai_company.server
```

`127.0.0.1` above is resolved **by the company server**, not by the browser. A container cannot reach a service on the host via its own localhost. See [models](docs/models.md) and [operations](docs/operations.md).

A wheel can also be built with `pip wheel --no-deps .` or installed with `pip install .`; it includes the console assets, seed knowledge and OpenAgents bridge/patch files. A source distribution additionally includes the guides, example configuration, Docker files, scripts, agent profiles and tests; runtime data and model weights are excluded. When running an installed wheel, set `COMPANY_DATA_DIR` and `COMPANY_AGENTS_DIR` to writable, private directories outside the Python installation, and provision `COMPANY_FOUNDER_TOKEN` as above. The optional Workspace and SDK remain separate services/dependencies.

## Official OpenAgents Workspace

The Workspace and PostgreSQL are **separate upstream services**, not included in the root Compose file. The integration was tested with upstream commit `c689995b05e9411ae148839763096807997d0b16` and SDK `0.9.3.post20`. Apply the provided upstream backend patch (required for canonical agent reply citations) and optional UI patch; run the official backend and frontend; configure a dedicated Workspace and machine token; then set `OPENAGENTS_WORKSPACE_ENABLED=true` and, for experimental agent execution, `OPENAGENTS_WORKSPACE_AGENTS_ENABLED=true`. Install the SDK extra with `pip install 'openagents[sdk]==0.9.3.post20' 'mcp>=1.15,<2'`. Select **Workspace agents · experimental** when creating a project. The detailed, security-sensitive setup is in [docs/openagents-integration.md](docs/openagents-integration.md).

- The opt-in **mirror** copies local project conversations and artifacts into private Workspace threads. Imports are untrusted and do not wake agents.
- The opt-in **experimental Workspace runtime** uses SDK joins, heartbeat and delivery polling and ONM messages in a private per-run thread. Agents are async tasks in one company process, with a shared powerful Workspace token; they are not independently isolated processes. The company engine makes the CEO's plan; specialists can address peers through targeted messages, while the coordinator manages review and finalization.
- The optional upstream UI patch adds a link to the separate founder console; it is **not** embedded management UI or SSO. Founder authentication and Workspace authentication are separate.
- A Workspace token has broad machine access and can impersonate human-looking metadata. Use a dedicated, trusted Workspace. Scopes restrict retrieval, not what an agent may disclose in its shared conversation.

## Organization and features

Founder is the final decision-maker. The seed roster comprises CEO, business strategist, researcher, product manager, UX designer, software architect, developer, copywriter, marketer, financial analyst, QA reviewer, project manager and legal/risk analyst. Profiles, models, goals, tool labels and knowledge scopes can be edited; the founder can add, pause or retire roles. Tool labels are not arbitrary shell or browser execution permissions.

Projects provide tasks, artifacts, QA notes, events and usage. Local runs include decision stances and may open founder approvals. Experimental Workspace runs record their actual messages, QA and final output; they do not yet implement all local decision and evolution features. QA is a model judgment, not a proof of accuracy. Token/time/turn/round checks reduce runaway work, but provider-reported usage and in-flight calls can exceed estimates; there is **no enforced monetary cap**. Sensitive external actions are not automatically executed.

## Repository and documentation

| Path | Purpose |
|---|---|
| `ai_company/core/`, `org/`, `runtime/`, `api/` | Company models, control plane, collaboration, SQLite, RAG, bridges and Workspace workers |
| `ai_company/ui/` | Separate Persian founder console |
| `agents/`, `knowledge/seed/` | Seed definitions and scoped knowledge |
| `integrations/openagents/network/` | Older SDK-network mod and adapter |
| `integrations/openagents/patches/` | Portable patches for the pinned official Workspace backend and UI |
| `scripts/workspace_real_pilot.py` | Real-provider Workspace pilot; records evidence but requires human review |
| `tests/` | Offline regression tests; simulated models are explicitly marked |

Guides: [architecture](docs/architecture.md) · [OpenAgents integration](docs/openagents-integration.md) · [operations](docs/operations.md) · [models](docs/models.md) · [agents](docs/agents.md) · [knowledge](docs/knowledge.md) · [API](docs/api.md) · [testing](docs/testing.md) · [acceptance](docs/acceptance-report.md) · [limits](docs/roadmap-and-limits.md) · [licences](docs/licenses.md) · [فارسی](docs/README.fa.md).

```bash
pip install -r requirements-dev.txt
python -m pytest tests -q
```

Project code is Apache-2.0; review [licences and model provenance](docs/licenses.md) for upstream and model dependencies. Docker/Compose definitions are provided but have not been verified in this sandbox.
