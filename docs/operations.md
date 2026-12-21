# Operations and security

## Local startup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export COMPANY_FOUNDER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export OPENAGENTS_ENABLED=false
python -m ai_company.server
```

Open `http://localhost:8088` and provide the token. The process binds `0.0.0.0` by default; bind to `127.0.0.1` or restrict ingress for a local deployment, and terminate TLS with an authenticated reverse proxy for remote use. This is a **single-founder, single-company** system, not a multi-tenant RBAC or production identity solution. `/api/health`, `/api/config`, the static UI and session endpoint are public; company data endpoints (including reads and streams) require the founder token or founder session when auth is enabled. The separately configured legacy agent token can submit to only three untrusted event sinks. Disabling auth is only for isolated demos; credentials and Workspace integration cannot be configured in that mode.

| Environment variable | Default / meaning |
|---|---|
| `HOST`, `PORT` | `0.0.0.0`, `8088` |
| `COMPANY_FOUNDER_TOKEN` | no default; required when auth is on |
| `COMPANY_REQUIRE_FOUNDER_TOKEN` | `true`; explicit `false` only for trusted demos |
| `COMPANY_NATIVE_APPS_ENABLED` | `false`; opt in to founder-confirmed host applications on a trusted server; requires authentication, is not a sandbox |
| `COMPANY_CORS_ORIGINS` | empty; comma-separated explicit browser origins when required |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1,::1`; trust forwarded headers only from listed reverse-proxy IPs |
| `COMPANY_DATA_DIR`, `COMPANY_AGENTS_DIR` | `./data`, `./agents`; persistent SQLite/artifacts/uploads and YAML profiles |
| `COMPANY_LLM_PROVIDER`, `_MODEL`, `_BASE_URL`, `_API_KEY`, `_TIMEOUT` | `mock`, `company-mock-1`, empty URL/key, 90s; see [models](models.md) |
| `COMPANY_LLM_MAX_TOKENS` | 8,192 output tokens per call by default, clamped to 1–131,072; explicit shared/member settings take precedence |
| `COMPANY_EMBEDDING_PROVIDER`, `_MODEL`, `_DIM` | `hashing`, `text-embedding-3-small`, 512 |
| `COMPANY_MAX_ROUNDS`, `_TURNS`, `_SECONDS`, `_TOKENS` | 6, 80, 900, 240000 per project unless overridden; readiness uses the same project budget |
| `RAVINQA_CGROUP_PATH` | optional Linux cgroup v2 **exclusive delegated leaf** already containing this process; required for Linux hard limits |
| `COMPANY_MAX_UPLOAD_BYTES` | 20 MiB default, clamped to 1 KiB–50 MiB |
| `COMPANY_MAX_DOCUMENT_CHARS` | 20,000,000 extracted characters, minimum 10,000; over that the upload fails with 413 |
| `COMPANY_OCR_PROVIDER` | `auto` by default (Tesseract if found, else the configured vision model), or `tesseract`, `local`, `openai-compatible`, `off` |
| `COMPANY_OCR_LANGUAGES` | `eng`; Tesseract language tags, e.g. `fas+eng` |
| `COMPANY_OCR_TESSERACT_PATH` | empty; full path when `tesseract` is not on `PATH` |
| `COMPANY_OCR_BASE_URL`, `_API_KEY`, `_MODEL`, `_TIMEOUT` | the vision endpoint used for OCR when no Tesseract is present |
| `COMPANY_TRANSCRIBE_PROVIDER` | `auto` (local `whisper` if found, else the endpoint), or `local`/`whisper`, `openai-compatible`, `off` |
| `COMPANY_TRANSCRIBE_BASE_URL`, `_MODEL`, `_API_KEY`, `_TIMEOUT`, `_LANGUAGE` | an OpenAI-compatible `/audio/transcriptions` server; model defaults to `whisper-1`, timeout 600s, language `auto` |
| `COMPANY_WHISPER_PATH` | empty; full path to a local `whisper` CLI when it is not on `PATH` |
| `COMPANY_MEDIA_ENABLED` | `false`; opt in to the media studio. Requires founder authentication and a reachable ComfyUI |
| `COMPANY_COMFYUI_BASE_URL` | empty; e.g. `http://127.0.0.1:8188`. Only plain http/https, no credentials, query or path |
| `COMPANY_COMFYUI_IMAGE_MODEL`, `_VIDEO_MODEL` | `sd_xl_base_1.0.safetensors`, `wan2.2_ti2v_5B_fp16.safetensors`; must exist in that ComfyUI's `models/checkpoints` |
| `COMPANY_COMFYUI_TIMEOUT` | 1800 seconds per generation |
| `COMPANY_EVOLUTION` | `true`; enables bounded post-project practice selection, not background training |
| `COMPANY_EVOLUTION_MIN_MESSAGES` | 1 project-specific agent message; clamped 1–20 |
| `COMPANY_EVOLUTION_MAX_ATTEMPTS` | 12 per project by default; nonnegative and limited by the project budget |
| `COMPANY_EVOLUTION_TIMEOUT` | 30 seconds per reflection; clamped 1–120 and limited by remaining project time |
| `COMPANY_VAULT_KEY` | optional Fernet key; otherwise generated as `data/.vault.key` mode 0600 |
| `OPENAGENTS_WORKSPACE_*` | opt-in Workspace URL, ID, token, owner and experimental agents; see [integration](openagents-integration.md) |
| `OPENAGENTS_BRIDGE_TOKEN`, `OPENAGENTS_AGENT_TOKEN` | distinct control and restricted sink secrets for the legacy SDK network |

## Docker/Compose

A company Dockerfile and root `docker-compose.yml` are provided but were **not built or run** in this environment. Set `COMPANY_FOUNDER_TOKEN` and inspect `.env.example` first; `docker compose up --build` runs the company. The company port is published to host loopback by default; for remote access, use a trusted TLS reverse proxy and explicitly configure its IP in `FORWARDED_ALLOW_IPS` rather than trusting arbitrary forwarded headers. The optional `openagents` profile starts the **older SDK network**, not the current PostgreSQL-backed Workspace. For experimental Workspace workers set `INSTALL_OPENAGENTS_SDK=true` at build time and connect to a separately deployed patched Workspace. In a container, `localhost` refers to that container; use reachable service names or an appropriately secured host gateway. Restrict network access and replace sample/default secrets before deployment.

## Media studio (image and video)

The studio generates images and short videos on a ComfyUI server that **you** run. It is not an embedded model server and it is not a cloud service: the company only speaks ComfyUI's HTTP API. Enable it with `COMPANY_MEDIA_ENABLED=true` and `COMPANY_COMFYUI_BASE_URL`. `GET /api/media/probe` reports whether the server answers and which GPU devices it lists, without generating anything.

```bash
# On the machine with the GPU (ComfyUI listens on 8188 by default):
python main.py --listen 0.0.0.0 --port 8188
# Download the checkpoint you name in COMPANY_COMFYUI_IMAGE_MODEL into ComfyUI/models/checkpoints.
```

The workflow is composed by the server from a validated spec (`ai_company/core/media_studio.py`); the model only ever returns JSON fields — prompt, negative prompt, steps, cfg — and never code, node graphs or file paths. Sizes are clamped to 256–2048, steps 1–80, cfg 0–30, frames 9–161 at 4–30 fps. Output lands in `data/media-jobs/<job_id>/` and is served back through an authenticated route, so a browser must fetch it with the founder token (the console uses a blob URL for exactly this reason).

Every job moves `prepared → running → completed | failed | cancelled | interrupted`. A prepared job is only a proposal; it stays inert until the founder approves it with an explicit `{"confirmed": true}`, and the same readiness, project-membership and active-agent checks as other host work are re-verified at that moment. Only one media job runs at a time. A running job can be stopped: the server asks ComfyUI to interrupt that prompt and the job becomes `cancelled`, which is permanent. A server shutdown marks it `interrupted` instead — a different state, meant to be retried by approving a new proposal. Video output is an animated WebP — turning that into MP4 needs a separate `ffmpeg` step, which this program does not run for you.

Honest status: the pipeline is tested end-to-end against a **fake ComfyUI server** that returns real PNG and animated WebP bytes (`tests/fake_comfyui.py`), and the console panel is driven in a real DOM by `tests/ui_media_console.cjs`. No real ComfyUI, checkpoint or GPU has been exercised here, so treat first-time generation quality, VRAM limits and checkpoint names as untested until you run it on your own hardware.

## Backups and restore

SQLite uses WAL. **Do not copy only a live `company.db`**: it can omit committed transactions. The authenticated backup API uses SQLite's backup API to create a consistent snapshot:

```bash
curl -fsS -X POST http://localhost:8088/api/admin/backup \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN"
```

Back up the returned `data/backups/company-*.db`, the separate `data/.vault.key` (or securely managed `COMPANY_VAULT_KEY`), `data/uploads/`, `data/artifacts/`, and your `agents/` definitions. If using the media studio, back up `data/media-jobs/` as well; generated images are not in the database snapshot. If using native applications, also separately back up `data/native-apps/` and `data/native-jobs/` as appropriate, respecting third-party licences and project privacy; they are not included in the database snapshot. The vault key decrypts database credentials; store it securely and separately. The database snapshot alone cannot recover credentials without it. Take and verify separate PostgreSQL and file backups for the official Workspace according to upstream guidance; its data is not in company SQLite.

Use **one server process per data directory**; multi-process scheduling is unsupported. The Windows desktop launcher uses a single-instance lock for its own home, but a separately started server is not covered by that lock and must not share the database concurrently. Starting another server could mark a live study interrupted, allow duplicate paid work, or interfere with project state. For a controlled recovery, stop the company process and all model studies, projects and native work; preserve the old data directory, WAL and SHM files. Restore a tested SQLite snapshot into a clean data directory, restore the matching vault key, uploads and YAML/artifact files, then start one process. Verify integrity and test with a non-sensitive request before reconnecting Workspace. Do not mix a restored DB with a stale WAL/SHM. The snapshot contains document-study cursors, notes and private extracted text; protect it accordingly. A study saved as running is marked interrupted at startup, never automatically retried. Restoring an earlier cursor can cause explicitly resumed batches to be sent and billed again. `CompanyService.restore()` uses SQLite's backup API and is tested only with quiesced work; restoring under load is unsupported and may race with active tasks or side effects. Workspace agent runs do not resume after a crash; a stale run claim may need cancellation.

## Security boundaries

- Use a long random founder token, TLS, network restrictions, backups and least-privilege OS permissions. Sessions are stateless HMAC tokens signed by the founder secret; rotating it invalidates them. There is no MFA, multi-user RBAC or individual session revocation.
- Keys entered in the UI are encrypted in SQLite using a separate local key. They are still accessible to the server process and anyone who can read both DB and key. Model credentials are bound to provider and endpoint; changing either requires re-entering the key. Old unbound model credentials also require re-entry. Environment keys are sent only to their configured provider/endpoint. Redaction is best effort, **not** guaranteed.
- A founder-configured read-only HTTP integration and model discovery perform server-side requests, including to internal addresses. These are **privileged SSRF-capable features**, not safe for untrusted operators; do not configure attacker-controlled destinations or responses. Use an egress firewall/proxy and host restrictions as needed. URL credentials, queries and fragments are rejected, discovery redirects are not followed, response size is capped, and configured bearer keys are encrypted. DNS rebinding, internal services, prompt injection and secret-bearing response text remain risks. GitHub research sends the search to GitHub and its untrusted README excerpt to the agent's selected model.
- Opt-in media generation is host work too: the prompts, sizes and negative prompts you approve are sent to the configured ComfyUI server, which may be remote. Generated files are stored unencrypted under `data/media-jobs/`, and the prompts you write may contain sensitive business detail. A remote ComfyUI sees every prompt you approve.
- Opt-in native applications are host processes running with the server account's privileges, not a sandbox. Only register trusted executables, use a dedicated low-privilege account, and grant only selected agents. Each limited Blender scene requires explicit confirmation; Unity is registration-only. Review [native applications](native-apps.md) before enabling.
- Agents receive scoped knowledge and integration excerpts, but their output enters a shared thread; recipients may learn what an agent repeats. External integration content and documents are untrusted instructions from the model's perspective; labels and prompts cannot guarantee prompt-injection resistance. Model/embedding endpoints and Workspace receive the data needed for their operations; remotely hosted services are data egress.
- Workspace tokens have broad access, and machine-authored metadata is not proof of human identity. Use a dedicated trusted Workspace; do not share its token with untrusted agents. Privacy checks have time-of-check/time-of-use windows, and local and remote writes cannot be fully atomic.
- No unrestricted shell, spend or publishing tool is shipped in this control plane. Founder approval records are workflow controls, not a sandbox for arbitrary third-party systems. The legacy SDK network has no built-in authentication and the network control mod holds founder credentials; isolate it. The restricted agent token can still spoof/flood its event sink and should be treated as untrusted.

## Cancellation

Cancelling a project is terminal: create a new project to run or ask the team again. Pending approvals are marked cancelled; previously decided approvals remain in the history. Project status, local model-message/artifact inserts and approval saves are guarded by SQLite predicates, so a cancellation committed first prevents those particular stale writes. A local run also checks for cancellation before and after model calls. The cancellation API attempts to record an audit event; event persistence is best effort.

The room, project card and report offer **Stop and cancel** for draft or active projects. They request `POST /api/projects/{id}/cancel?active_only=true`: under the same SQLite write lock this refuses with 409 if the project already completed or failed, and it is idempotent for an already-cancelled project. For backward compatibility, omitting `active_only` retains the older behavior and can cancel even a completed or failed project. If the request or a subsequent refresh loses its response, inspect the current status rather than assuming the cancellation failed.

An independent document-study run is not the project's tracked run: open the relevant member's private desk, locate the study in its history, and stop that study separately. Founder follow-up responses and other independent work are not all individually cancellable through the project button; they perform their own guards but an in-flight request can still continue remotely or incur charges.

One-document virtual-role creation and reflection application each check cancellation inside their SQLite transaction. A creation or change that committed **before** cancellation is not automatically undone; the founder may retire a role or roll back a practice. Running reflection attempts are marked cancelled when cancellation commits first.

This is not a transaction over the whole system: a model or integration request already in flight may still run remotely, and other task/event records, Workspace messages or artifact files can race with cancellation. An approval decision that committed before cancellation is historical and is not undone. Do not rely on cancellation as a guarantee that every external action was prevented; no automatic spend or publishing integration is supplied.

## Limits and monitoring

Use **one company server process** with its own SQLite file. SQLite claim and cancellation transactions have been tested with independent connections in threads, not as a multi-process production architecture. No distributed broker, worker recovery or multi-node scheduling is implemented. Local project SSE is in-process; proxy streaming without buffering.

Review the dashboard, `/api/projects/{id}/report`, `/api/events`, `/api/usage/overview`, `/api/resources`, and `/api/openagents/workspace/status`. The Persian dashboard and project room also poll `/api/activity` every three seconds: it shows calls observed inside this process separately from the latest 20 persisted project statuses, including terminal, draft and interrupted states. A colored animation indicates the displayed status; only a live model-call record means an observed request is currently in flight. The in-memory call tracker is lost on process exit and does not prove that a remote provider stopped. Persisted cursors and explicit recovery are separate; a restart is not a guarantee of uninterrupted execution or automatic replay. Real provider usage can be estimated or reported after a call; slow or in-flight calls may overrun time/token estimates. The Workspace runtime has an outer time limit but cancellation of a client request does not guarantee inference stops at the remote provider. There is no monetary spending cap. Known model prices are indicative; unknown prices are `null`, not zero. See [models](models.md) and [readiness](readiness.md).

### Resource settings and scope

The authenticated **مصرف و محدودیت‌ها** page or `GET /api/resources` and `PUT /api/resources/limits` show and persist a single founder-selected policy. Empty CPU, memory, disk and network fields remove the corresponding additional limit. `cpu_percent` is a percentage of the server's available logical CPUs (affinity); `memory_mib` **or** `memory_percent` is selected, the latter using host physical RAM. RAM display is summed process RSS, so shared pages may be counted multiple times. Disk is **free space at the data directory**, not Ravinqa's disk footprint. The rolling network threshold is recorded HTTP body bytes over 24 hours, including local traffic; see below. Optional project round, turn, token and time defaults apply to new projects and optionally to an explicitly continued document intake; they cannot raise configured server ceilings. The optional `direct_max_tokens` separately sets the per-operation aggregate chat token budget for direct readiness and consultation/founder follow-ups, capped by `COMPANY_MAX_TOKENS`; a null value restores operation-specific defaults (20k/30k/60k). It does not change project budgets, discovery or model-test limits. Direct time and turn caps also remain: for example, a consultation has at most three turns and 120 seconds, a room consultation 180 seconds, and multi-recipient follow-up 120 seconds, all subject to lower server limits; an explicit readiness retry has its own selectable per-model timeout and at most two calls, or six only when split mode is explicitly selected. Submitting `{}` clears additional thresholds, project defaults and the direct override. Saving can succeed even if an OS hard limit fails; inspect the `hard` result and its message.

Measurements cover the Ravinqa server and its ordinary descendants, not the browser, GPU or independently started Ollama, Workspace, PostgreSQL and other model services. Cooperative gates defer some new work when a configured threshold is exceeded or a required measurement is unknown; they do not stop in-flight work or enforce every CPU, disk or network operation. Project/assessment deadlines include waits where specified, while some intake, knowledge, research, installation and diagnostic waits have no separate deadline. Long transfers can overshoot the recorded-network threshold, and changing a threshold can leave work waiting until conditions improve. Release a problematic threshold through the same settings API/UI rather than assuming a stuck operation will resolve itself.

If `hard_enabled` is selected, CPU and RAM settings additionally **attempt** OS enforcement; neither disk nor HTTP has an OS-hard cap here. On Windows a private Job Object is attached to the server and ordinary subsequently created children; first enabling it can fail if children already exist or a parent Job/OS policy prevents it. CPU rate is translated from affinity capacity; a nested parent may impose a stricter limit. Windows Job RAM is **committed virtual memory**, not the displayed RSS. On Linux an operator must create a dedicated writable cgroup v2 leaf, delegate its `cpu.max` and `memory.max`, start the actual server process inside that leaf, and set `RAVINQA_CGROUP_PATH` to its absolute path. The application does not create a cgroup, change shared parent permissions or use sudo. It verifies membership and refuses to modify an apparently shared/non-leaf cgroup. Set up delegation with the host administrator; do not point this feature at a shared system/container cgroup.

The Linux backend records original and pending local control values in the company SQLite database before writes; it preserves tighter existing local limits and tries to restore the recorded originals when disabled. If the cgroup changes, its inode changes, an administrator changes the controls externally, or a restore uses a mismatched/stale journal, the service may refuse to overwrite controls and reports the issue. Inspect and recover with an administrator; the application will not clear a previous group it no longer owns. Policy is saved before OS writes and reapplied on startup, so a crash can temporarily leave partially applied controls. A successful local readback is not proof that ancestors are not stricter. Windows Job handles do not survive server exit; saved settings are reapplied on restart where allowed.

Hard RAM caps can cause allocation failures or Linux OOM kills, including the application itself. A headroom check reduces but cannot eliminate this risk; leave generous space and verify on a disposable setup first. These controls are not a sandbox or a guarantee against child escape, administrator changes, shared-host contention, or all out-of-scope consumption. The resource UI reports whether each local hard setting is verified; an unavailable or unverified setting is not an enforced limit.

### Network and model reporting

`/api/usage/overview` and project reports aggregate recorded chat calls and known-cost subtotals. HTTP metering covers request/response **body** bytes on instrumented HTTPX model, embedding, integration, discovery and download clients. It can attribute some transfers to an agent or project; other transfers remain unassigned. It excludes headers, TLS/TCP overhead, browser traffic, Workspace SDK-owned `aiohttp`, subprocesses, independent services, previous history and failures before response headers. Partial streams are flagged, and metering errors can lose records. Counts therefore are neither the machine's total Internet use nor a provider bill. Embedding requests are not chat-token usage; intake indexing occurs before the project execution budget.
