"""Structural regression for the local engine, using a deterministic mock.

The real acceptance scenario also requires meaningful collaboration using a
real model in the official OpenAgents Workspace. This local test cannot prove
that scenario; see docs/acceptance-report.md for observed real-model results.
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
    from ai_company.core.collaboration import GuardrailError
    engine = company["engine"]
    project = company["service"].create_project(goal="Force a very long debate", name="Budget")
    budget = BudgetState(max_rounds=5, max_turns=4, max_seconds=60, max_tokens=1000000)
    # Cold startup must pay for CEO and team readiness inside the same cap.
    # If it is exhausted during staffing, no specialist work is dispatched.
    with pytest.raises(GuardrailError, match="turn budget"):
        await engine.run_project(project, "Force a very long debate", budget=budget)
    assert budget.turns == 4
    assert engine.readiness.status(company["directory"].get("ceo"))["ready"]
    assert not [m for m in engine.room_transcript(project.room_id) if m.sender_kind == "agent"]


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["max_rounds", "max_turns", "max_seconds", "max_tokens"])
async def test_zero_project_limit_fails_closed_before_assessment(company, field):
    from ai_company.runtime.company_service import ProjectExecutionError
    service = company["service"]
    project = service.create_project(goal="A project with an explicit zero limit")
    project.budget[field] = 0
    service.db.save_project(project)
    with pytest.raises(ProjectExecutionError, match="budgets must all be positive"):
        await service.run_project_async(project)
    report = service.project_report(project.project_id)
    assert report["project"]["usage"][field] == 0
    assert not service.db.list_usage(project.project_id) and not report["tasks"]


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


def test_roster_resolution_is_exact_unambiguous_and_accepts_explicit_role_objects(company):
    from ai_company.core.collaboration import _resolve_roster_member
    from ai_company.models import AgentProfile
    roster = [a for a in company['directory'].list() if not a.is_ceo]
    assert _resolve_roster_member('business_strategist', roster) == 'business_strategist'
    assert _resolve_roster_member(' Business Strategist ', roster) == 'business_strategist'
    researcher = company['directory'].get('researcher')
    assert _resolve_roster_member({'role': researcher.role, 'name': researcher.name}, roster) == 'researcher'
    assert _resolve_roster_member({'agent_id': 'researcher', 'role': 'Developer'}, roster) is None
    assert _resolve_roster_member('invented specialist', roster) is None
    # A duplicate display label cannot silently select one of two specialists.
    duplicate = AgentProfile(agent_id='other_researcher', name='Other', role=researcher.role, department='Research')
    assert _resolve_roster_member(researcher.role, roster + [duplicate]) is None
    # An exact ID still works even if a display label happens to collide.
    assert _resolve_roster_member('researcher', roster + [duplicate]) == 'researcher'


@pytest.mark.asyncio
async def test_planning_retries_unstaffed_output_and_records_policy_provenance(company, monkeypatch):
    import json
    from ai_company.core import collaboration as module
    from ai_company.core.llm import LLMResponse

    service = company['service']
    researcher = service.directory.get('researcher')
    answers = [
        {'team': ['invented role'], 'tasks': []},
        {'objective': 'Test an online business',
         'team': ['Business Strategist', {'name': researcher.name, 'role': researcher.role}],
         'tasks': [{'role': 'Business Strategist', 'title': 'Choose a segment', 'description': 'Choose a segment'}],
         'first_speaker': 'Business Strategist'},
    ]
    prompts = []
    async def respond(_llm, messages, **kwargs):
        prompts.append(messages[-1]['content'])
        return LLMResponse(text=json.dumps(answers[len(prompts) - 1]), provider='openai-compatible', model='test',
                           tokens_in=50, tokens_out=20)
    monkeypatch.setattr(module, 'call_llm', respond)
    project = service.create_project(goal='Design an online business')
    budget = module.BudgetState(max_rounds=3, max_turns=20, max_tokens=100000, max_seconds=60)
    plan = await service.engine.plan_project(project, project.goal, budget, checkpoint=lambda: None)
    # The retry must name the fault and, since this project authorizes new
    # roles, must not forbid them: the old wording said "exact roster IDs",
    # which made a CEO that correctly saw missing specialists fail twice.
    assert budget.turns == 4  # two readiness + two plans
    assert 'previous reply was rejected because' in prompts[1]
    assert 'invented role' in prompts[1]
    assert 'do not exist' in prompts[1]
    # This project did not authorize new roles, so the retry must say so.
    assert 'roster IDs only' in prompts[1]
    assert 'authorized to create' not in prompts[1]
    assert service.engine.readiness.status(service.directory.get('ceo'))['ready']
    assert plan['_ceo_proposed_team'] == ['business_strategist', 'researcher']
    assert plan['_selection_source'] == 'ceo'
    assert set(plan['_supplemented_team']) == {'qa_reviewer', 'financial_analyst', 'product_manager'}
    assert len(plan['team']) == 5 and plan['first_speaker'] == 'business_strategist'
    assert next(t for t in plan['tasks'] if t['role'] == 'business_strategist')['title'] == 'Choose a segment'
    assert set(plan['_supplemented_tasks']) == set(plan['team']) - {'business_strategist'}
    event = next(e for e in service.db.list_events(project_id=project.project_id) if e['type'] == 'project.plan')
    assert event['payload']['ceo_proposed_team'] == plan['_ceo_proposed_team']
    assert event['payload']['tasks_supplemented_by_policy'] == plan['_supplemented_tasks']


@pytest.mark.asyncio
async def test_ceo_plan_retries_a_transient_429_before_failing_the_project(company, monkeypatch):
    import json
    from ai_company.core import collaboration as module
    from ai_company.core.llm import LLMResponse

    service = company["service"]
    project = service.create_project(goal="Design an online business")
    plan_calls = []
    async def respond(_llm, _messages, **kwargs):
        if kwargs.get("kind") != "plan":
            raise AssertionError(f"Unexpected CEO planning test call: {kwargs.get('kind')}")
        plan_calls.append(kwargs)
        if len(plan_calls) == 1:
            return LLMResponse(text="", provider="openai-compatible", model="test",
                               tokens_in=0, tokens_out=0, error="HTTP 429")
        return LLMResponse(text=json.dumps({"team": ["researcher"], "tasks": []}),
                           provider="openai-compatible", model="test", tokens_in=10, tokens_out=10)

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(module, "call_llm", respond)
    monkeypatch.setattr(module.asyncio, "sleep", no_wait)
    budget = module.BudgetState(max_rounds=3, max_turns=20, max_tokens=100000, max_seconds=60)
    result = await service.engine.plan_project(project, project.goal, budget,
                                               checkpoint=lambda: None)

    assert len(plan_calls) == 2
    assert budget.turns == 4  # two readiness calls, the failed plan call, and its retry
    assert result["_ceo_proposed_team"] == ["researcher"]
    retry = next(event for event in service.db.list_events(project_id=project.project_id)
                 if event["type"] == "model.retrying")
    assert retry["payload"]["error"] == "HTTP 429"
    assert retry["payload"]["wait_seconds"] == 5.0


@pytest.mark.asyncio
async def test_planning_fails_after_two_unstaffed_model_responses_without_fabricating_team(company, monkeypatch):
    from ai_company.core import collaboration as module
    from ai_company.core.llm import LLMResponse
    async def respond(*args, **kwargs):
        return LLMResponse(text='{"team":["not a real specialist"],"tasks":[]}', provider='openai-compatible', model='test',
                           tokens_in=10, tokens_out=10)
    monkeypatch.setattr(module, 'call_llm', respond)
    project = company['service'].create_project(goal='Design an online business')
    budget = module.BudgetState(max_turns=10, max_seconds=30, max_tokens=100000)
    with pytest.raises(RuntimeError, match='unstaffed plan'):
        await company['engine'].plan_project(project, project.goal, budget, checkpoint=lambda: None)
    assert budget.turns == 4  # two readiness calls plus two rejected plans
    assert company['service'].get_project(project.project_id).team == []


@pytest.mark.asyncio
async def test_ceo_planning_honors_shared_and_agent_sampling_limits(company, monkeypatch):
    from ai_company.core import collaboration as module
    from ai_company.core.llm import LLMResponse
    from ai_company.models import CompanyProfile
    calls = []
    async def respond(_llm, _messages, **kwargs):
        calls.append(kwargs)
        return LLMResponse(text='{"team":["researcher"],"tasks":[]}', provider='openai-compatible', model='test',
                           tokens_in=10, tokens_out=10)
    monkeypatch.setattr(module, 'call_llm', respond)
    service = company['service']
    profile = CompanyProfile(**service.db.get_company())
    profile.default_model.temperature = 0.3
    profile.default_model.max_tokens = 140
    service.db.save_company(profile)
    project = service.create_project(goal='Plan a research project')
    await service.engine.plan_project(project, project.goal, module.BudgetState(max_tokens=100000))
    assert calls[-1]['temperature'] == 0.3 and calls[-1]['max_tokens'] == 140
    ceo = service.directory.get_ceo()
    ceo.model.temperature = 0.15
    ceo.model.max_tokens = 70
    service.directory.save(ceo)
    await service.engine.plan_project(project, project.goal, module.BudgetState(max_tokens=100000))
    assert calls[-1]['temperature'] == 0.15 and calls[-1]['max_tokens'] == 70


def test_founder_team_must_name_active_specialists(client, company):
    base = {'goal': 'Design a service', 'run': False}
    assert client.post('/api/projects', json={**base, 'team': ['does_not_exist']}).status_code == 400
    assert client.post('/api/projects', json={**base, 'team': ['ceo']}).status_code == 400
    client.post('/api/agents/researcher/pause')
    assert client.post('/api/projects', json={**base, 'team': ['researcher']}).status_code == 400
    response = client.post('/api/projects', json={**base, 'team': ['developer', 'developer']})
    assert response.status_code == 200 and response.json()['project']['team'] == ['developer']


@pytest.mark.asyncio
async def test_paused_founder_selected_specialist_is_not_replaced_during_planning(company, monkeypatch):
    from ai_company.core import collaboration as module
    from ai_company.models import AgentStatus
    service = company['service']
    project = service.create_project(goal='Plan a service', team=['researcher'])
    service.directory.set_status('researcher', AgentStatus.PAUSED)
    async def forbidden(*args, **kwargs):
        raise AssertionError('Do not call a model after the chosen team becomes unavailable')
    monkeypatch.setattr(module, 'call_llm', forbidden)
    with pytest.raises(module.GuardrailError, match='founder-selected'):
        await service.engine.plan_project(project, project.goal, module.BudgetState())


@pytest.mark.asyncio
async def test_a_ceo_that_saw_a_missing_specialist_is_not_told_to_stop_proposing_it(company, monkeypatch):
    """The live run failed here: the CEO named art_director and level_designer,
    both absent from the roster, and the retry instruction said to use "exact
    roster IDs" -- even though the project had authorized new roles. The CEO
    obeyed, proposed nothing new, and failed twice for following the advice.

    The retry must instead tell it to declare the role in new_roles.
    """
    import json
    from ai_company.core import collaboration as module
    from ai_company.core.llm import LLMResponse

    service = company['service']
    answers = [
        {'team': ['level_designer'], 'tasks': [{'role': 'level_designer', 'title': 'Design 1-1'}]},
        {'objective': 'Build a Mario level',
         'team': ['researcher', 'level_designer'],
         'new_roles': [{'key': 'level_designer', 'role': 'Level Designer',
                        'department': 'Game', 'mission': 'Design playable levels'}],
         'tasks': [{'role': 'level_designer', 'title': 'Design 1-1', 'description': 'Design 1-1'},
                   {'role': 'researcher', 'title': 'Study the original', 'description': 'Study it'}],
         'first_speaker': 'level_designer'},
    ]
    prompts = []
    async def respond(_llm, messages, **kwargs):
        prompts.append(messages[-1]['content'])
        return LLMResponse(text=json.dumps(answers[min(len(prompts) - 1, 1)]),
                           provider='openai-compatible', model='test', tokens_in=50, tokens_out=20)
    monkeypatch.setattr(module, 'call_llm', respond)

    project = service.create_project(
        goal='Build a Mario level', metadata={'ceo_intake': {'autonomous_roles_authorized': True}})
    budget = module.BudgetState(max_rounds=3, max_turns=20, max_tokens=100000, max_seconds=60)
    plan = await service.engine.plan_project(project, project.goal, budget, checkpoint=lambda: None)

    retry = prompts[1]
    assert 'previous reply was rejected because' in retry
    assert 'level_designer' in retry
    assert 'authorized to create' in retry and 'new_roles' in retry
    assert 'roster IDs only' not in retry
    # And the second, correct answer is accepted rather than overruled: the new
    # specialty becomes a real member (created with a generated id), not a
    # rejection.
    assert len(plan['team']) >= 4
    created = [m for m in plan['team'] if m not in
               {'researcher', 'qa_reviewer', 'financial_analyst', 'business_strategist', 'product_manager'}]
    assert created, plan['team']
    profile = service.directory.get(created[0])
    assert 'level' in (profile.role or '').lower()


def test_a_role_key_missing_only_the_prefix_is_repaired_not_rejected():
    """The contract requires keys like new_level_designer.

    The live CEO proposed level_designer -- a real specialty, a correct team --
    and the whole plan was refused because of a naming convention. Wasting a
    good team over a prefix is not caution; it is a bug that looks like one.
    """
    from ai_company.org.staffing import proposed_roles

    repaired = proposed_roles([{"key": "level_designer", "role": "Level Designer",
                                "department": "Game", "mission": "Design levels"}])
    assert list(repaired) == ["new_level_designer"]
    assert repaired["new_level_designer"]["role"] == "Level Designer"
    # The declared form still works, and nothing else is accepted silently.
    assert list(proposed_roles([{"key": "new_audio_designer", "role": "Audio"}])) == ["new_audio_designer"]
    assert proposed_roles([{"key": "Level Designer!", "role": "X"}]) == {}
    assert proposed_roles([{"key": "  ", "role": "X"}]) == {}
    assert proposed_roles([{"key": "level design", "role": "X"}]) == {}


@pytest.mark.asyncio
async def test_a_turn_cut_off_by_the_output_limit_is_retried_with_more_room(company, monkeypatch):
    """The live Strategy unit failed six times with an empty answer.

    It was not a broken model and not a flaky provider: the answer was cut off
    before any text. The turn loop retried only transient provider errors, so
    nothing ever asked for more room and the same empty reply repeated.
    """
    from ai_company.core import collaboration as module
    from ai_company.core.llm import LLMResponse

    service = company['service']
    project = service.create_project(goal='Write a strategy for a game')
    asked = []

    async def respond(_llm, messages, **kwargs):
        prompt = "\n".join(str(m.get('content') or '') for m in messages)
        if '[[TASK:readiness' in prompt:
            # Readiness is a separate, deliberately fail-closed mechanism.
            from ai_company.core.llm import MockLLM
            return LLMResponse(text=MockLLM._readiness_answer(prompt),
                               provider='openai-compatible', model='test',
                               tokens_in=10, tokens_out=20)
        asked.append(kwargs.get('max_tokens'))
        if len(asked) == 1:
            return LLMResponse(
                text="", provider='openai-compatible', model='test', tokens_in=10, tokens_out=4000,
                raw={"choices": [{"message": {"content": "", "reasoning_content": "x" * 5000},
                                  "finish_reason": "length"}],
                     "usage": {"completion_tokens": 4000}})
        return LLMResponse(text='{"content": "A real strategy, written out."}',
                           provider='openai-compatible', model='test', tokens_in=10, tokens_out=50)

    monkeypatch.setattr(module, 'call_llm', respond)
    ceo = service.directory.get_ceo()
    room = service.db.list_rooms(project.project_id)[0] if service.db.list_rooms(project.project_id) else None
    if room is None:
        from ai_company.models import Room
        room = Room(name='board', kind='board', project_id=project.project_id, members=[ceo.agent_id])
        service.db.save_room(room)
    budget = module.BudgetState(max_rounds=3, max_turns=20, max_tokens=100000, max_seconds=60)
    reply = await service.engine.run_turn(ceo, project, room, instructions='Give the plan.',
                                          round_no=1, budget=budget, purpose='deliverable')

    assert 'A real strategy' in reply.message.text
    assert len(asked) == 2, asked
    assert asked[1] > asked[0], asked
