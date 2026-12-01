"""Verify the researcher's public GitHub repository-search path independently."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ai_company.core.github_tools import GitHubDiscoveryError, search_repositories


def main() -> int:
    try:
        result = asyncio.run(search_repositories("business plan"))
    except GitHubDiscoveryError:
        print(json.dumps({"stage": "researcher_github_search", "ok": False,
                          "endpoint_reached": False}, sort_keys=True), flush=True)
        return 1
    rows = result.get("results") or []
    print(json.dumps({"stage": "researcher_github_search", "ok": bool(rows),
                      "endpoint_reached": True, "result_count": len(rows),
                      "incomplete": bool(result.get("incomplete"))}, sort_keys=True), flush=True)
    return 0 if rows else 1


if __name__ == "__main__":
    raise SystemExit(main())
