# Operations: self-host, Docker, backups, monitoring, security

## 1. Local run

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m ai_company.server            # 0.0.0.0:8088
```

Environment (all optional):

| Variable | Default | Meaning |
|---|---|---|
| `HOST` / `PORT` | `0.0.0.0` / `8088` | API + UI bind |
| `COMPANY_DATA_DIR` | `./data` | sqlite, artifacts, uploads |
| `COMPANY_AGENTS_DIR` | `./agents` | where evolved YAML is written |
| `COMPANY_SEED_KNOWLEDGE` | `./knowledge/seed` | shipped knowledge corpus |
| `COMPANY_LLM_PROVIDER` / `_MODEL` / `_BASE_URL` / `_API_KEY` | `mock` | model backend |
| `COMPANY_EMBEDDING_PROVIDER` | `hashing` | `hashing` or `openai` |
| `COMPANY_MAX_ROUNDS` / `_MAX_TURNS` / `_MAX_SECONDS` / `_MAX_TOKENS` | 6 / 48 / 900 / 240000 | run budgets |
| `COMPANY_EVOLUTION` | `true` | enable self-improvement |
| `COMPANY_REQUIRE_FOUNDER_TOKEN` / `COMPANY_FOUNDER_TOKEN` | `false` / `local-founder` | founder gate |
| `OPENAGENTS_BASE_URL` | `http://localhost:8700` | bridge target |
| `COMPANY_CORS_ORIGINS` | `*` | comma-separated allow-list |

## 2. Docker

```bash
docker compose up --build          # company API + UI on :8088
# optional: OpenAgents workspace on :8700 in a second container/service
```

`docker-compose.yml` mounts `./data` so the company survives restarts, and passes the model
variables through from your shell or an `.env` file (see `.env.example`).

## 3. Backups and restore

- The whole company is `data/company.db` (WAL mode). `POST /api/admin/backup` takes a **consistent**
  snapshot with the sqlite backup API (a plain file copy can miss committed WAL data) and writes
  `data/backups/company-<timestamp>.db`.
- Restore while running: `service.restore(Path("data/backups/…db"))`, or copy the file over
  `data/company.db` while the service is stopped. A round-trip is covered by a test.
- Artifacts are mirrored as Markdown in `data/artifacts/`; agent definitions in `agents/*.yaml`
  (commit them to git — that is the org's audit trail).
- Suggested schedule: `cp data/company.db data/backups/$(date +%F).db` nightly, keep 30.

## 4. Monitoring

| What | Where |
|---|---|
| Live company activity | UI *Dashboard* (SSE feed) or `GET /api/stream` |
| Health | `GET /api/health` (provider, agents, projects, data dir) |
| Counts, usage, cost | `GET /api/dashboard` → `counts`, `usage` |
| Per-project trace | `GET /api/projects/{id}/report` (events, usage, conflicts) |
| Audit of everything | `GET /api/events?limit=1000` |
| Agent self-changes | `GET /api/evolution` |
| OpenAgents network | `GET /api/openagents/status` |

Failures are events too (`project.failed`, `openagents.*`); the dashboard surfaces error events.

## 5. Security checklist before exposing the API

1. `export COMPANY_REQUIRE_FOUNDER_TOKEN=true` and a long random `COMPANY_FOUNDER_TOKEN`.
2. Put the API behind TLS (reverse proxy); set `COMPANY_CORS_ORIGINS` to your UI origin.
3. Keep `data/` and `.env` out of git (`.gitignore` already does).
4. Use local models (Ollama/vLLM) if customer data must not leave the host.
5. Optionally exchange the static token for a short-lived one:
   `POST /api/auth/session` → `{"token": "…"}` (HMAC-signed, expiring, accepted as `X-Founder-Token`).
6. Review `policies.founder_approval_required_for` in the company profile
   (`publish`, `spend`, `delete_data`, `hire`, `fire`).
7. Audit: every sensitive action, approval and decision is persisted; back up before upgrades.

## 6. Scaling notes

- One process handles a small company comfortably. For more parallel projects, run several API
  instances against the same sqlite file only for read-mostly workloads; otherwise move to Postgres
  (the `Database` class is the only place that touches SQL).
- SSE connections are stateless; put a proxy that does not buffer (`X-Accel-Buffering: no` is set).
- Heavy LLM loads should be offloaded to a model server (vLLM) with its own concurrency limits;
  the engine already serialises turns per project.
