"""Non-destructive simulations of hard-limit journaling and readback.

The temporary files are NOT real cgroups; real isolated OS tests are separate.
"""
from __future__ import annotations

import mmap

import pytest

from ai_company.core.resource_hard_limits import LinuxCgroupLimits, _aligned_memory, _windows_rate
from ai_company.core.resource_limits import MIB, ResourcePolicy


def fake_cgroup(tmp_path, db, monkeypatch):
    group = tmp_path / "delegated"
    group.mkdir()
    (group / "cpu.max").write_text("50000 100000")  # pre-existing half-core operator cap
    (group / "memory.max").write_text(str(900 * MIB))
    (group / "memory.current").write_text(str(100 * MIB))
    backend = LinuxCgroupLimits(str(group), db=db)
    monkeypatch.setattr(backend, "_verify", lambda: group)
    return group, backend


def test_cgroup_preserves_and_restores_operator_limits_across_restart(company, tmp_path, monkeypatch):
    group, backend = fake_cgroup(tmp_path, company["service"].db, monkeypatch)
    # A weaker requested cap must never relax the administrator's existing one.
    result = backend.apply(50, 1024 * MIB, 2, True)
    assert result["cpu"]["active"] and result["cpu"]["effective_percent"] == 25
    assert result["memory"]["active"] and result["memory"]["effective_bytes"] == 900 * MIB
    assert (group / "cpu.max").read_text() == "50000 100000"
    assert (group / "memory.max").read_text() == str(900 * MIB)
    # Percentage RAM can yield a non-page-aligned byte count. The chosen
    # ceiling must be rounded DOWN and its actual value verified.
    result = backend.apply(10, 512 * MIB + 7, 2, True)
    assert result["cpu"]["active"] and result["memory"]["active"]
    assert result["memory"]["effective_bytes"] == 512 * MIB
    assert (group / "cpu.max").read_text() == "20000 100000"
    restarted = LinuxCgroupLimits(str(group), db=company["service"].db)
    monkeypatch.setattr(restarted, "_verify", lambda: group)
    removed = restarted.apply(None, None, 2, False)
    assert not removed["cpu"]["active"] and not removed["memory"]["active"]
    assert removed["cpu"]["effective_percent"] == 25
    assert removed["memory"]["effective_bytes"] == 900 * MIB
    assert "existing cgroup" in removed["message"]
    assert (group / "cpu.max").read_text() == "50000 100000"
    assert (group / "memory.max").read_text() == str(900 * MIB)


def test_cgroup_journals_before_failed_readback_so_disable_can_restore(company, tmp_path, monkeypatch):
    group, backend = fake_cgroup(tmp_path, company["service"].db, monkeypatch)
    original_read, original_write = backend._read, backend._write
    fail_next = False
    def write(path, value):
        nonlocal fail_next
        original_write(path, value)
        if path.name == "cpu.max":
            fail_next = True
    def read(path):
        nonlocal fail_next
        if path.name == "cpu.max" and fail_next:
            fail_next = False
            raise OSError("synthetic post-write readback failure")
        return original_read(path)
    monkeypatch.setattr(backend, "_read", read)
    monkeypatch.setattr(backend, "_write", write)
    result = backend.apply(10, None, 2, True)
    assert "could not be applied" in result["message"]
    assert (group / "cpu.max").read_text() == "20000 100000"
    # Simulate a restart after the write but before the journal's final commit.
    restarted = LinuxCgroupLimits(str(group), db=company["service"].db)
    monkeypatch.setattr(restarted, "_verify", lambda: group)
    removed = restarted.apply(None, None, 2, False)
    assert (group / "cpu.max").read_text() == "50000 100000"
    assert not removed["cpu"]["active"] and removed["cpu"]["effective_percent"] == 25


def test_external_cgroup_change_is_visible_and_never_overwritten(company, tmp_path, monkeypatch):
    group, backend = fake_cgroup(tmp_path, company["service"].db, monkeypatch)
    assert backend.apply(10, None, 2, True)["cpu"]["active"]
    (group / "cpu.max").write_text("10000 100000")  # another controller intervened
    status = backend.inspect(10, None, 2, True)
    assert not status["cpu"]["active"] and status["cpu"]["effective_percent"] == 5
    assert "changed externally" in status["message"]
    result = backend.apply(None, None, 2, False)
    assert "changed externally" in result["message"]
    assert (group / "cpu.max").read_text() == "10000 100000"


def test_cpu_rate_is_conservative_for_windows_affinity_and_memory_is_page_aligned():
    assert _windows_rate(50, 2, 4) == 2500  # half of two CPUs, not half of four
    assert _windows_rate(50, 4, 4) == 5000
    assert _windows_rate(1.25, 1, 8) == 15  # floor, not a more permissive cap
    assert _aligned_memory(512 * MIB + 7) == 512 * MIB
    assert _aligned_memory(512 * MIB + 7) % mmap.PAGESIZE == 0
    with pytest.raises(ValueError, match="precision"):
        _windows_rate(1, 1, 1000)
    with pytest.raises(ValueError, match="affinity"):
        _windows_rate(50, 4, 2)


def test_disabling_limits_still_reaches_backend_when_physical_ram_is_unknown(company, monkeypatch):
    from tests.test_resources import FakeHard
    resources = company["service"].resources
    resources.hard_backend = backend = FakeHard()
    def unavailable():
        raise OSError("not available")
    monkeypatch.setattr("ai_company.core.resource_limits.psutil.virtual_memory", unavailable)
    result = resources.update(ResourcePolicy(memory_percent=10, hard_enabled=False))
    assert backend.calls[-1][3] is False
    assert not result["hard"]["memory"]["active"]
