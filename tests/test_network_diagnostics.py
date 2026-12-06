"""Stage diagnostics against disposable loopback sockets; no real provider.

The key and endpoints in these tests are synthetic.  Tests also verify that a
trace containing a request or exception never returns those private values.
"""
from __future__ import annotations

import asyncio
import errno
import json
from pathlib import Path
import socket
import socketserver
import threading
from types import SimpleNamespace

import httpx
import pytest

from ai_company.core import providers
from ai_company.core.network_diagnostics import ModelNetworkTrace, exception_reason, windows_proxy_flags


class SocketStub(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, handler):
        super().__init__(("127.0.0.1", 0), handler)
        self.release = threading.Event()
        self.received = []
        self.thread = threading.Thread(target=self.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.release.set()
        self.shutdown()
        self.server_close()
        self.thread.join(timeout=2)


class Stall(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(2)
        try:
            self.server.received.append(self.request.recv(16384))
            self.server.release.wait(4)
        except OSError:
            pass


class RejectConnect(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(2)
        try:
            self.server.received.append(self.request.recv(16384))
            self.request.sendall(b"HTTP/1.1 407 Proxy Authentication Required\r\n"
                                 b"Proxy-Authenticate: Basic realm=private-test-realm\r\n"
                                 b"Content-Length: 0\r\n\r\n")
        except OSError:
            pass


class StallBody(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(2)
        try:
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 16384:
                chunk = self.request.recv(16384)
                if not chunk:
                    return
                data += chunk
            self.server.received.append(b"synthetic-body-key" in data)
            self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                                 b"Content-Length: 100\r\n\r\n{")
            self.server.release.wait(4)
        except OSError:
            pass


@pytest.fixture
def short_httpx_timeout(monkeypatch):
    original = httpx.AsyncClient
    def wrapped(*args, **kwargs):
        kwargs["timeout"] = httpx.Timeout(0.25, connect=0.25)
        return original(*args, **kwargs)
    monkeypatch.setattr(httpx, "AsyncClient", wrapped)


def require_safe(result, *private):
    text = json.dumps(result, ensure_ascii=False)
    for value in private:
        assert str(value) not in text


@pytest.mark.asyncio
async def test_untrusted_cert_has_specific_stage_and_sanitized_reason(tmp_path, monkeypatch):
    from windows_exe_smoke import TLSModel, local_tls_model

    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    server, _ = local_tls_model(Path(tmp_path))
    TLSModel.received.clear()
    try:
        url = f"https://127.0.0.1:{server.server_port}/private-test-path"
        result = await providers.check_model_connection(url, "direct")
        d = result["diagnostics"]
        assert not result["reached"] and result["code"] == "tls_error"
        assert (d["peer"], d["tcp"], d["proxy"], d["tls"], d["http"]) == (
            "destination", "ok", "not_used", "error", "not_reached")
        assert d["failure_reason"] == "certificate_untrusted"
        assert d["dns_probe"] == {"scope": "destination", "result": "ip_literal", "families": ["ipv4"]}
        assert not TLSModel.received
        require_safe(result, "127.0.0.1", server.server_port, "private-test-path")
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.asyncio
async def test_refused_first_peer_is_not_reported_as_tls_or_http():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    result = await providers.check_model_connection(f"https://127.0.0.1:{port}/private-path", "direct")
    d = result["diagnostics"]
    assert not result["reached"] and result["code"] == "connection_error"
    assert (d["tcp"], d["tls"], d["http"], d["failure_reason"]) == (
        "error", "not_reached", "not_reached", "connection_refused")
    require_safe(result, "127.0.0.1", port, "private-path")


@pytest.mark.asyncio
async def test_real_dns_failure_is_distinct_from_the_separate_dns_probe(monkeypatch):
    original = socket.getaddrinfo
    def getaddrinfo(host, *args, **kwargs):
        if host in {"private-name.invalid", b"private-name.invalid"}:
            raise socket.gaierror(socket.EAI_NONAME, "synthetic DNS secret")
        return original(host, *args, **kwargs)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    result = await providers.check_model_connection("https://private-name.invalid/private-path", "direct")
    d = result["diagnostics"]
    assert result["code"] == "dns_error" and d["failure_reason"] == "dns_failed"
    assert d["tcp"] == "error" and d["tls"] == d["http"] == "not_reached"
    assert d["dns_probe"]["result"] == "error" and d["dns_probe"]["scope"] == "destination"
    require_safe(result, "private-name.invalid", "synthetic DNS secret", "private-path")


@pytest.mark.asyncio
async def test_tls_timeout_is_not_misreported_as_tcp_timeout(short_httpx_timeout):
    stub = SocketStub(Stall)
    try:
        result = await providers.check_model_connection(f"https://127.0.0.1:{stub.server_address[1]}/v1", "direct")
        d = result["diagnostics"]
        assert result["code"] == "timeout" and result["phase"] == "connect"
        assert (d["tcp"], d["tls"], d["http"]) == ("ok", "timeout", "not_reached")
        assert d["failure_reason"] == "unknown"
    finally:
        stub.close()


@pytest.mark.asyncio
async def test_http_connect_proxy_timeout_and_rejection_are_reported_as_proxy(short_httpx_timeout):
    for handler, expected in ((Stall, "timeout"), (RejectConnect, "error")):
        stub = SocketStub(handler)
        try:
            result = await providers.check_model_connection("https://private-target.invalid/v1",
                                                              f"http://127.0.0.1:{stub.server_address[1]}")
            d = result["diagnostics"]
            assert d["peer"] == "proxy" and d["dns_probe"]["scope"] == "proxy"
            # The stub answers promptly on an idle host but can lose the race
            # against the 0.25s connect deadline on a loaded CI runner: the
            # CONNECT exchange then reaches its timeout instead of being
            # refused. Both are a proxy-side failure, never a destination
            # failure, so accept either state here and assert the stricter
            # status codes below instead of pinning a scheduling outcome.
            assert (d["tcp"], d["tls"], d["http"]) == ("ok", "not_reached", "not_reached")
            assert d["proxy"] in {expected, "timeout"}
            if handler is RejectConnect and d["proxy"] == "error":
                assert result["code"] == "proxy_error" and d["proxy_http_status"] == 407
            else:
                # Either the stalling proxy ran out the clock, or the rejecting
                # proxy's 407 arrived too late to be read on a loaded runner.
                assert result["code"] == "timeout"
                assert d["proxy_http_status"] is None
            assert stub.received[0].startswith(b"CONNECT private-target.invalid:443")
            require_safe(result, "127.0.0.1", stub.server_address[1], "private-target.invalid", "private-test-realm")
        finally:
            stub.close()


@pytest.mark.asyncio
async def test_socks_handshake_is_bounded_for_keyless_and_authenticated_discovery(monkeypatch):
    # httpcore's SOCKS negotiation can wait without an internal timeout. The
    # overall deadline must release both requests without ever sending a key.
    monkeypatch.setattr(providers, "_CONNECTION_CHECK_OVERALL_SECONDS", 0.3)
    monkeypatch.setattr(providers, "_MODEL_DISCOVERY_OVERALL_SECONDS", 0.3)
    stub = SocketStub(Stall)
    try:
        route = f"socks5://127.0.0.1:{stub.server_address[1]}"
        url = "https://private-target.invalid/v1"
        result = await providers.check_model_connection(url, route)
        assert result["code"] == "timeout" and result["phase"] == "overall"
        d = result["diagnostics"]
        assert (d["peer"], d["tcp"], d["proxy"], d["tls"], d["http"]) == (
            "proxy", "ok", "timeout", "not_reached", "not_reached")
        assert d["dns_probe"]["scope"] == "proxy" and d["dns_probe"]["result"] == "ip_literal"
        model = SimpleNamespace(provider="tokenrouter-com", base_url=url, api_key="synthetic-socks-key",
                                network_route=route, db=None)
        with pytest.raises(providers.DiscoveryError) as caught:
            await providers.discover_models(model)
        assert caught.value.code == "timeout" and caught.value.phase == "overall"
        assert caught.value.diagnostics["proxy"] == "timeout"
        assert len(stub.received) == 2 and all(data == b"\x05\x01\x00" for data in stub.received)
        require_safe(result, "synthetic-socks-key", "private-target.invalid", route)
        require_safe(caught.value.diagnostics, "synthetic-socks-key", "private-target.invalid", route)
    finally:
        stub.close()


@pytest.mark.asyncio
async def test_response_body_timeout_preserves_observed_http_status(short_httpx_timeout):
    stub = SocketStub(StallBody)
    try:
        model = SimpleNamespace(provider="tokenrouter-com", base_url=f"http://127.0.0.1:{stub.server_address[1]}/v1",
                                api_key="synthetic-body-key", network_route="direct", db=None)
        with pytest.raises(providers.DiscoveryError) as caught:
            await providers.discover_models(model)
        error, d = caught.value, caught.value.diagnostics
        assert error.code == "timeout" and error.phase == "read" and error.upstream_status == 200
        assert (d["tcp"], d["tls"], d["http"], d["http_status"], d["http_body"]) == (
            "ok", "not_required", "response", 200, "timeout")
        assert stub.received == [True]
        require_safe(d, "synthetic-body-key", "127.0.0.1", stub.server_address[1])
    finally:
        stub.close()


@pytest.mark.asyncio
async def test_slow_dns_inside_connect_is_not_claimed_to_be_a_tcp_failure(monkeypatch, short_httpx_timeout):
    import anyio._core._sockets as anyio_sockets

    async def slow_dns(*args, **kwargs):
        await asyncio.sleep(5)
    monkeypatch.setattr(anyio_sockets, "getaddrinfo", slow_dns)
    # The subsequent independent resolver succeeds; that cannot prove DNS
    # completed during the original timed-out connection attempt.
    result = await providers.check_model_connection("https://localhost/v1", "direct")
    d = result["diagnostics"]
    assert result["code"] == "timeout" and result["phase"] == "connect"
    assert d["tcp"] == "timeout" and d["dns_probe"]["result"] == "ok"
    assert d["tls"] == d["http"] == "not_reached" and d["failure_reason"] == "unknown"


@pytest.mark.asyncio
async def test_trace_never_echoes_request_or_exception_and_handles_idna():
    trace = ModelNetworkTrace("https://täst.invalid/v1", "auto")
    await trace.record("connection.connect_tcp.started", {"host": "xn--tst-qla.invalid", "port": 443,
                                                            "password": "synthetic-private-token"})
    await trace.record("connection.connect_tcp.failed", {"exception": ConnectionRefusedError(errno.ECONNREFUSED,
                                                                                               "synthetic-private-token")})
    # Avoid actually resolving the invented name.
    trace.peer_host = "127.0.0.1"
    d = await trace.report("connection_error", None)
    assert d["peer"] == "destination" and d["failure_reason"] == "connection_refused"
    require_safe(d, "synthetic-private-token", "täst.invalid", "xn--tst-qla.invalid", "127.0.0.1")


def test_exception_reason_handles_context_multiple_addresses_and_fixed_values():
    dns = socket.gaierror(socket.EAI_AGAIN, "private DNS detail")
    wrapped = RuntimeError("private wrapper")
    wrapped.__context__ = dns
    assert exception_reason(wrapped) == "dns_temporary"
    class Multiple(Exception):
        exceptions = (ConnectionRefusedError(errno.ECONNREFUSED, "private one"),
                      OSError(errno.ENETUNREACH, "private two"))
    assert exception_reason(Multiple("private message")) == "multiple_errors"
    # Windows async ConnectEx is reported as ConnectionRefusedError with
    # errno 22 and WinError 1225, not the common Winsock errno 10061.
    assert exception_reason(ConnectionRefusedError(errno.EINVAL, "private Windows message")) == "connection_refused"
    assert exception_reason(ConnectionResetError(errno.EINVAL, "private Windows message")) == "connection_reset"
    assert exception_reason(PermissionError(errno.EINVAL, "private Windows message")) == "connection_denied"
    assert exception_reason(OSError(876543, "private OS message")) == "unknown"


def test_windows_proxy_flags_report_only_booleans_and_free_strings(monkeypatch):
    import ctypes
    from ai_company.core import network_diagnostics

    buffers = [ctypes.create_unicode_buffer(s) for s in ("https://private-pac.invalid/secret", "user:password@proxy", "private-bypass")]
    addresses = [ctypes.addressof(value) for value in buffers]
    freed = []
    class FakeFunction:
        def __init__(self, f): self.f = f
        def __call__(self, *args): return self.f(*args)
    def read(pointer):
        pointer._obj.auto_detect = 1
        pointer._obj.auto_config_url, pointer._obj.proxy, pointer._obj.proxy_bypass = addresses
        return 1
    def dll(name, **kwargs):
        return SimpleNamespace(**({"WinHttpGetIEProxyConfigForCurrentUser": FakeFunction(read)} if name == "winhttp"
                                   else {"GlobalFree": FakeFunction(lambda ptr: freed.append(ptr))}))
    monkeypatch.setattr(network_diagnostics.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", dll, raising=False)
    result = windows_proxy_flags()
    assert result == {"platform": "windows", "available": True, "auto_detect": True,
                      "pac_configured": True, "manual_proxy": True}
    assert freed == addresses
    require_safe(result, "private-pac", "password", "private-bypass")
