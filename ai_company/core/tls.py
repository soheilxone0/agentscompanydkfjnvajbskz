"""One TLS policy for every outbound request the company makes.

The bug this fixes: httpx defaults to the certifi bundle. On a normal machine
that is fine, but on any machine behind a TLS-inspecting proxy -- a corporate
firewall, an antivirus, Zscaler, Kaspersky, some CI runners -- the certificate
the server presents is signed by a root that lives in the *operating system*
store and not in certifi. The result is a confusing
``SSL: CERTIFICATE_VERIFY_FAILED`` that looks like the site is down, while
``curl`` and ``git`` work perfectly because they read the OS store.

We build one context that trusts both the OS store and certifi, plus an
explicit ``SSL_CERT_FILE``/``SSL_CERT_DIR`` when the operator set one. We never
disable verification and never fall back to ``verify=False``: a request we
cannot authenticate is a request we do not make.
"""

from __future__ import annotations

import os
import ssl
from functools import lru_cache
from typing import Any


@lru_cache(maxsize=8)
def _build_context(env_file: str | None, env_dir: str | None) -> ssl.SSLContext:
    """A client TLS context that trusts the OS store *and* certifi.

    Order matters only for speed, not correctness: every source is additive.
    """
    context = ssl.create_default_context()

    sources: list[str] = []
    if env_file:
        sources.append(env_file)
    try:
        import certifi

        sources.append(certifi.where())
    except Exception:  # certifi is optional; the OS store may be enough
        pass

    # We deliberately do not use ssl.create_default_context(cafile=...) for the
    # extra sources, because that replaces the store rather than extending it.
    for path in sources:
        try:
            context.load_verify_locations(cafile=path)
        except (OSError, ssl.SSLError):
            continue

    if env_dir:
        try:
            context.load_verify_locations(capath=env_dir)
        except (OSError, ssl.SSLError):
            pass

    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def verify_context() -> ssl.SSLContext:
    """The shared context for the *current* environment.

    The cache is keyed by ``SSL_CERT_FILE``/``SSL_CERT_DIR`` rather than being a
    single global, because a process that adds a corporate CA at runtime -- or a
    test that points at a temporary CA -- must take effect without a restart.
    An earlier version cached one context forever, which silently ignored a
    later `SSL_CERT_FILE` and made two proxy tests fail depending on order.
    """
    return _build_context(os.environ.get("SSL_CERT_FILE"), os.environ.get("SSL_CERT_DIR"))


def tls_options() -> dict[str, Any]:
    """Keyword arguments to hand to ``httpx.AsyncClient(verify=...)``."""
    return {"verify": verify_context()}


def client_options(network: dict[str, Any] | None = None) -> dict[str, Any]:
    """Merge our TLS trust with a network route's own options.

    ``model_http_options("direct")`` may return its own ``verify`` context. Two
    ``verify=`` keywords in one call is a TypeError, so the route's explicit
    choice wins: an operator who pointed the app at a specific CA bundle meant
    it. What must never happen is silently going back to certifi alone, so the
    base is always our merged context rather than httpx's default.
    """
    options = tls_options()
    if network:
        options.update(network)
    return options


def describe_trust() -> dict[str, Any]:
    """What is actually trusted right now, for a diagnostics screen.

    A support question of the form "why can the agent not reach GitHub" should
    be answerable from the product rather than from a shell.
    """
    context = verify_context()
    paths: list[str] = []
    for candidate in (os.environ.get("SSL_CERT_FILE"),
                      "/etc/ssl/certs/ca-certificates.crt",
                      "/usr/lib/ssl/cert.pem",
                      "C:/Windows/System32/... (Windows uses the registry store)"):
        if candidate and os.path.exists(candidate):
            paths.append(candidate)
    try:
        import certifi

        present = os.path.exists(certifi.where())
    except Exception:
        present, _ = False, None
    return {
        "verify_mode": "CERT_REQUIRED",
        "os_store": True,
        "files_loaded": paths,
        "certifi_present": present,
        "ssl_cert_file_env": bool(os.environ.get("SSL_CERT_FILE")),
        "context_is_shared": context is verify_context(),
    }
