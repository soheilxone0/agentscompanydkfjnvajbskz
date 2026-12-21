"""`ravinqa doctor` -- tell the founder what is wrong in plain language.

The failure this exists for: a real API key sat in the environment, the company
silently ran on the offline model, and every screen looked healthy. A founder
cannot debug that, and should not have to. This command checks the five things
that actually break a live setup and says which one it is, in one line each.

It never prints the key. It never spends more than one tiny completion.
"""
from __future__ import annotations

import asyncio
import os
import sys
from typing import List, Tuple

OK = "OK  "
BAD = "FAIL"
WARN = "WARN"


def _mask(value: str) -> str:
    """Enough of a secret to recognise it, never enough to use it."""
    value = (value or "").strip()
    if len(value) <= 8:
        return "*" * len(value) if value else "(empty)"
    return f"{value[:4]}...{value[-4:]}"


def _line(status: str, label: str, detail: str) -> str:
    return f"  [{status}] {label:<26} {detail}"


async def _check_key(settings) -> Tuple[str, str, bool]:
    var = next((name for name in (
        "COMPANY_LLM_API_KEY", "RAVINQA_LIVE_API_KEY", "TOKENROUTER_API_KEY",
        "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY") if os.getenv(name, "").strip()), "")
    if var:
        return OK, f"found in {var} ({_mask(settings.llm_api_key)})", True
    return WARN, "no API key in the environment -- the offline model will be used", False


async def _check_provider(settings) -> Tuple[str, str, bool]:
    provider = (settings.llm_provider or "mock").lower()
    if provider in {"mock", "offline", "deterministic"}:
        return WARN, "offline model (no work leaves this machine)", False
    return OK, f"{settings.llm_provider} -> {settings.llm_base_url or '(default url)'}", True


async def _check_model(settings) -> Tuple[str, str, bool]:
    model = settings.llm_model or ""
    if not model or model.startswith("company-mock"):
        return WARN, f"{model or '(none)'} -- this is the offline simulator id", False
    return OK, model, True


async def _check_reach(settings) -> Tuple[str, str, bool]:
    """Can this machine open a connection to the model endpoint at all?"""
    base = (settings.llm_base_url or "").rstrip("/")
    if not base:
        return WARN, "no base URL to test", False
    try:
        from .core.providers import check_connection  # type: ignore
    except Exception:
        check_connection = None
    if check_connection:
        try:
            result = await asyncio.wait_for(check_connection(base, settings.llm_api_key), timeout=20)
            if isinstance(result, dict) and result.get("ok"):
                return OK, "endpoint answered", True
            detail = (result or {}).get("error") if isinstance(result, dict) else ""
            return BAD, f"unreachable ({str(detail)[:80] or 'no detail'})", False
        except Exception as exc:
            return BAD, f"unreachable ({type(exc).__name__})", False
    # Fall back to a plain HTTPS request; no third-party client needed.
    import json as _json
    import urllib.error
    import urllib.request
    url = base + "/models"
    request = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {settings.llm_api_key}", "Accept": "application/json"})
    try:
        with await asyncio.get_event_loop().run_in_executor(
                None, lambda: urllib.request.urlopen(request, timeout=15)) as response:
            body = response.read(4000).decode("utf-8", "ignore")
        try:
            rows = _json.loads(body).get("data") or []
            names = [str(r.get("id")) for r in rows[:4] if isinstance(r, dict)]
        except Exception:
            names = []
        return OK, "endpoint answered" + (f" (e.g. {', '.join(names)})" if names else ""), True
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return BAD, f"HTTP {exc.code} -- the key was rejected", False
        if exc.code == 404:
            return WARN, "HTTP 404 on /models -- the base URL may be wrong", False
        return BAD, f"HTTP {exc.code}", False
    except Exception as exc:
        return BAD, f"unreachable ({type(exc).__name__}) -- a firewall or the network", False


async def _check_call(settings, spend: bool) -> Tuple[str, str, bool]:
    """One tiny completion. Only when asked, because it costs money."""
    if not spend:
        return WARN, "not tested (run with --call to spend one tiny request)", False
    try:
        from .core.llm import build_llm
    except Exception:
        return BAD, "could not load the model adapter", False
    try:
        llm = build_llm(settings)
        response = await asyncio.wait_for(
            llm.chat([{"role": "user", "content": "Reply with the single word: ready"}],
                     max_tokens=8, temperature=0),
            timeout=60)
    except Exception as exc:
        return BAD, f"the call failed ({type(exc).__name__})", False
    if getattr(response, "error", ""):
        return BAD, f"the endpoint returned an error ({str(response.error)[:60]})", False
    text = (getattr(response, "text", "") or "").strip()
    if not text:
        return BAD, "an empty answer -- the model produced no text", False
    return OK, f"the model answered ({len(text)} characters)", True


async def run(argv: List[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    spend = "--call" in argv
    from .core.config import Settings

    settings = Settings()
    print("Ravinqa doctor -- what is set up, and what is not\n")

    key = await _check_key(settings)
    provider = await _check_provider(settings)
    model = await _check_model(settings)
    configured = key[2] and provider[2] and model[2]
    if configured:
        reach = await _check_reach(settings)
        complete = await _check_call(settings, spend) if reach[2] else (
            WARN, "not tested -- the endpoint could not be reached", False)
    else:
        reach = (WARN, "not tested -- a key and a provider are needed first", False)
        complete = (WARN, "not tested -- same reason", False)

    rows = [("API key", key), ("Provider", provider), ("Model id", model),
            ("Can connect", reach), ("Can complete", complete)]
    for label, (status, detail, _) in rows:
        print(_line(status, label, detail))

    print()
    if not key[2]:
        print("To use a real model, set one variable and restart:\n")
        print('  Windows (PowerShell):  setx RAVINQA_LIVE_API_KEY "your-key"')
        print("  macOS / Linux:         export RAVINQA_LIVE_API_KEY=your-key\n")
        print("Nothing else needs configuring: the provider, the base URL and the free")
        print("DeepSeek model are chosen from the key automatically.")
        return 1
    if any(status == BAD for status, _, _ in (key, provider, model, reach, complete)):
        print("A real model is configured but it is not working. The company will say so")
        print("rather than quietly falling back to the offline simulator.")
        return 2
    if not spend:
        print("Setup looks right. Add --call to prove the model really answers.")
        return 0
    print("A live model answered. The company will use it.")
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(run()))


if __name__ == "__main__":
    main()
