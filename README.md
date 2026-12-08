# Ravinqa · راوینکا

A self-hostable control plane for an AI CEO and twelve configurable specialists, with a Persian founder console, scoped knowledge, projects, model configuration, budgets, audit and review. It integrates the **official [OpenAgents Workspace](https://github.com/openagents-org/openagents)** and its SDK; the repository also contains a separate local collaboration engine and an older SDK-network bridge.

> **Acceptance status: not yet proven.** The requested scenario requires a genuine model to staff at least five specialists, have them meaningfully disagree and directly discuss, respond to a critique, revise, undergo a QA re-review and report to the founder in the actual Workspace UI. In the latest Qwen 1.5B pilot eight CEO-proposed specialists spoke, but repeated an unsupported financial claim; the two artifact versions were identical and QA's approvals lacked valid quotations. The run failed its quality gate. The CEO output was visible in the official UI but repetitive and cut off. Deterministic mock tests are useful engineering tests, **not** evidence of real-model acceptance. See the [acceptance report](docs/acceptance-report.md) and [testing](docs/testing.md) for the actual evidence and limitations.

## Windows download (experimental)

A single-file Windows x64 build is available with its Persian instructions and SHA-256 checksums on the [GitHub Releases page](https://github.com/soheilxone0/agentscompanydkfjnvajbskz/releases). See the [Windows desktop guide](docs/windows-desktop.fa.md) for launch, authentication, data storage, licensing and limitations. The unsigned executable starts a local-only server, opens the browser, and displays a per-user randomly generated founder token; Python is not needed on the target machine. The default model is **simulated**. Workspace/PostgreSQL and any actual AI model are separate. The Windows build workflow verifies the binary on a hosted Windows runner; check the corresponding successful run and release notes rather than assuming compatibility with every Windows machine.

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

**Never run a local model before?** The [Persian zero-to-running guide](docs/agency-test-2026-11-27/setup-local-model.fa.md) walks through checking your GPU memory, installing Ollama, pulling a model sized for your card, connecting it in the console, and the one output-token setting a small local model needs. It also states which limits were removed (prompt size, connection drops, project budget) and which four still stop a run on purpose.

## Beginner setup and tools

For step-by-step Windows, Linux and NVIDIA GB10/DGX Spark setup, including an SSH tunnel from a Windows browser, see the [Persian beginner guide](docs/setup-windows-linux-gb10.fa.md). The in-product guide is at `/static/guide.html`. The visible product is branded Ravinqa; the independent upstream project and its licences remain credited in [licences](docs/licenses.md). The name has not been legally cleared.

Model presets include GapGPT, Kaya, distinct TokenRouter domains, OpenRouter, Ollama and other compatible services. Founder-initiated discovery can use the unsaved form's endpoint and key before a model is selected, or a destination-bound saved credential; a zero-price filter is based solely on current OpenRouter pricing metadata and is not a billing guarantee. A keyless connection check and explicit direct or local HTTP/SOCKS5 proxy routes can help distinguish network failures; they do not validate a model or account. TokenRouter has not been tested with a real account. Windows executable smoke tests use local models; actual Iranian-provider accounts and GB10 have not been tested.

The tools page separates public GitHub metadata/README research, read-only HTTP sources, and native applications. A founder can optionally install a checksum-pinned official Blender archive on supported platforms, register a trusted executable and explicitly grant particular agents. The CEO model must approve the pinned download manifest and the founder must also confirm; this is not a security audit and does not cover arbitrary downloads. A selected agent may propose a **small declarative primitive scene**, which runs with Blender only after explicit founder confirmation; outputs are a new `.blend` and PNG. This is not general Blender control or an OS sandbox. Unity registration is available, but editing/building Unity projects and licence activation are **not** implemented. Native execution is opt-in, requires authentication, and executes on the server, not the browser. See [native applications](docs/native-apps.md).

## One document to the CEO

In **تعریف شرکت**, select one document and press **ارسال به مدیرعامل و شروع کار**. This authenticated submission authorizes the CEO to reuse active specialists and create missing **virtual profiles** for the project. There is no fixed role-count cap; model output/context limits, configured turn/token/time budgets and host resources still limit feasible teams. Known-truncated or malformed plans fail rather than silently omitting roles. The CEO's selected roles, policy-added reviewers, blocked matches and model provenance are recorded; paused/retired exact-title matches are not automatically recreated. No per-role confirmation is needed. New profiles get default tool labels and shared/project knowledge, not arbitrary tools or agent-specific credentials. Creating a software profile does not hire a person or authorize external spending, publication, deletion or legal commitments; the founder remains in control.

There is no file-type allowlist: one extractor reads PDF (with OCR for scanned pages), DOCX, XLSX/XLSM, PPTX, images, audio and video metadata, ZIP contents, EML, notebooks, CSV/TSV, JSON/YAML/XML/HTML and plain text, and explains precisely when it cannot read something. Text is indexed up to the configured extraction limit (default **20 million characters**, with a default 20 MiB upload limit). Inputs longer than 12,000 characters give the CEO a labelled excerpt from the beginning and end for planning, not the full document. Search retrieves relevant chunks with PDF page references. The founder may separately start a budgeted, resumable document study for an authorized agent to send all extractable chunks in batches; recorded coverage is not proof of comprehension or accuracy. OCR is off unless an engine is configured (`COMPANY_OCR_PROVIDER`); see [knowledge](docs/knowledge.md). Extraction can still omit image-internal text, handwriting and complex tables. The original file is not retained: its extracted text is stored as project-scoped knowledge and an artifact, and sent to the configured model. A configured remote model or embedding service receives data; project participants may repeat it. **Generated role titles and missions persist in the company roster and can carry document details into later project prompts**; review them. The console defaults to the local **departmental** workflow; the separately selected experimental Workspace runtime uses the flat coordinator and is not the same departmental system. Broken opted-in Workspace configuration fails rather than falling back. Each submission creates a new project.

The local departmental path groups roles heuristically, assigns a unit manager, and passes approved outputs sequentially from strategy through research to content. Each stage is reviewed by the quality specialists, its manager and a different board reviewer; if no separate manager is available, a clearly labelled peer is used, and if none is available the handoff stops. Failures halt or request bounded revision. Unit rooms, recorded reporting lines, founder interventions, private agent consultations and reports are visible. These are model judgments, not a real organizational or security boundary; assignment may need human review.

Before gated work, active participants automatically take a visible, role-specific, model-scored readiness assessment if they lack a current pass. Its answers, sources and scores are inspectable; failed or interrupted attempts require a founder retry. This is not independent certification. A cold assessment normally uses two calls from the project budget; see [readiness](docs/readiness.md).

After projects, eligible participants can, **if budget remains**, select or remove predefined working practices using references to their own project messages. The CEO may also direct a limited number of catalogue-only practice changes for eligible reporting subordinates, with evidence and transactional checks. Changes and skipped attempts are visible and the latest change can be rolled back; this is not fine-tuning or verified improvement, and inactive agents do not learn in the background. See [self-improvement](docs/self-improvement.md).

The Persian **مصرف و محدودیت‌ها** page shows recorded per-agent chat usage, partial HTTP traffic and live approximate server-process CPU/RAM. Optional founder-set CPU/RAM, disk-free, 24-hour recorded-HTTP thresholds and defaults for new project budgets are persisted. Cooperative gates delay some new work; optional Windows Job/Linux delegated-cgroup hard limits are verified where supported. **Ollama and Workspace running independently are not included**, recorded HTTP is not an Internet bill, and hard memory limits can stop processes. See [operations](docs/operations.md#limits-and-monitoring) for setup and limitations.

## Shared memory map and document vault

The local runtime now provides an evidence-linked, founder-curated memory map in addition to full source-document retrieval. Agents can propose project memories; company-wide promotion requires founder approval. A restricted MCP HTTP connector (`/mcp`) exposes `memory_search`, `vault_search`, and `memory_propose` to other model clients; configure a separate `COMPANY_MEMORY_CONNECTOR_TOKEN`, keep the server behind a private network, and never give that token founder privileges. See [shared memory setup, scopes, tools and limitations](docs/shared-memory.md).

A wheel can also be built with `pip wheel --no-deps .` or installed with `pip install .`; it includes the console assets, seed knowledge and OpenAgents bridge/patch files. A source distribution additionally includes the guides, example configuration, Docker files, scripts, agent profiles and tests; runtime data and model weights are excluded. When running an installed wheel, set `COMPANY_DATA_DIR` and `COMPANY_AGENTS_DIR` to writable, private directories outside the Python installation, and provision `COMPANY_FOUNDER_TOKEN` as above. The optional Workspace and SDK remain separate services/dependencies.

## Official OpenAgents Workspace

The Workspace and PostgreSQL are **separate upstream services**, not included in the root Compose file. The integration was tested with upstream commit `c689995b05e9411ae148839763096807997d0b16` and SDK `0.9.3.post20`. Apply the provided upstream backend patch (required for canonical agent reply citations) and optional UI patch; run the official backend and frontend; configure a dedicated Workspace and machine token; then set `OPENAGENTS_WORKSPACE_ENABLED=true` and, for experimental agent execution, `OPENAGENTS_WORKSPACE_AGENTS_ENABLED=true`. Install the SDK extra with `pip install 'openagents[sdk]==0.9.3.post20' 'mcp>=1.15,<2'`. Select **Workspace agents · experimental** when creating a project. The detailed, security-sensitive setup is in [docs/openagents-integration.md](docs/openagents-integration.md).

- The opt-in **mirror** copies local project conversations and artifacts into private Workspace threads. Imports are untrusted and do not wake agents.
- The opt-in **experimental Workspace runtime** uses SDK joins, heartbeat and delivery polling and ONM messages in a private per-run thread. Agents are async tasks in one company process, with a shared powerful Workspace token; they are not independently isolated processes. The company engine makes the CEO's plan; specialists can address peers through targeted messages, while the coordinator manages review and finalization.
- The optional upstream UI patch adds a link to the separate founder console; it is **not** embedded management UI or SSO. Founder authentication and Workspace authentication are separate.
- A Workspace token has broad machine access and can impersonate human-looking metadata. Use a dedicated, trusted Workspace. Scopes restrict retrieval, not what an agent may disclose in its shared conversation.

## Organization and features

Founder is the final decision-maker. The seed roster comprises CEO, business strategist, researcher, product manager, UX designer, software architect, developer, copywriter, marketer, financial analyst, QA reviewer, project manager and legal/risk analyst. Profiles, models, goals, tool labels and knowledge scopes can be edited; the founder can add, pause or retire roles. Tool labels are not arbitrary shell or browser execution permissions.

Projects provide tasks, artifacts, QA notes, events and usage. Local runs include decision stances and may open founder approvals. Experimental Workspace runs record their actual messages, QA, final output and bounded reflection, but do not implement the full local decision/approval flow. QA and reflection are model judgments, not proof of correctness or improvement. Token/time/turn/round checks reduce runaway work, but provider-reported usage and in-flight calls can exceed estimates; there is **no enforced monetary cap**. Sensitive external actions are not automatically executed.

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

**Image and video:** with `COMPANY_MEDIA_ENABLED=true` and a ComfyUI server you run, an agent proposes a spec, the founder approves it, and the server builds the workflow. Output is a PNG (or an animated WebP for short videos) stored under `data/media-jobs/`. See [operations](docs/operations.md#media-studio-image-and-video). Tested only against a fake ComfyUI server; no real GPU run is claimed.

Guides: [architecture](docs/architecture.md) · [OpenAgents integration](docs/openagents-integration.md) · [operations](docs/operations.md) · [models](docs/models.md) · [agents](docs/agents.md) · [knowledge](docs/knowledge.md) · [API](docs/api.md) · [testing](docs/testing.md) · [acceptance](docs/acceptance-report.md) · [limits](docs/roadmap-and-limits.md) · [licences](docs/licenses.md) · [فارسی](docs/README.fa.md).

```bash
pip install -r requirements-dev.txt
python -m pytest tests -q
```

Project code is Apache-2.0; review [licences and model provenance](docs/licenses.md) for upstream and model dependencies. Docker/Compose definitions are provided but have not been verified in this sandbox.
