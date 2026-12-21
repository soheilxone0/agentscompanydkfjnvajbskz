"""Local doubles for budget-safe chat, authorized retries and observed activity."""
from __future__ import annotations

import asyncio
import json
import re

import pytest

from test_founder_document_processing import wait_project


def medium_text():
    return "\n\n".join(f"بخش {i}: هدف و نیازمندی مشخص {i}. " + ("متن فارسی و محدودیت‌ها. " * 24)
                       for i in range(60))


def send_document(client, text=None, *, auto_retry=False):
    return client.post("/api/ceo/document", data={"execution_mode": "local", "auto_retry": str(auto_retry).lower()},
                       files={"file": ("founder.txt", (text or medium_text()).encode(), "text/plain")})


def test_large_configured_context_reads_the_full_document_in_adaptive_batches(client, company, monkeypatch):
    import ai_company.core.document_study as study_module

    assert client.put("/api/model/shared", json={
        "provider": "mock", "model": "wide-context", "context_window": 1_000_000,
        "max_tokens": 4096,
    }).status_code == 200
    calls = []
    original = study_module.call_llm

    async def capture(llm, messages, **kwargs):
        calls.append(messages[-1]["content"])
        return await original(llm, messages, **kwargs)

    monkeypatch.setattr(study_module, "call_llm", capture)
    text = (medium_text() + "\\n\\n") * 3
    assert len(text) > 80_000
    response = send_document(client, text)
    assert response.status_code == 200, response.text
    report = wait_project(client, company["service"], response.json()["project"]["project_id"])
    study = report["founder_document_study"]
    assert study["status"] == "completed"
    assert study["cursor"] == study["total_chunks"]
    assert 1 <= len(calls) <= 2
    assert report["project"]["metadata"]["ceo_document_processing"]["phase"] == "planned", report["project"].get("stop_reason")


def test_persian_consult_fits_budget_without_dropping_current_question(client, company, monkeypatch):
    import ai_company.core.collaboration as collab
    from ai_company.models import Message, Room
    from ai_company.core.llm import LLMResponse

    assert client.post("/api/agents/researcher/readiness/retry").status_code == 200
    room = Room(name="Consultation · researcher", kind="dm", members=["researcher"])
    company["service"].db.save_room(room)
    for i in range(8):
        company["service"].db.save_message(Message(room_id=room.room_id, sender_id="founder", sender_kind="human",
                                                  text=f"تاریخچه {i}: " + "🧪" * 870))
    seen = []
    async def answer(_llm, messages, **kw):
        seen.append((messages, kw))
        return LLMResponse(text=json.dumps({"content": "پاسخ آزمایشی", "intent": "answer"}, ensure_ascii=False),
                           provider="mock", model="test", tokens_in=100, tokens_out=20)
    monkeypatch.setattr(collab, "call_llm", answer)
    question = "پرسش فعلی را کامل نگه دار: " + "✅" * 90 + " انتهای پرسش"
    result = client.post("/api/consult", json={"agent_id": "researcher", "question": question})
    assert result.status_code == 200, result.text
    assert len(seen) == 1 and question in seen[0][0][-1]["content"]
    assert "conversation" in result.json()["message"]["metadata"]["context_omitted"]
    assert "Earlier conversation omitted" in seen[0][0][-1]["content"]
    input_upper = sum(len(m["content"].encode("utf-8")) for m in seen[0][0]) + 256
    assert input_upper + seen[0][1]["max_tokens"] <= 20_000


def test_oversized_current_question_is_not_silently_clipped_or_reported_as_upstream_failure(client, company, monkeypatch):
    import ai_company.core.collaboration as collab
    assert client.post("/api/agents/researcher/readiness/retry").status_code == 200
    async def no_call(*args, **kwargs):
        pytest.fail("A question exceeding the budget must not be sent or clipped")
    monkeypatch.setattr(collab, "call_llm", no_call)
    result = client.post("/api/consult", json={"agent_id": "researcher", "question": "پرسش" * 8000})
    assert result.status_code == 409
    assert "budget insufficient" in result.text.lower()


def test_timeout_retry_shrinks_only_uncommitted_batch_and_keeps_all_coverage(client, company, monkeypatch):
    import ai_company.core.document_study as module
    import ai_company.core.document_retry as retry
    from ai_company.core.llm import LLMResponse

    monkeypatch.setattr(retry, "RETRY_BACKOFF_SECONDS", 0)
    original = module.call_llm
    attempts, successful = [], []
    async def model(llm, messages, **kwargs):
        ids = re.findall(r"\[chunk=([^ ]+)", messages[-1]["content"])
        attempts.append(ids)
        if len(attempts) == 1:
            return LLMResponse(text="", provider="mock", model="test", error="ReadTimeout: private", estimated=True)
        successful.extend(ids)
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(module, "call_llm", model)
    response = send_document(client, auto_retry=True)
    assert response.status_code == 200, response.text
    pid, doc = response.json()["project"]["project_id"], response.json()["document"]["doc_id"]
    report = wait_project(client, company["service"], pid)
    study = report["founder_document_study"]
    assert study["status"] == "completed", report["project"]["stop_reason"]
    assert study["automatic_retries"] == 1 and len(attempts[1]) < len(attempts[0])
    assert attempts[1] == attempts[0][:len(attempts[1])]
    assert all(len(ids) <= len(attempts[1]) for ids in attempts[1:])
    indexed = [r["chunk_id"] for r in company["service"].db.query(
        "SELECT chunk_id FROM knowledge_chunks WHERE doc_id=? ORDER BY rowid", (doc,))]
    assert successful == indexed
    assert report["project"]["usage"]["uncertain_reserved_tokens"] > 0
    assert not report["project"]["metadata"]["ceo_document_processing"].get("auto_retry_once")


@pytest.mark.parametrize("auto,error,expected", [(False, "ReadTimeout", 1), (True, "HTTP 402", 1),
                                                  (True, "ReadTimeout", 3)])
def test_retries_are_opt_in_bounded_and_never_retry_payment(client, company, monkeypatch, auto, error, expected):
    import ai_company.core.document_study as module
    import ai_company.core.document_retry as retry
    from ai_company.core.llm import LLMResponse
    monkeypatch.setattr(retry, "RETRY_BACKOFF_SECONDS", 0)
    calls = []
    async def fail(_llm, messages, **kwargs):
        calls.append(messages[-1]["content"])
        return LLMResponse(text="", provider="mock", model="test", error=error)
    monkeypatch.setattr(module, "call_llm", fail)
    response = send_document(client, auto_retry=auto)
    assert response.status_code == 200
    report = wait_project(client, company["service"], response.json()["project"]["project_id"])
    assert len(calls) == expected and report["founder_document_study"]["cursor"] == 0
    assert report["project"]["status"] == "failed"
    assert not any(u["kind"] == "plan" for u in report["usage"]["records"])
    assert report["document_resume"]["available"]


@pytest.mark.asyncio
async def test_cancel_during_backoff_never_starts_another_attempt(client, company, monkeypatch):
    import ai_company.core.document_study as module
    import ai_company.core.document_retry as retry
    from ai_company.core.llm import LLMResponse
    from ai_company.runtime.company_service import RunHandle

    service = company["service"]
    monkeypatch.setattr(service, "start_project", lambda pid: RunHandle(project_id=pid, status="running"))
    monkeypatch.setattr(retry, "RETRY_BACKOFF_SECONDS", 10)
    calls, entered = [], asyncio.Event()
    async def fail(_llm, messages, **kwargs):
        calls.append(1)
        entered.set()
        return LLMResponse(text="", provider="mock", model="test", error="ReadTimeout")
    monkeypatch.setattr(module, "call_llm", fail)
    response = send_document(client, auto_retry=True)
    pid = response.json()["project"]["project_id"]
    task = asyncio.create_task(service.run_project_blocking(pid))
    await asyncio.wait_for(entered.wait(), 10)
    # The failed response is persisted and backoff yields the loop.
    for _ in range(100):
        snapshot = service.activity_snapshot(pid)
        if snapshot["projects"][0]["study"] and snapshot["projects"][0]["study"].get("retry_state") == "waiting":
            break
        await asyncio.sleep(0.01)
    else:
        pytest.fail("Retry backoff was not visible")
    service.cancel_project(pid)
    await asyncio.gather(task, return_exceptions=True)
    assert calls == [1]
    report = service.project_report(pid)
    assert report["project"]["status"] == "cancelled"
    assert report["founder_document_study"]["cursor"] == 0
    assert report["founder_document_study"]["retry_state"] == ""


@pytest.mark.asyncio
async def test_configured_window_adapts_study_and_synthesis_without_dropping_notes(client, company, monkeypatch):
    import ai_company.core.document_study as study_module
    import ai_company.core.document_analysis as analysis
    from ai_company.core.collaboration import BudgetState
    from ai_company.core.llm import LLMResponse

    assert client.put("/api/model/shared", json={"provider": "mock", "model": "window-test",
                                               "context_window": 12_000, "max_tokens": 1000}).status_code == 200
    service = company["service"]
    project = service.create_project(goal="بررسی سند", name="آزمایش")
    doc = service.knowledge.add_document(title="سند", text=medium_text(), scope=f"project:{project.project_id}")
    manager = service.document_study
    study = manager.create(doc.doc_id, "ceo", project.project_id)
    budget = BudgetState(max_rounds=1, max_turns=80, max_seconds=120, max_tokens=240_000)
    ready = await service.engine.ensure_ready("ceo", project, budget)
    sent, reductions = [], []
    async def fake_study(_llm, messages, **kwargs):
        sent.append((messages, kwargs["max_tokens"]))
        ids = re.findall(r"\[chunk=([^ ]+)", messages[-1]["content"])
        return LLMResponse(text="NOTES " + " ".join(ids) + " جزئیات مهم" * 600, provider="mock", model="test",
                           tokens_in=10, tokens_out=10)
    async def fake_reduce(_llm, messages, **kwargs):
        reductions.append((messages, kwargs["max_tokens"]))
        return LLMResponse(text="جمع‌بندی کوتاه و آزمایشی", provider="mock", model="test", tokens_in=10, tokens_out=10)
    monkeypatch.setattr(study_module, "call_llm", fake_study)
    monkeypatch.setattr(analysis, "call_llm", fake_reduce)
    result = await manager.run_for_project(study["study_id"], budget, ready)
    assert result["cursor"] == result["total_chunks"] and len(sent) > 1
    indexed = [r["chunk_id"] for r in service.db.query("SELECT chunk_id FROM knowledge_chunks WHERE doc_id=? ORDER BY rowid", (doc.doc_id,))]
    assert [i for messages, _ in sent for i in re.findall(r"\[chunk=([^ ]+)", messages[-1]["content"])] == indexed
    levels = []
    digest = await analysis.planning_digest(manager, study["study_id"], budget, ready,
        checkpoint=lambda: None, guard=lambda: None, progress=lambda *args: levels.append(args))
    assert digest["chunks"] == len(indexed) and reductions and levels
    for messages, output in sent + reductions:
        upper = sum(len(m["content"].encode("utf-8")) for m in messages) + 256
        assert upper + output <= 12_000
    for chunk_id in indexed:
        assert any(chunk_id in messages[-1]["content"] for messages, _ in reductions)


@pytest.mark.asyncio
async def test_activity_tracks_only_inflight_calls_and_clears_on_cancel(company):
    from ai_company.core.llm import build_llm, call_llm
    service = company["service"]
    project = service.create_project(goal="یک پروژه واقعی برای مشاهده")
    llm = build_llm(company["settings"], db=service.db)
    entered, release = asyncio.Event(), asyncio.Event()
    async def slow(*args, **kwargs):
        entered.set()
        await release.wait()
    llm.chat = slow
    task = asyncio.create_task(call_llm(llm, [{"role": "user", "content": "hello"}], agent_id="ceo",
                                        project_id=project.project_id, kind="document_study", retries=0))
    await asyncio.wait_for(entered.wait(), 5)
    snapshot = service.activity_snapshot(project.project_id)
    assert [(a["agent_id"], a["kind"]) for a in snapshot["active"]] == [("ceo", "document_study")]
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert service.activity_snapshot(project.project_id)["active"] == []


def test_restart_clears_unused_one_run_consent(client, company, monkeypatch):
    from ai_company.runtime.company_service import RunHandle
    service = company["service"]
    monkeypatch.setattr(service, "start_project", lambda pid: RunHandle(project_id=pid, status="running"))
    response = send_document(client, auto_retry=True)
    pid = response.json()["project"]["project_id"]
    assert service.get_project(pid).metadata["ceo_document_processing"]["auto_retry_once"] is True
    service.clear_interrupted_document_permissions()
    assert not service.get_project(pid).metadata["ceo_document_processing"].get("auto_retry_once")
    assert client.get("/api/activity", params={"project_id": pid}).status_code == 200
    assert client.get("/api/activity", params={"project_id": "missing"}).status_code == 404


def test_older_partial_project_resumes_saved_cursor_then_retries_automatically(client, company, monkeypatch):
    import ai_company.core.document_study as module
    import ai_company.core.document_retry as retry
    from ai_company.core.llm import LLMResponse
    from test_founder_document_processing import large_founder_text

    monkeypatch.setattr(retry, "RETRY_BACKOFF_SECONDS", 0)
    original = module.call_llm
    calls, successes = [], []
    async def model(llm, messages, **kwargs):
        ids = re.findall(r"\[chunk=([^ ]+)", messages[-1]["content"])
        calls.append(ids)
        if len(calls) in {3, 4}:
            return LLMResponse(text="", provider="mock", model="test", error="ReadTimeout", estimated=True)
        successes.extend(ids)
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(module, "call_llm", model)
    response = send_document(client, large_founder_text())
    pid, doc = response.json()["project"]["project_id"], response.json()["document"]["doc_id"]
    stopped = wait_project(client, company["service"], pid)
    saved = stopped["founder_document_study"]
    assert 0 < saved["cursor"] < saved["total_chunks"] and len(calls) == 3
    assert stopped["document_resume"]["available"]
    initial_successes = list(successes)
    resumed = client.post(f"/api/projects/{pid}/resume-document", json={"auto_retry": True})
    assert resumed.status_code == 200, resumed.text
    finished = wait_project(client, company["service"], pid)
    assert finished["founder_document_study"]["status"] == "completed", finished["project"]["stop_reason"]
    assert len(calls[4]) < len(calls[3])
    assert not set(initial_successes).intersection(i for ids in calls[3:] for i in ids)
    indexed = [r["chunk_id"] for r in company["service"].db.query(
        "SELECT chunk_id FROM knowledge_chunks WHERE doc_id=? ORDER BY rowid", (doc,))]
    assert successes == indexed


def test_authorized_synthesis_retry_reuses_completed_groups(client, company, monkeypatch):
    import ai_company.core.document_study as study_module
    import ai_company.core.document_analysis as analysis
    import ai_company.core.document_retry as retry
    from ai_company.core.llm import LLMResponse
    from test_founder_document_processing import large_founder_text

    monkeypatch.setattr(retry, "RETRY_BACKOFF_SECONDS", 0)
    reductions = []
    async def study(_llm, messages, **kwargs):
        ids = re.findall(r"\[chunk=([^ ]+)", messages[-1]["content"])
        return LLMResponse(text=" ".join(ids) + " evidence" * 180, provider="mock", model="test", tokens_in=10, tokens_out=10)
    async def reduce(_llm, messages, **kwargs):
        source = messages[-1]["content"]
        reductions.append(source)
        if len(reductions) == 2:
            return LLMResponse(text="", provider="mock", model="test", error="ReadTimeout", estimated=True)
        return LLMResponse(text="Compact simulated digest", provider="mock", model="test", tokens_in=10, tokens_out=10)
    monkeypatch.setattr(study_module, "call_llm", study)
    monkeypatch.setattr(analysis, "call_llm", reduce)
    response = send_document(client, large_founder_text(), auto_retry=True)
    pid = response.json()["project"]["project_id"]
    report = wait_project(client, company["service"], pid)
    assert report["project"]["metadata"]["ceo_document_processing"]["phase"] == "planned", report["project"]["stop_reason"]
    assert reductions[1] == reductions[2] and reductions.count(reductions[0]) == 1
    assert report["project"]["usage"]["uncertain_reserved_tokens"] > 0


def test_actual_async_timeout_is_reserved_and_retried(client, company, monkeypatch):
    import ai_company.core.document_study as module
    import ai_company.core.document_retry as retry
    monkeypatch.setattr(retry, "RETRY_BACKOFF_SECONDS", 0)
    original = module.call_llm
    calls = []
    async def slow(llm, messages, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            await asyncio.sleep(0.1)
        return await original(llm, messages, **kwargs)
    assert client.post("/api/agents/ceo/readiness/retry").status_code == 200
    monkeypatch.setattr(module, "call_llm", slow)
    company["settings"].llm_timeout = 0.03
    response = send_document(client, "متن مورد نیاز برای آزمایش خودکار و ادامه مطالعه. " * 20, auto_retry=True)
    report = wait_project(client, company["service"], response.json()["project"]["project_id"])
    assert report["founder_document_study"]["status"] == "completed"
    assert len(calls) == 1 + report["founder_document_study"]["batches"]
    assert report["founder_document_study"]["automatic_retries"] == 1
    assert report["project"]["usage"]["uncertain_reserved_tokens"] > 0


def test_context_window_inheritance_and_destination_changes(client, company):
    from ai_company.core.llm import resolve_model_config
    from ai_company.models import ModelConfig
    settings = company["settings"]
    company_cfg = {"shared_model_for_all": False, "default_model": {
        "provider": "openai-compatible", "model": "shared-model", "base_url": "https://one.example/v1",
        "context_window": 12000}}
    effective = lambda agent: resolve_model_config(settings, agent, company_cfg)
    assert effective(ModelConfig()).context_window == 12000
    assert effective(ModelConfig(provider="openai-compatible", model="shared-model")).context_window == 12000
    assert effective(ModelConfig(provider="openai-compatible", model="different-model")).context_window is None
    assert effective(ModelConfig(provider="openai-compatible", model="shared-model", base_url="https://two.example/v1")).context_window is None
    assert effective(ModelConfig(provider="openai-compatible", model="different-model", context_window=3000)).context_window == 3000
    assert resolve_model_config(settings, ModelConfig(model="different-model", context_window=3000),
        {**company_cfg, "shared_model_for_all": True}).context_window == 12000

    saved = client.put("/api/model/shared", json={"provider": "mock", "model": "a", "context_window": 10000,
                                                   "apply_to_all": False})
    assert saved.status_code == 200 and saved.json()["model"]["context_window"] == 10000
    same = client.put("/api/model/shared", json={"provider": "mock", "model": "a", "apply_to_all": False})
    assert same.json()["model"]["context_window"] == 10000
    changed = client.put("/api/model/shared", json={"provider": "mock", "model": "b", "apply_to_all": False})
    assert changed.json()["model"]["context_window"] is None
    own = client.patch("/api/agents/researcher/settings", json={"provider": "mock", "model": "a", "context_window": 8000})
    assert own.status_code == 200 and own.json()["agent"]["model"]["context_window"] == 8000
    own = client.patch("/api/agents/researcher/settings", json={"temperature": 0.3})
    assert own.json()["agent"]["model"]["context_window"] == 8000
    own = client.patch("/api/agents/researcher/settings", json={"base_url": "https://other.example/v1"})
    assert own.json()["agent"]["model"]["context_window"] is None
    assert client.patch("/api/agents/researcher/settings", json={"context_window": 12}).status_code == 400
    assert client.put("/api/model/shared", json={"provider": "mock", "model": "b", "context_window": 12}).status_code == 422


def test_activity_includes_each_persisted_project_status(client, company):
    from ai_company.models import ProjectStatus
    service = company["service"]
    expected = {}
    for status in ProjectStatus:
        project = service.create_project(goal=f"Activity status evidence for {status.value}.",
                                        name=f"Status {status.value}")
        project.status = status
        service.db.save_project(project)
        expected[project.project_id] = status.value
    response = client.get("/api/activity")
    assert response.status_code == 200
    visible = {project["project_id"]: project["status"] for project in response.json()["projects"]}
    assert all(visible.get(project_id) == status for project_id, status in expected.items())


def test_activity_requires_auth_and_keeps_recent_failed_intake_visible(client, company, monkeypatch):
    from ai_company.core.llm import LLMResponse
    import ai_company.core.document_study as module
    async def fail(*args, **kwargs):
        return LLMResponse(text="", provider="mock", model="test", error="HTTP 402")
    monkeypatch.setattr(module, "call_llm", fail)
    created = send_document(client)
    pid = created.json()["project"]["project_id"]
    wait_project(client, company["service"], pid)
    snap = client.get("/api/activity").json()
    stopped = next(p for p in snap["projects"] if p["project_id"] == pid)
    assert stopped["status"] == "failed" and stopped["running"] is False
    assert stopped["study"]["cursor"] == 0 and stopped["study"]["total_chunks"] > 0
    company["settings"].require_founder_token = True
    assert client.get("/api/activity").status_code == 403
    assert client.get("/api/activity", headers={"X-Founder-Token": "test-founder"}).status_code == 200


def test_consult_reclaims_history_space_if_knowledge_is_too_large(client, company, monkeypatch):
    import ai_company.core.collaboration as collab
    from ai_company.models import Message, Room
    from ai_company.core.llm import LLMResponse
    assert client.post("/api/agents/researcher/readiness/retry").status_code == 200
    room = Room(name="Consultation · researcher", kind="dm", members=["researcher"])
    company["service"].db.save_room(room)
    company["service"].db.save_message(Message(room_id=room.room_id, sender_id="founder", sender_kind="human",
                                               text="RECENT_HISTORY_SENTINEL و توضیح مرتبط"))
    monkeypatch.setattr(company["service"].knowledge, "answer_context", lambda *args, **kwargs:
        {"text": "📚" * 6000, "citations": [{"doc_id": "must-not-be-cited"}]})
    seen = []
    async def answer(_llm, messages, **kwargs):
        seen.append(messages[-1]["content"])
        return LLMResponse(text='{"content":"پاسخ","intent":"answer"}', provider="mock", model="test")
    monkeypatch.setattr(collab, "call_llm", answer)
    response = client.post("/api/consult", json={"agent_id": "researcher", "question": "پرسش جدید کامل"})
    assert response.status_code == 200, response.text
    assert "RECENT_HISTORY_SENTINEL" in seen[0] and "پرسش جدید کامل" in seen[0]
    assert "📚" not in seen[0]
    assert set(response.json()["message"]["metadata"]["context_omitted"]) == {"knowledge"}
    assert not response.json()["message"]["metadata"]["citations"]


def test_abrupt_process_restart_requires_consent_and_preserves_coverage(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    marker = tmp_path / "restart.json"
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("COMPANY_", "OPENAGENTS_", "RAVINQA_"))}
    env.update(COMPANY_DATA_DIR=str(tmp_path / "data"), COMPANY_AGENTS_DIR=str(tmp_path / "agents"),
               COMPANY_REQUIRE_FOUNDER_TOKEN="false", COMPANY_LLM_PROVIDER="mock", COMPANY_MAX_TURNS="120",
               COMPANY_MAX_SECONDS="120", OPENAGENTS_ENABLED="false", PYTHONPATH=str(root))
    worker = root / "tests" / "document_restart_worker.py"
    for mode in ("crash", "restart"):
        process = subprocess.run([sys.executable, str(worker), mode, str(marker)],
                                 cwd=root, env=env, capture_output=True, text=True, timeout=90)
        assert process.returncode == 0, process.stdout + process.stderr


@pytest.mark.asyncio
async def test_synthesis_adapts_to_remaining_budget_when_model_window_is_unknown(client, company, monkeypatch):
    import ai_company.core.document_study as study_module
    import ai_company.core.document_analysis as analysis
    from ai_company.core.collaboration import BudgetState
    from ai_company.core.llm import LLMResponse

    assert client.put("/api/model/shared", json={"provider": "mock", "model": "no-window", "max_tokens": 1000}).status_code == 200
    service = company["service"]
    project = service.create_project(goal="تجمیع کامل یادداشت‌های سند")
    doc = service.knowledge.add_document(title="سند نمونه", text=medium_text(), scope=f"project:{project.project_id}")
    manager = service.document_study
    study = manager.create(doc.doc_id, "ceo", project.project_id)
    budget = BudgetState(max_rounds=1, max_turns=100, max_seconds=120, max_tokens=240_000)
    ready = await service.engine.ensure_ready("ceo", project, budget)
    seen = []
    async def notes(_llm, messages, **kwargs):
        ids = re.findall(r"\[chunk=([^ ]+)", messages[-1]["content"])
        return LLMResponse(text=" ".join(ids) + " جزئیات دقیق" * 500,
                           provider="mock", model="test", tokens_in=10, tokens_out=10)
    async def reduce(_llm, messages, **kwargs):
        upper = sum(len(m["content"].encode("utf-8")) for m in messages) + 256
        assert upper + kwargs["max_tokens"] <= budget.max_tokens - budget.tokens
        seen.append(messages[-1]["content"])
        # A valid synthesis may exceed the old 6,000-character hard rejection
        # despite the token cap; it remains bounded and the next level condenses.
        text = "x" * 9000 if len(seen) == 1 else "short final digest"
        return LLMResponse(text=text, provider="mock", model="test", tokens_in=10, tokens_out=10)
    monkeypatch.setattr(study_module, "call_llm", notes)
    monkeypatch.setattr(analysis, "call_llm", reduce)
    await manager.run_for_project(study["study_id"], budget, ready)
    budget.max_tokens = 16_000
    digest = await analysis.planning_digest(manager, study["study_id"], budget, ready,
        checkpoint=lambda: None, guard=lambda: None, progress=lambda *args: None)
    indexed = [r["chunk_id"] for r in service.db.query("SELECT chunk_id FROM knowledge_chunks WHERE doc_id=? ORDER BY rowid", (doc.doc_id,))]
    assert digest["chunks"] == len(indexed) and seen
    for chunk_id in indexed:
        assert any(chunk_id in prompt for prompt in seen)
