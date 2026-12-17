"""Provider presets and bounded, founder-initiated model discovery.

Presets are conveniences, not endorsements or claims of compatibility. The
server can contact either the saved destination or an authenticated founder's
explicit form preview; existing stored credentials remain destination-bound.
A provider's model list and prices are untrusted and can change.
"""
from __future__ import annotations

import asyncio
import json
import re
import socket
import ssl
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List
from urllib.parse import urlsplit

import httpx
from ..core.tls import client_options

# Keep the ambiguous TokenRouter services separate: their keys are NOT
# interchangeable. Addresses remain editable in the founder console.
PRESETS: List[Dict[str, str]] = [
    {"id": "mock", "label": "Mock (آزمایشی)", "base_url": "", "model_hint": "company-mock-1"},
    # ``local`` is the entry a non-technical founder should pick: it explains
    # in one label that no key and no internet are needed. ``ollama`` stays for
    # anyone who already knows the name.
    {"id": "local", "label": "لوکال / Ollama — بدون کلید و بدون اینترنت",
     "base_url": "http://127.0.0.1:11434/v1", "model_hint": "llama3.1:8b",
     "needs_key": "no", "hint": "مدل روی همین کامپیوتر اجرا می‌شود؛ کلید API لازم نیست."},
    {"id": "ollama", "label": "Ollama (محلی)", "base_url": "http://127.0.0.1:11434/v1", "model_hint": "llama3.1:8b",
     "needs_key": "no", "hint": "مدل روی همین کامپیوتر اجرا می‌شود؛ کلید API لازم نیست."},
    {"id": "openai-compatible", "label": "سازگار با OpenAI (آدرس دلخواه)", "base_url": "", "model_hint": ""},
    {"id": "openai", "label": "OpenAI", "base_url": "https://api.openai.com/v1", "model_hint": ""},
    {"id": "arena", "label": "Arena.ai", "base_url": "https://api.arena.ai/v1", "model_hint": "coding-router-preview"},
    {"id": "anthropic", "label": "Anthropic", "base_url": "https://api.anthropic.com/v1", "model_hint": ""},
    {"id": "openrouter", "label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "model_hint": "openrouter/free"},
    {"id": "gapgpt", "label": "GapGPT · gapgpt.app", "base_url": "https://api.gapgpt.app/v1", "model_hint": "gpt-4o"},
    {"id": "kaya", "label": "Kaya · kayaai.ir", "base_url": "https://kayaai.ir/api/v1", "model_hint": "openai/gpt-4o"},
    {"id": "tokenrouter-com", "label": "TokenRouter · tokenrouter.com", "base_url": "https://api.tokenrouter.com/v1", "model_hint": ""},
    {"id": "tokenrouter-me", "label": "TokenRouter · tokenrouter.me", "base_url": "https://tokenrouter.me/v1", "model_hint": ""},
    {"id": "tokenrouter-io", "label": "TokenRouter · tokenrouter.io", "base_url": "https://api.tokenrouter.io/v1", "model_hint": ""},
    {"id": "token-router-org", "label": "Token Router · token-router.org", "base_url": "https://beta.token-router.org/v1", "model_hint": ""},
    {"id": "groq", "label": "Groq", "base_url": "https://api.groq.com/openai/v1", "model_hint": ""},
    {"id": "together", "label": "Together AI", "base_url": "https://api.together.xyz/v1", "model_hint": ""},
    {"id": "deepseek", "label": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model_hint": ""},
    {"id": "mistral", "label": "Mistral", "base_url": "https://api.mistral.ai/v1", "model_hint": ""},
    {"id": "xai", "label": "xAI", "base_url": "https://api.x.ai/v1", "model_hint": ""},
    {"id": "gemini-compatible", "label": "Gemini · سازگار با OpenAI", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model_hint": ""},
]
_PRESETS = {p["id"]: p for p in PRESETS}

# HTTPX has per-operation deadlines, but some SOCKS handshake implementations
# have no internal timeout. Bound the whole operation as well.
_CONNECTION_CHECK_OVERALL_SECONDS = 20.0
_MODEL_DISCOVERY_OVERALL_SECONDS = 90.0


def default_base_url(provider: str) -> str:
    if provider.lower() == "local":
        provider = "ollama"
    elif provider.lower() == "claude":
        provider = "anthropic"
    return _PRESETS.get(provider.lower(), {}).get("base_url", "")


def _openrouter_free(row: Dict[str, Any], provider: str, base_url: str) -> bool:
    # Do not apply OpenRouter's pricing schema to arbitrary compatible servers.
    # A dynamic router uses negative prices and is not a zero-price listing.
    parsed = urlsplit(base_url)
    if (provider != "openrouter" or parsed.scheme != "https" or parsed.netloc != "openrouter.ai"
            or parsed.path.rstrip("/") != "/api/v1"):
        return False
    pricing = row.get("pricing")
    if not isinstance(pricing, dict) or not {"prompt", "completion"}.issubset(pricing):
        return False
    try:
        values = [Decimal(str(value)) for value in pricing.values()]
        return bool(values) and all(value.is_finite() and value == 0 for value in values)
    except (InvalidOperation, TypeError, ValueError):
        return False


# Ports a local model server normally listens on, in probe order. Ollama is
# first because it is the default in this project's guides; the others are
# common OpenAI-compatible local servers (LM Studio, llama.cpp, vLLM,
# text-generation-webui, LocalAI).
LOCAL_PORTS = [
    (11434, "Ollama"),
    (1234, "LM Studio"),
    (8080, "llama.cpp / LocalAI"),
    (8000, "vLLM"),
    (5000, "text-generation-webui"),
]

_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")


async def probe_local_models() -> List[Dict[str, object]]:
    """Ask local model servers what they are serving.

    Founder-initiated only, and deliberately loopback-only: it never scans the
    LAN or the internet. A closed port is silent, a server that answers is
    reported with its model names so the console can offer them.
    """
    import httpx

    found: List[Dict[str, object]] = []
    async with httpx.AsyncClient(**client_options({"timeout": 2.5})) as client:
        for port, label in LOCAL_PORTS:
            for host in _LOCAL_HOSTS[:2]:
                base = f"http://{host}:{port}"
                try:
                    response = await client.get(base + "/v1/models")
                except Exception:
                    continue
                if response.status_code != 200:
                    continue
                try:
                    payload = response.json()
                except ValueError:
                    continue
                rows = payload.get("data") if isinstance(payload, dict) else None
                models = []
                for row in rows or []:
                    name = str((row or {}).get("id") or "").strip()
                    if name and name not in models:
                        models.append(name)
                provider = "ollama" if port == 11434 else "openai-compatible"
                found.append({"base_url": base + "/v1", "label": label, "provider": provider,
                              "models": models[:200], "model_count": len(models),
                              "needs_key": False, "port": port})
                break
    return found


class DiscoveryError(ValueError):
    """Sanitized model-list error with a shareable, non-secret category."""

    def __init__(self, message: str, *, code: str = "unknown", upstream_status: int | None = None,
                 phase: str | None = None, diagnostics: dict | None = None):
        super().__init__(message)
        self.code = code
        self.upstream_status = upstream_status
        self.phase = phase
        self.diagnostics = diagnostics


def _timeout_phase(exc: httpx.TimeoutException) -> str:
    if isinstance(exc, httpx.ConnectTimeout):
        return "connect"
    if isinstance(exc, httpx.ReadTimeout):
        return "read"
    if isinstance(exc, httpx.WriteTimeout):
        return "write"
    if isinstance(exc, httpx.PoolTimeout):
        return "pool"
    return "unknown"


def _connection_error_code(exc: Exception) -> str:
    """Classify best-effort without returning URLs or exception text to users."""
    from .network_diagnostics import exception_reason

    if isinstance(exc, httpx.ProxyError):
        return "proxy_error"
    reason = exception_reason(exc)
    if reason.startswith("certificate_") or reason == "tls_failure":
        return "tls_error"
    if reason in {"dns_failed", "dns_temporary"}:
        return "dns_error"
    if isinstance(exc, ssl.SSLError):
        return "tls_error"
    if isinstance(exc, (ValueError, ImportError)) and any(word in str(exc).lower() for word in ("proxy", "socks")):
        return "proxy_error"
    if isinstance(exc, httpx.ConnectError):
        current: BaseException | None = exc
        # HTTPX/httpcore may wrap the OS error more than once. Follow a bounded
        # cause chain and use message hints only if the native type is hidden.
        for _ in range(8):
            if current is None:
                break
            if isinstance(current, ssl.SSLError):
                return "tls_error"
            if isinstance(current, socket.gaierror):
                return "dns_error"
            current = current.__cause__
        text = str(exc).lower()
        if any(part in text for part in ("certificate verify failed", "certificate_verify_failed", "ssl: cert")):
            return "tls_error"
        if any(part in text for part in ("getaddrinfo", "name or service not known", "name resolution",
                                          "no such host", "nodename nor servname")):
            return "dns_error"
    return "connection_error"


async def check_model_connection(base_url: str, network_route: str) -> Dict[str, Any]:
    """Probe only HTTP response headers, without any model or vault credential.

    A response (including 401 or a redirect) means only that some HTTP service
    on the selected route answered. It does not validate an account or model.
    Redirects, response bodies and exceptions are never exposed or followed.
    """
    from .model_network import model_http_options
    from .network_diagnostics import ModelNetworkTrace

    started = time.monotonic()
    trace = ModelNetworkTrace(base_url, network_route)
    result: Dict[str, Any] = {"reached": False, "code": "connection_error", "phase": None,
                              "upstream_status": None}
    async def request() -> None:
        # A short diagnostic is distinct from the longer authenticated listing.
        async with httpx.AsyncClient(**client_options(
                {"timeout": httpx.Timeout(15.0, connect=15.0), "follow_redirects": False,
                 **model_http_options(network_route)})) as client:
            async with client.stream("GET", base_url.rstrip("/") + "/models",
                                     headers={"Accept": "application/json"},
                                     extensions={"trace": trace.record}) as response:
                result.update(reached=True, code="http_response", upstream_status=response.status_code)
    observed_error: BaseException | None = None
    try:
        await asyncio.wait_for(request(), timeout=_CONNECTION_CHECK_OVERALL_SECONDS)
    except asyncio.TimeoutError as exc:
        observed_error = exc
        result.update(code="timeout", phase="overall")
    except httpx.TimeoutException as exc:
        observed_error = exc
        result.update(code="timeout", phase=_timeout_phase(exc))
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, ImportError, OSError) as exc:
        observed_error = exc
        result["code"] = _connection_error_code(exc)
    result["diagnostics"] = await trace.report(result["code"], result["phase"],
                                                received_http=result["reached"], error=observed_error)
    result["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    return result


def base_url_suggestions(base_url: str) -> List[str]:
    """Likely corrections for a base URL that returned 404.

    A founder very often pastes the endpoint from the provider's docs, so it
    ends in /chat/completions or /models, or the /v1 segment is missing. These
    are pure rewrites of the same destination — no new host is contacted —
    and are only tried after the exact URL the user typed has failed.
    """
    value = (base_url or "").strip().rstrip("/")
    if not value:
        return []
    candidates: List[str] = []
    for suffix in ("/chat/completions", "/completions", "/models"):
        if value.endswith(suffix):
            candidates.append(value[: -len(suffix)])
            break
    base = candidates[0] if candidates else value
    if not re.search(r"/v\d+[a-z0-9]*$", base, re.IGNORECASE):
        candidates.append(base + "/v1")
    # Keep the original URL's scheme and host; never invent a destination.
    parsed = urlsplit(value)
    unique: List[str] = []
    for item in candidates:
        other = urlsplit(item)
        if (other.scheme, other.netloc) != (parsed.scheme, parsed.netloc):
            continue
        item = item.rstrip("/")
        if item and item != value and item not in unique:
            unique.append(item)
    return unique[:2]


async def discover_models(llm: Any, *, free_only: bool = False) -> Dict[str, Any]:
    """Read /models from an already-built adapter; never follow redirects.

    This is privileged server-side network access, not a generic URL fetch. A
    provider might not implement the endpoint or might not grant this key
    access to every listed model. Listings are not availability guarantees.
    """
    provider = str(getattr(llm, "provider", ""))
    base_url = str(getattr(llm, "base_url", "")).rstrip("/")
    if not base_url or provider in {"mock", "offline", "deterministic"}:
        raise DiscoveryError("Model discovery is not available for the simulator", code="simulator")
    key = str(getattr(llm, "api_key", "") or "")
    headers = {"Accept": "application/json"}
    if provider in {"anthropic", "claude"}:
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    elif key:
        headers["Authorization"] = f"Bearer {key}"
    from .network_diagnostics import ModelNetworkTrace
    route = getattr(llm, "network_route", "auto")
    trace = ModelNetworkTrace(base_url, route)
    body = bytearray()
    async def request() -> None:
        from .model_network import model_http_options
        from .traffic import async_hooks
        # Separate connection and response timeouts, rather than failing a slow
        # catalog after the old fixed 20-second deadline.
        async with httpx.AsyncClient(**client_options(
                {"timeout": httpx.Timeout(45.0, connect=25.0), "follow_redirects": False,
                 "event_hooks": async_hooks("model_discovery", getattr(llm, "db", None)),
                 **model_http_options(route)})) as client:
            async with client.stream("GET", base_url + "/models", headers=headers,
                                     extensions={"trace": trace.record}) as response:
                if response.status_code != 200:
                    raise DiscoveryError(f"Model list returned HTTP {response.status_code}",
                                         code="upstream_http", upstream_status=response.status_code)
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 4_000_000:
                        raise DiscoveryError("Model list is too large", code="response_too_large")
    try:
        await asyncio.wait_for(request(), timeout=_MODEL_DISCOVERY_OVERALL_SECONDS)
    except DiscoveryError:
        raise
    except asyncio.TimeoutError as exc:
        report = await trace.report("timeout", "overall", error=exc)
        raise DiscoveryError("Model list request timed out", code="timeout", phase="overall",
                             upstream_status=trace.http_status, diagnostics=report) from exc
    except httpx.TimeoutException as exc:
        phase = _timeout_phase(exc)
        report = await trace.report("timeout", phase, error=exc)
        raise DiscoveryError("Model list request timed out", code="timeout", phase=phase,
                             upstream_status=trace.http_status, diagnostics=report) from exc
    except httpx.DecodingError as exc:
        raise DiscoveryError("Provider did not return a valid model list", code="invalid_response") from exc
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, ImportError, OSError) as exc:
        code = _connection_error_code(exc)
        report = await trace.report(code, None, error=exc)
        raise DiscoveryError("Model list connection failed", code=code, upstream_status=trace.http_status,
                             diagnostics=report) from exc
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise DiscoveryError("Provider did not return a valid model list", code="invalid_response") from exc
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise DiscoveryError("Provider did not return a compatible model list", code="invalid_response")
    result: List[Dict[str, Any]] = []
    seen: set[str] = set()
    # Restrict what the untrusted provider can write into the UI or into a
    # later model setting. Untrusted text is escaped again in the browser.
    for row in rows[:5000]:
        if not isinstance(row, dict):
            continue
        model_id = row.get("id")
        if (not isinstance(model_id, str) or len(model_id) > 160
                or not re.fullmatch(r"[A-Za-z0-9._:/+@-]+", model_id)
                or model_id in seen or (key and key in model_id)):
            continue
        free = _openrouter_free(row, provider, base_url)
        if free_only and not free:
            continue
        seen.add(model_id)
        label = row.get("name") or row.get("display_name") or model_id
        label = str(label).replace(key, "[redacted]") if key else str(label)
        result.append({"id": model_id, "name": label[:200], "free_listed": free})
    # Put listed-zero-price models first, so they are easy to find.
    result.sort(key=lambda item: (not item["free_listed"], item["id"].lower()))
    # Return every accepted item in the bounded first page. Previously a
    # second 500-item cap silently hid later models from large catalogs.
    return {"provider": provider, "models": result, "truncated": len(rows) > 5000,
            "has_more": bool(payload.get("has_more")) if isinstance(payload, dict) else False,
            "note": "Model availability, pricing and terms can change. Zero listed prices are not a billing guarantee."}
