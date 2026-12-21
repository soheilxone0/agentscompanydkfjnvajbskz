"""Departmental gates, actual handoffs and founder room access (mock models)."""
from __future__ import annotations

import json

import pytest


@pytest.fixture(autouse=True)
def mock_web_research(monkeypatch):
    """Keep workflow tests offline while exercising search-then-read plumbing."""
    from ai_company.core import research_loop

    async def fake_search(_query):
        return {"results": [
            {"url": "https://school-source-one.example/management", "title": "School source one",
             "snippet": "Publicly available school management evidence."},
            {"url": "https://school-source-two.example/management", "title": "School source two",
             "snippet": "A second public education source."},
        ]}

    async def fake_read(url):
        return {"url": url, "title": "School management evidence",
                "text": "This public education source describes school management practice, "
                        "the methods used, and the limits of the reported findings. " * 6}

    monkeypatch.setattr(research_loop, "web_search", fake_search)
    monkeypatch.setattr(research_loop, "web_read", fake_read)


def prepare(company):
    service = company["service"]
    for agent_id, role, department in [("research_manager_test", "Research Manager", "Research"),
                                        ("content_manager_test", "Content Manager", "Content")]:
        service.directory.create(agent_id=agent_id, name=role, role=role, department=department)
    service.settings.max_turns = 100
    service.settings.max_rounds = 3
    service.settings.evolution_enabled = False
    project = service.create_project(goal="Prepare a school management proposal with research and copy",
                                     name="School", workflow_mode="departmental")
    plan = {"team": ["business_strategist", "researcher", "research_manager_test", "copywriter",
                      "content_manager_test", "qa_reviewer"], "tasks": [], "success_criteria": [],
            "_provider": "mock", "_model": "scripted"}
    return service, project, plan


@pytest.mark.asyncio
async def test_department_rooms_review_and_handoff_are_real_and_ordered(company):
    service, project, plan = prepare(company)
    result = await service.run_project_async(project, plan=plan)
    assert result.status.value == "completed"
    state = result.metadata["departmental"]
    stages = state["stages"]
    assert [s["kind"] for s in stages] == ["strategy", "research", "content"]
    assert all(s["status"] == "approved" and s["approved_artifact_id"] for s in stages)
    rooms = service.db.list_rooms(project.project_id)
    assert len(rooms) == 4 and {r["kind"] for r in rooms} == {"board", "department"}
    for index, stage in enumerate(stages):
        artifact = service.db.get_artifact(stage["approved_artifact_id"])
        assert artifact["author"] == stage["producer"]
        assert {"quality control", "department manager", "managers board"} <= {r["lane"] for r in stage["reviews"]}
        assert all(r["reviewer"] != artifact["author"] and r["verdict"] == "approve" for r in stage["reviews"])
        messages = service.db.list_messages(stage["room_id"], limit=100)
        assert any(m["sender_id"] == stage["manager"] and m["sender_kind"] == "agent" for m in messages)
        if index:
            prior = service.db.get_artifact(stages[index - 1]["approved_artifact_id"])
            assert stage["handoff_from"] == prior["artifact_id"]
            assert any(m["metadata"].get("artifact_id") == prior["artifact_id"] and prior["content"] in m["text"] for m in messages)
    research_reviews = stages[1]["reviews"]
    assert any(r["reviewer"] == stages[0]["manager"] and r["lane"] == "managers board" for r in research_reviews)
    # The deliverable is the assembled report, not the last unit's memo. This
    # used to assert equality with the final stage, which shipped a copywriter's
    # wording note as a market report while eight approved sections were dropped.
    delivered = service.db.find_artifact(project.project_id, "main_deliverable")["content"]
    for stage in stages:
        assert service.db.get_artifact(stage["approved_artifact_id"])["content"] in delivered
        assert f"## {stage['name']}" in delivered
    assert delivered.startswith("# ")
    assert not state["acceptance_verified"]  # Model approval is not objective proof.


@pytest.mark.asyncio
async def test_required_research_reads_seed_pages_and_saves_their_citations(company, monkeypatch):
    from ai_company.core import research_loop
    service, project, plan = prepare(company)
    seed_pages = [
        "https://primary-source.example/mayonnaise",
        "https://retailer-source.example/mayonnaise",
    ]
    project.metadata["research_seed_pages"] = seed_pages
    original_read = research_loop.web_read
    opened = []

    async def record_read(url):
        opened.append(url)
        return await original_read(url)

    monkeypatch.setattr(research_loop, "web_read", record_read)
    result = await service.run_project_async(project, plan=plan)
    assert result.status.value == "completed"
    research = next(row for row in result.metadata["departmental"]["stages"]
                    if row["kind"] == "research")
    assert set(seed_pages) <= set(opened)
    assert research["status"] == "approved"
    evidence = result.metadata["departmental"]["research"]
    assert any(row["required"] and row["status"] == "complete" and row["read"] >= 2
               for row in evidence)
    artifact = service.db.get_artifact(research["approved_artifact_id"])
    cited_urls = {citation.get("url") for citation in artifact["citations"]
                  if isinstance(citation, dict) and citation.get("url")}
    assert cited_urls >= set(seed_pages)


@pytest.mark.asyncio
async def test_compact_research_run_keeps_real_research_and_qa_without_unrelated_departments(company, monkeypatch):
    service, project, _ = prepare(company)
    import ai_company.core.collaboration as collaboration
    original = collaboration.call_llm
    review_calls = []

    async def count_reviews(llm, messages, **kwargs):
        if kwargs.get("kind") == "department_review":
            review_calls.append(kwargs.get("agent_id"))
        return await original(llm, messages, **kwargs)

    monkeypatch.setattr(collaboration, "call_llm", count_reviews)
    project.metadata["compact_research_workflow"] = True
    project.team = ["business_strategist", "researcher", "qa_reviewer"]
    service.db.save_project(project)
    plan = {
        "team": ["business_strategist", "researcher", "qa_reviewer"], "tasks": [],
        "success_criteria": ["Report evidence with page-read citations and stated limitations."],
        "_selection_source": "founder",
    }

    async def forbidden_ceo_planning(*_args, **_kwargs):
        raise AssertionError("The founder already supplied the minimal research team.")

    monkeypatch.setattr(service.engine, "plan_project", forbidden_ceo_planning)
    from scripts.live_project_probe import _run_with_heartbeats
    result = await _run_with_heartbeats(service, project.project_id, plan=plan)

    assert result.status.value == "completed", (
        result.stop_reason, result.metadata.get("departmental", {}).get("stages", [{}])[0])
    state = result.metadata["departmental"]
    assert state["status"] == "approved"
    assert [stage["kind"] for stage in state["stages"]] == ["research"]
    research_stage = state["stages"][0]
    assert research_stage["producer"] == "researcher"
    assert research_stage["manager"] == "ceo"
    assert research_stage["unit_reviewer"] == "business_strategist"
    assert "qa_reviewer" in research_stage["quality_reviewers"]
    assert any(review["reviewer"] == "business_strategist" and
               review["lane"] == "unit review" and review["verdict"] == "approve"
               for review in research_stage["reviews"])
    assert any(review["reviewer"] == "qa_reviewer" and
               review["lane"] == "quality control" and review["verdict"] == "approve"
               for review in research_stage["reviews"])
    assert research_stage["board_review_assignment"] == "strategy_peer_reused"
    assert {review["reviewer"] for review in research_stage["reviews"]} == {
        "business_strategist", "qa_reviewer", "ceo"}
    assert review_calls == ["business_strategist", "qa_reviewer", "ceo"]
    board_messages = service.db.list_messages(state["board_room_id"], limit=100)
    assert any(message["metadata"].get("kind") == "department_board_review_reused"
               for message in board_messages)
    assert result.team == ["ceo", "business_strategist", "researcher", "qa_reviewer"]
    assert any(row["required"] and row["status"] == "complete" and row["read"] >= 2
               for row in state["research"])
    report = service.db.find_artifact(project.project_id, "main_deliverable")
    assert report and "## Research" in report["content"]


@pytest.mark.asyncio
async def test_integrated_research_records_real_specialist_assignments_and_contributions(company, monkeypatch):
    service, project, _ = prepare(company)
    from scripts.live_project_probe import _run_with_heartbeats

    team = ["business_strategist", "researcher", "qa_reviewer"]
    project.metadata.update({
        "compact_research_workflow": True,
        "integrated_research_workflow": True,
        "integrated_research_required_agents": list(team),
    })
    project.team = ["ceo"] + team
    service.db.save_project(project)
    plan = {
        "team": team,
        "tasks": [
            {"role": "ceo", "title": "Chair", "description": "Keep scope and evidence boundaries."},
            {"role": "business_strategist", "title": "Competitive analysis",
             "description": "Analyse positioning and strategic implications from the opened evidence."},
            {"role": "researcher", "title": "Evidence synthesis",
             "description": "Write the sourced report and expose data gaps."},
            {"role": "qa_reviewer", "title": "Evidence review",
             "description": "Review source traceability and factual boundaries."},
        ],
        "success_criteria": ["Evidence-led integrated report"],
        "_selection_source": "founder",
    }

    async def forbidden_ceo_planning(*_args, **_kwargs):
        raise AssertionError("The founder already supplied the integrated research team and tasks.")

    monkeypatch.setattr(service.engine, "plan_project", forbidden_ceo_planning)
    result = await _run_with_heartbeats(service, project.project_id, plan=plan)

    assert result.status.value == "completed", result.stop_reason
    state = result.metadata["departmental"]
    stage = state["stages"][0]
    assert stage["integrated_research"] is True
    assert stage["kind"] == "research"
    assert stage["producer"] == "researcher"
    assert stage["manager"] == "ceo"
    assert stage["assignments_by_agent"]["business_strategist"]["title"] == "Competitive analysis"
    assert any(item["agent_id"] == "business_strategist" and item["status"] == "recorded"
               for item in stage["specialist_contributions"])
    assert any(review["reviewer"] == "qa_reviewer" and review["verdict"] == "approve"
               for review in stage["reviews"])
    delivered = service.db.find_artifact(project.project_id, "main_deliverable")["content"]
    assert "## نقش‌ها و سهم ثبت‌شدهٔ ایجنت‌ها" in delivered
    assert "تحلیل تخصصی در گفت‌وگوی پروژه ثبت شد" in delivered
    assert "Competitive analysis" in delivered


@pytest.mark.asyncio
async def test_rejected_manager_review_revises_before_next_unit(company, monkeypatch):
    import ai_company.core.collaboration as collaboration
    from ai_company.core.llm import LLMResponse
    service, project, plan = prepare(company)
    original = collaboration.call_llm
    rejected = False
    revision_prompts = []
    async def model(llm, messages, **kwargs):
        nonlocal rejected
        if (kwargs.get("kind") == "department_review" and kwargs.get("agent_id") == "research_manager_test"
                and "Review the Research department" in messages[-1]["content"] and not rejected):
            rejected = True
            return LLMResponse(text=json.dumps({"verdict": "request_changes", "findings": ["Evidence incomplete"],
                "required_changes": ["Add the missing school evidence"], "evidence": ""}),
                provider="mock", model="scripted", tokens_in=1, tokens_out=1)
        if kwargs.get("kind") == "deliverable" and kwargs.get("agent_id") == "researcher":
            revision_prompts.append(messages[-1]["content"])
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(collaboration, "call_llm", model)
    result = await service.run_project_async(project, plan=plan)
    assert result.status.value == "completed"
    research, content = result.metadata["departmental"]["stages"][1:]
    assert research["attempts"] == 2
    assert any(r["verdict"] == "request_changes" for r in research["reviews"])
    assert any("Add the missing school evidence" in prompt and "Previous output" in prompt for prompt in revision_prompts)
    assert content["handoff_from"] == research["approved_artifact_id"]
    assert content["handoff_from"] != research["reviews"][0]["artifact_id"]
    assert len([a for a in service.db.list_artifacts(project.project_id) if a["key"] == "department_stage_2"]) == 2


@pytest.mark.asyncio
async def test_unapproved_output_never_reaches_next_unit(company, monkeypatch):
    import ai_company.core.collaboration as collaboration
    from ai_company.core.llm import LLMResponse
    service, project, plan = prepare(company)
    service.settings.max_rounds = 2
    project.budget["max_rounds"] = 2
    original = collaboration.call_llm
    async def model(llm, messages, **kwargs):
        # Reject QA's review only for research's producer output.
        if kwargs.get("kind") == "department_review" and kwargs.get("agent_id") == "qa_reviewer" and "Research · v" in messages[-1]["content"]:
            return LLMResponse(text='{"verdict":"request_changes","findings":["missing"],"required_changes":["fix source"],"evidence":""}',
                               provider="mock", model="scripted", tokens_in=1, tokens_out=1)
        return await original(llm, messages, **kwargs)
    # The stage name is in the review instruction; match it instead of a title.
    async def reject_research(llm, messages, **kwargs):
        if kwargs.get("kind") == "department_review" and kwargs.get("agent_id") == "qa_reviewer" and "Review the Research department" in messages[-1]["content"]:
            return LLMResponse(text='{"verdict":"request_changes","findings":["missing"],"required_changes":["fix source"],"evidence":""}',
                               provider="mock", model="scripted", tokens_in=1, tokens_out=1)
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(collaboration, "call_llm", reject_research)
    result = await service.run_project_async(project, plan=plan)
    assert result.status.value == "review"
    strategy, research, content = result.metadata["departmental"]["stages"]
    assert strategy["status"] == "approved"
    assert research["status"] == "needs_revision" and research["approved_artifact_id"] is None
    assert content["status"] == "pending" and content["handoff_from"] is None
    assert result.metadata["reflection"]["skipped"] is True
    assert not service.db.list_messages(content["room_id"])
    assert service.db.find_artifact(project.project_id, "main_deliverable") is None


@pytest.mark.asyncio
async def test_budget_guardrail_is_saved_as_a_stage_blocker_and_skips_reflection(company, monkeypatch):
    import ai_company.runtime.departmental as departmental
    from ai_company.core.collaboration import GuardrailError

    service, project, plan = prepare(company)

    async def stop_at_review(self, reviewer_id, room, stage, artifact, **kwargs):
        raise GuardrailError("token budget insufficient for the next model input")

    monkeypatch.setattr(departmental.DepartmentalRun, "_review", stop_at_review)
    result = await service.run_project_async(project, plan=plan)

    assert result.status.value == "review"
    blocked = result.metadata["departmental"]["stages"][0]
    assert blocked["status"] == "needs_revision"
    assert "token budget insufficient" in blocked["status_note"]
    assert blocked["open_items"] == [result.stop_reason]
    assert blocked["escalation"]["decision"] == "blocked_execution"
    assert result.metadata["reflection"]["skipped"] is True


def test_founder_can_enter_department_and_private_chat_is_isolated(client, company):
    import asyncio
    service, project, plan = prepare(company)
    result = asyncio.run(service.run_project_async(project, plan=plan))
    stage = result.metadata["departmental"]["stages"][1]
    pid, rid = project.project_id, stage["room_id"]
    rooms = client.get(f"/api/projects/{pid}/rooms").json()["rooms"]
    assert rid in {r["room_id"] for r in rooms}
    posted = client.post(f"/api/projects/{pid}/rooms/{rid}/messages", json={"text": "Please explain this research"})
    assert posted.status_code == 200
    messages = client.get(f"/api/projects/{pid}/rooms/{rid}/messages").json()["messages"]
    assert any(m["sender_kind"] == "human" and m["text"] == "Please explain this research" for m in messages)
    assert any(m["sender_id"] == stage["manager"] and m["reply_to"] == posted.json()["message"]["message_id"] for m in messages)
    assert client.get(f"/api/projects/not-{pid}/rooms/{rid}/messages").status_code == 404
    assert client.post("/api/consult", json={"agent_id": "researcher", "question": "Private sapphire 883"}).status_code == 200
    assert client.post("/api/consult", json={"agent_id": "copywriter", "question": "Separate question"}).status_code == 200
    research_chat = client.get("/api/agents/researcher/consultation").json()["messages"]
    copy_chat = client.get("/api/agents/copywriter/consultation").json()["messages"]
    assert any(m["sender_kind"] == "human" and "sapphire 883" in m["text"] for m in research_chat)
    assert not any("sapphire 883" in m["text"] for m in copy_chat)


@pytest.mark.asyncio
async def test_turn_does_not_call_model_without_input_budget(company, monkeypatch):
    import ai_company.core.collaboration as collaboration
    from ai_company.core.collaboration import BudgetState, GuardrailError
    from ai_company.models import Room
    service = company["service"]
    project = service.create_project(goal="Test a bounded team consultation")
    agent = service.directory.get("researcher")
    room = Room(name="Budget test", project_id=project.project_id, members=[agent.agent_id])
    service.db.save_room(room)
    calls = []
    original = collaboration.call_llm
    async def wrapped(llm, messages, **kwargs):
        calls.append((messages, kwargs))
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(collaboration, "call_llm", wrapped)
    budget = BudgetState(max_turns=3, max_seconds=120, max_tokens=256)
    with pytest.raises(GuardrailError, match="[Tt]oken budget insufficient"):
        await service.engine.run_turn(agent, project, room, instructions="A detailed request",
                                      round_no=1, budget=budget)
    assert budget.turns == 0 and calls == []
    budget.max_tokens = 10_000
    await service.engine.run_turn(agent, project, room, instructions="A detailed request",
                                  round_no=1, budget=budget)
    messages, kwargs = calls[0]
    input_upper = sum(len(msg["content"].encode("utf-8")) for msg in messages) + 256
    assert 0 < kwargs["max_tokens"] <= budget.max_tokens - input_upper


@pytest.mark.asyncio
async def test_independent_peer_is_labelled_if_no_other_manager_can_review(company):
    service, project, plan = prepare(company)
    plan["team"] = ["business_strategist", "researcher", "copywriter", "qa_reviewer"]
    result = await service.run_project_async(project, plan=plan)
    assert result.status.value == "completed"
    strategy = result.metadata["departmental"]["stages"][0]
    assert strategy["board_review_assignment"] == "peer_fallback"
    review = next(r for r in strategy["reviews"] if r["lane"] == "peer board fallback")
    assert review["reviewer"] not in {strategy["producer"], strategy["manager"], "qa_reviewer"}
    board = service.db.get_room(result.metadata["departmental"]["board_room_id"])
    assert review["reviewer"] in board["members"]
    for stage in result.metadata["departmental"]["stages"]:
        assert stage["manager_reports_to"] != stage["manager"]


@pytest.mark.asyncio
async def test_extra_quality_specialist_reviews_instead_of_being_dropped(company):
    service, project, plan = prepare(company)
    service.directory.create(agent_id="extra_quality", name="Extra QA", role="QA Reviewer", department="Quality")
    plan["team"].append("extra_quality")
    result = await service.run_project_async(project, plan=plan)
    assert result.status.value == "completed"
    for stage in result.metadata["departmental"]["stages"]:
        assert stage["quality_reviewers"] == ["qa_reviewer", "extra_quality"]
        reviewers = {r["reviewer"] for r in stage["reviews"] if r["lane"] == "quality control"}
        assert reviewers == {"qa_reviewer", "extra_quality"}
        board = [r for r in stage["reviews"] if r["lane"] in {"managers board", "peer board fallback"}]
        assert board and all(r["reviewer"] not in reviewers | {stage["manager"], stage["producer"]} for r in board)


@pytest.mark.asyncio
async def test_departmental_cancellation_does_not_run_next_stage(company, monkeypatch):
    import asyncio
    import ai_company.core.collaboration as collaboration
    service, project, plan = prepare(company)
    entered, release = asyncio.Event(), asyncio.Event()
    original = collaboration.call_llm
    async def slow(llm, messages, **kwargs):
        if kwargs.get("kind") == "deliverable":
            entered.set()
            await release.wait()
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(collaboration, "call_llm", slow)
    task = asyncio.create_task(service.run_project_async(project, plan=plan))
    service._runs[project.project_id] = task
    await asyncio.wait_for(entered.wait(), 10)
    service.cancel_project(project.project_id)
    await asyncio.gather(task, return_exceptions=True)
    saved = service.get_project(project.project_id)
    assert saved.status.value == "cancelled"
    assert all(stage["approved_artifact_id"] is None for stage in saved.metadata["departmental"]["stages"])
    assert service.db.find_artifact(project.project_id, "main_deliverable") is None


@pytest.mark.asyncio
async def test_paused_selected_department_member_is_not_silently_dropped(company):
    from ai_company.runtime.company_service import ProjectExecutionError
    service, project, plan = prepare(company)
    service.directory.set_status("researcher", "paused")
    with pytest.raises(ProjectExecutionError, match="unavailable or paused"):
        await service.run_project_async(project, plan=plan)
    saved = service.get_project(project.project_id)
    assert saved.status.value == "failed" and "researcher" in saved.stop_reason


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["unresolved", "truncated"])
async def test_fixed_roster_plans_do_not_silently_accept_invalid_selection(company, monkeypatch, case):
    import ai_company.core.collaboration as module
    from ai_company.core.llm import LLMResponse
    service = company["service"]
    project = service.create_project(goal="A fixed roster project")
    plan = {"team": ["researcher", "missing_specialist"] if case == "unresolved" else ["researcher"], "tasks": []}
    async def reply(*args, **kwargs):
        return LLMResponse(text=json.dumps(plan), provider="mock", model="test", tokens_in=1, tokens_out=1,
                           raw={"choices": [{"finish_reason": "length"}]} if case == "truncated" else {})
    monkeypatch.setattr(module, "call_llm", reply)
    budget = module.BudgetState(max_tokens=100_000)
    # The message must name the actual fault. "Invalid or unstaffed" alone was
    # the reason a real run's failure read as a mystery: six different causes
    # shared one sentence.
    expected = "do not exist" if case == "unresolved" else "cut off by the output limit"
    with pytest.raises(module.ModelRunError, match=expected):
        await service.engine.plan_project(project, project.goal, budget)
    assert budget.turns == 4  # CEO readiness plus two rejected plans


@pytest.mark.asyncio
async def test_a_reviewer_is_told_what_it_demanded_last_round(company, monkeypatch):
    """A reviewer with no memory of its own demands is never satisfiable.

    The live run stopped at Strategy after six rounds with three different
    complaints -- a numeric SCORE constant, a missing blue sky, unclear
    ownership -- each raised by the same reviewer against a revised document.
    It was judging every revision as a first draft.
    """
    import json
    import ai_company.runtime.departmental as module
    from ai_company.models import Evaluation

    service = company["service"]
    project = service.create_project(goal="Build a Mario level", workflow_mode="departmental")
    run = module.DepartmentalRun(service, project, module.BudgetState(max_tokens=100000))
    prompts = []

    async def fake_turn(agent_id, room, instructions, **kwargs):
        prompts.append((agent_id, instructions))
        payload = {"verdict": "request_changes", "findings": ["needs a score constant"],
                   "required_changes": ["state a numeric SCORE constant"],
                   "evidence": "the document does not state a score"}
        class Msg:
            message_id = "m1"
            metadata = {"raw_response": json.dumps(payload)}
            text = "review"
        class Outcome:
            message = Msg()
        return Outcome()

    monkeypatch.setattr(run, "_turn", fake_turn)
    from ai_company.models import Artifact
    artifact = Artifact(project_id=project.project_id, key="k", title="t", author="business_strategist",
                        content="A strategy document about the Mario level. " * 20)

    from ai_company.models import Room
    stage = {"name": "Strategy", "reviews": []}
    review_room = Room(name="Strategy", kind="department", project_id=project.project_id,
                       members=["qa_reviewer", "business_strategist"])
    service.db.save_room(review_room)
    first = await run._review("qa_reviewer", review_room, stage, artifact,
                              lane="quality control", output_truncated=False)
    assert first["verdict"] == "request_changes"
    first_prompt = prompts[-1][1]
    assert "In the previous round you required" not in first_prompt
    assert "AUTHORITATIVE FOUNDER SCOPE" in first_prompt
    assert project.goal in first_prompt
    assert "Do not invent acceptance-row counts" in first_prompt
    assert "optional recommendations in findings, not as blocking required_changes" in first_prompt

    await run._review("qa_reviewer", review_room, stage, artifact,
                      lane="quality control", output_truncated=False,
                      previous_requests=first["required_changes"], revision=2)
    retry_prompt = prompts[-1][1]
    assert "AUTHORITATIVE FOUNDER SCOPE" in retry_prompt
    assert "In the previous round you required exactly these changes" in retry_prompt
    assert "state a numeric SCORE constant" in retry_prompt
    assert "This is revision 2" in retry_prompt
    assert "approve" in retry_prompt


@pytest.mark.asyncio
async def test_finite_round_exhaustion_never_waives_a_reviewer_objection(company, monkeypatch):
    """A budget stop is not a manager override; no rejected work may hand off."""
    from ai_company.core.llm import LLMResponse
    import ai_company.core.collaboration as collaboration

    service, project, plan = prepare(company)
    service.settings.max_rounds = 2
    project.budget["max_rounds"] = 2
    original = collaboration.call_llm
    escalation_calls = []

    async def respond(llm, messages, **kwargs):
        prompt = messages[-1]["content"]
        if (kwargs.get("kind") == "department_review"
                and kwargs.get("agent_id") == "qa_reviewer"
                and "Review the Strategy department" in prompt):
            return LLMResponse(text='{"verdict":"request_changes","findings":["x"],'
                                    '"required_changes":["Add the missing source evidence"],"evidence":""}',
                               provider="mock", model="scripted", tokens_in=1, tokens_out=1)
        if kwargs.get("kind") == "escalation":
            escalation_calls.append(kwargs.get("agent_id"))
            # Even an attempted override response cannot approve unresolved work.
            return LLMResponse(text='{"decision":"approve_with_open_items",'
                                    '"reason":"approve anyway","open_items":["still missing"]}',
                               provider="mock", model="scripted", tokens_in=1, tokens_out=1)
        return await original(llm, messages, **kwargs)

    monkeypatch.setattr(collaboration, "call_llm", respond)
    result = await service.run_project_async(project, plan=plan)

    strategy, *downstream = result.metadata["departmental"]["stages"]
    assert result.status.value == "review"
    assert strategy["attempts"] == 2
    assert strategy["status"] == "needs_revision"
    assert strategy.get("approved_artifact_id") is None
    assert strategy["escalation"]["decision"] == "blocked_unresolved_review"
    assert any("Add the missing source evidence" in item for item in strategy["open_items"])
    assert escalation_calls == []
    assert all(stage["status"] == "pending" for stage in downstream)


@pytest.mark.asyncio
async def test_unlimited_revision_cycle_continues_past_six_until_all_reviewers_approve(company, monkeypatch):
    """The old six-round default must not terminate an explicitly open review loop."""
    from ai_company.core.llm import LLMResponse
    import ai_company.core.collaboration as collaboration

    service, project, plan = prepare(company)
    service.settings.max_rounds = 2
    project.budget["max_rounds"] = -1
    service.settings.max_turns = 1000
    project.budget["max_turns"] = 1000
    original = collaboration.call_llm
    qa_rejections = 0
    producer_prompts = []

    async def respond(llm, messages, **kwargs):
        nonlocal qa_rejections
        prompt = messages[-1]["content"]
        if kwargs.get("kind") == "deliverable" and kwargs.get("agent_id") == "business_strategist":
            producer_prompts.append(prompt)
        if (kwargs.get("kind") == "department_review"
                and kwargs.get("agent_id") == "qa_reviewer"
                and "Review the Strategy department" in prompt):
            qa_rejections += 1
            if qa_rejections <= 6:
                return LLMResponse(text='{"verdict":"request_changes","findings":["one scoped issue"],'
                                        '"required_changes":["Add the missing source evidence"],"evidence":""}',
                                   provider="mock", model="scripted", tokens_in=1, tokens_out=1)
        return await original(llm, messages, **kwargs)

    monkeypatch.setattr(collaboration, "call_llm", respond)
    result = await service.run_project_async(project, plan=plan)

    strategy = result.metadata["departmental"]["stages"][0]
    assert result.status.value == "completed"
    assert qa_rejections == 7
    assert strategy["attempts"] == 7
    assert strategy["status"] == "approved"
    assert len(producer_prompts) >= 7
    assert all("Add the missing source evidence" in prompt for prompt in producer_prompts[1:7])


def test_units_are_ordered_by_what_can_be_done_when_not_by_agent_id():
    """Sorting specialist groups alphabetically put Delivery before Engineering.

    A real run then asked the delivery unit to prove an index.html that nobody
    had written, and it spent six rounds refusing to hand on a phantom build.
    """
    from ai_company.org.departments import department_rank

    order = sorted(
        [("Delivery", "Delivery Manager"), ("Engineering", "Software Engineer"),
         ("Art", "Art Director"), ("Game", "Game Designer"), ("Design", "Designer"),
         ("Finance", "Financial Analyst"), ("Legal", "Counsel")],
        key=lambda pair: department_rank(*pair))
    names = [d for d, _ in order]
    assert names.index("Engineering") < names.index("Delivery"), names
    assert names.index("Art") < names.index("Engineering"), names
    assert names.index("Delivery") < names.index("Finance"), names
    # Case and spacing do not change the answer.
    assert department_rank("ENGINEERING", "") == department_rank("engineering", "")
    assert department_rank("R&D", "engineer") == department_rank("Engineering", "Engineer")
    # A group is ranked by its own department, not by whichever member happens
    # to mention "design": that is how Product once ran before Art.
    for member_role in ("Product Manager", "Product Designer", "Design-minded PM"):
        assert department_rank("Product", member_role) > department_rank("Art", "Art Director")
    # The three lead functions are ahead of the build, not beside the officers.
    assert department_rank("Strategy", "") < department_rank("Game", "")
    assert department_rank("Research", "") < department_rank("Game", "")
    assert department_rank("Quality", "") < department_rank("Game", "")


@pytest.mark.asyncio
async def test_research_is_paid_for_once_per_unit_not_once_per_revision(company, monkeypatch):
    """Six revisions meant six identical research passes, each a model call.

    A revision is about wording and acceptance criteria; the sources have not
    changed. Searching again buys minutes of wall clock and the same pages.
    """
    from ai_company.core.llm import LLMResponse
    import ai_company.core.collaboration as collaboration

    service, project, plan = prepare(company)
    project.budget["max_rounds"] = 3
    service.settings.max_rounds = 3
    original = collaboration.call_llm
    research_calls = []

    async def respond(llm, messages, **kwargs):
        prompt = messages[-1]["content"]
        if kwargs.get("kind", "").startswith("research"):
            research_calls.append(kwargs.get("kind"))
        if kwargs.get("kind") == "department_review" and kwargs.get("agent_id") == "qa_reviewer" \
                and "Review the Strategy department" in prompt:
            return LLMResponse(text='{"verdict":"request_changes","findings":["x"],'
                                    '"required_changes":["tighten it"],"evidence":""}',
                               provider="mock", model="scripted", tokens_in=1, tokens_out=1)
        return await original(llm, messages, **kwargs)

    monkeypatch.setattr(collaboration, "call_llm", respond)
    result = await service.run_project_async(project, plan=plan)
    stage = result.metadata["departmental"]["stages"][0]
    assert stage["attempts"] >= 2, stage["attempts"]
    # Whatever research the unit did, it did it on the first attempt only.
    assert len(research_calls) <= 2, research_calls


@pytest.mark.asyncio
async def test_a_reviewer_is_told_the_deliverable_already_exists_on_disk(company, monkeypatch):
    """A real unit lost six rounds demanding "a real file, not a description".

    The pipeline writes every artifact to disk before review and never said so.
    The reviewer then asked for work that was already done, and could not see
    that it had been.
    """
    import json
    import ai_company.runtime.departmental as module
    from ai_company.models import Artifact, Room

    service = company["service"]
    project = service.create_project(goal="Draw the art", workflow_mode="departmental")
    run = module.DepartmentalRun(service, project, module.BudgetState(max_tokens=100000))
    prompts = []

    async def fake_turn(agent_id, room, instructions, **kwargs):
        prompts.append(instructions)
        payload = {"verdict": "approve", "findings": ["palette is complete"],
                   "required_changes": [], "evidence": "sky #4A90D9 full-frame"}
        class Msg:
            message_id = "m1"
            metadata = {"raw_response": json.dumps(payload)}
        class Outcome:
            message = Msg()
        return Outcome()

    monkeypatch.setattr(run, "_turn", fake_turn)
    artifact = Artifact(project_id=project.project_id, key="art", title="palette", author="auto_artist",
                        content="sky #4A90D9 full-frame\npipe #2FA02F\n")
    written = service.engine._write_artifact_file(artifact)
    assert written and "sky" in open(written, encoding="utf-8").read()
    stage = {"name": "Art", "reviews": [], "artifact_file": written}
    room = Room(name="Art", kind="department", project_id=project.project_id, members=["qa_reviewer"])
    service.db.save_room(room)

    review = await run._review("qa_reviewer", room, stage, artifact,
                               lane="unit review", output_truncated=False)
    assert review["verdict"] == "approve"
    instruction = prompts[-1]
    assert written in instruction
    assert "Do not ask the producer to create the file" in instruction
    assert "exact contiguous quote of at least 200 characters" in instruction
    assert "not only a title, label or heading" in instruction


@pytest.mark.asyncio
async def test_every_reviewer_sees_the_same_draft_in_the_same_round(company, monkeypatch):
    """Reviewers ran in a chain, so faults were discovered one round at a time.

    QA only looked after the unit approved; the manager only after QA. Each
    reviewer therefore met a fresh document and found a fresh fault, and a real
    unit needed six rounds to collect objections that three reviewers could
    have raised in the first. Every objection must still clear the gate; they
    are just collected together now.
    """
    import json
    from ai_company.core.llm import LLMResponse
    import ai_company.core.collaboration as collaboration

    service, project, plan = prepare(company)
    service.settings.max_rounds = 2
    project.budget["max_rounds"] = 2
    original = collaboration.call_llm
    reviewers_seen = []

    async def respond(llm, messages, **kwargs):
        prompt = messages[-1]["content"]
        if kwargs.get("kind") == "department_review" and "Review the Strategy department" in prompt:
            reviewers_seen.append(kwargs.get("agent_id"))
            return LLMResponse(text='{"verdict":"request_changes","findings":["x"],'
                                    '"required_changes":["one fix"],"evidence":""}',
                               provider="mock", model="scripted", tokens_in=1, tokens_out=1)
        return await original(llm, messages, **kwargs)

    monkeypatch.setattr(collaboration, "call_llm", respond)
    await service.run_project_async(project, plan=plan)

    # In the first round the unit reviewer, quality control and the manager all
    # looked, not just the first of them.
    first_round = reviewers_seen[:3]
    assert len(set(first_round)) == 3, first_round
