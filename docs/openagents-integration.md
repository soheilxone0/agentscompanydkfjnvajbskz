# OpenAgents integration (what is real, what was verified)

The brief required OpenAgents to be the **base**, not an inspiration. This is exactly how it is used.

## 1. Upstream project

- Repo: `https://github.com/openagents-org/openagents` (Apache-2.0)
- Version verified locally: **`openagents 0.9.3.post20`** (`pip install "openagents[sdk]"`)
- Installed and run with the official CLI: `openagents --no-banner network start <workspace>`
- Studio is launched with the official CLI: `openagents studio --host localhost --port 8700
  --studio-port 8050` (frontend on :8050, connected to the network on :8700). The first launch
  installs the studio package (`npm install` + webpack dev server), so it needs network access once.

## 2. What is taken from OpenAgents (not reimplemented)

| Capability | Where it comes from |
|---|---|
| Agent network + topology + transports (HTTP 8700 / gRPC 8600) | `openagents.sdk.network.AgentNetwork`, `sdk.topology` |
| Event bus, mod pipeline, event gateway | `openagents.sdk.event_gateway`, `event_processor` |
| Thread messaging mod (channels, threads, DMs, reactions) | `openagents.mods.workspace.messaging` |
| Project mod (templates, lifecycle, artifacts) | `openagents.mods.workspace.project` |
| Agent runtime (`CollaboratorAgent`, triggers, `send_channel_message`) | `openagents.agents.collaborator_agent` |
| Studio UI | served by the HTTP transport |
| Network config schema, mod loader, adapters | `openagents.utils.mod_loaders`, `sdk.base_mod`, `sdk.base_mod_adapter` |

## 3. What this repository adds (as modular extensions)

1. **`network.yaml` generation** — `ai_company/runtime/openagents_bridge.py` renders the live roster
   into a real OpenAgents workspace (`network.yaml`, `agents/<id>.yaml`, `mods/company_bridge/`).
2. **`company_bridge` network mod** (`integrations/openagents/network/mods/company_bridge/mod.py`)
   - mounted on the network's own aiohttp app (router if unfrozen, middleware otherwise — verified
     against a running 0.9.3 network),
   - exposes `GET /company/state`, `GET /company/agents`, `POST /company/announce`,
     `POST /company/agent_message`,
   - handles `company.announce` / `company.*` events on the OpenAgents bus,
   - mirrors board-room channel messages back into the company transcript.
3. **`company_bridge` agent adapter** (`.../adapter.py`) — tools for every OpenAgents agent:
   `company_state`, `report_to_company`, `ask_colleague`; auto-announces on connect.
4. **The company layer** (this repo): CEO planning, multi-round orchestration, budgets, knowledge
   scopes, evolution, approvals, dashboard. It does **not** re-implement messaging, projects or
   transports — those stay in OpenAgents.

## 4. Verified end-to-end (real run, not a mock)

```bash
# 1. start the company control plane
python -m ai_company.server                      # :8088

# 2. generate + install the OpenAgents workspace from the live roster
python -m ai_company.runtime.openagents_bridge --install ./openagents_workspace --overwrite

# 3. run the official network
openagents --no-banner network start ./openagents_workspace
```

Observed output (abridged):

```
INFO  Successfully loaded local mod: ./company_bridge
INFO  company_bridge bound to network ai-company-1 (company api: http://localhost:8088)
INFO  Loaded 4 network mods: ['./company_bridge', 'openagents.mods.workspace.default', …]
INFO  HTTP transport: Studio frontend enabled at /studio
INFO  company_bridge routes installed via middleware: GET /company/state, GET /company/agents,
      POST /company/announce, POST /company/agent_message
INFO  Started TransportType.HTTP transport on 0.0.0.0:8700

$ curl localhost:8700/company/state        → {"company": {"name": "AI Company OS", …}}
$ curl -X POST localhost:8700/company/announce -d '{"text":"Pilot approved"}'
  → {"ok": true, "channel": "board-room"}
$ curl -X POST localhost:8700/company/agent_message -d '{"agent_id":"ceo","text":"Top risk this week?"}'
  → {"message": {"sender_id": "ceo", "text": "Ava: - Budget guardrail: nobody spends …"}}
$ curl localhost:8088/api/openagents/status → {"reachable": true, "network": {"network_id": "ai-company-1", …}}
```

Round trip, verified end to end (`announce` → OpenAgents bus → company API):

```
$ curl -X POST localhost:8700/company/announce -d '{"text":"Round trip verified","channel":"board-room"}'
{"ok": true, "channel": "board-room", "mirrored": true, "relayed_to_company": true, "delivered": true}
$ curl "localhost:8088/api/events?limit=1"
{"type":"openagents.message","message":"openagents: Round trip verified ..."}
```

Three findings from that run (kept honest, they are upstream behaviour):

- **Upstream skips the mod that sourced an event** (`sdk/event_processor.py`: *"Skip processing if
  this mod is the source"*). Our first version sourced the announce from the bridge itself, so its
  own `company.*` handler could never fire. The route now relays to the company API directly and
  then asks the network to carry the announcement to channel members.
- **`POST /api/send_event` validates agent secrets**, so mods cannot impersonate agents through the
  HTTP API. The bridge therefore uses `network.process_event` (the documented internal path that
  bypasses authentication) and the bridge endpoints, never forged secrets.
- **OpenAgents freezes its aiohttp router** before serving, so the mod's routes are registered right
  after startup; the frozen case is handled with an aiohttp middleware (tested on aiohttp 3.14.5).

## 5. Studio

```bash
openagents --no-banner network start ./openagents_workspace     # network + API on :8700
openagents studio --host localhost --port 8700 --studio-port 8050 --no-browser   # Studio UI
# → http://localhost:8050
```

The network's own HTTP app meanwhile serves a small company page on <http://localhost:8700/> with
the live company state, and `/company/*` endpoints as shown above.

With Studio open, connect agents
(`openagents agent start ./openagents_workspace/agents/ceo.yaml`), and talk to your staff there.
The same agents remain visible in the company console, because the bridge mirrors channel traffic
and exposes the company state over the network's HTTP app.

## 6. Honest limitations

- OpenAgents' `CollaboratorAgent` needs a real LLM key to produce non-trivial replies; with no key
  the company console (which defaults to the deterministic mock) is the way to exercise the system.
- The message `secret` mechanism means the bridge cannot impersonate arbitrary agents via
  `/api/send_event`; that is by design and not worked around.
- Only the HTTP transport is used by the bridge; gRPC stays available for agents as shipped upstream.
