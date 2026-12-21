"""Public web research helpers are tested with mocked HTTP, not live sites."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from ai_company.core import web_research as web


def test_public_https_guard_rejects_local_and_non_https_targets():
    for url in ("http://example.org/", "https://127.0.0.1/", "https://localhost/",
                "https://example.org:8443/", "https://user:pass@example.org/"):
        with pytest.raises(web.WebResearchError):
            web._clean_url(url)
    assert web._clean_url("https://example.org/safe") == "https://example.org/safe"


def test_search_results_parse_titles_snippets_and_drop_unsafe_urls():
    parser = web._SearchResults()
    parser.feed('''<div class="result"><a class="result__a" href="https://example.org/a">Example <b>site</b></a>
      <a class="result__snippet">A useful public page</a></div>
      <a class="result__a" href="http://bad.example/">insecure</a>''')
    assert parser.rows[0]["url"] == "https://example.org/a"
    assert "Example" in parser.rows[0]["title"] and "site" in parser.rows[0]["title"]
    assert "useful" in parser.rows[0]["snippet"]
    assert web._search_target("https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2F") == "https://example.org/"
    with pytest.raises(web.WebResearchError):
        web._search_target("https://duckduckgo.com/l/?uddg=http%3A%2F%2F127.0.0.1%2F")


def test_search_parser_accepts_alternative_engine_title_classes():
    parser = web._SearchResults()
    parser.feed('<a class="snippet-title" href="https://example.org/mayo">Iran mayonnaise market</a>')
    assert parser.rows[0]["url"] == "https://example.org/mayo"
    assert parser.rows[0]["_known_result"] == "1"
    assert "mayonnaise" in parser.rows[0]["title"]


@pytest.mark.asyncio
async def test_public_host_dns_lookup_has_an_absolute_deadline(monkeypatch):
    async def stuck_dns(*_args, **_kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(web.asyncio, "to_thread", stuck_dns)
    monkeypatch.setattr(web, "DNS_LOOKUP_TIMEOUT_SECONDS", 0.02)
    with pytest.raises(web.WebResearchError, match="lookup timed out"):
        await web._validate_public_host("example.org")


@pytest.mark.asyncio
async def test_full_page_read_has_a_wall_clock_deadline(monkeypatch):
    async def trickling_response(*_args, **_kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(web, "_download_response_inner", trickling_response)
    monkeypatch.setattr(web, "WEB_OPERATION_TIMEOUT_SECONDS", 0.02)
    with pytest.raises(web.WebResearchError, match="exceeded 0.02s"):
        await web._download_response("https://example.org/page", max_bytes=1024, accept="text/html")


@pytest.mark.asyncio
async def test_search_falls_through_an_http_200_page_with_no_results(monkeypatch):
    original = httpx.AsyncClient
    engines = (
        {"id": "duckduckgo", "url": "https://html.duckduckgo.com/html/", "method": "post",
         "param": "q", "label": "DuckDuckGo"},
        {"id": "brave", "url": "https://search.brave.com/search", "method": "get",
         "param": "q", "label": "Brave"},
    )

    def client_factory(*args, **kwargs):
        def handler(request):
            if request.url.host == "html.duckduckgo.com":
                return httpx.Response(200, content=b"<html><body>bot check</body></html>")
            return httpx.Response(200, content=(
                b'<a class="snippet-title" href="https://example.org/mayo">'
                b"Iran mayonnaise market data</a>"))
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(web, "SEARCH_ENGINES", engines)
    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    result = await web.search_web("mayonnaise market Iran")
    assert result["engine"] == "brave"
    assert result["tried"] == ["duckduckgo:no_usable_results"]
    assert result["results"][0]["url"] == "https://example.org/mayo"


@pytest.mark.asyncio
async def test_search_and_page_read_extract_untrusted_text(monkeypatch):
    original = httpx.AsyncClient
    def client_factory(*args, **kwargs):
        def handler(request):
            if request.url.host == "html.duckduckgo.com":
                body = (b'<a class="result__a" href="https://example.org/a">Example page</a>'
                        b'<a class="result__snippet">Public snippet</a>')
                return httpx.Response(200, content=body)
            return httpx.Response(200, headers={"content-type": "text/html"}, content=(
                b"<title>Safe title</title><script>secret()</script><p>Visible text</p>"))
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)
    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(web, "_validate_public_host", lambda _host: asyncio.sleep(0, result={"93.184.216.34"}))
    results = await web.search_web("public research")
    assert results["results"][0]["url"] == "https://example.org/a"
    assert results["results"][0]["snippet"] == "Public snippet"
    page = await web.read_web_page("https://example.org/page")
    assert page["title"] == "Safe title"
    assert "Visible text" in page["text"] and "secret" not in page["text"]


@pytest.mark.asyncio
async def test_download_is_bounded_and_saved_under_opaque_id(monkeypatch, tmp_path):
    original = httpx.AsyncClient
    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(
            lambda request: httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF-data")), **kwargs)
    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(web, "_validate_public_host", lambda _host: asyncio.sleep(0, result={"93.184.216.34"}))
    file = await web.download_web_file("https://example.org/plan.pdf", tmp_path, max_bytes=100)
    assert file["filename"] == "plan.pdf" and file["bytes"] == 9
    path = web.downloaded_path(tmp_path, file["file_id"])
    assert path.read_bytes() == b"%PDF-data"
    assert web.downloaded_metadata(tmp_path, file["file_id"])["filename"] == "plan.pdf"
    with pytest.raises(web.WebResearchError):
        await web.download_web_file("https://example.org/plan.pdf", tmp_path, max_bytes=4)


def test_web_research_routes_require_founder_auth(client, company):
    settings = company["settings"]
    settings.require_founder_token = True
    settings.founder_token = "web-research-test-founder"
    assert client.post("/api/tools/web/search", json={"agent_id": "researcher", "query": "public web"}).status_code == 403
    assert client.post("/api/tools/web/read", json={"agent_id": "researcher", "url": "https://example.org"}).status_code == 403
    assert client.post("/api/tools/web/download", json={"agent_id": "researcher", "url": "https://example.org/a"}).status_code == 403


def test_web_research_routes_return_live_tool_data_for_an_authorized_agent(client, company, monkeypatch):
    import ai_company.core.web_research as web_module
    service = company["service"]
    settings = company["settings"]
    settings.require_founder_token = True
    settings.founder_token = "web-research-test-founder"

    async def ready(_agent):
        return {"assessment_id": "test-ready"}
    async def no_wait():
        return None
    monkeypatch.setattr(service, "ensure_direct_agent", ready)
    monkeypatch.setattr(service.resources, "wait_for_capacity", no_wait)
    monkeypatch.setattr(service.engine.readiness, "assert_ready", lambda *_a, **_k: None)
    async def search(query):
        return {"query": query, "provider": "mock-web", "results": [{
            "title": "Public result", "url": "https://example.org", "snippet": "snippet"}]}
    async def read(url):
        return {"url": url, "title": "Page", "text": "public text", "truncated": False}
    monkeypatch.setattr(web_module, "search_web", search)
    monkeypatch.setattr(web_module, "read_web_page", read)
    headers = {"X-Founder-Token": settings.founder_token}
    found = client.post("/api/tools/web/search", headers=headers,
                       json={"agent_id": "researcher", "query": "climate data"})
    assert found.status_code == 200 and found.json()["results"][0]["title"] == "Public result"
    page = client.post("/api/tools/web/read", headers=headers,
                       json={"agent_id": "researcher", "url": "https://example.org"})
    assert page.status_code == 200 and page.json()["text"] == "public text"


@pytest.mark.asyncio
async def test_download_route_stores_non_executable_file_and_serves_it_after_auth(
        client, company, monkeypatch, tmp_path):
    import ai_company.core.web_research as web_module
    import ai_company.core.knowledge as knowledge_module
    service = company["service"]
    settings = company["settings"]
    settings.require_founder_token = True
    settings.founder_token = "web-download-test-founder"
    settings.data_dir = tmp_path

    async def ready(_agent):
        return {"assessment_id": "download-ready"}
    async def no_wait():
        return None
    monkeypatch.setattr(service, "ensure_direct_agent", ready)
    monkeypatch.setattr(service.resources, "wait_for_capacity", no_wait)
    monkeypatch.setattr(service.engine.readiness, "assert_ready", lambda *_a, **_k: None)

    async def download(_url, uploads_dir, *, max_bytes):
        directory = uploads_dir / "research-downloads"
        directory.mkdir(parents=True, exist_ok=True)
        file_id = "a" * 32
        saved = directory / f"{file_id}.txt"
        saved.write_text("downloaded bytes", encoding="utf-8")
        (directory / f"{file_id}.json").write_text(
            '{"filename":"notes.txt","content_type":"text/plain"}', encoding="utf-8")
        return {"file_id": file_id, "filename": "notes.txt", "content_type": "text/plain",
                "bytes": 16, "path": str(saved)}
    monkeypatch.setattr(web_module, "download_web_file", download)
    monkeypatch.setattr(knowledge_module, "_extract_text", lambda *_a, **_k: "safe preview")
    headers = {"X-Founder-Token": settings.founder_token}
    downloaded = client.post("/api/tools/web/download", headers=headers,
        json={"agent_id": "researcher", "url": "https://example.org/notes.txt"})
    assert downloaded.status_code == 200
    result = downloaded.json()
    assert result["text_preview"] == "safe preview" and "path" not in result
    file_response = client.get(result["download_url"], headers=headers)
    assert file_response.status_code == 200 and file_response.content == b"downloaded bytes"
