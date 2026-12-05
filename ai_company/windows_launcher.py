"""Local-only Windows desktop launcher for the bundled Ravinqa server.

The single-file executable is a browser-based local application, not a Windows
service. Runtime state must live outside PyInstaller's temporary extraction
directory. Authentication is always enabled and the listener is loopback-only.
"""
from __future__ import annotations

import contextlib
import logging
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import webbrowser
from dataclasses import dataclass
from typing import Iterator, Optional


@dataclass(frozen=True)
class DesktopSettings:
    home: Path
    token: str
    token_file: Optional[Path]


def desktop_home() -> Path:
    """A per-user persistent location, overridable for isolated testing."""
    value = os.environ.get("RAVINQA_HOME", "").strip()
    if value:
        return Path(value).expanduser().resolve()
    local = os.environ.get("LOCALAPPDATA", "").strip()
    base = Path(local) if local else Path.home() / "AppData" / "Local"
    return (base / "Ravinqa").resolve()


def _validate_token(value: str) -> str:
    # HTTP header values must be a single printable ASCII token. Do not silently
    # replace a malformed existing file, which would unexpectedly invalidate it.
    if not value or len(value) > 1024 or not all("!" <= c <= "~" for c in value):
        raise ValueError("The founder token must be a non-empty single-line ASCII value without spaces.")
    return value


def _load_or_create_token(path: Path) -> str:
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as stream:
            stream.write(secrets.token_urlsafe(32) + "\n")
    return _validate_token(path.read_text(encoding="ascii").strip())


@contextlib.contextmanager
def single_instance(home: Path) -> Iterator[None]:
    """Avoid two desktop schedulers writing the same per-user database.

    The OS releases the advisory lock on process exit; the file itself is not
    a running-instance indicator. Other non-desktop server instances are not
    covered by this lock and should not use the same database simultaneously.
    """
    home.mkdir(parents=True, exist_ok=True)
    fd = os.open(home / ".desktop.lock", os.O_RDWR | os.O_CREAT, 0o600)
    locked = False
    try:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"0")
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Ravinqa is already running for this Windows user. Close the other window first.") from exc
        locked = True
        yield
    finally:
        if locked:
            os.lseek(fd, 0, os.SEEK_SET)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def configure(home: Path) -> DesktopSettings:
    """Configure persistent state and a founder secret before importing the app."""
    home.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("COMPANY_DATA_DIR", str(home / "data"))
    os.environ.setdefault("COMPANY_AGENTS_DIR", str(home / "agents"))
    os.environ.setdefault("OPENAGENTS_ENABLED", "false")
    os.environ.setdefault("OPENAGENTS_WORKSPACE_ENABLED", "false")
    os.environ.setdefault("OPENAGENTS_WORKSPACE_AGENTS_ENABLED", "false")
    # A desktop process must not accidentally expose an unauthenticated API due
    # to an inherited environment variable, even on the local machine.
    os.environ["COMPANY_REQUIRE_FOUNDER_TOKEN"] = "true"
    supplied = os.environ.get("COMPANY_FOUNDER_TOKEN", "").strip()
    token_file: Optional[Path] = None
    if supplied:
        token = _validate_token(supplied)
    else:
        token_file = home / "founder-token.txt"
        token = _load_or_create_token(token_file)
    os.environ["COMPANY_FOUNDER_TOKEN"] = token
    return DesktopSettings(home=home, token=token, token_file=token_file)


def bind_loopback() -> socket.socket:
    """Reserve an exclusive loopback port; never open a browser to another app."""
    raw_port = os.environ.get("RAVINQA_PORT", "").strip()
    if raw_port:
        try:
            port = int(raw_port)
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError as exc:
            raise ValueError("RAVINQA_PORT must be a port number from 1 to 65535.") from exc
        ports = [port]
    else:
        ports = list(range(8088, 8109)) + [0]
    last_error: Optional[OSError] = None
    for port in ports:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
            sock.listen(128)
            return sock
        except OSError as exc:
            last_error = exc
            sock.close()
    raise RuntimeError("Could not reserve the requested loopback port; close the other application or choose another port.") from last_error


def diagnose() -> None:
    """Check frozen dependencies and assets without creating a user database."""
    import ssl
    import aiohttp  # noqa: F401 -- OpenAgents WorkspaceClient's HTTP transport
    import certifi
    import docx  # noqa: F401
    import pypdf  # noqa: F401
    import psutil  # noqa: F401 -- process-tree resource metrics in the frozen build
    import socksio  # noqa: F401 -- HTTPX SOCKS5 routes must work in the frozen build
    from openagents.client.workspace_client import WorkspaceClient  # noqa: F401
    from .core.config import REPO_ROOT

    required = [
        REPO_ROOT / "ai_company" / "ui" / "index.html",
        REPO_ROOT / "ai_company" / "ui" / "guide.html",
        REPO_ROOT / "ai_company" / "native" / "blender_scene.py",
        REPO_ROOT / "knowledge" / "seed" / "shared" / "company_handbook.md",
        REPO_ROOT / "integrations" / "openagents" / "network" / "mods" / "company_bridge" / "mod.py",
    ]
    if getattr(sys, "frozen", False):
        required += [REPO_ROOT / "ai_company" / "ui" / "licenses" / "LICENSE",
                     REPO_ROOT / "ai_company" / "ui" / "licenses" / "THIRD-PARTY-NOTICES.txt"]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise RuntimeError("Required packaged assets are missing: " + ", ".join(missing))
    # HTTPX verifies HTTPS using this CA bundle unless the operator explicitly
    # configures another one. Check the frozen bundle is actually loadable.
    context = ssl.create_default_context(cafile=certifi.where())
    if not context.cert_store_stats().get("x509_ca"):
        raise RuntimeError("The packaged TLS certificate bundle is empty")
    print("Package diagnostics passed: UI, guide, seeds, native script, SDK, document readers and TLS CA bundle.")


def _stop_on_input(server) -> None:
    try:
        for line in sys.stdin:
            if line.strip().lower() in {"q", "quit", "exit"}:
                server.should_exit = True
                return
    except (OSError, ValueError):
        return


def run_desktop(settings: DesktopSettings) -> None:
    # These imports must occur after configure(): app.py creates the app and its
    # database at import time. The static import also lets PyInstaller find it.
    import uvicorn
    from .api.app import app
    from .core.knowledge import get_knowledge
    from .org.directory import get_directory

    directory = get_directory()
    directory.seed_if_empty()
    knowledge = get_knowledge()
    if not knowledge.list_docs():
        logging.getLogger(__name__).info("Seeded %s knowledge documents", knowledge.seed_from_repo())

    sock = bind_loopback()
    port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/"
    config = uvicorn.Config(app, host="127.0.0.1", port=port, loop="asyncio", http="h11", ws="none",
                            lifespan="on", proxy_headers=False, log_level="info")
    server = uvicorn.Server(config)
    done = threading.Event()

    print("\nRAVINQA - local Windows preview", flush=True)
    print(f"Address: {url}", flush=True)
    print(f"Founder token: {settings.token}", flush=True)
    if settings.token_file:
        print(f"Token file: {settings.token_file}", flush=True)
    print(f"User files: {settings.home}", flush=True)
    print("Keep this window open. To stop safely, type Q and press Enter, or press Ctrl+C.", flush=True)
    print("Default AI model is simulated. Configure a real model in the browser when ready.\n", flush=True)

    def open_when_ready() -> None:
        while not done.wait(0.1):
            if server.started:
                if os.environ.get("RAVINQA_NO_BROWSER", "").lower() not in {"1", "true", "yes"}:
                    try:
                        webbrowser.open(url)
                    except Exception:
                        logging.getLogger(__name__).warning("Could not open the browser; use the address shown above")
                return

    threading.Thread(target=open_when_ready, daemon=True, name="open-browser").start()
    threading.Thread(target=_stop_on_input, args=(server,), daemon=True, name="desktop-stop").start()
    try:
        server.run(sockets=[sock])
    finally:
        done.set()
        sock.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    try:
        if sys.argv[1:] == ["--diagnose"]:
            diagnose()
            return
        if sys.argv[1:]:
            raise ValueError("Unknown option. Start without arguments, or use --diagnose.")
        home = desktop_home()
        with single_instance(home):
            settings = configure(home)
            run_desktop(settings)
    except Exception as exc:
        print(f"\nRavinqa could not start ({type(exc).__name__}): {exc}", file=sys.stderr, flush=True)
        if sys.stdin and sys.stdin.isatty():
            try:
                input("Press Enter to close this window...")
            except EOFError:
                pass
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
