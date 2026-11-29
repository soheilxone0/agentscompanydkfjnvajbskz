"""Destructive interruption/recovery smoke for an EMPTY disposable cgroup v2.

The caller must create an empty, exclusively delegated leaf, make its local
cpu.max and memory.max writable by this user, and set both
COMPANY_SMOKE_DISPOSABLE=yes and RAVINQA_CGROUP_PATH. This script installs
pre-existing local limits, deliberately terminates disposable child processes
at two journal/write boundaries, restarts them, and changes the controls as an
external administrator. It uses sudo only to join the disposable leaf and then
immediately drops privileges. NEVER point it at a shared or real service group.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024
CORES = max(1, len(os.sched_getaffinity(0)))
BASE_CPU = f"{int(0.4 * CORES * 100000)} 100000"
BASE_MEMORY = str(768 * MIB)
EXTERNAL_CPU = f"{max(1000, int(0.05 * CORES * 100000))} 100000"
EXTERNAL_MEMORY = str(700 * MIB)


def child(phase: str) -> None:
    from ai_company.core.config import Settings
    from ai_company.core.db import Database
    from ai_company.core.resource_hard_limits import LinuxCgroupLimits

    group = Path(os.environ["RAVINQA_CGROUP_PATH"]).resolve(strict=True)
    data = Path(os.environ["COMPANY_SMOKE_DATA"])
    db = Database(Settings(data_dir=data))
    cores = max(1, len(os.sched_getaffinity(0)))

    class Crash(LinuxCgroupLimits):
        def _write(self, path, value):
            if path.name == "cpu.max" and phase == "crash_before":
                os._exit(91)
            super()._write(path, value)
            if path.name == "cpu.max" and phase == "crash_after":
                os._exit(92)

    backend = Crash(str(group), db=db)
    if phase == "preserve":
        result = backend.apply(80, 1024 * MIB, cores, True)
        assert result["cpu"]["active"] and result["memory"]["active"], result
        assert (group / "cpu.max").read_text().strip() == BASE_CPU
        assert (group / "memory.max").read_text().strip() == BASE_MEMORY
    elif phase in {"crash_before", "crash_after"}:
        backend.apply(10, 512 * MIB, cores, True)
        raise AssertionError("The injected interruption did not happen")
    elif phase == "recover_enable":
        result = backend.apply(10, 512 * MIB, cores, True)
        assert result["cpu"]["active"] and result["memory"]["active"], result
        assert int((group / "cpu.max").read_text().split()[0]) == max(1000, int(0.1 * cores * 100000))
        assert (group / "memory.max").read_text().strip() == str(512 * MIB)
    elif phase == "restore":
        result = backend.apply(None, None, cores, False)
        assert not result["cpu"]["active"] and not result["memory"]["active"], result
        assert (group / "cpu.max").read_text().strip() == BASE_CPU
        assert (group / "memory.max").read_text().strip() == BASE_MEMORY
        assert "existing cgroup" in result["message"], result
    elif phase == "external":
        result = backend.apply(None, None, cores, False)
        assert "cpu limit changed externally" in result["message"], result
        assert "memory limit changed externally" in result["message"], result
        assert (group / "cpu.max").read_text().strip() == EXTERNAL_CPU
        assert (group / "memory.max").read_text().strip() == EXTERNAL_MEMORY
    else:
        raise AssertionError(f"Unknown phase {phase}")
    db.close()


def main() -> None:
    if os.environ.get("COMPANY_SMOKE_DISPOSABLE") != "yes":
        raise SystemExit("Set COMPANY_SMOKE_DISPOSABLE=yes only for a disposable cgroup and test data")
    if len(sys.argv) == 3 and sys.argv[1] == "--child":
        child(sys.argv[2])
        return
    if len(sys.argv) != 1:
        raise SystemExit("Unexpected arguments")
    group = Path(os.environ["RAVINQA_CGROUP_PATH"]).resolve(strict=True)
    root = Path("/sys/fs/cgroup").resolve()
    if group == root or not group.is_relative_to(root) or not group.name.startswith("ravinqa-smoke-"):
        raise SystemExit("Use a new ravinqa-smoke-* cgroup leaf under /sys/fs/cgroup")
    if (group / "cgroup.procs").read_text().strip() or any(p.is_dir() for p in group.iterdir()):
        raise SystemExit("The delegated cgroup must be an empty leaf")
    if not (group / "cpu.max").read_text().startswith("max ") or (group / "memory.max").read_text().strip() != "max":
        raise SystemExit("Use a new disposable cgroup with unlimited local controls")
    (group / "cpu.max").write_text(BASE_CPU)
    (group / "memory.max").write_text(BASE_MEMORY)
    with tempfile.TemporaryDirectory(prefix="ravinqa-cgroup-recovery-") as temp:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": temp, "LANG": "C.UTF-8",
               "PYTHONPATH": str(ROOT), "COMPANY_SMOKE_DISPOSABLE": "yes", "RAVINQA_CGROUP_PATH": str(group),
               "COMPANY_SMOKE_DATA": str(Path(temp) / "data")}
        launcher = ('echo $$ > "$1/cgroup.procs"; shift; uid=$1; gid=$2; shift 2; '
                    'exec setpriv --reuid="$uid" --regid="$gid" --init-groups env -i "$@"')
        command = ["sudo", "-n", "sh", "-c", launcher, "sh", str(group), str(os.getuid()), str(os.getgid()),
                   *(f"{key}={value}" for key, value in env.items()), sys.executable, __file__, "--child"]

        def run(phase: str, expected: int = 0):
            result = subprocess.run(command + [phase], cwd=ROOT, capture_output=True, text=True, timeout=45)
            assert result.returncode == expected, (phase, result.returncode, result.stdout, result.stderr)
            assert not (group / "cgroup.procs").read_text().strip(), f"A test process remained after {phase}"

        def journal():
            with sqlite3.connect(Path(temp) / "data" / "company.db") as db:
                return json.loads(db.execute("SELECT data FROM resource_hard_state WHERE singleton=1").fetchone()[0])

        run("preserve")
        # The durable intent is committed, but the real kernel write has not happened.
        run("crash_before", 91)
        record = journal()["cpu"]
        assert record["last"] == BASE_CPU and record["pending"] != BASE_CPU
        assert (group / "cpu.max").read_text().strip() == BASE_CPU
        run("restore")
        assert "cpu" not in journal() and "memory" not in journal()
        # Now terminate after the kernel write but before the final journal commit.
        run("crash_after", 92)
        record = journal()["cpu"]
        assert record["last"] == BASE_CPU and (group / "cpu.max").read_text().strip() == record["pending"]
        run("recover_enable")
        run("restore")
        assert "cpu" not in journal() and "memory" not in journal()
        # A different administrator's edits must be reported and not overwritten.
        run("recover_enable")
        (group / "cpu.max").write_text(EXTERNAL_CPU)
        (group / "memory.max").write_text(EXTERNAL_MEMORY)
        run("external")
    print("PASS: real cgroup pre-existing limits, interruptions before/after write, restart recovery and external-change refusal")


if __name__ == "__main__":
    main()
