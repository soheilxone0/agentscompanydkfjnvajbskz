"""Verify public web search independently of the full project run."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ai_company.core.web_research import WebResearchError, search_web


def main() -> int:
    try:
        result = asyncio.run(search_web("business plan"))
    except WebResearchError:
        print(json.dumps({"stage": "researcher_public_web_search", "ok": False,
                          "endpoint_reached": False}, sort_keys=True), flush=True)
        return 1
    rows = result.get("results") or []
    print(json.dumps({"stage": "researcher_public_web_search", "ok": bool(rows),
                      "endpoint_reached": True, "result_count": len(rows),
                      "provider": result.get("provider")}, sort_keys=True), flush=True)
    return 0 if rows else 1


if __name__ == "__main__":
    raise SystemExit(main())
