"""Probe a live model before trusting it with a project.

Run this first. It answers one question the pipeline depends on: can this
endpoint, with this key, actually do the work? It tests the five things that
break in practice, and it names the model rather than assuming one.

    export RAVINQA_LIVE_API_KEY=...
    python scripts/check_live_model.py              # discover models, then test
    python scripts/check_live_model.py --model X    # test one named model

Nothing here writes to the company database, starts a project, or touches the
repository. The key is read from the environment, never printed, and never
sent anywhere except the endpoint being tested.

Exit codes: 0 all capabilities present, 1 a capability is missing, 2 setup.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_BASE = "https://api.tokenrouter.com/v1"
KEY_VARS = ("RAVINQA_LIVE_API_KEY", "TOKENROUTER_API_KEY", "COMPANY_LLM_API_KEY",
            "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY")

OK, BAD, WARN = "PASS", "FAIL", "SKIP"


def find_key() -> tuple[str, str]:
    for name in KEY_VARS:
        value = os.getenv(name, "").strip()
        if value:
            return value, name
    return "", ""


def mask(value: str) -> str:
    return f"{value[:5]}...{value[-4:]}" if len(value) > 10 else "*" * len(value)


async def call(base: str, key: str, model: str, messages, *, json_mode=False,
               max_tokens=64, timeout=90.0):
    """One HTTP call, returning (text, error, usage_seconds)."""
    import urllib.error
    import urllib.request

    body = {"model": model, "messages": messages, "temperature": 0,
            "max_tokens": max_tokens}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    request = urllib.request.Request(
        base.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"})
    started = time.time()

    def send():
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", "ignore")

    try:
        raw = await asyncio.get_event_loop().run_in_executor(None, send)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read(600).decode("utf-8", "ignore")
        except Exception:
            pass
        return "", f"HTTP {exc.code}: {detail[:300]}", time.time() - started
    except Exception as exc:
        return "", f"{type(exc).__name__}: {exc}", time.time() - started
    try:
        data = json.loads(raw)
    except Exception:
        return "", f"not JSON: {raw[:200]}", time.time() - started
    if "error" in data and not data.get("choices"):
        return "", f"endpoint error: {str(data['error'])[:300]}", time.time() - started
    choices = data.get("choices") or []
    if not choices:
        return "", f"no choices: {raw[:200]}", time.time() - started
    message = choices[0].get("message") or {}
    return str(message.get("content") or ""), "", time.time() - started


async def list_models(base: str, key: str):
    import urllib.error
    import urllib.request

    request = urllib.request.Request(
        base.rstrip("/") + "/models",
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})

    def send():
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8", "ignore")

    try:
        raw = await asyncio.get_event_loop().run_in_executor(None, send)
    except urllib.error.HTTPError as exc:
        return None, f"HTTP {exc.code}"
    except Exception as exc:
        return None, type(exc).__name__
    try:
        rows = json.loads(raw).get("data") or []
    except Exception:
        return None, "not JSON"
    return [str(r.get("id")) for r in rows if isinstance(r, dict) and r.get("id")], ""


def free_models(names):
    return [n for n in names if re.search(r"free|:0\b|flash", n, re.I)]


async def main() -> int:
    parser = argparse.ArgumentParser(description="Test a live model before using it")
    parser.add_argument("--base-url", default=os.getenv("COMPANY_LLM_BASE_URL", DEFAULT_BASE))
    parser.add_argument("--model", default=os.getenv("COMPANY_LLM_MODEL", ""))
    parser.add_argument("--list", action="store_true", help="only list models and exit")
    args = parser.parse_args()

    key, var = find_key()
    print(f"endpoint  {args.base_url}")
    if not key:
        print(f"key       MISSING. Set one of: {', '.join(KEY_VARS)}")
        print("\n  export RAVINQA_LIVE_API_KEY=your-key")
        return 2
    print(f"key       {mask(key)} (from {var})\n")

    names, err = await list_models(args.base_url, key)
    if names:
        print(f"models    {len(names)} available")
        for name in names[:40]:
            print(f"            {name}")
        free = free_models(names)
        if free:
            print(f"\nfree      {', '.join(free[:6])}")
    else:
        print(f"models    could not list ({err})")
        names = []

    if args.list:
        return 0 if names else 2

    model = args.model
    if not model:
        preferred = free_models(names) or names
        if not preferred:
            print("\nNo model named and none could be discovered.")
            print("Pass one explicitly:  --model <name>")
            return 2
        model = preferred[0]
        print(f"\nmodel     {model}  (chosen; override with --model)")
    else:
        print(f"\nmodel     {model}")

    results = []

    text, error, seconds = await call(
        args.base_url, key, model,
        [{"role": "user", "content": "Reply with exactly: READY"}], max_tokens=16)
    results.append(("basic completion", OK if "READY" in text else BAD,
                    f"{seconds:.1f}s" + (f" -- {error}" if error else f" -- said {text[:40]!r}")))

    text, error, seconds = await call(
        args.base_url, key, model,
        [{"role": "user", "content": 'Return ONLY JSON: {"ok": true, "n": 3}'}],
        json_mode=True, max_tokens=64)
    parsed = None
    if not error:
        try:
            parsed = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
        except Exception:
            parsed = None
    results.append(("JSON mode", OK if parsed and parsed.get("ok") is True else BAD,
                    f"{seconds:.1f}s" + (f" -- {error}" if error else f" -- {text[:60]!r}")))

    long_prompt = (
        "Write a complete, working HTML file with a canvas and a small animated "
        "square that moves. Include a full game loop. Return the complete file, "
        "no placeholders. About 300 lines.")
    text, error, seconds = await call(
        args.base_url, key, model,
        [{"role": "user", "content": long_prompt}], max_tokens=4000, timeout=180)
    wrote_code = ("<canvas" in text or "getContext" in text) and "requestAnimationFrame" in text
    truncated = text.rstrip().endswith(("```", "</html>", "}")) is False and len(text) > 200
    results.append(("long output (code)", OK if wrote_code else BAD,
                    f"{seconds:.1f}s, {len(text)} chars"
                    + (f" -- {error}" if error else
                       ("" if wrote_code else " -- no canvas+loop in the reply"))))

    text, error, seconds = await call(
        args.base_url, key, model,
        [{"role": "user", "content":
          "یک گزارش کوتاه دو جمله‌ای به فارسی دربارهٔ ماست میوه‌ای بنویس. "
          "فقط متن فارسی، بدون توضیح انگلیسی."}], max_tokens=200)
    persian = len(re.findall(r"[\u0600-\u06FF]", text))
    results.append(("Persian output", OK if persian >= 40 else BAD,
                    f"{seconds:.1f}s, {persian} Persian characters"))

    text, error, seconds = await call(
        args.base_url, key, model,
        [{"role": "user", "content":
          "Answer with the single word YES if you can follow this instruction: "
          "never use the letter e in your answer. If you cannot, answer NO."}],
        max_tokens=16)
    follows = "YES" in text.upper() or "NO" in text.upper()
    results.append(("instruction follow", OK if follows else BAD,
                    f"{seconds:.1f}s -- {text[:40]!r}"))

    print()
    for label, status, detail in results:
        print(f"  [{status}] {label:<20} {detail}")

    passed = sum(1 for _, s, _ in results if s == OK)
    print(f"\n{passed}/{len(results)} capabilities present")
    if passed == len(results):
        print(f"\nThis model can drive the pipeline. Configure it with:\n")
        print(f'  export COMPANY_LLM_PROVIDER=openai-compatible')
        print(f'  export COMPANY_LLM_BASE_URL={args.base_url}')
        print(f'  export COMPANY_LLM_MODEL={model}')
        return 0
    print("\nA model missing JSON mode or long output cannot build software; the")
    print("pipeline will report the failure rather than pretend. Try another model")
    print("from the list above, or one with a larger output limit.")
    return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
