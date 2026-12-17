"""Public GitHub repository discovery and README inspection.

Only github.com's API is contacted. The search terms are sent to GitHub, and
README text may be sent to the selected agent's configured model. Results are
untrusted: never execute, install, or grant access based on this module.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import json
import re
from typing import Any, Dict

import httpx
from ..core.tls import client_options

API = "https://api.github.com"
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\Z")


class GitHubDiscoveryError(ValueError):
    """Sanitized error for the founder console."""


def validate_repo(repo: str) -> str:
    if not SLUG.fullmatch(repo) or any(part in {".", ".."} for part in repo.split("/")):
        raise GitHubDiscoveryError("Use a GitHub owner/repository name")
    return repo


def _summary(row: Dict[str, Any]) -> Dict[str, Any]:
    full_name = row.get("full_name")
    if not isinstance(full_name, str):
        raise GitHubDiscoveryError("GitHub returned an invalid repository")
    validate_repo(full_name)
    license_ = row.get("license") if isinstance(row.get("license"), dict) else {}
    return {"repo": full_name, "url": "https://github.com/" + full_name,
            "description": str(row.get("description") or "")[:500],
            "stars": max(0, int(row.get("stargazers_count") or 0)),
            "pushed_at": str(row.get("pushed_at") or "")[:40],
            "license": str(license_.get("spdx_id") or "unknown")[:80],
            "archived": bool(row.get("archived"))}


async def _get(path: str, *, params: Dict[str, Any] | None = None, max_bytes: int = 1_000_000, db=None) -> Dict[str, Any]:
    data = bytearray()
    try:
        from .traffic import async_hooks
        async with httpx.AsyncClient(**client_options({"timeout": httpx.Timeout(15.0), "follow_redirects": False, "event_hooks": async_hooks("github_discovery", db), "headers": {"Accept": "application/vnd.github+json", "User-Agent": "Ravinqa-tool-discovery"}})) as client:
            async with client.stream("GET", API + path, params=params) as response:
                if response.status_code != 200:
                    raise GitHubDiscoveryError(f"GitHub returned HTTP {response.status_code}; check rate limits or repository visibility")
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > max_bytes:
                        raise GitHubDiscoveryError("GitHub response was too large")
    except GitHubDiscoveryError:
        raise
    except httpx.TimeoutException as exc:
        raise GitHubDiscoveryError("GitHub request timed out") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise GitHubDiscoveryError("GitHub connection failed") from exc
    try:
        result = json.loads(data)
    except (ValueError, UnicodeDecodeError) as exc:
        raise GitHubDiscoveryError("GitHub returned invalid data") from exc
    if not isinstance(result, dict):
        raise GitHubDiscoveryError("GitHub returned invalid data")
    return result


async def search_repositories(query: str, *, db=None) -> Dict[str, Any]:
    # Limit the query to words, not GitHub's arbitrary search qualifiers. The
    # frontend tells the founder that the query is sent to GitHub.
    clean = re.sub(r"[^\w\s.+-]", " ", query, flags=re.UNICODE)
    clean = " ".join(clean.split())[:100]
    if len(clean) < 2:
        raise GitHubDiscoveryError("Enter at least two search characters")
    since = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=365)).isoformat()
    data = await _get("/search/repositories", params={
        "q": f"{clean} in:name,description archived:false pushed:>={since}",
        "sort": "stars", "order": "desc", "per_page": 12,
    }, db=db)
    rows = data.get("items")
    if not isinstance(rows, list):
        raise GitHubDiscoveryError("GitHub did not return a repository list")
    results = []
    for row in rows[:12]:
        if not isinstance(row, dict) or row.get("archived"):
            continue
        try:
            results.append(_summary(row))
        except (GitHubDiscoveryError, TypeError, ValueError, OverflowError):
            continue
    return {"query": clean, "since": since, "results": results,
            "incomplete": bool(data.get("incomplete_results")),
            "note": "Recently pushed and popular are search signals, not proof of safety, quality or suitability."}


async def inspect_repository(repo: str, *, db=None) -> Dict[str, Any]:
    repo = validate_repo(repo)
    meta = await _get("/repos/" + repo, db=db)
    summary = _summary(meta)
    if summary["repo"].casefold() != repo.casefold():
        raise GitHubDiscoveryError("GitHub returned a different repository")
    readme = await _get("/repos/" + repo + "/readme", max_bytes=1_500_000, db=db)
    content = readme.get("content")
    if readme.get("encoding") != "base64" or not isinstance(content, str):
        raise GitHubDiscoveryError("GitHub did not return a readable README")
    try:
        decoded = base64.b64decode("".join(content.split()), validate=True)
        text = decoded.decode("utf-8", errors="replace")[:6000]
    except (ValueError, binascii.Error) as exc:
        raise GitHubDiscoveryError("GitHub README could not be decoded") from exc
    return {**summary, "readme_excerpt": text, "readme_truncated": len(decoded) > len(text.encode("utf-8"))}
