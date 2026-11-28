# Models: local first, swappable per agent

## 1. Provider modes

| `COMPANY_LLM_PROVIDER` | Backend | Requires |
|---|---|---|
| `mock` (default) | deterministic offline engine | nothing |
| `openai-compatible` | any `/chat/completions` endpoint | `COMPANY_LLM_BASE_URL` |
| `openai` | OpenAI | `COMPANY_LLM_API_KEY` |
| `anthropic` / `claude` | Claude Messages API | `COMPANY_LLM_API_KEY` |
| `ollama`, `vllm`, `groq`, `openrouter`, `together`, `deepseek` … | aliases of OpenAI-compatible | base URL (+ key if the service needs one) |

## 2. Ollama (local, no cost)

```bash
ollama serve
ollama pull llama3.1:8b && ollama pull qwen2.5-coder:14b

export COMPANY_LLM_PROVIDER=openai-compatible
export COMPANY_LLM_BASE_URL=http://localhost:11434/v1
export COMPANY_LLM_MODEL=llama3.1:8b
python -m ai_company.server
```

Per-agent override (a coder model for the developer, a small model for the PM):

```bash
curl -X PATCH localhost:8088/api/agents/developer -H 'content-type: application/json' \
  -d '{"model":{"provider":"openai-compatible","model":"qwen2.5-coder:14b",
       "base_url":"http://localhost:11434/v1","temperature":0.2}}'
curl -X PATCH localhost:8088/api/agents/project_manager -H 'content-type: application/json' \
  -d '{"model":{"provider":"openai-compatible","model":"llama3.2:3b",
       "base_url":"http://localhost:11434/v1"}}'
```

## 3. vLLM

```bash
python -m vllm.entrypoints.openai.api_server --model Qwen/Qwen2.5-14B-Instruct --port 8000
export COMPANY_LLM_PROVIDER=openai-compatible COMPANY_LLM_BASE_URL=http://localhost:8000/v1
export COMPANY_LLM_MODEL=Qwen/Qwen2.5-14B-Instruct
```

## 4. Hosted APIs (optional)

```bash
export COMPANY_LLM_PROVIDER=openai COMPANY_LLM_MODEL=gpt-4o-mini COMPANY_LLM_API_KEY=sk-…
# or
export COMPANY_LLM_PROVIDER=anthropic COMPANY_LLM_MODEL=claude-sonnet-4-20250514 COMPANY_LLM_API_KEY=sk-ant-…
```

Keys are read from the environment only; they are never written to the database, and `redact()`
strips key patterns from logs and API output.

## 5. Company default vs per-agent

The company profile holds a `default_model`; each agent's `model` field can override provider, model,
base_url, temperature and max_tokens. `inherit` means "use the company default".

```bash
curl -X PATCH localhost:8088/api/company -H 'content-type: application/json' \
  -d '{"default_model":{"provider":"openai-compatible","model":"llama3.1:8b",
       "base_url":"http://localhost:11434/v1"}}'
```

## 6. Cost and budget accounting

Every call records provider, model, tokens in/out and latency in `usage`; `cost_usd` is filled for
models with a known price list (the bundled mock and local models are free). The dashboard shows
totals; project runs are additionally bounded by `max_tokens`.

## 7. Embeddings

`COMPANY_EMBEDDING_PROVIDER=hashing` (default, offline) or `openai` with
`COMPANY_EMBEDDING_MODEL=text-embedding-3-small`. See [knowledge.md](knowledge.md).
