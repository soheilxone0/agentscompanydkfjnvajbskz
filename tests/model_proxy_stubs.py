"""Disposable loopback-only HTTP CONNECT/SOCKS5 tunnel for model smoke tests.

The proxy can connect ONLY to a designated local test-server port. It never
contacts a real provider and records only the requested target, not contents.
"""
from __future__ import annotations

import select
import socket
import socketserver
import struct
import threading


def _read_exact(sock: socket.socket, n: int) -> bytes:
    data = bytearray()
    while len(data) < n:
        part = sock.recv(n - len(data))
        if not part:
            raise EOFError("incomplete local proxy request")
        data.extend(part)
    return bytes(data)


def _pipe(left: socket.socket, right: socket.socket) -> None:
    left.settimeout(None)
    right.settimeout(None)
    while True:
        readable, _, _ = select.select([left, right], [], [], 5.0)
        if not readable:
            return
        for source in readable:
            data = source.recv(65536)
            if not data:
                return
            (right if source is left else left).sendall(data)


class TunnelHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(5)
        try:
            first = _read_exact(self.request, 1)
            if first == b"\x05":
                self._socks()
            else:
                self._http(first)
        except (EOFError, OSError, ValueError):
            # A disconnected local test client is not an external request.
            return

    def _connect(self, kind: str, host: str, port: int) -> socket.socket:
        # A hard safety boundary: never let a malformed test reach the network.
        if host not in {"127.0.0.1", "localhost"} or port != self.server.allowed_port:
            raise ValueError("proxy target is outside the local test server")
        self.server.requests.append((kind, host, port))
        return socket.create_connection(("127.0.0.1", port), timeout=5)

    def _http(self, first: bytes) -> None:
        data = bytearray(first)
        while b"\r\n\r\n" not in data and len(data) < 16384:
            data.extend(_read_exact(self.request, 1))
        method, target, _ = bytes(data).split(b"\r\n", 1)[0].decode("ascii").split(" ", 2)
        if method != "CONNECT":
            raise ValueError("test proxy only supports HTTPS CONNECT")
        host, port_text = target.rsplit(":", 1)
        with self._connect("http", host, int(port_text)) as upstream:
            self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            _pipe(self.request, upstream)

    def _socks(self) -> None:
        methods = _read_exact(self.request, _read_exact(self.request, 1)[0])
        if 0 not in methods:
            raise ValueError("test proxy only accepts unauthenticated SOCKS5")
        self.request.sendall(b"\x05\x00")
        version, command, reserved, kind = _read_exact(self.request, 4)
        if (version, command, reserved) != (5, 1, 0):
            raise ValueError("unsupported SOCKS request")
        if kind == 1:
            host = socket.inet_ntoa(_read_exact(self.request, 4))
        elif kind == 3:
            host = _read_exact(self.request, _read_exact(self.request, 1)[0]).decode("ascii")
        else:
            raise ValueError("unsupported test address type")
        port = struct.unpack("!H", _read_exact(self.request, 2))[0]
        with self._connect("socks5", host, port) as upstream:
            self.request.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
            _pipe(self.request, upstream)


class TunnelServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, allowed_port: int):
        super().__init__(("127.0.0.1", 0), TunnelHandler)
        self.allowed_port = allowed_port
        self.requests: list[tuple[str, str, int]] = []
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return self.server_address[1]

    def close(self) -> None:
        self.shutdown()
        self.server_close()


class SilentProxyHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(5)
        try:
            # Accept the SOCKS greeting, but never answer or connect outward.
            self.server.greetings.append(self.request.recv(1024))
            self.server.release.wait(30)
        except OSError:
            pass


class SilentProxyServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), SilentProxyHandler)
        self.release = threading.Event()
        self.greetings: list[bytes] = []
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return self.server_address[1]

    def close(self) -> None:
        self.release.set()
        self.shutdown()
        self.server_close()
