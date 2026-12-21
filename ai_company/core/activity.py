"""In-process snapshot of model and tool operations actually in flight.

This is intentionally not a durable work queue or evidence of model progress.
A server restart clears it; persisted document cursors are reported separately.
"""
from __future__ import annotations

import threading
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any


class ActivityTracker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: dict[str, dict[str, Any]] = {}

    def begin(self, *, agent_id: str | None, project_id: str | None, kind: str,
              timeout_seconds: float | None = None, activity_type: str = "model") -> str:
        ticket = uuid.uuid4().hex
        with self._lock:
            self._active[ticket] = {"agent_id": agent_id, "project_id": project_id,
                                    "kind": kind, "activity_type": activity_type,
                                    "started_at": time.time(),
                                    "timeout_seconds": timeout_seconds}
        return ticket

    def end(self, ticket: str) -> None:
        with self._lock:
            self._active.pop(ticket, None)

    def snapshot(self, project_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._active.values()
                    if project_id is None or item["project_id"] == project_id]


_tracker = ActivityTracker()


def get_activity_tracker() -> ActivityTracker:
    """Return the shared process-local operation tracker."""
    return _tracker


@asynccontextmanager
async def track_operation(kind: str, *, agent_id: str | None = None,
                          project_id: str | None = None,
                          timeout_seconds: float | None = None):
    """Track an awaited external tool/network operation for live heartbeats."""
    tracker = get_activity_tracker()
    ticket = tracker.begin(agent_id=agent_id, project_id=project_id, kind=kind,
                           timeout_seconds=timeout_seconds, activity_type="tool")
    try:
        yield
    finally:
        tracker.end(ticket)
