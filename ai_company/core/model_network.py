"""Founder-selected network route for model API traffic.

This is deliberately separate from API credentials and applies only to model
listing, connection checks and model inference, not the rest of the app. A
manual proxy is restricted to an unauthenticated local listener; it is never
probed or selected automatically and failures never fall back to another route.
"""
from __future__ import annotations

import ipaddress
import os
import ssl
from typing import Any
from urllib.parse import urlsplit


ROUTE_ERROR = ("Model network route must be auto, direct, inherit, or an HTTP/SOCKS5 "
               "proxy on localhost with a port and without credentials")


def validate_model_network_route(value: str) -> str:
    """Validate and canonicalize a route without echoing untrusted input."""
    if not isinstance(value, str) or len(value) > 256:
        raise ValueError(ROUTE_ERROR)
    value = value.strip()
    if value in {"inherit", "auto", "direct"}:
        return value
    try:
        if not value or any(not "!" <= c <= "~" for c in value):
            raise ValueError
        parsed = urlsplit(value)
        port = parsed.port
        if (parsed.scheme not in {"http", "socks5"} or not parsed.hostname or not port
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
                or "?" in value or "#" in value):
            raise ValueError
        host = parsed.hostname.lower()
        if host != "localhost" and not ipaddress.ip_address(host).is_loopback:
            raise ValueError
        if ":" in host:
            host = f"[{host}]"
        return f"{parsed.scheme}://{host}:{port}"
    except ValueError as exc:
        raise ValueError(ROUTE_ERROR) from exc


def model_http_options(route: str) -> dict[str, Any]:
    """HTTPX options shared by discovery, keyless checks and real model calls.

    HTTPX's default route honours its environment/system proxy lookup. Direct
    ignores those proxies but still honours explicitly configured TLS CA paths;
    it never disables certificate verification. An explicit proxy is exclusive
    and is not bypassed by NO_PROXY. HTTPS still verifies the destination.
    """
    route = validate_model_network_route(route)
    if route in {"inherit", "auto"}:
        return {}
    if route == "direct":
        options: dict[str, Any] = {"trust_env": False}
        if os.environ.get("SSL_CERT_FILE"):
            options["verify"] = ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])
        elif os.environ.get("SSL_CERT_DIR"):
            options["verify"] = ssl.create_default_context(capath=os.environ["SSL_CERT_DIR"])
        return options
    return {"proxy": route}
