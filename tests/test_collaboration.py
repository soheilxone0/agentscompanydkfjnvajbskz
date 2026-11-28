"""The acceptance scenario: real collaboration between at least five agents.

Requirement from the founder brief (section 11):
founder request -> CEO staffs 5+ specialists -> they collaborate in a shared room
-> at least two agents disagree -> they talk directly -> one critiques another's
output -> the receiver answers and revises -> QA re-reviews -> CEO summarises.
"""

import pytest

from ai_company.core.collaboration import BudgetState, GuardrailError


@pytest.mark.asyncio
async def test_acceptance_scenario_full_collaboration(company):
    engine = company["engine"]
    service = company["service"]

    project = service.create_project(goal="Design a new online business", name="Online Business")
    updated = await service.run_project_async(project, "یک کسب‌وکار آنلاین جدید طراحی کن")

    # 1. CEO staffed at least five specialists
    assert len(updated.team) >= 6, updated.team
    assert "ceo" in updated.team
    assert "qa_reviewer" in updated.team and "financial_analyst" in updated.team

    messages = engine.room_transcript(updated.room_id)
    speakers = {m.sender_id for m in messages if m.sender_kind == "agent"}
    assert len(speakers) >= 5, speakers

    # 2. agents talk to each other directly (reply_to points at another agent's message)
    by_id = {m.message_id: m for m in messages}
    direct_replies = [
        m for m in messages
        if m.reply_to and m.reply_to in by_id
        and by_id[m.reply_to].sender_kind == "agent"
        and by_id[m.reply_to].sender_id != m.sender_id
    ]
    assert direct_replies, "no agent replied directly to another agent"

    # 3. at least one agent critiques another agent's contribution
    critiques = [m for m in messages if m.intent == "critique"]
    assert critiques, "no critique happened"
    critiqued_agents = {by_id[m.reply_to].sender_id for m in critiques
                        if m.reply_to in by_id and by_id[m.reply_to].sender_kind == "agent"}
    assert critiqued_agents, "critiques did not target another agent"

    # 4. real disagreement recorded on decisions
    decisions = engine.db.list_decisions(updated.project_id)
    assert decisions, "no decisions were opened"
    stances = [s.get("stance") for d in decisions for s in d["stances"].values()]
    assert "object" in stances and "support" in stances, stances
    assert any(d["conflict"] for d in decisions), "no decision recorded a conflict"
    assert all(d["resolution"] for d in decisions), "CEO did not resolve the decisions"

    # 5. the criticized agent revised its position
    revisions = [a for a in company["directory"].list() if a.metrics.revisions > 0]
    assert revisions, "nobody revised after critique"

    # 6. QA reviewed the deliverable and the verdict is recorded
    tasks = engine.db.list_tasks(updated.project_id)
    review_notes = [n for t in tasks for n in t.get("review_notes", [])]
    assert review_notes, "QA never reviewed the deliverable"
    assert review_notes[0]["verdict"] in {"approve", "request_changes"}

    # 7. an artifact exists and the CEO wrote a founder-ready summary
    artifacts = engine.db.list_artifacts(updated.project_id)
    assert artifacts and len(artifacts[0]["content"]) > 300
    assert updated.summary and len(updated.summary) > 80
    assert "Final Report" in updated.final_report

    # 8. project finished and the budget is recorded honestly
    assert updated.status in {"completed", "awaiting_approval"}
    assert updated.usage["turns"] > 5
    assert updated.usage["stop_reason"]
    assert updated.usage["turns"] <= updated.budget["max_turns"]


@pytest.mark.asyncio
async def test_budget_guardrail_stops_loops(company):
    engine = company["engine"]
    project = company["service"].create_project(goal="Force a very long debate", name="Budget")
    budget = BudgetState(max_rounds=5, max_turns=4, max_seconds=60, max_tokens=1000000)
    updated = await engine.run_project(project, "Force a very long debate", budget=budget)
    assert updated.usage["turns"] <= 4
    assert "budget" in updated.usage["stop_reason"].lower() or updated.stop_reason


@pytest.mark.asyncio
async def test_paused_agent_is_not_used(company):
    from ai_company.models import AgentStatus

    directory = company["directory"]
    directory.set_status("researcher", AgentStatus.PAUSED)
    engine = company["engine"]
    project = company["service"].create_project(goal="Research heavy plan", name="Paused")
    updated = await engine.run_project(project, "Research heavy plan")
    assert "researcher" not in updated.team


@pytest.mark.asyncio
async def test_founder_message_and_agent_consultation(company):
    service = company["service"]
    project = service.create_project(goal="Test room messaging", name="Room test")
    updated = await service.run_project_async(project, "Test room messaging")
    message = await service.founder_message(updated.project_id, "Please double-check the pricing claim.")
    assert message.sender_kind == "human"
    answer = await service.ask_agent(updated.project_id, "financial_analyst",
                                     "Quote the break-even in units.")
    assert answer.sender_id == "financial_analyst"
    assert len(answer.text) > 40


@pytest.mark.asyncio
async def test_agents_request_work_from_each_other(company):
    """Agents can wake a teammate with a direct request (not only the CEO)."""
    service, directory = company["service"], company["directory"]
    project = service.create_project(goal="Design a new online business", name="Handoffs")
    finished = await service.run_project_async(project, project.goal)

    assert finished.metadata.get("handoffs") is not None
    events = company["engine"].db.list_events(project_id=finished.project_id, limit=500)
    handoffs = [e for e in events if e["type"] == "agent.handoff"]
    assert handoffs, "no agent asked another agent for anything"
    for event in handoffs:
        assert event["payload"]["to"] != event["agent_id"], "an agent asked itself"
        assert event["payload"]["to"] in finished.team

    # and at least one of those requests was answered by the addressed teammate
    messages = service.transcript(finished.project_id, limit=500)
    senders = {m.sender_id for m in messages}
    assert {h["payload"]["to"] for h in handoffs} & senders
