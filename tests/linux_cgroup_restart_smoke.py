"""Destructive smoke against an EMPTY disposable delegated cgroup v2 leaf.

The caller must create a leaf, delegate cpu.max and memory.max to this user,
and explicitly set COMPANY_SMOKE_DISPOSABLE=yes plus RAVINQA_CGROUP_PATH.
The launcher uses passwordless sudo only to join the new group, then drops back
to this user. It starts and stops mock servers and changes local limits.
Never point it at an existing server or shared group.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
OPENER = build_opener(ProxyHandler({}))


def main() -> None:
    if os.environ.get("COMPANY_SMOKE_DISPOSABLE") != "yes":
        raise SystemExit("Set COMPANY_SMOKE_DISPOSABLE=yes only for a disposable cgroup and test data")
    path = Path(os.environ["RAVINQA_CGROUP_PATH"]).resolve(strict=True)
    root = Path("/sys/fs/cgroup").resolve()
    if path == root or not path.is_relative_to(root):
        raise SystemExit("The test requires a dedicated cgroup under /sys/fs/cgroup")
    if (path / "cgroup.procs").read_text().strip() or any(p.is_dir() for p in path.iterdir()):
        raise SystemExit("The delegated cgroup must be an empty leaf")
    if not (path / "cpu.max").read_text().startswith("max ") or (path / "memory.max").read_text().strip() != "max":
        raise SystemExit("Use a new disposable cgroup with unlimited local controls")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    token = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory(prefix="ravinqa-cgroup-server-") as temp:
        # Do not pass the runner's inherited credentials via the env command.
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": temp, "LANG": "C.UTF-8"}
        env.update(COMPANY_DATA_DIR=str(Path(temp) / "data"), COMPANY_AGENTS_DIR=str(Path(temp) / "agents"),
                   COMPANY_FOUNDER_TOKEN=token, COMPANY_REQUIRE_FOUNDER_TOKEN="true", COMPANY_LLM_PROVIDER="mock",
                   OPENAGENTS_ENABLED="false", RAVINQA_CGROUP_PATH=str(path), HOST="0.0.0.0", PORT=str(port),
                   PYTHONPATH=str(ROOT))
        # Moving between cgroups additionally requires write permission at the
        # common ancestor; do not change permissions on a shared parent. Join as
        # root in this disposable leaf, then drop privileges before exec.
        launcher = ('echo $$ > "$1/cgroup.procs"; shift; uid=$1; gid=$2; shift 2; '
                    'exec setpriv --reuid="$uid" --regid="$gid" --init-groups env "$@"')
        command = ["sudo", "-n", "sh", "-c", launcher, "sh", str(path), str(os.getuid()), str(os.getgid()),
                   *(f"{key}={value}" for key, value in env.items()), sys.executable, "-m", "ai_company.server"]
        process = None
        log_path = Path(temp) / "server.log"
        with log_path.open("w+b") as output:
            def call(endpoint, method="GET", data=None):
                headers = {"X-Founder-Token": token}
                if data is not None:
                    headers["Content-Type"] = "application/json"
                    data = json.dumps(data).encode()
                with OPENER.open(Request(base + endpoint, data=data, method=method, headers=headers), timeout=5) as res:
                    return json.load(res)
            def start():
                p = subprocess.Popen(command, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT)
                deadline = time.monotonic() + 45
                while time.monotonic() < deadline:
                    if p.poll() is not None:
                        raise AssertionError(f"Test server exited early: {p.returncode}")
                    try:
                        if call("/api/health").get("status") == "ok":
                            return p
                    except (OSError, URLError):
                        time.sleep(0.2)
                stop(p)
                raise AssertionError("Test server did not become ready")
            def stop(p):
                # sudo may be a parent of the server, so signal the actual
                # user-owned processes in this exclusive group, not the runner.
                for pid in (path / "cgroup.procs").read_text().split():
                    try:
                        os.kill(int(pid), signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                p.wait(timeout=20)
                assert not (path / "cgroup.procs").read_text().strip(), "A test process remained in the cgroup"
            try:
                process = start()
                policy = {"cpu_percent": 40, "memory_mib": 768, "hard_enabled": True}
                saved = call("/api/resources/limits", "PUT", policy)
                assert saved["hard"]["cpu"]["active"] and saved["hard"]["memory"]["active"], saved["hard"]
                stop(process)
                process = start()
                restored = call("/api/resources")
                assert restored["limits"]["cpu_percent"] == 40 and restored["limits"]["memory_mib"] == 768
                assert restored["hard"]["cpu"]["active"] and restored["hard"]["memory"]["active"], restored["hard"]
                cleared = call("/api/resources/limits", "PUT", {})
                assert not cleared["hard"]["message"], cleared["hard"]
                assert (path / "cpu.max").read_text().startswith("max ")
                assert (path / "memory.max").read_text().strip() == "max"
                stop(process)
                process = None
                print("PASS: mock server restart reloaded and verified real cgroup limits, then restored original controls")
            except BaseException:
                if process is not None and process.poll() is None:
                    stop(process)
                output.flush()
                print(log_path.read_text(encoding="utf-8", errors="replace")[-8000:], file=sys.stderr)
                raise


if __name__ == "__main__":
    main()
