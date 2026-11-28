# Model and embedding configuration

The default `mock` provider produces deterministic simulated output for tests and demos. It is **not** evidence of independent AI reasoning. A failed real provider is reported as an error, not silently replaced with mock.

| Provider | Endpoint |
|---|---|
| `openai-compatible` and aliases | Explicit `/v1` base URL for Ollama, llama.cpp, vLLM, etc. |
| `ollama` / `local` | Defaults to `http://127.0.0.1:11434/v1` on the **server's** network |
| `openai` | Defaults to OpenAI's endpoint if no base URL is given |
| `anthropic` / `claude` | Defaults to Anthropic's endpoint; key required |
| `mock` | Deterministic offline simulator |

## Local OpenAI-compatible server

Install your model server and a suitably licensed model separately. For example, once Ollama is running and the model is installed:

```bash
export COMPANY_FOUNDER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export COMPANY_LLM_PROVIDER=openai-compatible
export COMPANY_LLM_BASE_URL=http://127.0.0.1:11434/v1
export COMPANY_LLM_MODEL=llama3.1:8b
# Optional, only if the service needs a bearer key:
# export COMPANY_LLM_API_KEY=...
python -m ai_company.server
```

The endpoint must support `/chat/completions`; the app requests JSON mode for structured turns, so check your server/model compatibility. Model weights are not bundled. Verify model provenance, licensing and hardware needs independently. In Docker, `127.0.0.1` is the company container, not the host or the user's browser. Provide a reachable private model URL.

In **Models** in the founder console or via `PUT /api/model/shared`, set a company provider/model/URL, optional temperature, response-token limit and key; use `POST /api/model/test` to make a short real connection test. Each agent can inherit or override the provider, model, URL, temperature, token limit and key via `PATCH /api/agents/{id}/settings` or the agent settings dialog. Explicit agent temperature takes precedence over the shared value; when neither is set, agent creativity determines sampling temperature. Changing the creativity slider clears that agent's explicit temperature, but a configured shared temperature still takes precedence. The CEO planner honors the effective response-token limit (also capped at 1200). Authenticate every call with `X-Founder-Token`.

```bash
curl -fsS -X PATCH http://localhost:8088/api/agents/developer/settings \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN" -H 'Content-Type: application/json' \
  -d '{"provider":"openai-compatible","model":"your-coding-model","base_url":"http://127.0.0.1:11434/v1","temperature":0.2}'
```

Set both model and provider when switching providers; a model name can otherwise inherit independently. Agents with their own endpoint need their own key if that endpoint requires one.

## Credentials and data egress

`COMPANY_LLM_API_KEY` supplies the environment model key. Alternatively, founder-authenticated model settings store keys encrypted in SQLite, with a separate Fernet key in `data/.vault.key` or `COMPANY_VAULT_KEY`. The key file and database together permit decryption; they do not protect against server compromise. Back up both separately. Never put credentials in URLs, YAML definitions or frontend build arguments.

A shared or per-agent vault key is bound to its effective provider and base URL when saved. If the target later changes, calls fail locally until the founder re-enters or clears that key; existing unbound model keys created before this protection also require re-entry. An agent does not implicitly inherit a shared key for a different provider or endpoint. The environment model key is used only for its environment provider/endpoint. This reduces accidental forwarding; it does not protect against a malicious founder, DNS changes, a compromised host, or a provider returning secrets. Prompt, retrieved text and outputs go to the configured endpoint, which may be remote.

Hosted providers are optional and may have usage charges, different terms, model restrictions and data policies. No hosted service is required for self-hosting.

## Usage and budgets

Each completed recorded attempt includes provider, model, tokens and latency; retries are recorded separately on a best-effort basis. Some providers omit usage, in which case counts are estimated. Failed or interrupted attempts have status `error` or `cancelled` and unknown (`null`) cost; an interrupted record's zero token fields mean **unknown**, not necessarily zero consumption. Historical rows without a status count as incomplete. `incomplete_calls` reports failed, interrupted or status-unknown records. A remote provider can continue after cancellation, and a crash or metering failure can prevent a record altogether.

The cost table covers only a small number of named provider/model pairs and may be outdated. Mock cost is zero; unknown cost is `null`, **not** free. Totals show a known-cost subtotal and count unknown-price calls. A project report aggregates all its **recorded** attempts even though its recent records list is limited to 200 (`records_truncated` indicates more). Verify prices and billing with the actual provider. No enforced dollar spending cap exists; a project checks turn, round, token and time budgets, but in-flight calls and reported usage may exceed limits. Other uses such as ad-hoc consultation are not part of the project budget.

## Embeddings

Default `COMPANY_EMBEDDING_PROVIDER=hashing` is local, deterministic and lexical-ish. For an OpenAI-compatible embeddings server configure `COMPANY_EMBEDDING_PROVIDER=openai-compatible`, `COMPANY_EMBEDDING_MODEL`, `COMPANY_EMBEDDING_BASE_URL` and, if needed, `COMPANY_EMBEDDING_API_KEY`. An environment model key is reused only for the same compatible endpoint. UI/vault model keys are not currently used for embeddings. Selecting an unsupported or unconfigured embedding provider fails rather than silently pretending it is active. Changing the embedding model/dimension does not automatically re-embed existing documents; re-ingest them and verify retrieval. Document text and queries are sent to the configured embedding service.
