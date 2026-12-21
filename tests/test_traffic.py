"""Measured HTTP body-byte accounting using a real disposable local server.

These tests do not claim to measure headers, browser/SDK traffic or an ISP bill.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from ai_company.core.traffic import async_hooks, sync_hooks, traffic_scope


class TrafficServer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # A real HTTP response with compressed wire body, deliberately distinguish
    # raw bytes from the much longer content returned after HTTPX decoding.
    plain = ("پاسخ نمونه " * 500).encode("utf-8")
    encoded = gzip.compress(plain)
    large = b"z" * 262_144
    requests = []
    lock = threading.Lock()

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        with self.lock:
            self.requests.append((self.path, body, self.headers.get("Authorization")))
        if self.path == "/v1/chat/completions":
            output = json.dumps({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                                 "usage": {"prompt_tokens": 12, "completion_tokens": 7}}).encode()
            encoding = None
        elif self.path == "/v1/embeddings":
            output = json.dumps({"data": [{"embedding": [0.01] * 512}]}).encode()
            encoding = None
        else:
            output, encoding = self.encoded, "gzip"
        self.send_response(200)
        self.send_header("Content-Length", str(len(output)))
        if encoding:
            self.send_header("Content-Encoding", encoding)
        self.end_headers()
        self.wfile.write(output)

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.large)))
        self.end_headers()
        try:
            self.wfile.write(self.large)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *_args):
        pass


@pytest.fixture
def http_server():
    TrafficServer.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), TrafficServer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)


@pytest.mark.asyncio
async def test_async_counts_exact_raw_bodies_and_never_persists_secrets(company, http_server):
    db = company["service"].db
    private_body = b"request-body-should-not-be-stored"
    async with httpx.AsyncClient(event_hooks=async_hooks("model", db), trust_env=False) as client:
        with traffic_scope(agent_id="researcher", project_id="project-a", kind="turn"):
            response = await client.post(http_server + "/private-url-path", content=private_body,
                                         headers={"Authorization": "Bearer private-api-credential"})
    assert response.content == TrafficServer.plain
    totals = db.network_totals("project-a")
    assert totals["transfers"] == 1 and totals["partial_transfers"] == 0
    assert totals["sent_bytes"] == len(private_body)
    assert totals["received_bytes"] == len(TrafficServer.encoded) < len(response.content)
    assert totals["by_agent"]["researcher"]["sent_bytes"] == len(private_body)
    row = dict(db.query("SELECT * FROM network_transfers")[0])
    serialized = json.dumps(row)
    assert all(secret not in serialized for secret in ("private-url-path", "private-api-credential", private_body.decode()))
    assert row["kind"] == "turn" and row["category"] == "model"


def test_sync_stream_partial_close_counts_once(company, http_server):
    db = company["service"].db
    with httpx.Client(event_hooks=sync_hooks("embeddings", db), trust_env=False) as client:
        with traffic_scope(agent_id="developer", project_id="project-b", kind="knowledge_retrieval"):
            with client.stream("GET", http_server + "/large") as response:
                assert len(next(response.iter_raw(chunk_size=1024))) == 1024
    result = db.network_totals("project-b")
    assert result["transfers"] == 1 and result["partial_transfers"] == 1
    assert result["sent_bytes"] == 0 and 0 < result["received_bytes"] < len(TrafficServer.large)
    assert result["by_category"]["embeddings"]["partial_transfers"] == 1


@pytest.mark.asyncio
async def test_async_cancelled_stream_records_partial_bytes_once(company, http_server):
    db = company["service"].db
    async with httpx.AsyncClient(event_hooks=async_hooks("integrations", db), trust_env=False) as client:
        with pytest.raises(asyncio.CancelledError):
            with traffic_scope(agent_id="researcher", project_id="partial-project", kind="integration"):
                async with client.stream("GET", http_server + "/large") as response:
                    assert len(await anext(response.aiter_raw(chunk_size=1024))) == 1024
                    raise asyncio.CancelledError()
    result = db.network_totals("partial-project")
    assert result["transfers"] == result["partial_transfers"] == 1
    assert 0 < result["received_bytes"] < len(TrafficServer.large)


@pytest.mark.asyncio
async def test_attribution_is_task_local_and_failures_without_headers_are_unknown(company, http_server):
    db = company["service"].db
    async with httpx.AsyncClient(event_hooks=async_hooks("model", db), trust_env=False) as client:
        async def work(agent, project, body):
            with traffic_scope(agent_id=agent, project_id=project, kind="turn"):
                return await client.post(http_server + "/body", content=body)
        await asyncio.gather(work("researcher", "p1", b"abc"), work("developer", "p2", b"1234567"))
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            unreachable_port = probe.getsockname()[1]
        with pytest.raises(httpx.ConnectError):
            with traffic_scope(agent_id="researcher", project_id="p1", kind="connection_test"):
                await client.post(f"http://127.0.0.1:{unreachable_port}/", content=b"unreported")
    p1, p2 = db.network_totals("p1"), db.network_totals("p2")
    assert p1["transfers"] == p2["transfers"] == 1
    assert p1["sent_bytes"] == 3 and p2["sent_bytes"] == 7
    assert set(p1["by_agent"]) == {"researcher"} and set(p2["by_agent"]) == {"developer"}
    assert db.network_totals()["transfers"] == 2  # no response headers means no captured row


@pytest.mark.asyncio
async def test_readiness_source_embedding_is_attributed_to_project(company, http_server):
    from ai_company.core.knowledge import OpenAIEmbedder
    service = company["service"]
    db = service.db
    project = service.create_project(goal="Source-backed readiness", team=["researcher"])
    private = service.knowledge.add_document(title="CEO project-only secret", scope=f"project:{project.project_id}",
                                              text="CEO company strategy leadership planning project evidence.")
    service.knowledge.embedder = OpenAIEmbedder("test-embedding", http_server + "/v1", "", db=db)
    result = await service.engine.readiness.ensure("ceo", project_id=project.project_id,
                                                   budget=service.budget_for(project))
    assert result["status"] == "passed" and result["sources"]
    assert private.doc_id not in {source["doc_id"] for source in result["sources"]}
    rows = [dict(row) for row in db.query("SELECT * FROM network_transfers WHERE project_id=?", (project.project_id,))]
    assert any(row["agent_id"] == "ceo" and row["kind"] == "readiness_retrieval"
               and row["category"] == "embeddings" and row["sent_bytes"] > 0
               and row["received_bytes"] > 0 for row in rows)


def test_document_intake_embedding_is_attributed_to_project_but_is_not_a_model_turn(client, company, http_server, monkeypatch):
    from ai_company.core.knowledge import OpenAIEmbedder
    from ai_company.runtime.company_service import RunHandle
    service = company["service"]
    service.knowledge.embedder = OpenAIEmbedder("test-embedding", http_server + "/v1", "", db=service.db)
    monkeypatch.setattr(service, "start_project", lambda pid: RunHandle(project_id=pid, status="scheduled"))
    response = client.post("/api/ceo/document", files={"file": ("brief.txt", b"Prepare a small research project.", "text/plain")})
    assert response.status_code == 200, response.text
    project_id = response.json()["project"]["project_id"]
    rows = service.db.query("SELECT * FROM network_transfers WHERE project_id=? AND kind='ceo_intake_index'", (project_id,))
    assert rows and rows[0]["category"] == "embeddings" and rows[0]["sent_bytes"] > 0 and rows[0]["received_bytes"] > 0
    assert service.db.usage_totals(project_id)["calls"] == 0  # embeddings are not chat turns or chat-token costs


@pytest.mark.asyncio
async def test_model_token_and_byte_meters_use_the_injected_database(company, tmp_path, http_server):
    from ai_company.core.config import Settings
    from ai_company.core.db import Database
    from ai_company.core.llm import build_llm, call_llm
    from ai_company.models import ModelConfig
    settings = Settings(data_dir=tmp_path / "separate", yaml_agents_dir=tmp_path / "separate-agents")
    other = Database(settings)
    try:
        cfg = ModelConfig(provider="openai-compatible", model="test", base_url=http_server + "/v1")
        llm = build_llm(settings, cfg, db=other)
        response = await call_llm(llm, [{"role": "user", "content": "a private prompt"}],
                                  agent_id="researcher", project_id="separate-project", kind="turn", retries=0)
        assert response.text == "ok" and (response.tokens_in, response.tokens_out) == (12, 7)
        assert other.usage_totals("separate-project")["calls"] == 1
        assert other.usage_totals("separate-project")["estimated_calls"] == 0
        assert other.network_totals("separate-project")["transfers"] == 1
        assert company["service"].db.usage_totals()["calls"] == 0
        assert company["service"].db.network_totals()["transfers"] == 0
        mock = build_llm(settings, ModelConfig(provider="mock", model="offline"), db=other)
        await call_llm(mock, [{"role": "user", "content": "[[TASK:facts]]"}], agent_id="developer", retries=0)
        assert other.usage_totals()["calls"] == 2 and other.usage_totals()["estimated_calls"] == 1
        assert company["service"].db.usage_totals()["calls"] == 0
    finally:
        other.close()
