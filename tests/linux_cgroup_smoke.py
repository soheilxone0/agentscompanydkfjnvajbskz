"""Optional destructive-to-a-disposable-cgroup OS smoke, never run on a shared group.

Start this process *inside* a dedicated, delegated cgroup v2 leaf and set
RAVINQA_CGROUP_PATH to that leaf. It changes that group's CPU and memory limits,
creates a CPU burner and an allocation expected to fail, then removes its limits.
Do not run it inside a shared service, container or user's real application.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from ai_company.core.resource_hard_limits import LinuxCgroupLimits


def read_events(path: Path) -> dict[str, int]:
    return {line.split()[0]: int(line.split()[1]) for line in path.read_text().splitlines()}


def main():
    path = Path(os.environ["RAVINQA_CGROUP_PATH"])
    backend = LinuxCgroupLimits(str(path))
    cores = max(1, len(os.sched_getaffinity(0)))
    cap = 256 * 1024 * 1024
    result = backend.apply(25, cap, cores, True)
    assert result["cpu"]["active"] and result["memory"]["active"], result
    try:
        before = read_events(path / "cpu.stat").get("nr_throttled", 0)
        subprocess.run([sys.executable, "-c", "import time; t=time.monotonic()+2; exec('while time.monotonic()<t: pass')"],
                       check=True, timeout=15)
        after = read_events(path / "cpu.stat").get("nr_throttled", 0)
        assert after > before, (before, after)
        before_oom = read_events(path / "memory.events").get("oom_kill", 0)
        child = subprocess.run([sys.executable, "-c", "x=bytearray(400*1024*1024); print(len(x))"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        after_oom = read_events(path / "memory.events").get("oom_kill", 0)
        assert child.returncode != 0 and after_oom > before_oom, (child.returncode, before_oom, after_oom)
    finally:
        result = backend.apply(None, None, cores, False)
        assert not result["message"], result
    assert (path / "cpu.max").read_text().strip().startswith("max ")
    assert (path / "memory.max").read_text().strip() == "max"
    print("PASS: exclusive cgroup CPU throttling, memory OOM enforcement and removal; disposable child only")


if __name__ == "__main__":
    main()
