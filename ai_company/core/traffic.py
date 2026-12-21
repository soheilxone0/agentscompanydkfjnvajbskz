"""Best-effort counts of HTTP body bytes on instrumented clients.

Counts outgoing request-body chunks and incoming *raw* response-body chunks;
headers, TLS, TCP/IP, browser traffic, SDK-owned clients, native subprocesses,
failed connections without response headers, older traffic and other programs
are outside this meter. A partial transfer is retained when possible. No URL,
header, credential or body is persisted. This is not an ISP or billing meter.
"""
from __future__ import annotations

import contextvars
import logging
from contextlib import contextmanager
from typing import Any, Optional

import httpx

from ..models import new_id, now_ts

logger = logging.getLogger(__name__)
_context = contextvars.ContextVar("ravinqa_traffic_context", default={})


@contextmanager
def traffic_scope(*, agent_id: Optional[str] = None, project_id: Optional[str] = None, kind: str = ""):
    token = _context.set({"agent_id": agent_id, "project_id": project_id, "kind": kind[:100]})
    try:
        yield
    finally:
        _context.reset(token)


class _Capture:
    def __init__(self, category: str, db: Any):
        self.category, self.db = category[:80], db
        self.context = dict(_context.get())
        self.sent = 0
        self.received = 0
        self.request_complete = False
        self.response_complete = False
        self.saved = False
        self.created_at = now_ts()

    def save(self) -> None:
        if self.saved:
            return
        self.saved = True
        try:
            if self.db is None:
                from .db import get_db
                self.db = get_db()
            self.db.execute("INSERT INTO network_transfers(transfer_id,category,agent_id,project_id,kind,sent_bytes,received_bytes,complete,created_at) "
                            "VALUES (?,?,?,?,?,?,?,?,?)", (new_id("net"), self.category, self.context.get("agent_id"),
                            self.context.get("project_id"), self.context.get("kind", ""), self.sent, self.received,
                            int(self.request_complete and self.response_complete), self.created_at))
        except Exception as exc:
            logger.warning("Could not record network transfer (%s); accounting is incomplete", type(exc).__name__)


class _AsyncRequestStream(httpx.AsyncByteStream):
    def __init__(self, stream, capture):
        self.stream, self.capture = stream, capture

    async def __aiter__(self):
        async for chunk in self.stream:
            self.capture.sent += len(chunk)
            yield chunk
        self.capture.request_complete = True

    async def aclose(self):
        await self.stream.aclose()


class _AsyncResponseStream(httpx.AsyncByteStream):
    def __init__(self, stream, capture):
        self.stream, self.capture = stream, capture

    async def __aiter__(self):
        try:
            async for chunk in self.stream:
                self.capture.received += len(chunk)
                yield chunk
            self.capture.response_complete = True
        finally:
            self.capture.save()

    async def aclose(self):
        try:
            await self.stream.aclose()
        finally:
            self.capture.save()


class _SyncRequestStream(httpx.SyncByteStream):
    def __init__(self, stream, capture):
        self.stream, self.capture = stream, capture

    def __iter__(self):
        for chunk in self.stream:
            self.capture.sent += len(chunk)
            yield chunk
        self.capture.request_complete = True

    def close(self):
        self.stream.close()


class _SyncResponseStream(httpx.SyncByteStream):
    def __init__(self, stream, capture):
        self.stream, self.capture = stream, capture

    def __iter__(self):
        try:
            for chunk in self.stream:
                self.capture.received += len(chunk)
                yield chunk
            self.capture.response_complete = True
        finally:
            self.capture.save()

    def close(self):
        try:
            self.stream.close()
        finally:
            self.capture.save()


def async_hooks(category: str, db=None):
    async def request_hook(request):
        capture = _Capture(category, db)
        request.extensions["ravinqa_traffic"] = capture
        request.stream = _AsyncRequestStream(request.stream, capture)

    async def response_hook(response):
        capture = response.request.extensions.get("ravinqa_traffic")
        if capture is not None:
            response.stream = _AsyncResponseStream(response.stream, capture)

    return {"request": [request_hook], "response": [response_hook]}


def sync_hooks(category: str, db=None):
    def request_hook(request):
        capture = _Capture(category, db)
        request.extensions["ravinqa_traffic"] = capture
        request.stream = _SyncRequestStream(request.stream, capture)

    def response_hook(response):
        capture = response.request.extensions.get("ravinqa_traffic")
        if capture is not None:
            response.stream = _SyncResponseStream(response.stream, capture)

    return {"request": [request_hook], "response": [response_hook]}
