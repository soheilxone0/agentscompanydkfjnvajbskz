"""Optional OS-enforced limits for this server and its ordinary children.

Windows uses a private Job Object. Linux only writes an explicitly delegated,
exclusive cgroup v2 in which the server was started; it never changes a shared
container's cgroup or uses sudo. Independent services (for example Ollama) are
outside this boundary. Readback is local: ancestors may be more restrictive.
"""
from __future__ import annotations

import json
import math
import mmap
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Optional

import psutil

_MIB = 1024 * 1024


def _result(backend: str, cpu: Any = None, memory: Any = None, message: str = "") -> dict:
    return {"backend": backend, "cpu": cpu or {"active": False, "effective_percent": None},
            "memory": memory or {"active": False, "effective_bytes": None}, "message": message}


def _aligned_memory(value: int) -> int:
    """Both kernels account in pages; round down so readback cannot exceed the request."""
    return max(mmap.PAGESIZE, value // mmap.PAGESIZE * mmap.PAGESIZE)


def _windows_rate(percent: float, affinity_cpus: int, system_cpus: int) -> int:
    """Translate an affinity-normalized percentage to Windows' system/job rate.

    A capped parent Job can make the result *lower* than requested. Windows
    exposes the rate in 1/10000ths; do not round a too-small cap up.
    """
    if not 0 < affinity_cpus <= system_cpus:
        raise ValueError("Cannot determine the Windows CPU affinity and system CPU count.")
    rate = math.floor(percent * 100 * affinity_cpus / system_cpus + 1e-9)
    if not 1 <= rate <= 10000:
        raise ValueError("The requested CPU cap is outside Windows Job Object precision.")
    return rate


class UnavailableLimits:
    def apply(self, cpu: Optional[float], memory: Optional[int], cores: int, enabled: bool) -> dict:
        requested = enabled and (cpu is not None or memory is not None)
        return _result("unavailable", message=("OS hard limits are unavailable on this host." if requested else ""))


class LinuxCgroupLimits:
    """Control only the delegated, already-joined v2 leaf specified by an operator.

    The journal is written before changing a control file. It preserves the
    original leaf limits across restarts and interrupted writes/readbacks. It
    never relaxes an existing leaf limit, and refuses to overwrite a file that
    somebody else changed since the last application. Parent limits are not
    modified. The journal is tied to the cgroup path *and inode*.
    """
    def __init__(self, path: str, db=None):
        self.path, self.db = path, db
        self._journal = None

    def _verify(self) -> Path:
        if not self.path:
            raise ValueError("Start the server in an exclusively delegated cgroup v2 and set RAVINQA_CGROUP_PATH.")
        root = Path("/sys/fs/cgroup").resolve()
        group = Path(self.path).resolve(strict=True)
        if group == root or not group.is_relative_to(root):
            raise ValueError("The delegated cgroup must be a dedicated leaf under /sys/fs/cgroup.")
        memberships = Path("/proc/self/cgroup").read_text().splitlines()
        current = next((line[3:] for line in memberships if line.startswith("0::")), None)
        if current is None or (root / current.lstrip("/")).resolve() != group:
            raise ValueError("The server was not started inside the configured cgroup.")
        if any(p.is_dir() for p in group.iterdir()):
            raise ValueError("The configured cgroup is not an exclusive leaf.")
        permitted = {os.getpid()}
        try:
            permitted.update(p.pid for p in psutil.Process().children(recursive=True))
        except psutil.Error as exc:
            raise ValueError("Cannot verify the cgroup's process membership.") from exc
        members = {int(x) for x in (group / "cgroup.procs").read_text().split()}
        if not members or os.getpid() not in members or not members.issubset(permitted):
            raise ValueError("The configured cgroup contains other processes; refusing to change it.")
        return group

    @staticmethod
    def _read(path: Path) -> str:
        return " ".join(path.read_text().split())

    @staticmethod
    def _write(path: Path, value: str) -> None:
        path.write_text(value)

    def _load(self, group: Path) -> dict:
        if self.db is None:
            state = self._journal
        else:
            rows = self.db.query("SELECT data FROM resource_hard_state WHERE singleton=1")
            try:
                state = json.loads(rows[0]["data"]) if rows else None
            except (ValueError, TypeError) as exc:
                raise ValueError("The cgroup limit journal is invalid; refusing to change limits.") from exc
        if state is not None and not isinstance(state, dict):
            raise ValueError("The cgroup limit journal is invalid; refusing to change limits.")
        identity = {"path": str(group), "inode": group.stat().st_ino}
        if state is None:
            return identity
        if (state.get("path"), state.get("inode")) != (identity["path"], identity["inode"]):
            # Never write to a previous group after a move or group recreation.
            if state.get("cpu") or state.get("memory") or state.get("previous_group_abandoned"):
                identity["previous_group_abandoned"] = True
            return identity
        return state

    def _save(self, state: dict) -> None:
        data = json.dumps(state, separators=(",", ":"))
        if self.db is None:
            self._journal = json.loads(data)
        else:
            self.db.execute("INSERT INTO resource_hard_state(singleton,data,updated_at) VALUES(1,?,?) "
                            "ON CONFLICT(singleton) DO UPDATE SET data=excluded.data,updated_at=excluded.updated_at",
                            (data, int(time.time())))

    @staticmethod
    def _cpu_parts(value: str) -> tuple[Optional[int], int]:
        parts = value.split()
        if len(parts) != 2:
            raise ValueError("Invalid cgroup CPU limit readback.")
        try:
            quota = None if parts[0] == "max" else int(parts[0])
            period = int(parts[1])
        except ValueError as exc:
            raise ValueError("Invalid cgroup CPU limit readback.") from exc
        if period <= 0 or (quota is not None and quota <= 0):
            raise ValueError("Invalid cgroup CPU limit readback.")
        return quota, period

    @staticmethod
    def _memory_value(value: str) -> Optional[int]:
        if value == "max":
            return None
        try:
            result = int(value)
        except ValueError as exc:
            raise ValueError("Invalid cgroup memory limit readback.") from exc
        if result <= 0:
            raise ValueError("Invalid cgroup memory limit readback.")
        return result

    def _target(self, dimension: str, baseline: str, requested, cores: int) -> str:
        if requested is None:
            return baseline
        if dimension == "cpu":
            quota, period = self._cpu_parts(baseline)
            desired = max(1000, math.floor(requested / 100 * cores * 100000 + 1e-9))
            # Preserve any tighter pre-existing local cap, even if its period differs.
            return baseline if quota is not None and quota * 100000 <= desired * period else f"{desired} 100000"
        original = self._memory_value(baseline)
        desired = _aligned_memory(requested)
        return baseline if original is not None and original <= desired else str(desired)

    def _change(self, group: Path, state: dict, dimension: str, requested, cores: int) -> None:
        filename = "cpu.max" if dimension == "cpu" else "memory.max"
        path = group / filename
        record = state.get(dimension)
        if requested is None and not record:
            return  # No authority to erase a limit we did not install.
        actual = self._read(path)
        # Validate even baselines before ever persisting or writing them.
        self._cpu_parts(actual) if dimension == "cpu" else self._memory_value(actual)
        if record:
            if not isinstance(record, dict) or not isinstance(record.get("baseline"), str) or not isinstance(record.get("last"), str):
                raise ValueError("The cgroup limit journal is invalid; refusing to change limits.")
            if actual not in {record["last"], record.get("pending")}:
                raise ValueError(f"The cgroup {dimension} limit changed externally; it was not overwritten.")
            baseline = record["baseline"]
        else:
            baseline = actual
        target = self._target(dimension, baseline, requested, cores)
        if dimension == "memory" and requested is not None and target != actual:
            current = int(self._read(group / "memory.current"))
            # A low write can trigger the kernel OOM killer immediately. This
            # margin reduces, but cannot eliminate, risk to the control plane.
            if int(target) < current * 1.25 + 32 * _MIB:
                raise ValueError("Memory hard limit is too close to current cgroup use; choose a larger value.")
        # A crash can happen at any point after this commit; recovery accepts
        # either the previously verified value or the pending target.
        state[dimension] = {"baseline": baseline, "last": actual, "pending": target}
        self._save(state)
        if actual != target:
            self._write(path, target)
        actual = self._read(path)
        if actual != target:
            raise OSError("control readback differs")
        if requested is None:
            state.pop(dimension, None)
        else:
            state[dimension] = {"baseline": baseline, "last": actual, "pending": None}
        self._save(state)

    def inspect(self, cpu: Optional[float], memory: Optional[int], cores: int, enabled: bool) -> dict:
        cpu, memory = (cpu, memory) if enabled else (None, None)
        if not self.path and cpu is None and memory is None:
            return _result("linux_cgroup_v2")
        try:
            group = self._verify()
            state = self._load(group)
        except (OSError, ValueError, sqlite3.Error) as exc:
            return _result("linux_cgroup_v2", message=str(exc) if isinstance(exc, ValueError)
                           else "The delegated cgroup or its journal is inaccessible.")
        issues = []
        if state.get("previous_group_abandoned"):
            issues.append("A previous cgroup was replaced; its limits were not changed or cleared.")
        result_cpu = {"active": False, "effective_percent": None}
        result_memory = {"active": False, "effective_bytes": None}
        for dimension, requested, output, filename in (("cpu", cpu, result_cpu, "cpu.max"),
                                                       ("memory", memory, result_memory, "memory.max")):
            record = state.get(dimension)
            try:
                actual = self._read(group / filename)
                if dimension == "cpu":
                    quota, period = self._cpu_parts(actual)
                    output["effective_percent"] = round(100 * quota / period / max(1, cores), 2) if quota else None
                else:
                    output["effective_bytes"] = self._memory_value(actual)
                if record:
                    if not isinstance(record, dict) or not isinstance(record.get("baseline"), str) or not isinstance(record.get("last"), str):
                        raise ValueError("The cgroup limit journal is invalid; refusing to change limits.")
                    if actual not in {record["last"], record.get("pending")}:
                        issues.append(f"The cgroup {dimension} limit changed externally; it was not overwritten.")
                    elif requested is not None:
                        output["active"] = actual == self._target(dimension, record["baseline"], requested, cores)
                    elif actual != record["baseline"]:
                        issues.append(f"Restoring the prior cgroup {dimension} limit is not confirmed.")
                elif requested is not None:
                    issues.append(f"The requested cgroup {dimension} limit is not verified.")
                elif output.get("effective_percent", output.get("effective_bytes")) is not None:
                    issues.append(f"An existing cgroup {dimension} limit remains outside this policy.")
            except (OSError, ValueError) as exc:
                if requested is not None or record:
                    issues.append(str(exc) if isinstance(exc, ValueError) else f"The cgroup {dimension} limit cannot be read.")
        return _result("linux_cgroup_v2", result_cpu, result_memory, " ".join(issues))

    def apply(self, cpu: Optional[float], memory: Optional[int], cores: int, enabled: bool) -> dict:
        cpu, memory = (cpu, memory) if enabled else (None, None)
        if not self.path and cpu is None and memory is None:
            return _result("linux_cgroup_v2")
        try:
            group = self._verify()
            state = self._load(group)
        except (OSError, ValueError, sqlite3.Error) as exc:
            return _result("linux_cgroup_v2", message=str(exc) if isinstance(exc, ValueError)
                           else "The delegated cgroup or its journal is inaccessible.")
        issues = []
        for dimension, requested in (("cpu", cpu), ("memory", memory)):
            try:
                self._change(group, state, dimension, requested, cores)
            except (OSError, ValueError, sqlite3.Error) as exc:
                issues.append(str(exc) if isinstance(exc, ValueError) else
                              f"The cgroup {dimension} limit could not be applied, restored or verified.")
                # Reload the last committed journal if a write/readback failed.
                try:
                    state = self._load(group)
                except (OSError, ValueError, sqlite3.Error):
                    break
        result = self.inspect(cpu, memory, cores, enabled)
        if issues:
            result["message"] = " ".join(dict.fromkeys(issues + ([result["message"]] if result["message"] else [])))
        return result


class WindowsJobLimits:
    """A private job; normal CreateProcess children inherit membership.

    Existing children are not retroactively attached: wait for them to finish
    before first enabling a job. The handle is kept for the process lifetime.
    """
    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ctypes = ctypes

        class Basic(ctypes.Structure):
            _fields_ = [("per_process_time", ctypes.c_longlong), ("per_job_time", ctypes.c_longlong),
                        ("flags", wintypes.DWORD), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
                        ("active_processes", wintypes.DWORD), ("affinity", ctypes.c_size_t),
                        ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]

        class IO(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in
                        ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")]

        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", IO), ("process_memory", ctypes.c_size_t),
                        ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t),
                        ("peak_job", ctypes.c_size_t)]

        class CPU(ctypes.Structure):
            _fields_ = [("flags", wintypes.DWORD), ("rate", wintypes.DWORD)]

        self.Extended, self.CPU = Extended, CPU
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.kernel.CreateJobObjectW.restype = wintypes.HANDLE
        self.kernel.GetCurrentProcess.restype = wintypes.HANDLE
        self.kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        self.kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.kernel.SetInformationJobObject.restype = wintypes.BOOL
        self.kernel.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                          wintypes.DWORD, ctypes.c_void_p]
        self.kernel.QueryInformationJobObject.restype = wintypes.BOOL
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.CloseHandle.restype = wintypes.BOOL
        self.job = None
        self._cpu_touched = self._memory_touched = False

    def _start(self) -> None:
        if self.job:
            return
        try:
            if psutil.Process().children(recursive=True):
                raise ValueError("Stop existing child processes before enabling the Windows job limit.")
        except psutil.Error as exc:
            raise ValueError("Cannot verify existing child processes.") from exc
        handle = self.kernel.CreateJobObjectW(None, None)
        if not handle:
            raise ValueError("Windows could not create a private Job Object.")
        if not self.kernel.AssignProcessToJobObject(handle, self.kernel.GetCurrentProcess()):
            self.kernel.CloseHandle(handle)
            raise ValueError("Windows could not assign the process to a private Job Object (parent-job policy may forbid it).")
        self.job = handle

    def _query(self, info_class: int, structure):
        c = self.ctypes
        result = structure()
        if not self.kernel.QueryInformationJobObject(self.job, info_class, c.byref(result), c.sizeof(result), None):
            raise OSError("readback failed")
        return result

    def _set_and_read(self, info_class: int, value, check) -> None:
        c = self.ctypes
        if not self.kernel.SetInformationJobObject(self.job, info_class, c.byref(value), c.sizeof(value)):
            raise OSError("set failed")
        if not check(self._query(info_class, type(value))):
            raise OSError("readback differs")

    def inspect(self, cpu: Optional[float], memory: Optional[int], cores: int, enabled: bool) -> dict:
        cpu, memory = (cpu, memory) if enabled else (None, None)
        if not self.job:
            return _result("windows_job", message="Windows Job Object is not initialized." if cpu is not None or memory is not None else "")
        issues, result_cpu, result_memory = [], {"active": False, "effective_percent": None}, {"active": False, "effective_bytes": None}
        if cpu is not None or self._cpu_touched:
            try:
                value = self._query(15, self.CPU)
                if value.flags & 0x1:
                    system = os.cpu_count() or 0
                    if not system or not cores:
                        raise ValueError("Cannot determine the Windows system CPU count.")
                    result_cpu["effective_percent"] = round(value.rate / 100 * system / cores, 2)
                    result_cpu["job_rate_percent"] = value.rate / 100
                    if cpu is not None:
                        result_cpu["active"] = value.flags == 0x5 and value.rate == _windows_rate(cpu, cores, system)
                    else:
                        issues.append("Removal of the Windows CPU limit is not confirmed.")
                elif cpu is not None:
                    issues.append("The Windows CPU hard limit is not active.")
            except (OSError, ValueError) as exc:
                issues.append(str(exc) if isinstance(exc, ValueError) else "The Windows CPU hard limit cannot be read.")
        if memory is not None or self._memory_touched:
            try:
                value = self._query(9, self.Extended)
                if value.basic.flags & 0x200:
                    result_memory["effective_bytes"] = value.job_memory
                    if memory is not None:
                        result_memory["active"] = value.job_memory == _aligned_memory(memory)
                    else:
                        issues.append("Removal of the Windows memory limit is not confirmed.")
                elif memory is not None:
                    issues.append("The Windows memory hard limit is not active.")
            except OSError:
                issues.append("The Windows memory hard limit cannot be read.")
        return _result("windows_job", result_cpu, result_memory, " ".join(issues))

    def apply(self, cpu: Optional[float], memory: Optional[int], cores: int, enabled: bool) -> dict:
        cpu, memory = (cpu, memory) if enabled else (None, None)
        if not self.job and cpu is None and memory is None:
            return _result("windows_job")
        try:
            self._start()
        except ValueError as exc:
            return _result("windows_job", message=str(exc))
        issues = []
        if cpu is not None or self._cpu_touched:
            try:
                rate = _windows_rate(cpu, cores, os.cpu_count() or 0) if cpu is not None else 0
                value = self.CPU(0x1 | 0x4 if cpu is not None else 0, rate)
                # Remember even an unverified write, so a later disable tries
                # to clear it rather than silently leaving a cap in place.
                self._cpu_touched = True
                self._set_and_read(15, value, lambda v: v.flags == value.flags and (not value.flags or v.rate == rate))
                self._cpu_touched = cpu is not None
            except (OSError, ValueError) as exc:
                issues.append(str(exc) if isinstance(exc, ValueError) else "Windows CPU hard limit could not be applied or verified.")
        if memory is not None or self._memory_touched:
            try:
                target = _aligned_memory(memory) if memory is not None else 0
                if memory is not None:
                    process = psutil.Process()
                    infos = [process.memory_info(), *(p.memory_info() for p in process.children(recursive=True))]
                    # Job limits committed virtual memory, not the displayed RSS.
                    committed = sum(getattr(info, "pagefile", info.rss) for info in infos)
                    if target < committed * 1.25 + 32 * _MIB:
                        raise ValueError("Memory hard limit is too close to current committed memory; choose a larger value.")
                value = self.Extended()
                value.basic.flags = 0x200 if memory is not None else 0  # JOB_OBJECT_LIMIT_JOB_MEMORY
                value.job_memory = target
                self._memory_touched = True
                self._set_and_read(9, value, lambda v: bool(v.basic.flags & 0x200) == (memory is not None)
                                   and (memory is None or v.job_memory == target))
                self._memory_touched = memory is not None
            except (OSError, psutil.Error, ValueError) as exc:
                issues.append(str(exc) if isinstance(exc, ValueError) else "Windows memory hard limit could not be applied or verified.")
        result = self.inspect(cpu, memory, cores, enabled)
        if issues:
            result["message"] = " ".join(dict.fromkeys(issues + ([result["message"]] if result["message"] else [])))
        return result


def system_hard_limits(db=None):
    if os.name == "nt":
        try:
            return WindowsJobLimits()
        except (OSError, AttributeError):
            return UnavailableLimits()
    if sys.platform.startswith("linux"):
        return LinuxCgroupLimits(os.environ.get("RAVINQA_CGROUP_PATH", "").strip(), db=db)
    return UnavailableLimits()
