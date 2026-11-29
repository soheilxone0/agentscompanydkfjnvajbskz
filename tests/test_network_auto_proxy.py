"""Check that reported automatic and direct paths match real loopback traffic."""
from pathlib import Path


def test_auto_respects_environment_proxy_and_direct_bypasses_it(client, company, tmp_path, monkeypatch):
    from model_proxy_stubs import TunnelServer
    from windows_exe_smoke import TLSModel, local_tls_model

    company["settings"].require_founder_token = True
    company["settings"].founder_token = "test-founder"
    headers = {"X-Founder-Token": "test-founder"}
    server, ca = local_tls_model(Path(tmp_path))
    tunnel = TunnelServer(server.server_port)
    TLSModel.received.clear()
    proxy = f"http://127.0.0.1:{tunnel.port}"
    for key in ("HTTPS_PROXY", "https_proxy"):
        monkeypatch.setenv(key, proxy)
    for key in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("SSL_CERT_FILE", str(ca))
    body = {"provider": "tokenrouter-com", "base_url": f"https://127.0.0.1:{server.server_port}/v1"}
    try:
        auto = client.post("/api/model/connection-check", headers=headers, json={**body, "network_route": "auto"}).json()
        assert auto["reached"] and auto["diagnostics"]["peer"] == "proxy"
        assert auto["diagnostics"]["proxy"] == auto["diagnostics"]["tls"] == "ok"
        assert len(tunnel.requests) == 1
        direct = client.post("/api/model/connection-check", headers=headers, json={**body, "network_route": "direct"}).json()
        assert direct["reached"] and direct["diagnostics"]["peer"] == "destination"
        assert direct["diagnostics"]["proxy"] == "not_used" and direct["diagnostics"]["tls"] == "ok"
        assert len(tunnel.requests) == 1
        assert TLSModel.received == [("/v1/models", ""), ("/v1/models", "")]
        assert proxy not in str(auto) and body["base_url"] not in str(auto)
    finally:
        tunnel.close()
        server.shutdown()
        server.server_close()
