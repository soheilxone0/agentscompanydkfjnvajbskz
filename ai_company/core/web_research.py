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
# block or a provider outage silently removes all research. Each engine is tried
# in order and the first that answers wins. They are separate hosts on purpose,
# so a block of one is not a block of all.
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


class WebResearchError(ValueError):
    """Safe-to-display validation or remote web error."""


class _SearchResults(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None
        self._capture = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag == "a" and "result__a" in classes:
            self._current = {"url": attrs.get("href", ""), "title": ""}
            self._capture = "title"
        elif tag in {"a", "div", "span"} and "result__snippet" in classes:
            self._capture = "snippet"

    def handle_data(self, data):
        if self._capture == "snippet" and self.rows:
            self.rows[-1]["snippet"] = (self.rows[-1].get("snippet", "") + " " + data).strip()[:800]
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
        addresses = await asyncio.to_thread(socket.getaddrinfo, host, 443, type=socket.SOCK_STREAM)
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


def _search_target(href: str) -> str:
    href = html.unescape(href)
    candidate = urljoin(SEARCH_URL, href)
    query = parse_qs(urlsplit(candidate).query)
    if urlsplit(candidate).hostname in {"duckduckgo.com", "www.duckduckgo.com"} and query.get("uddg"):
        candidate = unquote(query["uddg"][0])
    return _clean_url(candidate)


async def search_web(query: str, *, limit: int = 8) -> dict[str, Any]:
    """Search the public web, trying each engine until one answers.

    The returned dict records which engine answered, so a report never implies
    DuckDuckGo when it was Mojeek, and a caller can see that one host was
    blocked rather than concluding the web is gone.
    """
    clean = " ".join(str(query).split())[:300]
    if len(clean) < 2:
        raise WebResearchError("Enter at least two search characters")
    failures: list[str] = []
    response = None
    answered_by = ""
    for engine in SEARCH_ENGINES:
        try:
            async with httpx.AsyncClient(**client_options({"timeout": httpx.Timeout(15.0), "follow_redirects": False, "headers": {"User-Agent": "Ravinqa-WebResearch/1.0", "Accept": "text/html"}})) as client:
                if engine["method"] == "post":
                    attempt = await client.post(engine["url"], data={engine["param"]: clean})
                else:
                    attempt = await client.get(engine["url"], params={engine["param"]: clean})
        except httpx.HTTPError as exc:
            failures.append(f"{engine['id']}:{type(exc).__name__}")
            continue
        if attempt.status_code != 200 or len(attempt.content) > MAX_SEARCH_BYTES:
            failures.append(f"{engine['id']}:http_{attempt.status_code}")
            continue
        if not attempt.text.strip():
            failures.append(f"{engine['id']}:empty")
            continue
        response, answered_by = attempt, engine["id"]
        break
    if response is None:
        raise WebResearchError(
            "Public web search is unreachable from this machine "
            f"({', '.join(failures) or 'no engine answered'}). Check that the server can reach the internet.")
    parser = _SearchResults()
    parser.feed(response.text)
    results = []
    seen = set()
    for row in parser.rows:
        try:
            url = _search_target(row["url"])
        except WebResearchError:
            continue
        if url in seen:
            continue
        seen.add(url)
        results.append({"title": row.get("title", "")[:300], "url": url,
                        "snippet": row.get("snippet", "")[:800]})
        if len(results) >= max(1, min(limit, MAX_RESULTS)):
            break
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
