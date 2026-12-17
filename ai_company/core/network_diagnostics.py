"""Privacy-preserving observations of a model connection, not a root-cause oracle.

HTTPX/httpcore trace callbacks can expose request objects, URLs and exception
messages. This module deliberately returns only a small set of stage states,
HTTP status numbers and whether the first TCP peer was the destination or a
proxy. A peer hostname is held briefly in memory for a separate DNS probe but
never returned or persisted. No request, headers, credentials, addresses, PAC
URL, proxy URL, certificates or raw exceptions are recorded or returned.
"""
from __future__ import annotations

import asyncio
import errno
import ipaddress
import socket
import ssl
import sys
import time
from typing import Any
from urllib.parse import urlsplit


def windows_proxy_flags() -> dict[str, Any]:
    """Read only boolean Windows Internet settings, not PAC/proxy values.

    WinHTTP returns allocated strings; they must be freed even when the call
    fails. This does not evaluate a PAC file, discover WPAD, inspect browsers or
    perform any network request. Browser extensions may override these flags.
    """
    if sys.platform != "win32":
        return {"platform": "other", "available": False}
    result: dict[str, Any] = {"platform": "windows", "available": False}
    try:
        import ctypes
        from ctypes import wintypes

        class IEProxyConfig(ctypes.Structure):
            _fields_ = [("auto_detect", wintypes.BOOL), ("auto_config_url", ctypes.c_void_p),
                        ("proxy", ctypes.c_void_p), ("proxy_bypass", ctypes.c_void_p)]

        winhttp = ctypes.WinDLL("winhttp", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        read = winhttp.WinHttpGetIEProxyConfigForCurrentUser
        read.argtypes, read.restype = [ctypes.POINTER(IEProxyConfig)], wintypes.BOOL
        free = kernel.GlobalFree
        free.argtypes, free.restype = [ctypes.c_void_p], ctypes.c_void_p
        config = IEProxyConfig()
        try:
            if read(ctypes.byref(config)):
                result.update(available=True, auto_detect=bool(config.auto_detect),
                              pac_configured=bool(config.auto_config_url), manual_proxy=bool(config.proxy))
        finally:
            for address in (config.auto_config_url, config.proxy, config.proxy_bypass):
                if address:
                    free(address)
    except (AttributeError, OSError, ValueError):
        pass
    return result


def exception_reason(exc: BaseException | None) -> str:
    """Reduce a bounded exception tree to a fixed, non-secret OS/TLS hint.

    HTTPX/anyio may wrap errors in both __cause__ and __context__, and a
    multi-address connection failure may contain an ExceptionGroup. Never
    expose exception text, arbitrary errno values, verify messages or URLs.
    """
    pending = [exc] if exc else []
    seen: set[int] = set()
    reasons: set[str] = set()
    while pending and len(seen) < 40:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, ssl.SSLCertVerificationError):
            reasons.add({9: "certificate_not_yet_valid", 10: "certificate_expired",
                         18: "certificate_untrusted", 19: "certificate_untrusted",
                         20: "certificate_untrusted", 21: "certificate_untrusted",
                         62: "certificate_hostname_mismatch"}.get(getattr(current, "verify_code", None), "certificate_invalid"))
        elif isinstance(current, ssl.SSLError) and not isinstance(current, (ssl.SSLWantReadError, ssl.SSLWantWriteError)):
            # Nonblocking TLS uses WANT_READ/WANT_WRITE as ordinary control
            # flow; it can appear as context on a later timeout/cancellation.
            reasons.add("tls_failure")
        elif isinstance(current, socket.gaierror):
            reasons.add("dns_temporary" if current.errno in {socket.EAI_AGAIN, 11002} else "dns_failed")
        elif isinstance(current, OSError):
            number = getattr(current, "winerror", None) or current.errno
            # Windows asyncio/ConnectEx can raise ConnectionRefusedError with
            # errno EINVAL and winerror 1225, rather than WSAECONNREFUSED.
            if isinstance(current, ConnectionRefusedError) or number in {errno.ECONNREFUSED, 10061, 1225}:
                reasons.add("connection_refused")
            elif number in {errno.ENETUNREACH, 10051}:
                reasons.add("network_unreachable")
            elif number in {errno.EHOSTUNREACH, 10065}:
                reasons.add("host_unreachable")
            elif isinstance(current, PermissionError) or number in {errno.EACCES, errno.EPERM, 10013}:
                reasons.add("connection_denied")
            elif isinstance(current, ConnectionResetError) or number in {errno.ECONNRESET, 10054}:
                reasons.add("connection_reset")
        for related in (current.__cause__, current.__context__):
            if related is not None:
                pending.append(related)
        children = getattr(current, "exceptions", ())
        if isinstance(children, tuple):
            pending.extend(child for child in children if isinstance(child, BaseException))
    # Different resolved addresses may fail differently; do not choose one
    # reason and imply it was the only failure. A certificate error is more
    # specific than its enclosing generic SSL error.
    if any(reason.startswith("certificate_") for reason in reasons):
        reasons.discard("tls_failure")
    if pending or len(reasons) > 1:
        return "multiple_errors"
    return next(iter(reasons), "unknown")


async def _dns_probe(host: str, port: int) -> dict[str, Any]:
    """A bounded, separate lookup of the actual TCP peer; return no addresses."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return {"result": "ip_literal", "families": ["ipv4" if address.version == 4 else "ipv6"]}
    try:
        entries = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM), timeout=3.0)
        families = sorted({"ipv4" if item[0] == socket.AF_INET else "ipv6" for item in entries
                           if item[0] in {socket.AF_INET, socket.AF_INET6}})
        return {"result": "ok" if families else "error", "families": families}
    except asyncio.TimeoutError:
        return {"result": "timeout", "families": []}
    except (OSError, ValueError):
        return {"result": "error", "families": []}


class ModelNetworkTrace:
    """Collect allowlisted progress from the actual HTTPX request's transport."""

    def __init__(self, base_url: str, route: str):
        parsed = urlsplit(base_url)
        try:
            # httpcore's connect trace uses the ASCII/IDNA form.
            self.target_host = (parsed.hostname or "").encode("idna").decode("ascii").lower()
        except UnicodeError:
            self.target_host = ""
        self.target_port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self.target_https = parsed.scheme == "https"
        self.started = time.monotonic()
        self.explicit_proxy = route.startswith(("http://", "socks5://"))
        self.peer = "unknown"
        self.peer_host = ""
        self.peer_port = 0
        self.tcp = "unknown"
        self.proxy = "unknown"
        self.tls = "unknown" if self.target_https else "not_required"
        self.http = "unknown"
        self.http_body = "not_observed"
        self.http_status: int | None = None
        self.proxy_http_status: int | None = None
        self.failure_reason = "unknown"
        self._request_method = ""
        self._last_stage = ""
        self._trace_seen = False

    async def record(self, event: str, info: dict[str, Any]) -> None:
        # Never retain info itself: it may contain request headers and secrets.
        if event.endswith(".failed"):
            error = info.get("exception")
            reason = exception_reason(error if isinstance(error, BaseException) else None)
            if reason != "unknown":
                self.failure_reason = reason
        if event.endswith(".connect_tcp.started"):
            self._trace_seen = True
            host = info.get("host")
            if isinstance(host, bytes):
                host = host.decode("ascii", "ignore")
            port = info.get("port")
            if isinstance(host, str) and isinstance(port, int):
                self.peer_host, self.peer_port = host, port
                is_target = host.lower() == self.target_host and port == self.target_port
                self.peer = "proxy" if self.explicit_proxy or not is_target else "destination"
                if self.peer == "destination":
                    self.proxy = "not_used"
            self.tcp, self._last_stage = "in_progress", "tcp"
        elif event.endswith(".connect_tcp.complete"):
            self.tcp = "ok"
        elif event.endswith(".connect_tcp.failed"):
            self.tcp, self._last_stage = "error", "tcp"
        elif ".setup_socks5_connection." in event:
            self.peer = "proxy"
            state = event.rsplit(".", 1)[-1]
            self.proxy = {"started": "in_progress", "complete": "ok", "failed": "error"}.get(state, "unknown")
            self._last_stage = "proxy"
        elif ".start_tls." in event:
            # The first TLS connection may be to an HTTPS proxy. Count only TLS
            # to the destination; proxy/socks-prefixed TLS follows the tunnel.
            prefix = event.split(".", 1)[0]
            destination_tls = self.peer == "destination" or prefix in {"proxy", "socks", "http_proxy", "socks_proxy"}
            state = event.rsplit(".", 1)[-1]
            mapped = {"started": "in_progress", "complete": "ok", "failed": "error"}.get(state, "unknown")
            if destination_tls:
                self.tls, self._last_stage = mapped, "tls"
            elif self.peer == "proxy":
                # TLS to an HTTPS proxy is not yet a successful CONNECT tunnel.
                self.proxy, self._last_stage = ("error" if mapped == "error" else "in_progress"), "proxy"
        elif event.endswith(".send_request_headers.started"):
            request = info.get("request")
            method = getattr(request, "method", b"")
            self._request_method = "CONNECT" if method in (b"CONNECT", "CONNECT") else "other"
            if self._request_method == "CONNECT":
                self.peer = "proxy"
                self.proxy, self._last_stage = "in_progress", "proxy"
            else:
                self.http, self._last_stage = "in_progress", "http"
        elif event.endswith(".receive_response_headers.complete"):
            value = info.get("return_value")
            status = value[1] if isinstance(value, tuple) and len(value) > 1 else None
            if self._request_method == "CONNECT":
                self.proxy_http_status = status if isinstance(status, int) and 100 <= status <= 599 else None
                self.proxy = "ok" if self.proxy_http_status and 200 <= self.proxy_http_status < 300 else "error"
                self._last_stage = "proxy"
            else:
                self.http_status = status if isinstance(status, int) and 100 <= status <= 599 else None
                self.http, self._last_stage = "response", "http"
        elif event.endswith((".send_request_headers.failed", ".receive_response_headers.failed")):
            if self._request_method == "CONNECT":
                self.proxy, self._last_stage = "error", "proxy"
            else:
                self.http, self._last_stage = "error", "http"
        elif ".receive_response_body." in event and self._request_method != "CONNECT":
            state = event.rsplit(".", 1)[-1]
            self.http_body = {"started": "in_progress", "complete": "ok", "failed": "error"}.get(state, "unknown")
            self._last_stage = "http_body"

    async def report(self, code: str, phase: str | None, *, received_http: bool = False,
                     error: BaseException | None = None) -> dict[str, Any]:
        """Produce a safe report; DNS is a subsequent probe, not a trace event."""
        if received_http:
            self.http = "response"
        outer_reason = exception_reason(error)
        if outer_reason != "unknown" and self.failure_reason in {"unknown", "tls_failure"}:
            self.failure_reason = outer_reason
        elif self.failure_reason == "unknown" and code == "dns_error":
            self.failure_reason = "dns_failed"
        elif self.failure_reason == "unknown" and code == "tls_error":
            self.failure_reason = "tls_failure"
        if code == "timeout" and self._last_stage in {"tcp", "proxy", "tls", "http", "http_body"}:
            setattr(self, self._last_stage, "timeout")
        if self.peer == "proxy" and not self.target_https and self.tcp == "ok" and self.proxy == "unknown":
            self.proxy = "forward_proxy"
        if self._trace_seen:
            if self.tcp in {"error", "timeout"}:
                if self.peer == "proxy":
                    self.proxy = "not_reached"
                if self.tls == "unknown":
                    self.tls = "not_reached" if self.target_https else "not_required"
                if self.http == "unknown":
                    self.http = "not_reached"
            elif self.proxy in {"error", "timeout"}:
                if self.tls == "unknown":
                    self.tls = "not_reached" if self.target_https else "not_required"
                if self.http == "unknown":
                    self.http = "not_reached"
            elif self.tls in {"error", "timeout"} and self.http == "unknown":
                self.http = "not_reached"
        # Only resolve the observed TCP peer. In particular, do not leak the
        # target's DNS query locally when SOCKS/HTTP proxy routing was selected.
        dns: dict[str, Any] = {"scope": "unknown", "result": "not_observed", "families": []}
        if self.peer_host and self.peer_port:
            dns = {"scope": self.peer, **await _dns_probe(self.peer_host, self.peer_port)}
        return {"peer": self.peer, "dns_probe": dns, "tcp": self.tcp, "proxy": self.proxy,
                "proxy_http_status": self.proxy_http_status, "tls": self.tls, "http": self.http,
                "http_status": self.http_status, "http_body": self.http_body,
                "failure_reason": self.failure_reason, "elapsed_ms": int((time.monotonic() - self.started) * 1000),
                "windows_proxy": windows_proxy_flags(), "trace_observed": self._trace_seen}
