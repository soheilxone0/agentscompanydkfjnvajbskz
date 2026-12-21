# Model and embedding configuration

The default `mock` provider produces deterministic simulated output for tests and demos. It is **not** evidence of independent AI reasoning. A failed real provider is reported as an error, not silently replaced with mock.

Each model request has its own finite wall-clock deadline, independently of the project's total time budget. `COMPANY_LLM_TIMEOUT` may set a shorter limit, but `unlimited` only removes that configurable limit: the hard per-request ceiling remains **300 seconds**. A timed-out request is cancelled locally and metered as incomplete with unknown provider usage; cancellation cannot prove the remote service stopped or that it did not bill.

| Provider | Endpoint |
|---|---|
| `openai-compatible` and aliases | Explicit `/v1` base URL for Ollama, llama.cpp, vLLM, etc. |
| `ollama` / `local` | Defaults to `http://127.0.0.1:11434/v1` on the **server's** network; **no API key is required** |
| `openai` | Defaults to OpenAI's endpoint if no base URL is given |
| `arena` | Arena's OpenAI-compatible `https://api.arena.ai/v1`; discovery and chat require an Arena API key and eligible models |
| `anthropic` / `claude` | Defaults to Anthropic's endpoint; key required |
| `mock` | Deterministic offline simulator |
| `gapgpt` | `https://api.gapgpt.app/v1`; editable, compatibility unverified with a real account |
| `kaya` | `https://kayaai.ir/api/v1`; editable, provider examples differ and a real account was not tested |
| `tokenrouter-com`, `tokenrouter-me`, `tokenrouter-io`, `token-router-org` | Different services and distinct credentials; editable URLs |
| `openrouter`, `groq`, `together`, `deepseek`, `mistral`, `xai`, `gemini-compatible` | Named OpenAI-compatible presets; availability, JSON-mode support and terms vary |

Presets are conveniences, not endorsements or guarantees. Confirm the exact service, URL and model with the provider before sending data or a key. GapGPT's [quickstart](https://gapgpt.app/platform-v2/docs/quickstart) uses the preset URL. Kaya's examples have varied. The TokenRouter domains refer to different operators; a key for one must not be sent to another. Any preset URL remains editable. Only `anthropic` uses the Anthropic Messages protocol; the other named remote presets use OpenAI-compatible chat completions. Not every model supports the JSON response format used by planning, reflection or tool proposals.

## Entering an API key and a base URL (the cloud path)

1. Pick the provider in the menu. The URL is prefilled and stays editable.
2. Paste the key. Any provider that needs one says so under the field; a local
   provider disables the field instead of leaving it blank and unexplained.
3. Press **دریافت فهرست مدل‌ها**, choose a model, save, then test.

**Keys that were only *copied* wrong now work.** A key taken from a provider's
web page usually arrives with a trailing newline, a non-breaking space, a
byte-order mark, or zero-width/bidi marks from an RTL editor; a key re-typed on
a Persian keyboard carries Persian (۱۲۳) or Arabic-Indic (٤٥٦) digits. All of
these used to be rejected as "the API key must be a single-line ASCII key",
which reads as *your key is wrong* when the key is fine. They are now removed
or mapped back to ASCII before validation. A whitespace character or newline
**inside** the key is still refused (it would build a different key and allow
header injection), and the key is never echoed in an error or a log.

**A pasted endpoint is corrected.** Pasting `…/v1/chat/completions`,
`…/v1/models`, or an address missing `/v1` is the most common mistake. That
URL returns 404 and discovery now retries the corrected path **on the same
host** (never a different destination), returns `corrected_base_url` plus a
`note`, and the console visibly puts the working URL in the field and says it
did so — so the saved setting is the one that works. If no correction works you
still get the original 404 with its explanation.

**Every failure is explained in Persian** next to the form, with a stable
identifier (`upstream_http/401`, `connection_error`, `tls_error`, `timeout/…`)
and what to check. A `502` shown in the browser's network panel is *this* app's
local answer, not the provider's status; the panel says so. Errors never
include the key, and there is an explicit reminder not to send it to anyone.

## Discovering models and free listings

With founder authentication enabled, the UI can discover models using the provider, URL and optional key currently entered in the shared or agent form, **before saving and without entering a model name**. Select a model from the returned list and save the settings to use it; manual model entry is optional. A newly typed key is sent to the selected destination for discovery but is not stored until saving; if the field is empty, only a credential bound to the effective provider and URL may be reused. The UI clears an unsaved key when the provider or URL changes, and discards stale results and a selected list model after relevant edits. Verify the destination before entering a key.

For newly entered model keys, surrounding whitespace and a copied `Bearer ` prefix are removed consistently for discovery and saving. Embedded whitespace, line breaks, non-ASCII and values longer than 4,096 characters are rejected; use the API key, not a login/session token. Existing vault/environment values are not silently rewritten; re-enter a malformed stored key. No key or provider response body is included in discovery errors.

For API clients, `POST /api/model/discover` with `{}` or `{"agent_id":"researcher"}` still queries the **saved** destination. Supplying `provider`, optional `base_url`, and optional `api_key` previews those settings without saving; `provider: "inherit"` is supported for an agent. It does not follow redirects. `{"free_only":true}` filters to models for which the official `openrouter` endpoint reports zero in every supplied pricing field, including prompt and completion. Missing, malformed, negative (dynamic-router) or non-zero prices are not labelled free; other providers' unverified labels do not qualify. This is a snapshot of provider data, **not a promise of free use**: rate limits, billing, fees, terms, availability and data policies can change. Verify them with the provider. The filter may be empty, even for a provider that offers a free tier; enter a valid model manually in that case.

Model listing is a privileged server-side network request to a founder-selected URL and can reach the server's private network; only configure trusted destinations. Some providers do not implement `/models`, return only the first page, or require permissions beyond chat. At most 4 MB and 5,000 entries from the first page are processed; truncation and `has_more` are reported, but further pages are not automatically fetched. A listing does not prove a model supports chat, JSON mode, or the account's billing requirements. The agent and shared settings dialogs each allow choosing a returned model, but the selection must be saved. Discovery and tests consume provider requests outside an individual project's budget.

The browser's HTTP 502 is **the local application's response**, not necessarily an upstream 502. Discovery errors retain the legacy `detail` string and include a non-secret `code` (and `upstream_status` if response headers were received). Timeouts additionally identify `connect`, `read`, `write`, `pool`, `overall`, or `unknown`, without claiming a root cause. Discovery permits 25 seconds per connection operation, 45 seconds per other operation and 90 seconds overall; the overall deadline also bounds SOCKS negotiation. Network failures also show the sanitized stage observations from that actual request. The UI shows actionable messages for HTTP authentication, redirects, timeouts, TLS, DNS, proxy, and malformed responses; network classification is best-effort and a proxy may itself generate the upstream status. Error bodies, raw exception text, URLs and keys are not included in this diagnostic. Never disable TLS verification to work around a certificate problem; review the network's trusted CA configuration instead.

## Diagnosing network routes without an API key

Open **Check connection without a key and configure a proxy** in the shared or agent model form. It sends an unauthenticated `GET <base>/models` using that form's current endpoint and route, without loading or transmitting the model key or model name. It stops at the response headers, does not follow redirects, and reports a status or a sanitized error/timeout phase. **Any HTTP response, including 401, can come from a proxy or destination and only demonstrates a response on that route**; it does not validate the account, catalog, model or TLS interception policy. The check uses a 15-second HTTPX inactivity timeout per operation and a 20-second overall deadline; cleanup and the separate DNS probe can take longer. It is founder-authenticated and, like discovery, can reach the server's private network. It can use network bandwidth and provider requests.

The report distinguishes the observed first peer (destination or proxy), connection, proxy tunnel, destination TLS, and HTTP headers/body when the HTTPX transport supplies those events. Its connection stage **includes DNS as well as TCP**: a `connect` timeout alone cannot distinguish the two for a hostname. A separate, up-to-three-second DNS lookup of the observed first peer runs after the request, returns only success/failure and IP families, and may differ from what happened during the request. It does not resolve the destination locally when the observed peer is a proxy. A fixed OS/TLS reason such as `dns_failed`, `connection_refused` or `certificate_untrusted` is included only when recognizable from the actual exception; unknown or multiple errors remain uncertain. A 407 CONNECT response is a proxy response, not the model endpoint. No hostname, IP, port, proxy/PAC URL, credential, response body or raw exception is included in the copyable report. Traces, OS hints and network conditions can be incomplete or change; they do not prove whether a firewall, VPN or provider is responsible.

The comparison button opens the **explicit URL currently in the form** plus `/models` in a new browser tab, without copying the API key. A browser may send its own cookies or credentials, so do not share its page contents or screenshots; report only whether that exact API page opens or errors. A provider's homepage opening is not equivalent to its API opening, and browser extensions, cookies, VPN, PAC, proxy bypass and certificate trust can differ. The browser button requires an explicit URL rather than guessing an inherited destination.

The shared route defaults to `auto`, HTTPX's environment/system proxy behavior; it does not evaluate PAC/WPAD scripts. On Windows, the report attempts to read only boolean current-user settings for automatic detection, PAC and a manual proxy; it does not read or disclose their values, evaluate PAC or inspect browser extensions. Those flags alone do not prove the browser's actual path or the cause of an error. `direct` bypasses proxy settings but retains TLS verification and any explicit `SSL_CERT_FILE` / `SSL_CERT_DIR`. A founder can explicitly select a local, unauthenticated `http://127.0.0.1:<port>` or `socks5://127.0.0.1:<port>` proxy (also `localhost` or `[::1]`). Get the actual port and protocol from the trusted local VPN/proxy; example ports are not defaults and nothing is scanned or started automatically. Routes with credentials, paths, or remote hosts are rejected. A manually selected proxy is used even if `NO_PROXY` would otherwise bypass it, and errors do not cause a direct fallback. The proxy can observe destinations and, for unencrypted HTTP endpoints, credentials and data; use HTTPS for remote models and only a trusted proxy/CA.

The unsaved route is used for keyless checks and form discovery; it is persisted when the shared or agent model is saved and applies to subsequent model inference. Agents inherit the shared route even when using an independent provider/key, or may override it. `localhost` refers to the server, not the browser or host outside a container. Routing applies to this application's model adapter only, not independent Workspace SDK workers, embeddings or other connections. These features have been exercised using loopback TLS/HTTP/SOCKS5 stubs, not the user's network or a live TokenRouter account.

## TokenRouter

These similarly named services are **not interchangeable**. Select the exact domain associated with your API key and verify it with that account's documentation:

| Preset | Base URL | Documentation |
|---|---|---|
| `tokenrouter-com` | `https://api.tokenrouter.com/v1` | [.com setup](https://www.tokenrouter.com/docs/zcode-setup/) |
| `tokenrouter-me` | `https://tokenrouter.me/v1` | [.me API](https://docs.tokenrouter.me/) |
| `tokenrouter-io` | `https://api.tokenrouter.io/v1` | [.io models](https://www.tokenrouter.io/docs/models) |
| `token-router-org` | `https://beta.token-router.org/v1` | [.org API](https://docs.token-router.org/reference/api/) |

The configured base URL is editable, and the app sends `GET <base>/models` with `Authorization: Bearer <API key>` to that destination only; do not append `/models` or `/chat/completions` to the base. Redirects are not followed and neither another domain nor a public pricing catalog is silently substituted on failure. Leave the OpenRouter-only zero-price filter unchecked. The caller can select an ID from the `data` list without first naming or saving a model. Local HTTP/TLS doubles exercise this contract for each preset, but **no real TokenRouter account or API key has been tested**; a user's local 502 cannot be diagnosed from the browser status alone.

## Arena API

1. In **Models**, select **Arena.ai**. The preset uses the [documented OpenAI-compatible API](https://platform.arena.ai/docs/api), `https://api.arena.ai/v1`, and initially suggests `coding-router-preview`. Enter your Arena API key only in your private, authenticated application. A key from another provider is not interchangeable.
2. Leave **only reported zero price** unchecked and request the model list using the form's current provider, URL and key. Choose an available model, **save the settings**, then test the saved connection. For an agent-specific Arena model/key, first explicitly enable advanced member overrides; otherwise the saved shared configuration remains effective.
3. A connection test is a short chat request, can use account balance, and does not prove that every feature or model will work. Arena says the suggested router is optimized for coding tools and direct models require applicable paid or promotional funds. Review access, quotas, prices and data policies with Arena. The application uses `response_format: {"type":"json_object"}` for structured tasks; compatibility of Arena's models with that parameter has not been verified here. If a model or task fails, try an eligible compatible model and consult the provider.

A successful model listing is not evidence that inference is funded or authorized. When the saved Arena setting returns `HTTP 402`, the console advises checking the Workspace balance and funding eligibility rather than automatically retrying. The model-test response's `error_code` and readiness history's `provider_error_code` only expose the four [documented Arena funding codes](https://platform.arena.ai/docs/errors): `paid_credits_required`, `out_of_credits`, `insufficient_credits_for_request` and `insufficient_credits`. A missing/unrecognized code remains unknown; HTTP status can also be generated by an intermediary. Direct models require eligible paid or promotional all-models funds; Router-only credits need not cover them. Follow the provider's current account, pricing and credit guidance. No raw error body, billing URL or API key is intentionally returned in these diagnostics.

The integration has been exercised with HTTP doubles and a loopback stub, **not a real Arena account**. If migrating a saved `openai-compatible` configuration to the `arena` preset, re-enter the key for the new provider binding even when the URL is unchanged. Never share a real key in chat or put it in a URL.

## Two ways to run a model: a key or a local model

Every model setting in this project accepts either path, and both live in the
same **Models** form:

| | Cloud provider | Local model |
|---|---|---|
| What you need | account + API key | the model running on your own computer |
| Internet | required | not required after the model is downloaded |
| Cost per call | provider pricing | electricity only |
| Key field | required (Anthropic refuses to start without one) | **not needed**; select **لوکال / Ollama** and the field is disabled |
| Default URL | provider URL | `http://127.0.0.1:11434/v1` |
| Privacy | prompt leaves the machine | prompt stays on the machine |

**Detecting a local server.** In **Models**, press **جست‌وجوی مدل لوکال**.
The server checks only loopback ports (11434 Ollama, 1234 LM Studio, 8080
llama.cpp/LocalAI, 8000 vLLM, 5000 text-generation-webui), never your LAN or
the internet, and lists the models each one reports. `GET /api/model/local`
returns the same data; an empty answer is reported as "nothing found" with
install instructions, never as a silent success.

**Context window on Ollama.** Ollama's OpenAI-compatible endpoint ignores the
`num_ctx` request parameter and falls back to its own default (4096 tokens at
the time of writing), which silently truncates long documents. When the
destination is Ollama — by provider label or by a loopback `:11434` URL — the
app sends `options: {"num_ctx": N}` using the saved **context window** value.
Other compatible servers reject unknown keys, so they never receive it. Set
the context window to the value your model was loaded with; a value larger
than the model supports is rejected or clamped by the server, not by us.
`OLLAMA_CONTEXT_LENGTH` or a Modelfile `PARAMETER num_ctx` is an alternative
that changes the server default for every client.

## Local OpenAI-compatible server

Install your model server and a suitably licensed model separately. For example, once Ollama is running and the model is installed:

```bash
export COMPANY_FOUNDER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export COMPANY_LLM_PROVIDER=openai-compatible
export COMPANY_LLM_BASE_URL=http://127.0.0.1:11434/v1
export COMPANY_LLM_MODEL=llama3.1:8b
# No key: a local server does not need one. COMPANY_LLM_API_KEY is optional
# and only sent when set, so a cloud key is never shipped to a local server.
python -m ai_company.server
```

The endpoint must support `/chat/completions`; the app requests JSON mode for structured turns, so check your server/model compatibility. Model weights are not bundled. Verify model provenance, licensing and hardware needs independently. In Docker, `127.0.0.1` is the company container, not the host or the user's browser. Provide a reachable private model URL.

In **Models**, select a company provider/model/URL, optional temperature, response-token limit and key. Saving with **apply to all** checked (the default) makes that shared configuration effective for every member, including the CEO and members added later. It does not erase old member settings or destination-bound keys: they are preserved but inactive. Existing installations keep their previous per-member behavior until a shared model is saved. In an installation where advanced overrides were explicitly enabled, the UI keeps that choice until changed. Member details show the effective model and whether shared mode is active.

For API clients, `PUT /api/model/shared` applies to all by default; send `"apply_to_all":false` to deliberately activate per-member inheritance/overrides, or use the checkbox and save. `PATCH /api/agents/{id}/settings` can stage member settings even while shared mode is active, but those settings do not affect execution until advanced mode is enabled. `GET /api/agents/{id}` reports `effective_model` and `effective_output_tokens`. In advanced mode, explicit member temperature takes precedence over shared temperature; when neither is set, each member's creativity determines its sampling temperature. A shared model with no explicit temperature still permits that creativity-based sampling. Authenticate protected calls with `X-Founder-Token`.

The default per-call output setting is **8,192 tokens** (`COMPANY_LLM_MAX_TOKENS`, clamped to 1–131,072); an explicit shared/member setting of 1–131,072 takes precedence. Existing explicit settings and environment values, including 900, are not silently changed. Readiness no longer imposes the former 900/850 caps: each call requests no more than the effective model output setting and the remaining operation budget after a conservative input allowance. CEO planning and reflection/management likewise use their effective output setting and remaining project budget rather than their old small fixed output caps. Other operation-specific context, time and turn limits still apply. The provider/model can impose a smaller context or output limit or reject a value; choose a setting supported by that model. A larger limit can cost more and does not guarantee a complete or correct JSON response. `POST /api/model/test` sends a real short greeting with the effective output limit; it is a separate call that may cost money, not proof of readiness.

```bash
curl -fsS -X PATCH http://localhost:8088/api/agents/developer/settings \
  -H "X-Founder-Token: $COMPANY_FOUNDER_TOKEN" -H 'Content-Type: application/json' \
  -d '{"provider":"openai-compatible","model":"your-coding-model","base_url":"http://127.0.0.1:11434/v1","temperature":0.2}'
```

The example only takes effect after explicitly disabling shared-for-all mode. Set both model and provider when switching providers; a model name can otherwise inherit independently. Agents with their own endpoint need their own key if that endpoint requires one.

## Credentials and data egress

`COMPANY_LLM_API_KEY` supplies the environment model key. Alternatively, founder-authenticated model settings store keys encrypted in SQLite, with a separate Fernet key in `data/.vault.key` or `COMPANY_VAULT_KEY`. The key file and database together permit decryption; they do not protect against server compromise. Back up both separately. Never put credentials in URLs, YAML definitions or frontend build arguments.

A shared or per-agent vault key is bound to its effective provider and base URL when saved. If the target later changes, calls fail locally until the founder re-enters or clears that key; existing unbound model keys created before this protection also require re-entry. An agent does not implicitly inherit a shared key for a different provider or endpoint. The environment model key is used only for its environment provider/endpoint. This reduces accidental forwarding; it does not protect against a malicious founder, DNS changes, a compromised host, or a provider returning secrets. Prompt, retrieved text and outputs go to the configured endpoint, which may be remote.

Hosted providers are optional and may have usage charges, different terms, model restrictions and data policies. No hosted service is required for self-hosting.

## Usage and budgets

Each completed recorded attempt includes provider, model, tokens and latency; retries are recorded separately on a best-effort basis. Some providers omit usage, in which case counts are estimated. Failed or interrupted attempts have status `error` or `cancelled` and unknown (`null`) cost; an interrupted record's zero token fields mean **unknown**, not necessarily zero consumption. Historical rows without a status count as incomplete. `incomplete_calls` reports failed, interrupted or status-unknown records. A remote provider can continue after cancellation, and a crash or metering failure can prevent a record altogether.

The cost table covers only a small number of named provider/model pairs and may be outdated. Mock cost is zero; unknown cost is `null`, **not** free. Totals show a known-cost subtotal and count unknown-price calls. A project report aggregates all its **recorded** attempts even though its recent records list is limited to 200 (`records_truncated` indicates more). Verify prices and billing with the actual provider. No enforced dollar spending cap exists; a project checks turn, round, token and time budgets, but in-flight calls and reported usage may exceed limits. Other uses such as ad-hoc consultation are not part of the project budget. Direct chat and readiness use their own aggregate input/output token budgets, configurable in **Usage and limits** or `PUT /api/resources/limits`: `direct_max_tokens` can raise or lower them, but never above `COMPANY_MAX_TOKENS` (240,000 by default). With the field empty/null, operation defaults are 20,000 for single consultation/project follow-up, 30,000 for room consultation or direct readiness, and 60,000 for a multi-recipient founder response. Model connection tests, discovery, embeddings and other separately executed tools are not covered by that direct budget. Larger budgets may increase costs, and provider reports, interruptions or in-flight usage can still be incomplete.

A cold readiness assessment normally consumes two chat calls for each participating agent, within the execution budget. An explicitly confirmed split-question retry instead uses up to six calls under the same rubric; budgets still apply and success is not guaranteed. See [readiness](readiness.md). For a new CEO document project, extraction and embeddings occur before execution budgeting, while sequential study, bounded synthesis, planning and other model work share the project budget. A partial study is not replayed automatically after an uncertain request; explicit local continuation is limited to before planning. See [knowledge](knowledge.md). `/api/usage/overview` additionally shows partial measured HTTP bodies from instrumented clients, including local requests, but not headers, browser/SDK/subprocess traffic, older traffic or connections that failed before response headers. Embedding requests do not contribute chat tokens. This partial meter is neither a complete network total nor a bill; see [operations](operations.md#network-and-model-reporting).

## Embeddings

Default `COMPANY_EMBEDDING_PROVIDER=hashing` is local, deterministic and lexical-ish. For an OpenAI-compatible embeddings server configure `COMPANY_EMBEDDING_PROVIDER=openai-compatible`, `COMPANY_EMBEDDING_MODEL`, `COMPANY_EMBEDDING_BASE_URL` and, if needed, `COMPANY_EMBEDDING_API_KEY`. An environment model key is reused only for the same compatible endpoint. UI/vault model keys are not currently used for embeddings. Selecting an unsupported or unconfigured embedding provider fails rather than silently pretending it is active. Changing the embedding model/dimension does not automatically re-embed existing documents; re-ingest them and verify retrieval. Document text and queries are sent to the configured embedding service.
