"""Exercise real Windows Job Object limits in disposable test processes.

An independent, low-level OS probe runs in a separate process first. CI may
report an unsupported parent Job (assignment error 5) or documented Windows
CPU-rate restriction (error 50), but cannot call an implementation regression
"unsupported" when the same OS operations succeeded in that probe. No real
server, user data or external service is involved.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ai_company.core.resource_hard_limits import WindowsJobLimits


def probe() -> dict:
    """Use raw Win32 independently of the implementation under test."""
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

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                wintypes.DWORD, ctypes.c_void_p]
    kernel.QueryInformationJobObject.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    result = {"assignment_supported": False, "cpu_supported": False, "memory_supported": False}
    try:
        if not kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess()):
            error = ctypes.get_last_error()
            # ERROR_ACCESS_DENIED can indicate a parent job that forbids nesting.
            # All other errors are unexpected and fail CI rather than being hidden.
            if error != 5:
                raise ctypes.WinError(error)
            result["assignment_error"] = error
            return result
        result["assignment_supported"] = True

        def set_value(info_class, value):
            return kernel.SetInformationJobObject(handle, info_class, ctypes.byref(value), ctypes.sizeof(value))

        def query(info_class, cls):
            value = cls()
            if not kernel.QueryInformationJobObject(handle, info_class, ctypes.byref(value), ctypes.sizeof(value), None):
                raise ctypes.WinError(ctypes.get_last_error())
            return value

        cpu = CPU(0x5, 1000)  # a real hard cap in units of 1/10000
        if not set_value(15, cpu):
            error = ctypes.get_last_error()
            # SetInformationJobObject documents error 50 when DFSS is enabled.
            if error != 50:
                raise ctypes.WinError(error)
            result["cpu_error"] = error
        else:
            observed = query(15, CPU)
            assert observed.flags == 0x5 and observed.rate == 1000, (observed.flags, observed.rate)
            assert set_value(15, CPU(0, 0)), f"CPU probe removal failed: {ctypes.get_last_error()}"
            assert not (query(15, CPU).flags & 0x1), "CPU probe limit was not removed"
            result["cpu_supported"] = True

        memory = Extended()
        memory.basic.flags = 0x200  # JOB_OBJECT_LIMIT_JOB_MEMORY
        memory.job_memory = 512 * 1024 * 1024
        if not set_value(9, memory):
            raise ctypes.WinError(ctypes.get_last_error())
        observed_memory = query(9, Extended)
        assert observed_memory.basic.flags & 0x200 and observed_memory.job_memory == memory.job_memory
        assert set_value(9, Extended()), f"Memory probe removal failed: {ctypes.get_last_error()}"
        assert not (query(9, Extended).basic.flags & 0x200), "Memory probe limit was not removed"
        result["memory_supported"] = True
        return result
    finally:
        kernel.CloseHandle(handle)


def exercise(report_path: str | None) -> None:
    if os.name != "nt":
        print("SKIP: Windows Job Object smoke requires Windows")
        return
    raw = subprocess.run([sys.executable, __file__, "--probe"], capture_output=True, text=True, timeout=45)
    assert raw.returncode == 0, f"Independent Windows OS probe failed:\n{raw.stdout}\n{raw.stderr}"
    capabilities = json.loads(raw.stdout)
    print("Independent Windows Job OS probe:", capabilities, flush=True)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print("::notice title=Windows Job OS capabilities::"
              f"assignment={capabilities['assignment_supported']}, CPU={capabilities['cpu_supported']}, "
              f"memory={capabilities['memory_supported']}; errors are in the workflow log", flush=True)
    if report_path:
        Path(report_path).write_text(json.dumps(capabilities), encoding="utf-8")

    backend = WindowsJobLimits()
    try:
        cores = len(psutil.Process().cpu_affinity())
    except (psutil.Error, AttributeError, NotImplementedError):
        cores = os.cpu_count() or 1
    limit = 512 * 1024 * 1024
    result = backend.apply(25, limit, cores, True)
    cpu_active, memory_active = result["cpu"]["active"], result["memory"]["active"]
    if capabilities["assignment_supported"]:
        assert backend.job, f"Job assignment failed despite successful independent probe: {result}"
    else:
        assert not backend.job and not cpu_active and not memory_active and result["message"], result
        print("UNAVAILABLE: parent Job forbids assignment (independent Win32 error 5)")
        return
    if capabilities["cpu_supported"]:
        assert cpu_active, f"CPU cap failed despite successful independent OS probe: {result}"
    else:
        assert capabilities.get("cpu_error") == 50 and not cpu_active and result["message"], result
        print("UNAVAILABLE: OS rejected CPU rate control (independent Win32 error 50)")
    assert capabilities["memory_supported"] and memory_active, (
        f"Memory cap failed despite successful independent OS probe: {result}")
    fraction = None
    try:
        # A newly created child must appear in this exact job's process list.
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            class ProcessIds(ctypes.Structure):
                _fields_ = [("assigned", wintypes.DWORD), ("count", wintypes.DWORD), ("ids", ctypes.c_size_t * 16)]
            ids = ProcessIds()
            ok = backend.kernel.QueryInformationJobObject(backend.job, 3, ctypes.byref(ids), ctypes.sizeof(ids), None)
            assert ok and os.getpid() in ids.ids[:ids.count] and child.pid in ids.ids[:ids.count]
        finally:
            child.terminate()
            child.wait(timeout=15)
        if cpu_active and cores <= 8:
            class Accounting(ctypes.Structure):
                _fields_ = [("user", ctypes.c_longlong), ("kernel", ctypes.c_longlong),
                            ("period_user", ctypes.c_longlong), ("period_kernel", ctypes.c_longlong),
                            ("faults", wintypes.DWORD), ("total", wintypes.DWORD),
                            ("active", wintypes.DWORD), ("terminated", wintypes.DWORD)]
            def cpu_time():
                data = Accounting()
                assert backend.kernel.QueryInformationJobObject(backend.job, 1, ctypes.byref(data), ctypes.sizeof(data), None)
                return (data.user + data.kernel) / 10_000_000
            workers = [subprocess.Popen([sys.executable, "-c", "import time; t=time.monotonic()+6; exec('while time.monotonic()<t: pass')"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(cores)]
            try:
                start, used = time.monotonic(), cpu_time()
                time.sleep(2.5)
                elapsed, consumed = time.monotonic() - start, cpu_time() - used
                fraction = consumed / elapsed / cores
                assert 0.005 < fraction < 0.45, (fraction, result)  # requested 25%, allow sampling jitter
                print("PASS: Windows Job CPU cap readback and bounded aggregate CPU sampling")
            finally:
                for worker in workers:
                    worker.terminate()
                for worker in workers:
                    worker.wait(timeout=15)
        elif cpu_active:
            print("PASS: Windows Job CPU readback; load sampling skipped on a host with more than eight cores")
        # Require the child itself to report MemoryError, rather than treating
        # any unrelated nonzero exit (including interpreter startup) as proof.
        allocation = subprocess.run([sys.executable, "-c",
            "try:\n bytearray(800*1024*1024)\nexcept MemoryError:\n print('memory-denied')\n raise SystemExit(23)\n"],
            capture_output=True, text=True, timeout=30)
        assert allocation.returncode == 23 and "memory-denied" in allocation.stdout, (
            "Child did not report memory allocation denial", allocation.returncode, allocation.stdout[-300:], allocation.stderr[-300:])
        print("PASS: Windows Job child membership and committed-memory allocation denial")
    finally:
        removed = backend.apply(None, None, cores, False)
        if cpu_active:
            assert removed["cpu"]["effective_percent"] is None and "CPU" not in removed["message"], removed
        assert removed["memory"]["effective_bytes"] is None and "memory" not in removed["message"].lower(), removed
        if removed["message"]:
            print("CPU removal unverified because OS rate control was unavailable:", removed)
        else:
            print("PASS: Windows Job limits removed")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        sampled = "not sampled" if fraction is None else f"sampled at {fraction:.3f} of available CPU"
        cpu_removal = "CPU limit removed" if cpu_active else "CPU removal not verified"
        print("::notice title=Windows Job enforcement::"
              f"Child membership and MemoryError passed; CPU load {sampled}; memory limit removed; {cpu_removal}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--report", help="write OS capability results for the frozen EXE smoke")
    args = parser.parse_args()
    if args.probe:
        if os.name != "nt":
            raise SystemExit("The Windows OS probe requires Windows")
        print(json.dumps(probe()))
    else:
        exercise(args.report)


if __name__ == "__main__":
    main()
