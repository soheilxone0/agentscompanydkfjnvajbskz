# Licence audit

Project licence: **Apache-2.0** (see `LICENSE`), compatible with the upstream project it extends.

## Runtime dependencies

| Package | Licence | Used for | Copyleft? |
|---|---|---|---|
| `openagents` | Apache-2.0 | agent network, mods, transports (upstream) | no |
| `fastapi` | MIT | REST API | no |
| `uvicorn[standard]` | BSD-3-Clause | ASGI server | no |
| `pydantic` | MIT | data models | no |
| `pyyaml` | MIT | agent definitions | no |
| `httpx` | BSD-3-Clause | upstream calls | no |
| `pypdf` | BSD-3-Clause | PDF text extraction | no |
| `python-docx` | MIT | DOCX extraction | no |
| `python-multipart` | Apache-2.0 | file uploads | no |
| `sse-starlette` | BSD-3-Clause | live event stream | no |
| `jinja2` (optional) | BSD-3-Clause | templating | no |

## Development / test dependencies

| Package | Licence |
|---|---|
| `pytest` | MIT |
| `pytest-asyncio` | Apache-2.0 |
| `httpx` | BSD-3-Clause |
| `ruff` | MIT |

## Front-end

The founder console is hand-written HTML/CSS/JS in `ai_company/ui/` — **no npm packages, no build
step, no bundled third-party code**. Icons are Unicode/emoji.

## Model access

No proprietary service is required: the default provider is the bundled offline engine, and Ollama /
vLLM / llama.cpp are supported for local inference. Hosted APIs (OpenAI, Anthropic, Groq, …) are
**optional** and configured only through environment variables.

## Data

No telemetry. Nothing leaves the host unless you configure a remote model or embedding endpoint.
