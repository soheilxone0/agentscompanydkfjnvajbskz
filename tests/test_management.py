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


@pytest.mark.asyncio
async def test_ceo_review_fits_escaped_evidence_and_keeps_exact_ids(company):
    """Eight busy participants cannot silently overflow the Workspace event."""
    from ai_company.core.prompt_limits import WORKSPACE_MESSAGE_LIMIT
    service = company["service"]
    members = ["ceo"]
    for index in range(8):
        aid = f"bounded_target_{index}"
        service.directory.create(agent_id=aid, name=aid, role="Role " + '\\"\x01' * 80)
        members.append(aid)
    project, messages = make_project(company, tuple(members))
    source_text = {}
    for aid in members[1:]:
        first = messages[aid]
        first.text = "  Evidence " + '\\"\x01' * 500
        service.db.save_message(first, project_id=project.project_id)
        second = Message(room_id=project.room_id, sender_id=aid, sender_kind="agent",
                         text="More evidence " + '\\"\x01' * 500)
        service.db.save_message(second, project_id=project.project_id)
        source_text[first.message_id] = first.text
        source_text[second.message_id] = second.text

    seen = []
    async def reflector(agent_id, prompt):
        assert agent_id == "ceo" and len(prompt) <= WORKSPACE_MESSAGE_LIMIT
        targets = json.loads(next(line.removeprefix("CEO_TARGETS_JSON: ")
                                  for line in prompt.splitlines() if line.startswith("CEO_TARGETS_JSON: ")))
        assert len(targets) == 8 and {t["agent_id"] for t in targets} == set(members[1:])
        for target in targets:
            assert target["role_truncated"] and len(target["evidence"]) == 2
            for evidence in target["evidence"]:
                assert evidence["text_truncated"] and evidence["text"]
                assert source_text[evidence["message_id"]].lstrip().startswith(evidence["text"])
        seen.extend(targets)
        chosen = targets[0]
        return {"raw": json.dumps({"changes": [change(chosen["agent_id"], chosen["evidence"][-1]["message_id"]) ]}),
                "provider": "mock", "model": "bounded-test"}

    result = await ManagementEngine(company["engine"].evolution).review(project, budget=b(), reflector=reflector)
    assert result["status"] == "applied" and result["updated"] == [members[1]] and seen
    attempt = service.project_report(project.project_id)["management_attempt"]
    assert attempt["targets"] == members[1:] and attempt["omitted_targets"] == []
    record = service.evolution.history(members[1])[0]
    assert record.evidence_message_ids == [seen[0]["evidence"][-1]["message_id"]]


@pytest.mark.asyncio
async def test_ceo_review_omits_unrepresentable_legacy_profile_without_hiding_it(company):
    service = company["service"]
    project, messages = make_project(company)
    legacy = service.directory.get("researcher")
    legacy.learning_strategies = ["legacy_" + "x" * 9000]
    service.directory.save(legacy)
    offered = []
    async def reflector(_agent_id, prompt):
        targets = json.loads(next(line.removeprefix("CEO_TARGETS_JSON: ")
                                  for line in prompt.splitlines() if line.startswith("CEO_TARGETS_JSON: ")))
        offered.extend(targets)
        return {"raw": json.dumps({"changes": [change("developer", messages["developer"].message_id)]}),
                "provider": "mock"}
    result = await ManagementEngine(company["engine"].evolution).review(project, budget=b(), reflector=reflector)
    assert result["status"] == "applied" and [t["agent_id"] for t in offered] == ["developer"]
    attempt = service.project_report(project.project_id)["management_attempt"]
    assert attempt["targets"] == ["developer"] and attempt["omitted_targets"] == ["researcher"]
    assert service.directory.get("researcher").learning_strategies == legacy.learning_strategies


@pytest.mark.asyncio
async def test_ceo_review_reports_when_no_candidate_context_fits(company):
    service = company["service"]
    project, _ = make_project(company, ("ceo", "researcher"))
    legacy = service.directory.get("researcher")
    legacy.learning_strategies = ["legacy_" + "x" * 9000]
    service.directory.save(legacy)
    async def forbidden(*_args):
        pytest.fail("An oversized structured request must not reach the transport")
    result = await ManagementEngine(company["engine"].evolution).review(project, budget=b(), reflector=forbidden)
    assert result == {"status": "skipped", "updated": [], "reason": "CEO review context cannot fit the bounded work request"}
    assert service.project_report(project.project_id)["management_attempt"] is None
    assert not service.db.list_usage(project_id=project.project_id)  # no CEO assessment was needed


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["tail", "delete", "kind", "sender"])
async def test_ceo_rechecks_full_message_during_review(company, mutation):
    service = company["service"]
    project, messages = make_project(company, ("ceo", "researcher"))
    evidence = messages["researcher"]
    evidence.text = "A recorded contribution. " + "x" * 700
    service.db.save_message(evidence, project_id=project.project_id)
    entered, release = asyncio.Event(), asyncio.Event()
    async def reflector(_agent_id, _prompt):
        entered.set()
        await release.wait()
        return {"raw": json.dumps({"changes": [change("researcher", evidence.message_id)]}), "provider": "mock"}
    task = asyncio.create_task(ManagementEngine(company["engine"].evolution).review(project, budget=b(), reflector=reflector))
    await asyncio.wait_for(entered.wait(), 5)
    if mutation == "delete":
        service.db.execute("DELETE FROM messages WHERE message_id=?", (evidence.message_id,))
    else:
        if mutation == "tail":
            evidence.text = evidence.text[:-1] + "y"  # after the model's excerpt
        elif mutation == "kind":
            evidence.sender_kind = "human"
        else:
            evidence.sender_id = "developer"
        service.db.save_message(evidence, project_id=project.project_id)
    release.set()
    result = await task
    assert result["status"] == "invalid" and result["reason"] == "CEO review evidence changed"
    assert not service.evolution.history("researcher")


# --- The documented limits must be the enforced limits ---------------------
#
# docs/self-improvement.md and docs/agents.md state these numbers. They once
# disagreed (agents.md said "three" for a path that accepts two), which would
# make a reader distrust both the document and the code. This test fails the
# moment either side drifts again, instead of waiting for someone to notice.

def test_documented_management_limits_match_the_enforced_ones():
    import re
    from pathlib import Path

    from ai_company.org.management import MAX_CHANGES, MAX_TARGETS
    from ai_company.org.evolution import EvolutionEngine  # noqa: F401  (import side effect)
    from ai_company.strategies import MAX_ACTIVE_STRATEGIES

    root = Path(__file__).resolve().parents[1]
    doc = (root / "docs" / "self-improvement.md").read_text(encoding="utf-8")
    agents = (root / "docs" / "agents.md").read_text(encoding="utf-8")

    # "at most three catalogue additions/removals, at most one per target"
    assert MAX_CHANGES == 3, "the CEO review cap changed; update the docs with it"
    assert MAX_TARGETS == 8
    assert "at most three catalogue additions/removals" in doc
    assert "up to eight active project participants" in doc
    assert "at most two additions/removals" in doc          # individual reflection
    assert "limits the active list to four" in doc
    assert MAX_ACTIVE_STRATEGIES == 4
    # agents.md must not promise a different number for the same review
    assert "up to three evidence-linked catalogue changes" not in agents
    assert "at most three evidence-linked catalogue changes in total" in agents

    # the one-change-per-subordinate rule is code, not prose
    source = (root / "ai_company" / "org" / "management.py").read_text(encoding="utf-8")
    assert "aid in seen" in source, "the one-change-per-target guard disappeared"

    # individual reflection still accepts two, and the prompt says so
    evo = (root / "ai_company" / "org" / "evolution.py").read_text(encoding="utf-8")
    assert re.search(r"len\(raw\) > 2", evo), "individual reflection cap changed; update docs/self-improvement.md"
    assert "at most two changes" in evo
