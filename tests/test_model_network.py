"""Network routing, no-key diagnosis and real loopback proxy regressions.

These tests use synthetic credentials and disposable local stubs; no external
model account or real user network is contacted.
"""
from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from ai_company.core.model_network import model_http_options, validate_model_network_route
from ai_company.models import ModelConfig


def auth(company):
    company["settings"].require_founder_token = True
    company["settings"].founder_token = "test-founder"
    return {"X-Founder-Token": "test-founder"}


@pytest.mark.parametrize("route,expected", [
    ("inherit", "inherit"), ("auto", "auto"), ("direct", "direct"),
    (" http://LOCALHOST:7890/ ", "http://localhost:7890"),
    ("socks5://127.0.0.1:10808", "socks5://127.0.0.1:10808"),
    ("http://[::1]:1234", "http://[::1]:1234"),
])
def test_network_route_validation_accepts_only_explicit_local_routes(route, expected):
    assert validate_model_network_route(route) == expected
    assert ModelConfig(network_route=route).network_route == expected


@pytest.mark.parametrize("route", [
    "", "proxy", "http://127.0.0.1", "http://127.0.0.1:0", "http://127.0.0.1:65536",
    "https://127.0.0.1:1234", "socks4://127.0.0.1:1234", "http://remote.example:1234",
    "http://192.168.1.2:1234", "http://localhost.evil.example:1234", "http://user:secret@127.0.0.1:1234",
    "http://127.0.0.1:1234/path", "http://127.0.0.1:1234?", "http://127.0.0.1:1234#fragment",
    "http://127.0.0.1:1234\r\nAuthorization: secret", "x" * 257,
])
def test_network_route_rejects_remote_credentials_and_malformed_values(route):
    with pytest.raises(ValueError) as error:
        validate_model_network_route(route)
    assert "secret" not in str(error.value)
    with pytest.raises(ValueError) as error:
        ModelConfig(network_route=route)
    assert "secret" not in str(error.value)


def test_direct_ignores_proxy_environment_but_never_disables_tls(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    assert model_http_options("auto") == {}
    assert model_http_options("direct") == {"trust_env": False}
    assert model_http_options("http://127.0.0.1:1234") == {"proxy": "http://127.0.0.1:1234"}


def test_model_network_inheritance_is_independent_of_provider(company):
    from ai_company.core.llm import build_llm, resolve_model_config

    settings = company["settings"]
    shared = {"default_model": {"provider": "tokenrouter-com", "model": "x",
                                 "network_route": "socks5://127.0.0.1:1234"}}
    inherited = resolve_model_config(settings, ModelConfig(provider="arena", model="other"), shared)
    assert inherited.network_route == "socks5://127.0.0.1:1234"
    assert build_llm(settings, inherited).network_route == inherited.network_route
    overridden = resolve_model_config(settings, ModelConfig(provider="arena", model="other", network_route="direct"), shared)
    assert overridden.network_route == "direct"
    assert resolve_model_config(settings, None, {}).network_route == "auto"


def test_anthropic_preview_and_chat_use_the_same_route(client, company, monkeypatch):
    headers = auth(company)
    route = "socks5://127.0.0.1:1234"
    original = httpx.AsyncClient
    seen = []
    def handler(req):
        assert req.headers["x-api-key"] == "test-anthropic-key"
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        return httpx.Response(200, json={"content": [{"type": "text", "text": "local response"}],
                                         "usage": {"input_tokens": 1, "output_tokens": 1}})
    def wrapped(*args, **kwargs):
        seen.append(kwargs.get("proxy"))
        # Transport double intentionally replaces the socket proxy; the real
        # SOCKS protocol is exercised separately against a local tunnel.
        kwargs.pop("proxy", None)
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)
    monkeypatch.setattr(httpx, "AsyncClient", wrapped)
    preview = {"provider": "anthropic", "network_route": route, "api_key": "test-anthropic-key"}
    assert client.post("/api/model/discover", headers=headers, json=preview).status_code == 200
    assert client.put("/api/model/shared", headers=headers, json={**preview, "model": "test-model"}).status_code == 200
    assert client.post("/api/model/test", headers=headers, json={}).json()["ok"]
    assert seen == [route, route]


def test_connection_check_is_founder_only_keyless_and_does_not_follow_redirects(client, company, monkeypatch):
    from ai_company.core.vault import Vault

    headers = auth(company)
    secret = "saved-credential-that-never-leaves"
    assert client.put("/api/model/shared", headers=headers,
        json={"provider": "tokenrouter-com", "model": "example", "api_key": secret}).status_code == 200
    def forbid_vault(*args, **kwargs):
        raise AssertionError("The diagnostic must not read the vault")
    monkeypatch.setattr(Vault, "get", forbid_vault)
    seen = []
    original = httpx.AsyncClient
    def handler(req):
        seen.append(req)
        assert str(req.url) == "https://api.tokenrouter.com/v1/models"
        assert "authorization" not in req.headers and "x-api-key" not in req.headers
        return httpx.Response(302, headers={"Location": "https://other.invalid/"}, content=b"private data")
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: original(*a, transport=httpx.MockTransport(handler), **kw))
    assert client.post("/api/model/connection-check", json={}).status_code == 403
    response = client.post("/api/model/connection-check", headers=headers, json={})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["reached"] and response.json()["upstream_status"] == 302
    assert len(seen) == 1 and secret not in response.text and "private data" not in response.text
    company["settings"].require_founder_token = False
    assert client.post("/api/model/connection-check", json={}).status_code == 403
    assert len(seen) == 1


@pytest.mark.parametrize("exc,code,phase", [
    (httpx.ConnectTimeout("secret address"), "timeout", "connect"),
    (httpx.ReadTimeout("secret address"), "timeout", "read"),
    (httpx.WriteTimeout("secret address"), "timeout", "write"),
    (httpx.PoolTimeout("secret address"), "timeout", "pool"),
    (httpx.ProxyError("secret proxy"), "proxy_error", None),
    (httpx.ConnectError("certificate verify failed secret"), "tls_error", None),
    (httpx.ConnectError("getaddrinfo failed secret"), "dns_error", None),
])
def test_timeout_phase_is_shareable_without_exception_text(client, company, monkeypatch, exc, code, phase):
    headers = auth(company)
    original = httpx.AsyncClient
    def handler(req):
        raise exc
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: original(*a, transport=httpx.MockTransport(handler), **kw))
    preview = {"provider": "tokenrouter-com", "api_key": "synthetic-key"}
    diagnosis = client.post("/api/model/connection-check", headers=headers, json={"provider": "tokenrouter-com"})
    assert diagnosis.status_code == 200
    assert diagnosis.json()["code"] == code and diagnosis.json()["phase"] == phase
    assert not diagnosis.json()["reached"] and "secret" not in diagnosis.text
    listing = client.post("/api/model/discover", headers=headers, json=preview)
    assert listing.status_code == 502 and listing.json()["code"] == code
    assert listing.json().get("phase") == phase
    assert "secret" not in listing.text and "synthetic-key" not in listing.text


def test_bad_proxy_never_saves_or_echoes_credentials(client, company):
    headers = auth(company)
    bad = "http://user:proxy-password@127.0.0.1:8080"
    body = {"provider": "tokenrouter-com", "model": "example", "network_route": bad}
    before = company["service"].db.get_company()
    for method, path, payload in (
        ("put", "/api/model/shared", body),
        ("post", "/api/model/discover", body),
        ("post", "/api/model/connection-check", body),
        ("patch", "/api/agents/researcher/settings", body),
        ("patch", "/api/company", {"default_model": body}),
    ):
        response = getattr(client, method)(path, headers=headers, json=payload)
        assert response.status_code == 400, (path, response.text)
        assert "proxy-password" not in response.text and "user:" not in response.text
    assert company["service"].db.get_company() == before


def test_proxy_preview_save_and_agent_inheritance_reach_real_local_tls_server(client, company, tmp_path, monkeypatch):
    # This is the same CA-backed TLS server and actual socket tunnel exercised
    # by the frozen Windows smoke. NO_PROXY must not override an explicit route.
    from model_proxy_stubs import TunnelServer
    from windows_exe_smoke import TLSModel, local_tls_model

    headers = auth(company)
    server, ca = local_tls_model(Path(tmp_path))
    tunnel = TunnelServer(server.server_port)
    TLSModel.received.clear()
    monkeypatch.setenv("SSL_CERT_FILE", str(ca))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    base_url = f"https://127.0.0.1:{server.server_port}/v1"
    original_company = company["service"].db.get_company()
    proxy_closed = False
    try:
        for scheme in ("http", "socks5"):
            route = f"{scheme}://127.0.0.1:{tunnel.port}"
            preview = {"provider": "tokenrouter-com", "base_url": base_url,
                       "network_route": route, "api_key": "  Bearer tls-test-key "}
            checked = client.post("/api/model/connection-check", headers=headers,
                                  json={k: v for k, v in preview.items() if k != "api_key"})
            assert checked.status_code == 200 and checked.json()["upstream_status"] == 401
            d = checked.json()["diagnostics"]
            assert (d["peer"], d["tcp"], d["proxy"], d["tls"], d["http"], d["http_status"]) == (
                "proxy", "ok", "ok", "ok", "response", 401)
            assert d["dns_probe"] == {"scope": "proxy", "result": "ip_literal", "families": ["ipv4"]}
            assert d["proxy_http_status"] == (200 if scheme == "http" else None)
            assert "tls-test-key" not in checked.text and route not in checked.text and base_url not in checked.text
            assert TLSModel.received[-1] == ("/v1/models", "")
            listed = client.post("/api/model/discover", headers=headers, json=preview)
            assert listed.status_code == 200 and listed.json()["models"][0]["id"] == "tls/test-model"
            assert company["service"].db.get_company() == original_company or scheme == "socks5"
            saved = client.put("/api/model/shared", headers=headers, json={**preview, "model": "tls/test-model", "apply_to_all": False})
            assert saved.status_code == 200 and saved.json()["model"]["network_route"] == route
            tested = client.post("/api/model/test", headers=headers, json={})
            assert tested.status_code == 200 and tested.json()["ok"] and tested.json()["response"] == "local tls reply"
            # An agent's independent key/provider inherits the shared route.
            saved_agent = client.patch("/api/agents/researcher/settings", headers=headers,
                json={"provider": "tokenrouter-com", "model": "tls/test-model", "base_url": base_url,
                      "api_key": "tls-test-key", "network_route": "inherit"})
            assert saved_agent.status_code == 200
            agent_test = client.post("/api/model/test", headers=headers, json={"agent_id": "researcher"})
            assert agent_test.status_code == 200 and agent_test.json()["ok"]
            assert sum(kind == scheme for kind, _, _ in tunnel.requests) >= 4
        # An agent can override the now-shared SOCKS route with its own HTTP
        # route; preview, saving and the actual model call all use that route.
        agent_route = f"http://127.0.0.1:{tunnel.port}"
        agent_preview = {"agent_id": "researcher", "provider": "tokenrouter-com", "base_url": base_url,
                         "network_route": agent_route, "api_key": "tls-test-key"}
        seen_http = sum(kind == "http" for kind, _, _ in tunnel.requests)
        assert client.post("/api/model/discover", headers=headers, json=agent_preview).status_code == 200
        assert client.patch("/api/agents/researcher/settings", headers=headers,
                            json={"network_route": agent_route}).status_code == 200
        assert client.post("/api/model/test", headers=headers, json={"agent_id": "researcher"}).json()["ok"]
        assert sum(kind == "http" for kind, _, _ in tunnel.requests) >= seen_http + 2
        # A dead explicit local proxy must fail rather than leak the request via
        # a direct connection to the otherwise healthy TLS server.
        tunnel.close()
        proxy_closed = True
        count = len(TLSModel.received)
        failed = client.post("/api/model/discover", headers=headers,
            json={"provider": "tokenrouter-com", "base_url": base_url,
                  "network_route": f"http://127.0.0.1:{tunnel.port}", "api_key": "tls-test-key"})
        assert failed.status_code == 502
        d = failed.json()["diagnostics"]
        assert (d["peer"], d["tcp"], d["proxy"], d["tls"], d["http"], d["failure_reason"]) == (
            "proxy", "error", "not_reached", "not_reached", "not_reached", "connection_refused")
        assert "tls-test-key" not in failed.text and base_url not in failed.text
        assert len(TLSModel.received) == count
        # Direct mode also respects the explicitly supplied TLS test CA.
        checked = client.post("/api/model/connection-check", headers=headers,
            json={"provider": "tokenrouter-com", "base_url": base_url, "network_route": "direct"})
        assert checked.status_code == 200 and checked.json()["upstream_status"] == 401
        d = checked.json()["diagnostics"]
        assert (d["peer"], d["tcp"], d["proxy"], d["tls"], d["http"]) == (
            "destination", "ok", "not_used", "ok", "response")
    finally:
        if not proxy_closed:
            tunnel.close()
        server.shutdown()
        server.server_close()
