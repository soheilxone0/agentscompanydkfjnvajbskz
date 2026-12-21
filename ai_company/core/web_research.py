"""Public web search, page reading, and bounded file download helpers.

All fetched content is untrusted data. Requests are HTTPS-only, redirects are
rejected, DNS answers and the connected peer must be globally routable, and
response sizes/time are bounded. Downloads are stored as opaque files under the
application upload directory; they are never executed.
"""
from __future__ import annotations

import asyncio
import html
from html.parser import HTMLParser
import ipaddress
import json
import re
import socket
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import httpx
from ..core.tls import client_options

SEARCH_URL = "https://html.duckduckgo.com/html/"

# One search host is a single point of failure: a corporate network, a national
# block, a bot-check page or a provider outage silently removes all research.
# Each engine is tried in order until usable result links are parsed. They are
# separate hosts on purpose, so a block of one is not a block of all.
SEARCH_ENGINES = (
    {"id": "duckduckgo", "url": "https://html.duckduckgo.com/html/", "method": "post",
     "param": "q", "label": "DuckDuckGo"},
    {"id": "brave", "url": "https://search.brave.com/search", "method": "get",
     "param": "q", "label": "Brave"},
    {"id": "startpage", "url": "https://www.startpage.com/sp/search", "method": "get",
     "param": "query", "label": "Startpage"},
    {"id": "mojeek", "url": "https://www.mojeek.com/search", "method": "get",
     "param": "q", "label": "Mojeek"},
)
MAX_SEARCH_BYTES = 1_000_000
MAX_PAGE_BYTES = 1_500_000
MAX_RESULTS = 10
DNS_LOOKUP_TIMEOUT_SECONDS = 5.0
SEARCH_ENGINE_TIMEOUT_SECONDS = 15.0
WEB_OPERATION_TIMEOUT_SECONDS = 45.0
SEARCH_OPERATION_TIMEOUT_SECONDS = SEARCH_ENGINE_TIMEOUT_SECONDS * len(SEARCH_ENGINES)


class WebResearchError(ValueError):
    """Safe-to-display validation or remote web error."""


class _SearchResults(HTMLParser):
    """Extract result links across search engines, preferring result-specific anchors.

    Search engines do not share DuckDuckGo's ``result__a`` class. Keep that
    selector, recognize the common title selectors used by the configured
    alternatives, and retain other titled links as a last-resort fallback. The
    caller removes links that still point at a search-engine host.
    """
    TITLE_CLASSES = {
        "result__a", "snippet-title", "result-link", "w-gl__result-title",
        "oblink", "result-title", "result-header", "result__title",
        "web-result-link",
    }
    SNIPPET_CLASSES = {
        "result__snippet", "snippet-description", "result-description",
        "w-gl__description", "obdesc", "result-snippet",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None
        self._capture = ""
        self._snippet_index = -1

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag in {"a", "div", "span"} and classes & self.SNIPPET_CLASSES:
            self._capture = "snippet"
            self._snippet_index = len(self.rows) - 1
            return
        if tag == "a" and attrs.get("href"):
            known_result = bool(classes & self.TITLE_CLASSES)
            self._current = {
                "url": attrs.get("href", ""), "title": "", "snippet": "",
                "_known_result": "1" if known_result else "0",
            }
            self._capture = "title"

    def handle_data(self, data):
        if self._capture == "snippet" and 0 <= self._snippet_index < len(self.rows):
            row = self.rows[self._snippet_index]
            row["snippet"] = (row.get("snippet", "") + " " + data).strip()[:800]
        elif self._current is not None and self._capture == "title":
            self._current["title"] = (self._current.get("title", "") + " " + data).strip()[:300]

    def handle_endtag(self, tag):
        if tag == "a" and self._current is not None and self._capture == "title":
            if self._current.get("url") and self._current.get("title"):
                self.rows.append(self._current)
            self._current = None
            self._capture = ""
        elif tag in {"a", "div", "span"} and self._capture == "snippet":
            self._capture = ""
            self._snippet_index = -1


class _Text(HTMLParser):
    DROP = {"script", "style", "noscript", "svg", "nav", "footer", "header"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._title = False
        self._drop = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.DROP:
            self._drop += 1
        if tag == "title":
            self._title = True

    def handle_endtag(self, tag):
        if tag in self.DROP and self._drop:
            self._drop -= 1
        if tag == "title":
            self._title = False

    def handle_data(self, data):
        text = " ".join(data.split())
        if not text:
            return
        if self._title:
            self.title = (self.title + " " + text).strip()[:300]
        elif not self._drop:
            self.parts.append(text)


def _clean_url(url: str) -> str:
    if not isinstance(url, str) or len(url) > 2048:
        raise WebResearchError("Use a valid public HTTPS URL")
    parts = urlsplit(url)
    if parts.scheme.lower() != "https" or not parts.hostname or parts.username or parts.password:
        raise WebResearchError("Only public HTTPS URLs without embedded credentials are allowed")
    if parts.port not in (None, 443):
        raise WebResearchError("Non-standard web ports are not allowed")
    host = parts.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".test")):
        raise WebResearchError("Private and local network addresses are not allowed")
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        address = None
    if address and not address.is_global:
        raise WebResearchError("Private and local network addresses are not allowed")
    return url


async def _validate_public_host(host: str) -> set[str]:
    try:
        addresses = await asyncio.wait_for(
            asyncio.to_thread(socket.getaddrinfo, host, 443, type=socket.SOCK_STREAM),
            timeout=DNS_LOOKUP_TIMEOUT_SECONDS)
    except asyncio.TimeoutError as exc:
        raise WebResearchError("The public host lookup timed out") from exc
    except OSError as exc:
        raise WebResearchError("The public host could not be resolved") from exc
    ips = {item[4][0].split("%", 1)[0] for item in addresses}
    if not ips:
        raise WebResearchError("The public host has no address")
    try:
        if any(not ipaddress.ip_address(value).is_global for value in ips):
            raise WebResearchError("Private and local network addresses are not allowed")
    except ValueError as exc:
        raise WebResearchError("The public host returned an invalid network address") from exc
    return ips


def _connected_peer(response: httpx.Response) -> str | None:
    try:
        stream = response.extensions.get("network_stream")
        address = stream.get_extra_info("server_addr") if stream else None
        return str(address[0]) if address else None
    except Exception:
        return None


async def _download_response(url: str, *, max_bytes: int, accept: str) -> tuple[bytes, str, str]:
    """Bound DNS, connection, and the full body read by one wall-clock limit."""
    try:
        return await asyncio.wait_for(
            _download_response_inner(url, max_bytes=max_bytes, accept=accept),
            timeout=WEB_OPERATION_TIMEOUT_SECONDS)
    except asyncio.TimeoutError as exc:
        raise WebResearchError(
            f"The public web request exceeded {WEB_OPERATION_TIMEOUT_SECONDS:g}s") from exc


async def _download_response_inner(url: str, *, max_bytes: int, accept: str) -> tuple[bytes, str, str]:
    url = _clean_url(url)
    host = urlsplit(url).hostname or ""
    allowed_ips = await _validate_public_host(host)
    data = bytearray()
    try:
        async with httpx.AsyncClient(**client_options({"timeout": httpx.Timeout(20.0), "follow_redirects": False, "headers": {"User-Agent": "Ravinqa-WebResearch/1.0", "Accept": accept}})) as client:
            async with client.stream("GET", url) as response:
                if 300 <= response.status_code < 400:
                    # Reject redirects rather than risk an unchecked hop to an
                    # internal address or a downgrade to a non-HTTPS scheme.
                    raise WebResearchError("Redirected URLs must be opened directly after review")
                if response.status_code != 200:
                    raise WebResearchError(f"The web host returned HTTP {response.status_code}")
                peer = _connected_peer(response)
                if peer and (not ipaddress.ip_address(peer).is_global or peer not in allowed_ips):
                    raise WebResearchError("The connected host did not match its validated public address")
                content_type = response.headers.get("content-type", "application/octet-stream").split(";", 1)[0].lower()
                length = response.headers.get("content-length")
                if length and int(length) > max_bytes:
                    raise WebResearchError("The file exceeds the configured download size limit")
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > max_bytes:
                        raise WebResearchError("The response exceeds the configured size limit")
    except WebResearchError:
        raise
    except (httpx.HTTPError, OSError, ValueError) as exc:
        raise WebResearchError("The public web request failed") from exc
    return bytes(data), content_type, url


def _search_target(href: str, *, base_url: str = SEARCH_URL) -> str:
    href = html.unescape(href)
    candidate = urljoin(base_url, href)
    query = parse_qs(urlsplit(candidate).query)
    if urlsplit(candidate).hostname in {"duckduckgo.com", "www.duckduckgo.com", "html.duckduckgo.com"} and query.get("uddg"):
        candidate = unquote(query["uddg"][0])
    return _clean_url(candidate)


async def search_web(query: str, *, limit: int = 8) -> dict[str, Any]:
    """Search the public web, falling back until an engine yields usable links.

    An HTTP 200 is not a successful search: it can be a bot-check page or a
    changed results template. Parse each response before choosing an engine so
    an empty DuckDuckGo shell does not prevent trying Brave, Startpage, or
    Mojeek. ``engine`` records the source of the actual result links.
    """
    clean = " ".join(str(query).split())[:300]
    if len(clean) < 2:
        raise WebResearchError("Enter at least two search characters")
    failures: list[str] = []
    answered_by = ""
    results: list[dict[str, str]] = []
    result_limit = max(1, min(limit, MAX_RESULTS))
    search_hosts = {urlsplit(engine["url"]).hostname or "" for engine in SEARCH_ENGINES}

    for engine in SEARCH_ENGINES:
        try:
            async with httpx.AsyncClient(**client_options({"timeout": httpx.Timeout(SEARCH_ENGINE_TIMEOUT_SECONDS), "follow_redirects": False, "headers": {"User-Agent": "Ravinqa-WebResearch/1.0", "Accept": "text/html"}})) as client:
                if engine["method"] == "post":
                    attempt = await asyncio.wait_for(
                        client.post(engine["url"], data={engine["param"]: clean}),
                        timeout=SEARCH_ENGINE_TIMEOUT_SECONDS)
                else:
                    attempt = await asyncio.wait_for(
                        client.get(engine["url"], params={engine["param"]: clean}),
                        timeout=SEARCH_ENGINE_TIMEOUT_SECONDS)
        except (httpx.HTTPError, asyncio.TimeoutError) as exc:
            failures.append(f"{engine['id']}:{type(exc).__name__}")
            continue
        if attempt.status_code != 200 or len(attempt.content) > MAX_SEARCH_BYTES:
            failures.append(f"{engine['id']}:http_{attempt.status_code}")
            continue
        if not attempt.text.strip():
            failures.append(f"{engine['id']}:empty")
            continue

        parser = _SearchResults()
        parser.feed(attempt.text)
        seen = set()
        engine_results = []
        # Keep result-class anchors ahead of generic links, which are only a
        # fallback for engines whose markup changed or uses different classes.
        for row in sorted(parser.rows, key=lambda item: item.get("_known_result") != "1"):
            try:
                url = _search_target(row.get("url", ""), base_url=engine["url"])
            except WebResearchError:
                continue
            host = (urlsplit(url).hostname or "").lower().rstrip(".")
            if any(host == blocked or host.endswith("." + blocked)
                   for blocked in search_hosts if blocked):
                continue
            title = " ".join(str(row.get("title") or "").split())[:300]
            if len(title) < 4 or url in seen:
                continue
            seen.add(url)
            engine_results.append({"title": title, "url": url,
                                   "snippet": str(row.get("snippet") or "")[:800]})
            if len(engine_results) >= result_limit:
                break
        if not engine_results:
            failures.append(f"{engine['id']}:no_usable_results")
            continue
        answered_by = engine["id"]
        results = engine_results
        break

    if not answered_by:
        raise WebResearchError(
            "No usable public search results were returned "
            f"({', '.join(failures) or 'no search engine answered'}).")
    label = next((e["label"] for e in SEARCH_ENGINES if e["id"] == answered_by), answered_by)
    return {"query": clean, "results": results, "provider": label,
            "engine": answered_by, "tried": failures}



async def read_web_page(url: str) -> dict[str, Any]:
    data, content_type, final_url = await _download_response(url, max_bytes=MAX_PAGE_BYTES,
                                                              accept="text/html,text/plain;q=0.9")
    if content_type not in {"text/html", "application/xhtml+xml", "text/plain"}:
        raise WebResearchError("This page type is not readable as text; use the bounded download action")
    text = data.decode("utf-8", errors="replace")
    if content_type == "text/plain":
        return {"url": final_url, "title": "", "text": "\n".join(text.splitlines())[:20000],
                "truncated": len(text) > 20000}
    parser = _Text()
    parser.feed(text[:MAX_PAGE_BYTES])
    extracted = "\n".join(parser.parts)
    return {"url": final_url, "title": parser.title, "text": extracted[:20000],
            "truncated": len(extracted) > 20000}


def _filename(response_name: str, content_type: str, url: str) -> str:
    candidate = response_name or Path(urlsplit(url).path).name or "download"
    candidate = unquote(candidate).replace("\\", "/").split("/")[-1]
    candidate = re.sub(r"[^A-Za-z0-9._-]+", "_", candidate).strip("._")[:120]
    return candidate or "download"


async def download_web_file(url: str, uploads_dir: Path, *, max_bytes: int) -> dict[str, Any]:
    data, content_type, final_url = await _download_response(url, max_bytes=max_bytes,
                                                              accept="*/*")
    file_id = uuid.uuid4().hex
    disposition = ""
    # Fetch the suggested filename only from response metadata would require
    # returning it from the transport; use the sanitized URL basename instead.
    name = _filename(disposition, content_type, final_url)
    suffix = Path(name).suffix[:12] or ".bin"
    directory = Path(uploads_dir) / "research-downloads"
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"{file_id}{suffix}"
    destination.write_bytes(data)
    (directory / f"{file_id}.json").write_text(json.dumps(
        {"filename": name, "content_type": content_type}, ensure_ascii=True), encoding="utf-8")
    return {"file_id": file_id, "filename": name, "content_type": content_type,
            "bytes": len(data), "path": str(destination)}


def downloaded_path(uploads_dir: Path, file_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", file_id):
        raise WebResearchError("Unknown downloaded file")
    directory = Path(uploads_dir) / "research-downloads"
    matches = [path for path in directory.glob(file_id + ".*") if path.suffix.lower() != ".json"]
    if len(matches) != 1 or not matches[0].is_file():
        raise WebResearchError("Downloaded file was not found")
    return matches[0]


def downloaded_metadata(uploads_dir: Path, file_id: str) -> dict[str, str]:
    if not re.fullmatch(r"[a-f0-9]{32}", file_id):
        raise WebResearchError("Unknown downloaded file")
    path = Path(uploads_dir) / "research-downloads" / f"{file_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WebResearchError("Downloaded file metadata was not found") from exc
    return {"filename": str(data.get("filename") or "download")[:120],
            "content_type": str(data.get("content_type") or "application/octet-stream")[:120]}
