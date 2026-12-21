"""Resource meters and gates use isolated databases and controlled test loads.

No provider, separately running model, production process or actual user data is
subjected to a hard cap in these tests. OS backends have separate smoke checks.
"""
from __future__ import annotations

import asyncio
import subprocess
import sys
import time

import pytest

from ai_company.core.resource_limits import MIB, ResourceController, ResourcePolicy


class FakeHard:
    def __init__(self):
        self.calls = []

    def apply(self, cpu, memory, cores, enabled):
        self.calls.append((cpu, memory, cores, enabled))
        return {"backend": "test", "cpu": {"active": enabled and cpu is not None, "effective_percent": cpu if enabled else None},
                "memory": {"active": enabled and memory is not None, "effective_bytes": memory if enabled else None},
                "message": ""}


def sample(**values):
    return {"sampled_at": time.time(), "cpu_percent": 10.0, "logical_cpus": 2,
            "rss_bytes": 256 * MIB, "rss_percent_of_host_ram": 6.25, "host_ram_bytes": 4096 * MIB,
            "processes": 1, "incomplete": False, "disk_free_bytes": 4096 * MIB,
            "disk_total_bytes": 10_000 * MIB, "recorded_http_24h_bytes": 0, **values}


def test_project_and_runtime_default_turn_limits_are_consistent(monkeypatch):
    from ai_company.core.collaboration import BudgetState
    from ai_company.core.config import Settings
    from ai_company.models import Project
    # Explicit project budgets still take precedence; default constructors
    # agree when no environment override is present.
    monkeypatch.delenv("COMPANY_MAX_TURNS", raising=False)
    assert Project(name="default", goal="default").budget["max_turns"] == BudgetState().max_turns == Settings().max_turns == 80


def test_limits_api_auth_validation_persistence_and_project_defaults(client, company, monkeypatch):
    service, settings = company["service"], company["settings"]
    backend = FakeHard()
    service.resources.hard_backend = backend
    settings.require_founder_token, settings.founder_token = True, "resource-owner-test"
    headers = {"X-Founder-Token": settings.founder_token}
    assert client.get("/api/resources").status_code == 403
    assert client.put("/api/resources/limits", json={}).status_code == 403
    assert client.put("/api/resources/limits", headers=headers, json={"cpu_percent": 101}).status_code == 422
    assert client.put("/api/resources/limits", headers=headers, json={"memory_mib": 512, "memory_percent": 20}).status_code == 422
    assert client.put("/api/resources/limits", headers=headers, json={"memory_mib": 1}).status_code == 422
    assert client.put("/api/resources/limits", headers=headers, json={"unexpected": "value"}).status_code == 422
    old_project = service.create_project(goal="Before resource settings")
    policy = {"cpu_percent": 65, "memory_mib": 1024, "hard_enabled": True,
              "project_max_turns": 11, "project_max_tokens": 50_000, "project_max_seconds": 40,
              "project_max_rounds": 2, "network_24h_mib": 30, "disk_min_free_mib": 10,
              "direct_max_tokens": 75_000}
    result = client.put("/api/resources/limits", headers=headers, json=policy)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["scope"] == "server_process_and_descendants" and data["hard"]["cpu"]["active"]
    assert backend.calls[-1][0:2] == (65, 1024 * MIB)
    assert data["project_budget_defaults"] == {"max_rounds": 2, "max_turns": 11, "max_tokens": 50_000, "max_seconds": 40}
    new_project = service.create_project(goal="After resource settings")
    assert new_project.budget == data["project_budget_defaults"]
    assert old_project.budget["max_turns"] == settings.max_turns
    # Founder defaults cannot silently raise the configured server ceilings.
    policy.update(project_max_turns=settings.max_turns + 20, project_max_tokens=settings.max_tokens_budget + 20)
    assert client.put("/api/resources/limits", headers=headers, json=policy).status_code == 200
    assert service.create_project(goal="Ceilings").budget["max_turns"] == settings.max_turns
    restored = ResourceController(service.db, settings, hard_backend=FakeHard())
    restored.apply_saved()
    assert restored.policy.cpu_percent == 65 and restored.hard["memory"]["active"]
    assert restored.policy.direct_max_tokens == 75_000
    assert restored.direct_budgets()["readiness"] == min(75_000, settings.max_tokens_budget)
    assert restored.hard_backend.calls[0][1] == 1024 * MIB


def test_thresholds_unknowns_disk_network_and_memory_percent_fail_closed(company, monkeypatch):
    resources = company["service"].resources
    resources.hard_backend = FakeHard()
    fake = sample(cpu_percent=70, rss_bytes=2048 * MIB, disk_free_bytes=5 * MIB,
                  recorded_http_24h_bytes=11 * MIB)
    monkeypatch.setattr(resources, "_sample", lambda force=False: dict(fake))
    monkeypatch.setattr("ai_company.core.resource_limits.psutil.virtual_memory",
                        lambda: type("Memory", (), {"total": 4096 * MIB})())
    policy = ResourcePolicy(cpu_percent=50, memory_percent=25, disk_min_free_mib=10, network_24h_mib=10)
    result = resources.update(policy)
    assert resources.hard_backend.calls[-1][1] == 1024 * MIB
    assert set(result["blocked_reasons"]) == {"cpu_limit", "memory_limit", "disk_reserve", "network_limit"}
    fake.update(cpu_percent=None, rss_bytes=None, disk_free_bytes=None, recorded_http_24h_bytes=None, incomplete=True)
    result = resources.snapshot()
    assert set(result["blocked_reasons"]) == {"cpu_measurement_unknown", "memory_measurement_unknown",
                                               "disk_measurement_unknown", "network_measurement_unknown"}
    resources.update(ResourcePolicy(hard_enabled=False))
    assert not resources.snapshot()["blocked"]


@pytest.mark.asyncio
async def test_resource_capacity_wait_has_a_hard_deadline(company, monkeypatch):
    from ai_company.core.resource_limits import ResourceCapacityTimeout, ResourcePolicy

    resources = company["service"].resources
    resources.policy = ResourcePolicy(memory_mib=128, hard_enabled=False)
    monkeypatch.setattr(resources, "snapshot", lambda: {"blocked": True})
    with pytest.raises(ResourceCapacityTimeout, match="next operation did not start"):
        await resources.wait_for_capacity(timeout=0.02)


@pytest.mark.asyncio
async def test_gate_waits_then_resumes_and_cancelled_wait_is_not_a_model_call(company, monkeypatch):
    from ai_company.core.llm import LLMResponse, call_llm
    service = company["service"]
    resources = service.resources
    resources.hard_backend = FakeHard()
    fake = sample(rss_bytes=256 * MIB)
    monkeypatch.setattr(resources, "_sample", lambda force=False: dict(fake))
    resources.update(ResourcePolicy(memory_mib=128, hard_enabled=False))

    class Model:
        db, provider, model = service.db, "test", "test"
        calls = 0
        async def chat(self, *_args, **_kwargs):
            self.calls += 1
            return LLMResponse(text="ok", provider="test", model="test", tokens_in=2, tokens_out=1)

    llm = Model()
    pending = asyncio.create_task(call_llm(llm, [{"role": "user", "content": "hello"}], retries=0))
    await asyncio.sleep(0.15)
    assert not pending.done() and llm.calls == 0 and service.db.usage_totals()["calls"] == 0
    resources.update(ResourcePolicy(memory_mib=512, hard_enabled=False))
    result = await asyncio.wait_for(pending, 3)
    assert result.text == "ok" and llm.calls == 1 and service.db.usage_totals()["calls"] == 1
    resources.update(ResourcePolicy(memory_mib=128, hard_enabled=False))
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(call_llm(llm, [{"role": "user", "content": "hello"}], retries=0), 0.15)
    assert llm.calls == 1 and service.db.usage_totals()["calls"] == 1


@pytest.mark.asyncio
async def test_capacity_wait_timeout_is_bounded_and_records_no_provider_usage(company, monkeypatch):
    from ai_company.core.llm import ModelCallTimeout, call_llm

    service = company["service"]
    project = service.create_project(goal="A capacity wait must be bounded")
    entered = asyncio.Event()

    async def blocked_capacity():
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(service.resources, "wait_for_capacity", blocked_capacity)

    class Model:
        db, provider, model, timeout = service.db, "test", "capacity", 0.02
        calls = 0
        async def chat(self, *_args, **_kwargs):
            self.calls += 1
            raise AssertionError("a provider request must not be sent while capacity is blocked")

    llm = Model()
    with pytest.raises(ModelCallTimeout, match="no provider request was sent") as raised:
        await call_llm(llm, [{"role": "user", "content": "wait for capacity"}],
                       project_id=project.project_id, retries=0)
    assert entered.is_set() and raised.value.phase == "resource_capacity"
    assert llm.calls == 0
    assert service.db.list_usage(project.project_id) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["cancel", "pause", "mission"])
async def test_work_rechecks_authorization_after_capacity_wait(company, monkeypatch, change):
    from ai_company.core.collaboration import GuardrailError
    from ai_company.models import Room
    service, engine = company["service"], company["engine"]
    project = service.create_project(goal="A resource-gated project", team=["researcher"])
    await engine.readiness.ensure("researcher", budget=service.budget_for(project), project_id=project.project_id)
    previous_calls = service.db.usage_totals()["calls"]
    room = Room(name="Gated", project_id=project.project_id, members=["researcher"])
    service.db.save_room(room)
    entered, release = asyncio.Event(), asyncio.Event()
    gates = 0
    async def wait():
        nonlocal gates
        gates += 1
        if gates == 2:  # after the prompt is built, just before provider I/O
            entered.set()
            await release.wait()
    monkeypatch.setattr(service.resources, "wait_for_capacity", wait)
    task = asyncio.create_task(engine.run_turn(company["directory"].get("researcher"), project, room,
        instructions="Work on the project", round_no=1, budget=service.budget_for(project)))
    await asyncio.wait_for(entered.wait(), 3)
    if change == "cancel":
        service.cancel_project(project.project_id)
    elif change == "pause":
        company["directory"].set_status("researcher", "paused")
    else:
        company["directory"].update("researcher", {"mission": "A changed role after the capacity wait"})
    release.set()
    expected = asyncio.CancelledError if change == "cancel" else GuardrailError
    with pytest.raises(expected):
        await task
    assert service.db.usage_totals()["calls"] == previous_calls
    assert not service.db.list_project_agent_messages(project.project_id, "researcher")


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["pause", "mission"])
async def test_inflight_work_is_not_saved_after_agent_becomes_stale(company, monkeypatch, change):
    from ai_company.core.collaboration import GuardrailError
    from ai_company.core.llm import MockLLM
    from ai_company.models import Room
    service, engine = company["service"], company["engine"]
    project = service.create_project(goal="An in-flight project", team=["researcher"])
    await engine.readiness.ensure("researcher", budget=service.budget_for(project), project_id=project.project_id)
    before = service.db.usage_totals()["calls"]
    room = Room(name="Gated", project_id=project.project_id, members=["researcher"])
    service.db.save_room(room)
    entered, release = asyncio.Event(), asyncio.Event()
    original = MockLLM.chat
    async def delayed(model, messages, **kwargs):
        entered.set()
        await release.wait()
        return await original(model, messages, **kwargs)
    monkeypatch.setattr(MockLLM, "chat", delayed)
    task = asyncio.create_task(engine.run_turn(company["directory"].get("researcher"), project, room,
        instructions="Work on the project", round_no=1, budget=service.budget_for(project)))
    await asyncio.wait_for(entered.wait(), 3)
    if change == "pause":
        company["directory"].set_status("researcher", "paused")
    else:
        company["directory"].update("researcher", {"mission": "A changed role during the model call"})
    release.set()
    with pytest.raises(GuardrailError):
        await task
    assert service.db.usage_totals()["calls"] == before + 1  # sent calls are still accounted
    assert not service.db.list_project_agent_messages(project.project_id, "researcher")


@pytest.mark.asyncio
async def test_readiness_rechecks_changed_role_after_capacity_wait(company, monkeypatch):
    from ai_company.org.readiness import ReadinessError
    service = company["service"]
    entered, release = asyncio.Event(), asyncio.Event()
    gates = 0
    async def wait():
        nonlocal gates
        gates += 1
        if gates == 2:
            entered.set()
            await release.wait()
    monkeypatch.setattr(service.resources, "wait_for_capacity", wait)
    task = asyncio.create_task(service.engine.readiness.ensure("researcher", budget=service.budget_for(
        service.create_project(goal="A cold assessment"))))
    await asyncio.wait_for(entered.wait(), 3)
    company["directory"].update("researcher", {"mission": "A changed role while awaiting capacity"})
    release.set()
    with pytest.raises(ReadinessError, match="changed"):
        await task
    assert service.db.usage_totals()["calls"] == 0
    assert service.engine.readiness.history("researcher")[0]["status"] == "error"


def test_rolling_http_cap_counts_only_last_24_hours(company):
    service = company["service"]
    now = int(time.time())
    for ident, ts, size in (("recent", now, MIB), ("older", now - 86410, 3 * MIB)):
        service.db.execute("INSERT INTO network_transfers VALUES (?,?,?,?,?,?,?,?,?)",
                           (ident, "model", None, None, "test", size, 0, 1, ts))
    service.resources.update(ResourcePolicy(network_24h_mib=1, hard_enabled=False))
    status = service.resources.snapshot(force=True)
    assert status["sample"]["recorded_http_24h_bytes"] == MIB
    assert status["blocked_reasons"] == ["network_limit"]
    service.db.execute("DELETE FROM network_transfers WHERE transfer_id='recent'")
    assert not service.resources.snapshot(force=True)["blocked"]


def test_live_sampler_includes_child_process_and_real_cpu(company):
    resources = company["service"].resources
    child = subprocess.Popen([sys.executable, "-c", "import time\na=bytearray(8*1024*1024)\nt=time.monotonic()+3\nwhile time.monotonic()<t: pass\n"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        resources.snapshot(force=True)
        time.sleep(0.8)
        data = resources.snapshot(force=True)["sample"]
        assert data["processes"] >= 2 and data["rss_bytes"] > 8 * MIB
        assert data["cpu_percent"] is not None and data["cpu_percent"] > 0
        assert data["host_ram_bytes"] > 0 and data["disk_free_bytes"] > 0
    finally:
        child.terminate()
        child.wait(timeout=5)
