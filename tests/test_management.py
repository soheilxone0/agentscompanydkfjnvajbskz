"""CEO-directed practice changes remain bounded, evidenced and reversible."""
from __future__ import annotations

import asyncio
import json

import pytest

from ai_company.core.llm import LLMResponse
from ai_company.models import Message, ProjectStatus, Room
from ai_company.org.management import ManagementEngine


def make_project(company, members=("ceo", "researcher", "developer")):
    service = company["service"]
    project = service.create_project(goal="Review evidence from a completed project")
    project.team = list(members)
    project.status = ProjectStatus.COMPLETED
    room = Room(name="Team evidence", project_id=project.project_id, members=list(members))
    project.room_id = room.room_id
    service.db.save_room(room)
    service.db.save_project(project)
    messages = {}
    for aid in members:
        message = Message(room_id=room.room_id, sender_id=aid, sender_kind="agent",
                          text=f"{aid} noted a concrete uncertainty in the delivery.")
        service.db.save_message(message, project_id=project.project_id)
        messages[aid] = message
    return project, messages


def b():
    from ai_company.core.collaboration import BudgetState
    return BudgetState(max_turns=20, max_seconds=60, max_tokens=150_000)


def change(aid, evidence, strategy="record_uncertainty"):
    return {"agent_id": aid, "action": "add", "strategy_id": strategy,
            "evidence_message_id": evidence, "rationale": "The contribution needs explicitly recorded uncertainty."}


def reply(changes, *, truncated=False):
    return LLMResponse(text=json.dumps({"changes": changes}), provider="mock", model="ceo-script",
        tokens_in=100, tokens_out=30, raw={"choices": [{"finish_reason": "length"}]} if truncated else {})


@pytest.mark.asyncio
async def test_ceo_changes_are_project_evidenced_audited_and_founder_reversible(company, client, monkeypatch):
    import ai_company.org.management as module
    service, evolution = company["service"], company["engine"].evolution
    project, messages = make_project(company)
    before = {aid: service.directory.get(aid) for aid in ("researcher", "developer")}
    proposed = [change("researcher", messages["researcher"].message_id),
                change("developer", messages["developer"].message_id, "verify_calculations")]
    prompts = []
    async def scripted(_llm, model_messages, **kwargs):
        assert kwargs["agent_id"] == "ceo" and kwargs["kind"] == "ceo_practice_review"
        prompts.append(model_messages[-1]["content"])
        return reply(proposed)
    monkeypatch.setattr(module, "call_llm", scripted)
    outcome = await ManagementEngine(evolution).review(project, budget=b())
    assert outcome == {"status": "applied", "updated": ["researcher", "developer"], "reason": ""}
    assert all(m.message_id in prompts[0] for aid, m in messages.items() if aid != "ceo")
    assert messages["ceo"].message_id not in prompts[0]
    report = service.project_report(project.project_id)
    assert report["management_attempt"]["status"] == "applied"
    assert set(report["management_attempt"]["updated"]) == {"researcher", "developer"}
    for aid in ("researcher", "developer"):
        record = evolution.history(aid)[0]
        current = service.directory.get(aid)
        assert record.actor_id == "ceo" and record.mechanism == "ceo_review" and record.simulated
        assert record.project_id == project.project_id and record.evidence_message_ids == [messages[aid].message_id]
        assert current.version == before[aid].version + 1
        assert current.instruction == before[aid].instruction and current.skills == before[aid].skills
        assert current.model == before[aid].model and current.tools == before[aid].tools
        assert current.learning_strategies == record.after_state["learning_strategies"]
        result = client.post(f"/api/agents/{aid}/rollback/{record.evolution_id}")
        assert result.status_code == 200 and result.json()["agent"]["learning_strategies"] == before[aid].learning_strategies
        assert evolution.history(aid)[0].status == "rolled_back"
    # Durable project reservation prevents duplicate automatic application.
    again = await ManagementEngine(evolution).review(project, budget=b())
    assert again["status"] == "skipped" and "already attempted" in again["reason"]


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["wrong_agent_evidence", "unknown_strategy", "duplicate", "too_many", "ceo_target", "truncated"])
async def test_invalid_batch_is_rejected_atomically(company, monkeypatch, bad):
    import ai_company.org.management as module
    service, evolution = company["service"], company["engine"].evolution
    project, messages = make_project(company)
    baseline = {aid: service.directory.get(aid).model_dump() for aid in ("researcher", "developer", "ceo")}
    first = change("researcher", messages["researcher"].message_id)
    second = change("developer", messages["developer"].message_id)
    if bad == "wrong_agent_evidence":
        second["evidence_message_id"] = messages["researcher"].message_id
    elif bad == "unknown_strategy":
        second["strategy_id"] = "execute_arbitrary_command"
    elif bad == "duplicate":
        second = change("researcher", messages["researcher"].message_id, "verify_calculations")
    elif bad == "too_many":
        second = [second, second, second]
    elif bad == "ceo_target":
        second = change("ceo", messages["ceo"].message_id)
    changes = [first, *second] if isinstance(second, list) else [first, second]
    async def scripted(*_args, **_kwargs):
        return reply(changes, truncated=bad == "truncated")
    monkeypatch.setattr(module, "call_llm", scripted)
    outcome = await ManagementEngine(evolution).review(project, budget=b())
    assert outcome["status"] == "invalid" and outcome["updated"] == []
    assert not service.project_report(project.project_id)["evolution"]
    assert all(service.directory.get(aid).model_dump() == baseline[aid] for aid in baseline)
    assert service.project_report(project.project_id)["management_attempt"]["status"] == "invalid"


@pytest.mark.asyncio
async def test_only_actual_ceo_reporting_chain_can_be_managed(company, monkeypatch):
    import ai_company.org.management as module
    service = company["service"]
    service.directory.update("developer", {"reports_to": "founder"})
    project, messages = make_project(company)
    seen = []
    async def scripted(_llm, model_messages, **_kwargs):
        seen.append(model_messages[-1]["content"])
        return reply([change("developer", messages["developer"].message_id)])
    monkeypatch.setattr(module, "call_llm", scripted)
    result = await ManagementEngine(company["engine"].evolution).review(project, budget=b())
    assert result["status"] == "invalid" and messages["developer"].message_id not in seen[0]
    assert messages["researcher"].message_id in seen[0]
    assert service.directory.get("developer").learning_strategies == []


@pytest.mark.asyncio
@pytest.mark.parametrize("event", ["edit", "cancel", "reporting_line"])
async def test_ceo_review_rechecks_conflicts_cancellation_and_hierarchy_before_commit(company, monkeypatch, event):
    import ai_company.org.management as module
    service = company["service"]
    if event == "reporting_line":
        service.directory.update("researcher", {"reports_to": "developer"})
    project, messages = make_project(company)
    entered, release = asyncio.Event(), asyncio.Event()
    async def delayed(*_args, **_kwargs):
        entered.set()
        await release.wait()
        return reply([change("researcher", messages["researcher"].message_id)])
    monkeypatch.setattr(module, "call_llm", delayed)
    task = asyncio.create_task(ManagementEngine(company["engine"].evolution).review(project, budget=b()))
    await asyncio.wait_for(entered.wait(), 5)
    if event == "cancel":
        service.cancel_project(project.project_id)
    elif event == "edit":
        service.directory.update("researcher", {"mission": "Founder changed the role during review"})
    else:
        service.directory.update("developer", {"reports_to": "founder"})
    release.set()
    if event == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        result = await task
        assert result["status"] == "invalid"
    assert not service.directory.get("researcher").learning_strategies
    assert not service.project_report(project.project_id)["evolution"]
    assert service.project_report(project.project_id)["management_attempt"]["status"] == ("cancelled" if event == "cancel" else "invalid")


@pytest.mark.asyncio
@pytest.mark.parametrize("setting", ["disabled", "zero_limit"])
async def test_disabling_evolution_also_blocks_ceo_changes(company, monkeypatch, setting):
    import ai_company.org.management as module
    service = company["service"]
    project, _ = make_project(company)
    if setting == "disabled":
        company["settings"].evolution_enabled = False
    else:
        company["settings"].evolution_max_attempts = 0
    async def forbidden(*_args, **_kwargs):
        pytest.fail("Disabled evolution must not call the CEO")
    monkeypatch.setattr(module, "call_llm", forbidden)
    result = await ManagementEngine(company["engine"].evolution).review(project, budget=b())
    assert result["status"] == "skipped" and not service.project_report(project.project_id)["evolution"]
    assert service.project_report(project.project_id)["management_attempt"] is None


@pytest.mark.asyncio
async def test_concurrent_ceo_review_is_reserved_once(company, monkeypatch):
    import ai_company.org.management as module
    service = company["service"]
    project, messages = make_project(company)
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []
    async def delayed(*_args, **_kwargs):
        calls.append(1)
        entered.set()
        await release.wait()
        return reply([change("researcher", messages["researcher"].message_id)])
    monkeypatch.setattr(module, "call_llm", delayed)
    management = ManagementEngine(company["engine"].evolution)
    first = asyncio.create_task(management.review(project, budget=b()))
    await asyncio.wait_for(entered.wait(), 5)
    second = await management.review(project, budget=b())
    assert second["status"] == "skipped" and "already attempted" in second["reason"]
    release.set()
    assert (await first)["status"] == "applied" and len(calls) == 1
    assert len(service.evolution.history("researcher")) == 1
