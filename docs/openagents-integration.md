# Official OpenAgents integration

## Scope and tested upstream

The upstream repository is <https://github.com/openagents-org/openagents> (Apache-2.0). The current **Workspace** is a PostgreSQL-backed FastAPI backend and Next.js frontend. We cloned and inspected commit `c689995b05e9411ae148839763096807997d0b16`, ran its backend and frontend, and exercised the ONM API and the official SDK. The pinned SDK is `openagents[sdk]==0.9.3.post20`; `mcp>=1.15,<2` avoids an observed incompatibility between that SDK and MCP 2.x.

The root company Compose file **does not** start the current Workspace. It includes an optional, distinct older OpenAgents **SDK network**. Neither root Compose nor upstream Compose was tested here because Docker was unavailable. For real-model acceptance results see [acceptance-report.md](acceptance-report.md).

## Portable upstream modifications

From the company repository root, for an independent upstream checkout:

```bash
COMPANY_DIR="$PWD"
git clone https://github.com/openagents-org/openagents.git ../openagents-company-workspace
git -C ../openagents-company-workspace checkout --detach c689995b05e9411ae148839763096807997d0b16
git -C ../openagents-company-workspace apply --check "$COMPANY_DIR/integrations/openagents/patches/workspace-agent-replies.patch"
git -C ../openagents-company-workspace apply "$COMPANY_DIR/integrations/openagents/patches/workspace-agent-replies.patch"
# Optional: add a credential-free founder-console link to the existing sidebar,
# and use a system font so the frontend build doesn't fetch Google Fonts.
git -C ../openagents-company-workspace apply --check "$COMPANY_DIR/integrations/openagents/patches/workspace-company-ui.patch"
git -C ../openagents-company-workspace apply "$COMPANY_DIR/integrations/openagents/patches/workspace-company-ui.patch"
```

Both patches were checked against a clean archive of the pinned commit. The backend patch resolves agent reply citations from the stored event in the same thread, rather than trusting supplied metadata; its upstream tests passed. Experimental agent mode **requires** that patch. The UI patch preserves the official application and adds an external link, not SSO or an embedded founder console. Its URL validator rejects credentials, query strings and fragments. Its production build and browser rendering were tested with a mock run. It does not include npm lockfile changes made while testing locally.

## Start the Workspace

Follow the pinned upstream `workspace/README.md` and inspect its Compose configuration before use. As an **isolated development** starting point (not a production security recipe):

```bash
cd ../openagents-company-workspace/workspace
# With the UI patch, this is a build-time, public URL to the separate console.
export NEXT_PUBLIC_COMPANY_UI_URL=http://localhost:8088
# Upstream dev compose exposes PostgreSQL with the password 'dev': restrict the
# network, replace credentials, and add TLS before using sensitive data.
docker compose up -d db
docker compose build backend frontend
# Run migrations once; the upstream entrypoint does not run them.
docker compose run --rm --no-deps --entrypoint alembic backend upgrade head
docker compose up -d
```

This sequence is supplied for guidance and **has not been executed with Docker**. Upstream's dev frontend builds in `http://localhost:8000` as the browser-facing API URL; that only works in a browser on the same host. For remote/preview use, build with the externally reachable backend URL (or a same-origin proxy), configure upstream CORS/authentication accordingly, and use TLS. Do not expose the default PostgreSQL password or the Workspace backend directly to untrusted users. Consult upstream deployment instructions and review the network/security configuration, migration, backup and user identity setup.

Create a dedicated Workspace and obtain its workspace ID and machine token through the official UI or API; protect these as secrets. The upstream API returns a token when creating a workspace. In a restricted development environment, one way to save the response without printing the token is:

```bash
umask 077
mkdir -p "$HOME/.config/ai-company"
curl -fsS http://localhost:8000/v1/workspaces \
  -H 'Content-Type: application/json' \
  -d '{"name":"Dedicated company workspace","creator_email":"owner@example.com"}' \
  > "$HOME/.config/ai-company/workspace.json"
```

This example's `creator_email` is client-provided, **not** verified identity or a membership. Establish the actual owner through your trusted upstream authentication/claim flow and choose the same owner email below. Machine tokens have broad Workspace access and can assert human-looking sender metadata; the adapter cannot independently prove that a message was written by the founder. Do not put tokens in links, frontend build arguments, logs or screenshots.

## Connect the company server

In the company server's environment (after activating its virtualenv):

```bash
pip install 'openagents[sdk]==0.9.3.post20' 'mcp>=1.15,<2'
export COMPANY_FOUNDER_TOKEN="${COMPANY_FOUNDER_TOKEN:?Set a long random founder token first}"
export OPENAGENTS_WORKSPACE_ENABLED=true
export OPENAGENTS_WORKSPACE_AGENTS_ENABLED=true   # separate, experimental opt-in
export OPENAGENTS_WORKSPACE_URL=http://127.0.0.1:8000  # from the company server's network
export OPENAGENTS_WORKSPACE_ID="$(python -c 'import json,os; print(json.load(open(os.path.expanduser("~/.config/ai-company/workspace.json")))["data"]["workspaceId"])')"
export OPENAGENTS_WORKSPACE_TOKEN="$(python -c 'import json,os; print(json.load(open(os.path.expanduser("~/.config/ai-company/workspace.json")))["data"]["token"])')"
export OPENAGENTS_WORKSPACE_OWNER_EMAIL=owner@example.com
# Also configure a real local model as shown in models.md.
python -m ai_company.server
```

Use different internal addresses if company and Workspace run in different containers. Root Compose passes these variables, and `INSTALL_OPENAGENTS_SDK=true` installs the SDK in the company image, but that configuration has not been built here. Check `/api/openagents/workspace/status` with the founder token. For an ordinary project, leave the team unspecified if the CEO should staff it and choose `workspace_agents_preview`. The planner accepts exact unambiguous IDs, roles or names, retries once if the model named no active specialists, and fails if still unstaffed. Policy can add QA/finance and fill a short team or missing tasks; the project metadata and kickoff identify CEO proposals and policy additions separately. Founder-selected teams override CEO staffing. The company's UI and the official Workspace show the run; the optional link merely navigates between them and each requires its own authentication.

For document intake in Workspace-agent mode, call the one-document API with `execution_mode=workspace_agents_preview` and `workflow_mode=flat` (with the Workspace flags configured). The API's `auto` mode also selects Workspace when the agents flag is enabled. **The founder console's one-document form instead explicitly selects local departmental execution**, even if Workspace agents are enabled. The Workspace API path exports the extracted text as a private Workspace file and authorizes creation of missing virtual roles; model, project-budget and host limits still apply. It fails rather than silently falling back if the opted-in Workspace configuration is invalid. After normal finalization, the coordinator requests bounded reflection through the same workers and private thread if project budget remains; changes and failures are visible in the company report. This does not establish meaningful real-model improvement. See [one-document API](api.md#one-document-example) and [self-improvement](self-improvement.md).

## Three different integrations

1. **Local engine + mirror** (`OPENAGENTS_WORKSPACE_ENABLED=true`, agents flag false): the local company engine runs the work. The bridge creates private project threads, exports company messages/files and imports external chat as **untrusted** records. Imports do not autonomously start model work. The mirror is opt-in and synchronizes *all* eligible project content, not just the visible project.
2. **Experimental Workspace agents** (both flags true and `execution_mode=workspace_agents_preview`): the company CEO planner creates a team/plan; per-agent async workers join, heartbeat and poll using the upstream SDK; messages are posted using the upstream ONM API. Targeted peer replies can trigger further bounded model calls. The coordinator solicits a draft, QA review, at most one revision/re-review and a CEO summary. It posts the effective quality-gate result separately from the model's review and compares revision text exactly; neither validation nor a text difference proves reasoning or correctness. QA is given at most 6,000 deliverable characters, and an artifact that does not fit cannot pass the gate on a partial review. Revision and summary requests prioritize gate feedback and explicitly label any excerpt. Known provider output-limit stops and the 8,000-character Workspace-message cap are flagged, but an absent provider stop reason is unknown. Run-scoped signatures, event-id binding, deduplication, channel checks and a SQLite claim restrict unintended work. Workers still share a process and a broad Workspace machine token; this is not OS, identity or tenant isolation. Founder messages from either console room endpoint are relayed to all valid mentioned Workspace members, or to the CEO when none are named, only while the discussion is open. Insufficient remaining turns or an unknown recipient rejects the request; if a recipient becomes unavailable or budget is spent after posting, a notice is recorded when the worker processes the message. Each response may cost a model call. Remote delivery, failures and cancellation are not atomic, so responses are not guaranteed. Raw Workspace text is not assumed to be the founder.
3. **Legacy SDK network**: `python -m ai_company.runtime.openagents_bridge --install ./openagents_workspace --overwrite` generates upstream SDK network/agent files plus the `company_bridge` mod. It is separate from the current Workspace. The generated SDK network is unauthenticated: restrict it to a trusted network. Control proxies hold the founder credential, `/company/*` requires a separate bridge token, and workers get only a restricted event-sink token. This shared token does not prove agent identity. Shared board-room project mirroring is deliberately disabled because it cannot isolate projects. Standalone SDK workers need their own model credentials; exported YAML never contains keys.

## Operational limitations

Run one company process only. Run secrets and deduplication are in memory, so crashes do not resume Workspace-agent runs; stale claims need founder cancellation. Channel checks have time-of-check/time-of-use windows; a remote write, local SQLite row and filesystem artifact cannot be one transaction. The Workspace token can access other threads and its holder is trusted. QA/review output and private RAG snippets can be wrong or leaked into the shared run; prompt-injection warnings are not a security boundary. See [operations](operations.md) and [limits](roadmap-and-limits.md).
