"""In-process event bus: every meaningful action becomes an observable event.

The bus feeds the UI live feed via Server-Sent Events and the persistent event
log used for auditability. Post-project reflection uses recorded project
messages rather than inferring improvements from lifetime event counts.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..models import EventRecord, now_ts

logger = logging.getLogger(__name__)

Subscriber = Callable[[EventRecord], Awaitable[None]]


class EventBus:
    def __init__(self) -> None:
        self._subscribers: List[Subscriber] = []
        self._queues: List[asyncio.Queue] = []
        self._history: List[EventRecord] = []
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ publish
    async def publish(
        self,
        type: str,
        *,
        project_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        room_id: Optional[str] = None,
        message: str = "",
        payload: Optional[Dict[str, Any]] = None,
        persist: bool = True,
    ) -> EventRecord:
        event = EventRecord(
            type=type, project_id=project_id, agent_id=agent_id, room_id=room_id,
            message=message, payload=payload or {}, created_at=now_ts(),
        )
        if persist:
            try:
                from .db import get_db

                get_db().save_event(event)
            except Exception as exc:  # persistence must never break the flow
                logger.warning("Failed to persist event %s (%s)", event.type, exc.__class__.__name__)
        async with self._lock:
            self._history.append(event)
            if len(self._history) > 500:
                self._history = self._history[-500:]
            queues = list(self._queues)
        for queue in queues:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass
        for subscriber in list(self._subscribers):
            try:
                await subscriber(event)
            except Exception as exc:
                logger.warning("Event subscriber failed (%s)", exc.__class__.__name__)
        return event

    # --------------------------------------------------------------- subscribe
    def subscribe_queue(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._queues.append(queue)
        return queue

    def unsubscribe_queue(self, queue: asyncio.Queue) -> None:
        if queue in self._queues:
            self._queues.remove(queue)

    def subscribe(self, subscriber: Subscriber) -> None:
        self._subscribers.append(subscriber)

    def history(self, limit: int = 100) -> List[EventRecord]:
        return list(reversed(self._history[-limit:]))


_bus: Optional[EventBus] = None


def get_bus() -> EventBus:
    global _bus
    if _bus is None:
        _bus = EventBus()
    return _bus


def reset_bus() -> None:
    global _bus
    _bus = EventBus()


class IntentTracker:
    """Keeps a per-project tally of collaboration intents.

    Used by the dashboard to summarize collaboration activity; these lifetime
    counters are not evidence for the post-project reflection engine.
    """

    def __init__(self) -> None:
        self.by_project: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self.by_agent: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))

    def record(self, project_id: str, agent_id: str, intent: str) -> None:
        self.by_project[project_id][intent] += 1
        self.by_agent[agent_id][intent] += 1

    def project_summary(self, project_id: str) -> Dict[str, int]:
        return dict(self.by_project.get(project_id, {}))

    def agent_summary(self, agent_id: str) -> Dict[str, int]:
        return dict(self.by_agent.get(agent_id, {}))


_tracker: Optional[IntentTracker] = None


def get_tracker() -> IntentTracker:
    global _tracker
    if _tracker is None:
        _tracker = IntentTracker()
    return _tracker
