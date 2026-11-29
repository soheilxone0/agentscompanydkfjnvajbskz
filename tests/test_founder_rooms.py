"""Founder messages must route to the intended room and disclose budget skips."""
from __future__ import annotations

import pytest

from ai_company.models import AgentStatus, Room


MEMBERS = ["researcher", "developer", "copywriter", "financial_analyst", "product_manager"]


@pytest.mark.asyncio
@pytest.mark.parametrize("room_endpoint", [False, True])
async def test_all_mentioned_local_members_are_attempted_once_with_budget(company, room_endpoint):
    service = company["service"]
    project = service.create_project(goal="Founder asks the project members", team=MEMBERS)
    room = Room(name="Team room", project_id=project.project_id, members=["ceo", *MEMBERS])
    service.db.save_room(room)
    project.room_id = room.room_id
    service.db.save_project(project)
    mentions = MEMBERS + [MEMBERS[0]]
    if room_endpoint:
        message = await service.founder_room_message(project.project_id, room.room_id, "Please respond", mentions)
    else:
        message = await service.founder_message(project.project_id, "Please respond", mentions)
    rows = service.db.list_messages(room.room_id, limit=100)
    replies = [r for r in rows if r.get("reply_to") == message.message_id and r["sender_kind"] == "agent"]
    assert [r["sender_id"] for r in replies] == MEMBERS
    assert not any(r["metadata"].get("kind") == "founder_reply_notice" for r in rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("room_endpoint", [False, True])
async def test_budget_skips_are_recorded_and_invalid_mentions_are_not_retargeted(company, room_endpoint):
    service = company["service"]
    # Pre-assess the first two so this test isolates the follow-up turn cap.
    from ai_company.core.collaboration import BudgetState
    warmup = BudgetState(max_turns=4, max_seconds=60, max_tokens=100_000)
    for aid in MEMBERS[:2]:
        await service.engine.readiness.ensure(aid, budget=warmup)
    service.settings.max_turns = 2
    project = service.create_project(goal="Budgeted founder message", team=MEMBERS)
    room = Room(name="Team room", project_id=project.project_id, members=["ceo", *MEMBERS])
    service.db.save_room(room)
    project.room_id = room.room_id
    service.db.save_project(project)
    async def post(mentions):
        if room_endpoint:
            return await service.founder_room_message(project.project_id, room.room_id, "Question", mentions)
        return await service.founder_message(project.project_id, "Question", mentions)
    message = await post(MEMBERS)
    rows = service.db.list_messages(room.room_id, limit=100)
    assert [r["sender_id"] for r in rows if r.get("reply_to") == message.message_id] == MEMBERS[:2]
    notice = next(r for r in rows if r["metadata"].get("kind") == "founder_reply_notice")
    assert notice["metadata"]["requested_agents"] == MEMBERS[2:]
    assert notice["metadata"]["founder_message_id"] == message.message_id
    assert "budget exhausted" in notice["text"]
    before = len(rows)
    with pytest.raises(ValueError, match="not a member"):
        await post(["not_a_member"])
    assert len(service.db.list_messages(room.room_id, limit=100)) == before


@pytest.mark.asyncio
async def test_paused_and_zero_budget_responses_are_visible(company):
    service = company["service"]
    project = service.create_project(goal="Check paused recipients", team=MEMBERS[:2])
    service.directory.set_status(MEMBERS[0], AgentStatus.PAUSED)
    message = await service.founder_message(project.project_id, "Question", MEMBERS[:2])
    project = service.get_project(project.project_id)
    rows = service.db.list_messages(project.room_id, limit=100)
    assert any(r["metadata"].get("requested_agents") == [MEMBERS[0]] and "paused" in r["text"] for r in rows)
    assert any(r.get("reply_to") == message.message_id and r["sender_id"] == MEMBERS[1] for r in rows)
    service.settings.max_tokens_budget = 0
    second = await service.founder_message(project.project_id, "Another question", [MEMBERS[1]])
    rows = service.db.list_messages(project.room_id, limit=100)
    assert not any(r.get("reply_to") == second.message_id and r["sender_kind"] == "agent" for r in rows)
    assert any(r["metadata"].get("founder_message_id") == second.message_id and "token budget" in r["text"] for r in rows)
