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


async def call_detail(base: str, key: str, model: str, messages, *, json_mode=False,
                      max_tokens=64, timeout=90.0) -> dict:
    """One HTTP call, with what the endpoint said about how it answered.

    A reasoning model can spend the whole token budget thinking and return an
    empty message. Calling that "the model wrote nothing" hides the real cause
    -- the answer ran out of room -- so finish_reason and the reasoning length
    come back with the text.
    """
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
        return _reply(f"HTTP {exc.code}: {detail[:300]}", started)
    except Exception as exc:
        return _reply(f"{type(exc).__name__}: {exc}", started)
    try:
        data = json.loads(raw)
    except Exception:
        return _reply(f"not JSON: {raw[:200]}", started)
    if "error" in data and not data.get("choices"):
        return _reply(f"endpoint error: {str(data['error'])[:300]}", started)
    choices = data.get("choices") or []
    if not choices:
        return _reply(f"no choices: {raw[:200]}", started)
    message = choices[0].get("message") or {}
    usage = data.get("usage") or {}
    reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
    return {
        "text": str(message.get("content") or ""),
        "error": "",
        "seconds": time.time() - started,
        "finish_reason": str(choices[0].get("finish_reason") or ""),
        "reasoning_chars": len(str(reasoning)),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
    }


def _reply(error: str, started: float) -> dict:
    return {"text": "", "error": error, "seconds": time.time() - started,
            "finish_reason": "", "reasoning_chars": 0, "completion_tokens": 0}


async def call(base: str, key: str, model: str, messages, *, json_mode=False,
               max_tokens=64, timeout=90.0):
    """One HTTP call, returning (text, error, usage_seconds)."""
    reply = await call_detail(base, key, model, messages, json_mode=json_mode,
                              max_tokens=max_tokens, timeout=timeout)
    return reply["text"], reply["error"], reply["seconds"]


async def call_roomy(base: str, key: str, model: str, messages, *, json_mode=False,
                     max_tokens=1024, timeout=180.0, ceiling=32000):
    """Call, and give the model room when the limit -- not the model -- cut it off.

    A thinking model spends part of the budget before it writes a word. With a
    small budget that produces an empty message, and with a middling one it
    produces a file truncated in the middle of a <style> block. Neither is a
    fact about the model; both are facts about the limit used to ask. So the
    call is repeated with more room while the reply is empty, or while the
    endpoint itself says finish_reason == "length".

    It stops as soon as the answer is complete, and stops growing at the
    ceiling. A model that refuses -- completes normally with nothing to say --
    is not retried: that refusal is a real answer.

    Returns the same dict as call_detail plus "note": a true, short account of
    what the limit did, so a failure is readable rather than mysterious.
    """
    budget = max_tokens
    reply = await call_detail(base, key, model, messages, json_mode=json_mode,
                              max_tokens=budget, timeout=timeout)
    notes = []
    while not reply["error"] and budget * 2 <= ceiling:
        empty = not reply["text"].strip()
        cut_off = reply["finish_reason"] == "length"
        if not (empty or cut_off):
            break
        # An empty reply only means "starved" when the endpoint says the budget
        # went somewhere: a finish of length, or reasoning that used it up.
        if empty and not (cut_off or reply["reasoning_chars"] > 0):
            break
        budget *= 2
        notes.append((f"{'empty' if empty else 'cut off'} at {budget // 2} "
                      f"(reasoning {reply['reasoning_chars']} chars, "
                      f"finish={reply['finish_reason'] or 'unknown'})"))
        reply = await call_detail(base, key, model, messages, json_mode=json_mode,
                                  max_tokens=budget, timeout=timeout)
    reply["note"] = (f"{'; '.join(notes)}; answered at {budget} tokens" if notes else "")
    reply["budget"] = budget
    return reply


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
        print(f"\nmodel     {model}")
        print("          (chosen from the list; pass --model to test another)")
    else:
        print(f"\nmodel     {model}")

    results = []

    first = await call_roomy(
        args.base_url, key, model,
        [{"role": "user", "content": "Reply with exactly: READY"}], max_tokens=512,
        ceiling=4096)
    text, error, seconds = first["text"], first["error"], first["seconds"]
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
    reply = await call_roomy(
        args.base_url, key, model,
        [{"role": "user", "content": long_prompt}], max_tokens=8000, timeout=300,
        ceiling=32000)
    text, error, seconds = reply["text"], reply["error"], reply["seconds"]
    wrote_code = ("<canvas" in text or "getContext" in text) and "requestAnimationFrame" in text
    # Keep the reply: "no canvas+loop" is a claim about someone's output and
    # must be checkable, not a verdict the reader has to take on faith.
    try:
        Path("/tmp/long_reply.txt").write_text(text, encoding="utf-8")
    except OSError:
        pass
    marks = [m for m in ("<canvas", "getContext", "requestAnimationFrame",
                         "setInterval", "<script", "<!DOCTYPE", "```")
             if m in text]
    detail = f"{seconds:.1f}s, {len(text)} chars"
    if text.strip():
        detail += f" [found: {', '.join(marks) or 'none of the markers'}]"
    if error:
        detail += f" -- {error}"
    elif reply["note"]:
        detail += f" -- {reply['note']}"
    elif not text.strip():
        detail += (f" -- empty message after {reply['completion_tokens']} tokens"
                   f" (finish={reply['finish_reason'] or 'unknown'})")
    elif not wrote_code:
        detail += " -- no canvas+loop in the reply"
    results.append(("long output (code)", OK if wrote_code else BAD, detail))

    reply_fa = await call_roomy(
        args.base_url, key, model,
        [{"role": "user", "content":
          "یک گزارش کوتاه دو جمله‌ای به فارسی دربارهٔ ماست میوه‌ای بنویس. "
          "فقط متن فارسی، بدون توضیح انگلیسی."}], max_tokens=1500, ceiling=6000)
    text, error, seconds = reply_fa["text"], reply_fa["error"], reply_fa["seconds"]
    persian = len(re.findall(r"[\u0600-\u06FF]", text))
    fa_detail = f"{seconds:.1f}s, {persian} Persian characters"
    if text.strip() and persian < 40:
        fa_detail += f" -- the reply was {text.strip()[:40]!r}"
    results.append(("Persian output", OK if persian >= 40 else BAD, fa_detail))

    last = await call_roomy(
        args.base_url, key, model,
        [{"role": "user", "content":
          "Follow this instruction precisely: write a three-word slogan for a "
          "fruit-yoghurt brand, all in capitals, and nothing else."}],
        max_tokens=1024, ceiling=8192)
    text, error, seconds = last["text"], last["error"], last["seconds"]
    words = re.findall(r"[A-Za-z\u0600-\u06FF]+", text)
    followed = bool(words) and all(w.isupper() for w in words) and 1 <= len(words) <= 8
    why = f"{seconds:.1f}s -- {text.strip()[:60]!r}"
    if not text.strip():
        why = (f"{seconds:.1f}s -- empty message even at {last['budget']} tokens"
               f" (finish={last['finish_reason'] or 'unknown'})")
    elif not followed:
        why += f" ({len(words)} words, capitals={all(w.isupper() for w in words)})"
    results.append(("instruction follow", OK if followed else BAD, why))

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
