"""In-process snapshot of model calls actually in flight.

This is intentionally not a durable work queue or evidence of model progress.
A server restart clears it; persisted document cursors are reported separately.
"""
from __future__ import annotations

import threading
import time
import uuid
from typing import Any


class ActivityTracker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: dict[str, dict[str, Any]] = {}

    def begin(self, *, agent_id: str | None, project_id: str | None, kind: str) -> str:
        ticket = uuid.uuid4().hex
        with self._lock:
            self._active[ticket] = {"agent_id": agent_id, "project_id": project_id,
                                    "kind": kind, "started_at": time.time()}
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
    """Return the shared process-local call tracker."""
    return _tracker
