"""Founder-visible process-tree measurements and cooperative resource gates.

CPU is sampled over time and normalized by the server's logical CPU affinity.
RAM is the sum of process RSS (shared pages may be counted more than once).
Only this process and descendants are measured, not independent model or
Workspace services. Cooperative gates do not stop already-running operations.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import threading
import time
from typing import Any, Optional

import psutil
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..models import now_ts
from .resource_hard_limits import system_hard_limits

MIB = 1024 * 1024
MAX_RESOURCE_WAIT_SECONDS = 300.0


class ResourceCapacityTimeout(TimeoutError):
    """The cooperative gate stayed closed; the next stage was not started."""

    def __init__(self, timeout_seconds: float):
        self.timeout_seconds = float(timeout_seconds)
        super().__init__(
            f"Resource limits remained blocked for {self.timeout_seconds:g}s; "
            "the next operation did not start")


class ResourcePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 100% means all logical CPUs available to the server, not one core.
    cpu_percent: Optional[float] = Field(default=None, ge=1, le=100, allow_inf_nan=False)
    memory_mib: Optional[int] = Field(default=None, ge=128, le=16_777_216)
    memory_percent: Optional[float] = Field(default=None, ge=1, le=100, allow_inf_nan=False)
    hard_enabled: bool = True
    disk_min_free_mib: Optional[int] = Field(default=None, ge=1, le=16_777_216)
    network_24h_mib: Optional[int] = Field(default=None, ge=1, le=16_777_216)
    # These lower the server's limits for projects created after saving.
    project_max_rounds: Optional[int] = Field(default=None, ge=1, le=10_000)
    project_max_turns: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    project_max_tokens: Optional[int] = Field(default=None, ge=1, le=2_000_000_000)
    project_max_seconds: Optional[int] = Field(default=None, ge=1, le=31_536_000)
    # A founder may raise or lower the per-operation token budget for direct
    # chat/readiness, always under the configured server ceiling. None keeps
    # the existing 20k/30k/60k operation-specific defaults.
    direct_max_tokens: Optional[int] = Field(default=None, ge=1, le=2_000_000_000)

    @model_validator(mode="after")
    def one_memory_unit(self):
        if self.memory_mib is not None and self.memory_percent is not None:
            raise ValueError("Choose a memory limit in MiB or percent, not both")
        return self

    def has_soft_limits(self) -> bool:
        return any(value is not None for value in (self.cpu_percent, self.memory_mib, self.memory_percent,
                                                   self.disk_min_free_mib, self.network_24h_mib))


class ResourceController:
    def __init__(self, db, settings, hard_backend=None):
        self.db, self.settings = db, settings
        self.lock = threading.RLock()
        rows = db.query("SELECT data FROM resource_limits WHERE singleton=1")
        self.policy = ResourcePolicy.model_validate_json(rows[0]["data"]) if rows else ResourcePolicy()
        self.hard_backend = hard_backend or system_hard_limits(db)
        self.hard = {"backend": "not_initialized", "cpu": {"active": False, "effective_percent": None},
                     "memory": {"active": False, "effective_bytes": None}, "message": ""}
        self._hard_apply_issue = ""
        self._previous = None
        self._cached = None
        self._sample_at = 0.0

    @staticmethod
    def _cores() -> int:
        try:
            return max(1, len(psutil.Process().cpu_affinity()))
        except (psutil.Error, AttributeError, NotImplementedError):
            return max(1, os.cpu_count() or 1)

    def _memory_limit(self, policy: ResourcePolicy) -> Optional[int]:
        if policy.memory_mib is not None:
            return policy.memory_mib * MIB
        if policy.memory_percent is not None:
            try:
                return int(psutil.virtual_memory().total * policy.memory_percent / 100)
            except (OSError, psutil.Error):
                return None
        return None

    def apply_saved(self) -> None:
        with self.lock:
            memory = self._memory_limit(self.policy)
            if self.policy.hard_enabled and self.policy.memory_percent is not None and memory is None:
                self._hard_apply_issue = "Physical RAM could not be measured; hard limits were not changed."
                self.hard = {"backend": "unknown", "cpu": {"active": False, "effective_percent": None},
                             "memory": {"active": False, "effective_bytes": None}, "message": self._hard_apply_issue}
                return
            self.hard = self.hard_backend.apply(self.policy.cpu_percent, memory, self._cores(), self.policy.hard_enabled)
            self._hard_apply_issue = self.hard.get("message", "")

    def update(self, policy: ResourcePolicy) -> dict:
        with self.lock:
            # Persist before OS application: a crash cannot silently forget a
            # requested guard. OS and SQLite cannot be one atomic transaction.
            self.db.execute("INSERT INTO resource_limits(singleton,data,updated_at) VALUES(1,?,?) "
                            "ON CONFLICT(singleton) DO UPDATE SET data=excluded.data,updated_at=excluded.updated_at",
                            (policy.model_dump_json(), now_ts()))
            self.policy = policy
            self.apply_saved()
            return self.snapshot(force=True)

    def project_budget(self) -> dict:
        with self.lock:
            p = self.policy
            def effective(configured, server):
                return min(configured, server) if configured is not None else server
            return {"max_rounds": effective(p.project_max_rounds, self.settings.max_rounds),
                    "max_turns": effective(p.project_max_turns, self.settings.max_turns),
                    "max_tokens": effective(p.project_max_tokens, self.settings.max_tokens_budget),
                    "max_seconds": effective(p.project_max_seconds, self.settings.max_seconds)}

    def direct_token_budget(self, default: int) -> int:
        """Effective aggregate budget for a founder-initiated non-project operation."""
        with self.lock:
            configured = self.policy.direct_max_tokens
            return max(0, min(configured if configured is not None else default, self.settings.max_tokens_budget))

    def direct_budgets(self) -> dict:
        return {"consult": self.direct_token_budget(20_000), "room": self.direct_token_budget(30_000),
                "readiness": self.direct_token_budget(30_000), "multi_recipient": self.direct_token_budget(60_000)}

    def _sample(self, force: bool = False) -> dict:
        now = time.monotonic()
        if self._cached and not force and now - self._sample_at < 0.5:
            return dict(self._cached)
        wall = time.time()
        cpus, rss, processes, incomplete = {}, 0, 0, False
        cores = self._cores()
        try:
            root = psutil.Process()
            children = root.children(recursive=True)
            for process in [root, *children]:
                try:
                    with process.oneshot():
                        identity = (process.pid, process.create_time())
                        times = process.cpu_times()
                        rss += process.memory_info().rss
                    cpus[identity] = times.user + times.system
                    processes += 1
                except (psutil.NoSuchProcess, psutil.ZombieProcess):
                    incomplete = True
                except (psutil.AccessDenied, OSError):
                    incomplete = True
        except (psutil.Error, OSError):
            incomplete = True
        total_ram = None
        try:
            total_ram = psutil.virtual_memory().total
        except (psutil.Error, OSError):
            incomplete = True
        percent = None
        if self._previous:
            previous_time, previous_wall, previous_cpus = self._previous
            elapsed = now - previous_time
            if elapsed >= 0.25:
                used = 0.0
                for identity, cpu_time in cpus.items():
                    if identity in previous_cpus:
                        used += max(0.0, cpu_time - previous_cpus[identity])
                    elif identity[1] >= previous_wall:
                        used += cpu_time
                    else:
                        # Child existed before our previous snapshot but was
                        # missed; do not invent its earlier CPU usage.
                        incomplete = True
                if set(previous_cpus) - set(cpus):
                    incomplete = True
                percent = max(0.0, round(100 * used / elapsed / cores, 2))
        if not self._previous or now - self._previous[0] >= 0.25:
            self._previous = (now, wall, cpus)
        try:
            disk = shutil.disk_usage(self.settings.data_dir)
            disk_free, disk_total = disk.free, disk.total
        except OSError:
            disk_free, disk_total = None, None
        try:
            row = self.db.query("SELECT COALESCE(SUM(sent_bytes + received_bytes),0) AS n "
                                "FROM network_transfers WHERE created_at>=?", (int(wall) - 86400,))[0]
            network = int(row["n"])
        except Exception:
            network = None
        # If called faster than the minimum CPU interval, retain the prior
        # calculated value instead of displaying an invented zero.
        if percent is None and self._cached and now - self._sample_at < 2:
            percent = self._cached.get("cpu_percent")
        data = {"sampled_at": wall, "cpu_percent": percent, "logical_cpus": cores,
                "rss_bytes": rss if processes else None,
                "rss_percent_of_host_ram": round(100 * rss / total_ram, 2) if total_ram and processes else None,
                "host_ram_bytes": total_ram, "processes": processes, "incomplete": incomplete,
                "disk_free_bytes": disk_free, "disk_total_bytes": disk_total,
                "recorded_http_24h_bytes": network}
        self._sample_at, self._cached = now, data
        return dict(data)

    def snapshot(self, force: bool = False) -> dict:
        with self.lock:
            sample = self._sample(force=force)
            p = self.policy
            memory = self._memory_limit(p)
            # Read the local OS controls again: another administrator, a lost
            # cgroup membership or a failed clear must not remain displayed as
            # an indefinitely verified hard cap. Ancestors can be stricter.
            inspect = getattr(self.hard_backend, "inspect", None)
            if inspect is not None:
                current = inspect(p.cpu_percent, memory, self._cores(), p.hard_enabled)
                issue = self._hard_apply_issue
                if issue and issue not in current.get("message", ""):
                    current["message"] = " ".join(filter(None, (issue, current.get("message", ""))))
                self.hard = current
            reasons = []
            if p.cpu_percent is not None:
                if sample["cpu_percent"] is None or sample["incomplete"]:
                    reasons.append("cpu_measurement_unknown")
                elif sample["cpu_percent"] >= p.cpu_percent:
                    reasons.append("cpu_limit")
            if p.memory_mib is not None or p.memory_percent is not None:
                if sample["rss_bytes"] is None or sample["incomplete"] or memory is None:
                    reasons.append("memory_measurement_unknown")
                elif sample["rss_bytes"] >= memory:
                    reasons.append("memory_limit")
            if p.disk_min_free_mib is not None:
                if sample["disk_free_bytes"] is None:
                    reasons.append("disk_measurement_unknown")
                elif sample["disk_free_bytes"] < p.disk_min_free_mib * MIB:
                    reasons.append("disk_reserve")
            if p.network_24h_mib is not None:
                if sample["recorded_http_24h_bytes"] is None:
                    reasons.append("network_measurement_unknown")
                elif sample["recorded_http_24h_bytes"] >= p.network_24h_mib * MIB:
                    reasons.append("network_limit")
            return {"scope": "server_process_and_descendants", "sample": sample,
                    "limits": p.model_dump(), "memory_limit_bytes": memory,
                    "blocked": bool(reasons), "blocked_reasons": reasons, "hard": dict(self.hard),
                    "project_budget_defaults": self.project_budget(), "direct_budget_tokens": self.direct_budgets(),
                    "server_budget_limits": {"max_rounds": self.settings.max_rounds,
                        "max_turns": self.settings.max_turns, "max_tokens": self.settings.max_tokens_budget,
                        "max_seconds": self.settings.max_seconds}}

    async def wait_for_capacity(self, timeout: Optional[float] = None) -> None:
        """Wait for resource gates, but never let a closed gate hang a task forever."""
        try:
            requested = float(timeout) if timeout is not None else MAX_RESOURCE_WAIT_SECONDS
        except (TypeError, ValueError, OverflowError):
            requested = MAX_RESOURCE_WAIT_SECONDS
        if not math.isfinite(requested):
            requested = MAX_RESOURCE_WAIT_SECONDS
        timeout_seconds = max(0.001, min(MAX_RESOURCE_WAIT_SECONDS, requested))
        deadline = time.monotonic() + timeout_seconds
        while True:
            with self.lock:
                if not self.policy.has_soft_limits():
                    return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ResourceCapacityTimeout(timeout_seconds)
            try:
                status = await asyncio.wait_for(asyncio.to_thread(self.snapshot), timeout=remaining)
            except asyncio.TimeoutError:
                raise ResourceCapacityTimeout(timeout_seconds) from None
            if not status["blocked"]:
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ResourceCapacityTimeout(timeout_seconds)
            await asyncio.sleep(min(0.75, remaining))
