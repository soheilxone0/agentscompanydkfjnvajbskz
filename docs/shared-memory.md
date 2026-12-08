# Shared memory map and local source vault

The system now has two deliberately separate layers:

- **Vault / source of truth:** original uploaded knowledge files and their complete SQLite chunk index remain the authoritative documents. Search returns document, chunk and page references; project-scoped sources do not become company-wide automatically.
- **Memory map:** compact points for preferences, goals, decisions, policies, entities, project status, procedures, risks and metrics. Each point keeps its scope, confidence, evidence references, status, creator and revision history. It is an index of claims, not a replacement for the source document.

The local SQLite database is canonical, and the service also mirrors original files and memory-point Markdown into `COMPANY_MEMORY_VAULT_DIR` (`$COMPANY_DATA_DIR/vault` by default), under `documents/` and `memory-map/`. Set that path inside an Obsidian vault to let Obsidian Sync mirror the human-readable local files across devices. The mirror is currently **one-way**: edit/approve facts through the founder UI/API rather than editing Markdown and expecting the database to ingest it. Agents in the runtime retrieve approved company points and relevant project points on each turn. A normal agent turn may also save up to two source-linked project memory proposals from its response. Those are marked `candidate`; they are visible to the project team as unverified claims and cannot silently become company policy. A founder can approve, reject, revise, or explicitly promote a proposal to company scope. Revisions append a new version and retain the old point and its event history.

## Local MCP connector

A stateless Streamable HTTP MCP endpoint is available at `/mcp`. It exposes:

- `memory_search`: retrieve source-linked shared/project points.
- `vault_search`: query original document chunks and return citations.
- `memory_propose`: submit a project-scoped, source-validated memory candidate.

The MCP interface accepts the founder credential or the separately configured `COMPANY_MEMORY_CONNECTOR_TOKEN`. Prefer the limited connector token for external clients. It grants only these three MCP tools; it cannot call the founder-only approval, revision, project-control, native-app or other APIs. Keep the service on a private interface/network (for example, a Tailscale-protected host); do not expose it unauthenticated to the public Internet.

For an MCP client, configure the server URL as `https://<private-company-host>/mcp` and send `Authorization: Bearer <COMPANY_MEMORY_CONNECTOR_TOKEN>`. Configure the token in the MCP client's secret store, not in prompts or a checked-in config file. The service implements `initialize`, `tools/list`, and `tools/call` using MCP protocol version `2025-03-26`.

The founder-only REST endpoints support curation and integrations:

- `GET /api/memory/search?q=...&project_id=...`
- `GET /api/memory/pending?project_id=...`
- `POST /api/memory/points`
- `POST /api/memory/points/{memory_id}/approve` (`target_scope: "company"` promotes)
- `POST /api/memory/points/{memory_id}/reject`
- `POST /api/memory/points/{memory_id}/revise`
- `GET /api/memory/points/{memory_id}/history`

These APIs are authenticated with the normal founder token/session; MCP proposals cannot approve themselves. Use the existing SQLite-safe founder backup endpoint and back up the database and vault files. Local persistence is not protection from disk loss, ransomware, or operator deletion. This is a retrieval-and-curation memory system, not model fine-tuning; retrieval and stored notes do not guarantee perfect recall or correctness.
