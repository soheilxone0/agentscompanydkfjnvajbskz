"""One bounded, real TokenRouter completion for an explicitly approved CI run.

Only the application adapter is exercised. The prompt is fixed and synthetic;
no repository documents are sent. The API key and model response are never
printed. Exactly one attempt is made with at most 64 output tokens.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PROVIDER = "tokenrouter-com"
MODEL = "deepseek/deepseek-v4.1-flash-1017-free"
BASE_URL = "https://api.tokenrouter.com/v1"
MARKER = "RAVINQA_TOKENROUTER_OK"


def main() -> int:
    secret = os.environ.get("COMPANY_LLM_API_KEY", "")
    if not secret.strip():
        print("Live model test not run: required GitHub Actions secret is missing.")
        return 2

    # Load the same application adapter and request accounting used by Ravinqa.
    from ai_company.core.config import get_settings
    from ai_company.core.db import get_db
    from ai_company.core.llm import build_llm, call_llm, safe_model_error
    from ai_company.models import ModelConfig

    settings = get_settings(refresh=True)
    settings.llm_provider = PROVIDER
    settings.llm_model = MODEL
    settings.llm_base_url = BASE_URL
    settings.llm_api_key = secret
    settings.llm_max_tokens = 64
    settings.llm_timeout = 45.0
    settings.ensure_dirs()
    db = get_db(refresh=True)
    try:
        model = build_llm(settings, ModelConfig(
            provider=PROVIDER, model=MODEL, base_url=BASE_URL, max_tokens=64,
        ), db=db)
        result = asyncio.run(call_llm(
            model,
            [{"role": "user", "content": f"Reply with exactly this marker and nothing else: {MARKER}"}],
            temperature=0,
            max_tokens=64,
            agent_id="ceo",
            kind="connection_test",
            retries=0,
        ))
        if result.error:
            # safe_model_error intentionally maps arbitrary upstream bodies and
            # exceptions to a small allow-listed category.
            print(json.dumps({"ok": False, "error": safe_model_error(result.error),
                              "provider": PROVIDER, "model": MODEL}))
            return 1
        if MARKER not in result.text:
            print(json.dumps({"ok": False, "error": "unexpected_model_reply",
                              "provider": PROVIDER, "model": MODEL}))
            return 1
        print(json.dumps({"ok": True, "provider": PROVIDER, "model": MODEL,
                          "tokens_in": result.tokens_in, "tokens_out": result.tokens_out,
                          "estimated_usage": result.estimated}, ensure_ascii=True))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
