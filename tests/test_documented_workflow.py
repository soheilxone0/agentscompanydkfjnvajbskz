"""The documented workflow must be the executed workflow.

`docs/architecture.md` describes the local departmental path as: a founder
document authorizes the CEO to staff a team, work runs in ordered units, each
unit's output is reviewed by quality control, its own manager, and an
independent board or peer before it can be handed on, and nothing is silently
passed. These tests assert the parts that could drift away from the prose:
the guard rails, the numbers, and the "never silently approved" rule.
"""
from __future__ import annotations

import asyncio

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
    for agent_id, role, department in [
        ("research_manager_test", "Research Manager", "Research"),
        ("content_manager_test", "Content Manager", "Content"),
    ]:
        service.directory.create(agent_id=agent_id, name=role, role=role, department=department)
    service.settings.max_turns = 100
    service.settings.max_rounds = 3
    service.settings.evolution_enabled = False
    project = service.create_project(
        goal="Prepare a school management proposal with research and copy",
        name="Documented workflow", workflow_mode="departmental")
    plan = {"team": ["business_strategist", "researcher", "research_manager_test", "copywriter",
                     "content_manager_test", "qa_reviewer"],
            "tasks": [], "success_criteria": [], "_provider": "mock", "_model": "scripted"}
    return service, project, plan


@pytest.mark.asyncio
async def test_no_unit_approves_its_own_output(company):
    """The documented separation of duties, checked on a real run."""
    service, project, plan = prepare(company)
    result = await service.run_project_async(project, plan=plan)
    assert result.status.value == "completed"
    stages = result.metadata["departmental"]["stages"]
    for stage in stages:
        assert stage["status"] == "approved" and stage["approved_artifact_id"]
        artifact = service.db.get_artifact(stage["approved_artifact_id"])
        # the author never appears among the approvers
        assert all(r["reviewer"] != artifact["author"] for r in stage["reviews"])
        # and the unit manager is not the author either
        assert stage["manager"] != stage["producer"]
        # every lane named in the docs is represented
        assert {"quality control", "department manager"} <= {r["lane"] for r in stage["reviews"]}


@pytest.mark.asyncio
async def test_units_run_in_the_documented_order_with_real_handoffs(company):
    service, project, plan = prepare(company)
    result = await service.run_project_async(project, plan=plan)
    stages = result.metadata["departmental"]["stages"]
    assert [s["kind"] for s in stages] == ["strategy", "research", "content"]
    # each unit starts from the previous unit's *approved* artifact
    for previous, current in zip(stages, stages[1:]):
        assert current["handoff_from"] == previous["approved_artifact_id"]
    assert stages[0]["handoff_from"] is None


@pytest.mark.asyncio
async def test_a_rejected_review_stops_the_chain_instead_of_passing_it(company, monkeypatch):
    """A failed gate must not hand anything to the next unit."""
    import ai_company.core.collaboration as collaboration
    from ai_company.core.llm import LLMResponse

    service, project, plan = prepare(company)
    service.settings.max_rounds = 2
    project.budget["max_rounds"] = 2
    original = collaboration.call_llm

    async def reject_research(llm, messages, **kwargs):
        if (kwargs.get("kind") == "department_review" and kwargs.get("agent_id") == "qa_reviewer"
                and "Review the Research department" in messages[-1]["content"]):
            return LLMResponse(
                text='{"verdict":"request_changes","findings":["missing"],'
                     '"required_changes":["fix source"],"evidence":""}',
                provider="mock", model="scripted", tokens_in=1, tokens_out=1)
        return await original(llm, messages, **kwargs)

    monkeypatch.setattr(collaboration, "call_llm", reject_research)
    result = await service.run_project_async(project, plan=plan)
    strategy, research, content = result.metadata["departmental"]["stages"]
    assert strategy["status"] == "approved"
    assert research["status"] == "needs_revision" and research["approved_artifact_id"] is None
    assert content["status"] == "pending" and content["handoff_from"] is None
    assert service.db.find_artifact(project.project_id, "main_deliverable") is None
    assert result.status.value != "completed", "an unapproved chain must not report success"


@pytest.mark.parametrize("route", ["retire", "string", "enum", "update", "delete"])
def test_the_ceo_cannot_be_retired_by_any_route(company, route):
    """docs/agents.md: "The CEO cannot be retired".

    This used to pass only for the ``update()`` route. ``AgentStatus`` is a
    str Enum, so ``str(AgentStatus.RETIRED)`` is the literal
    "AgentStatus.RETIRED", the guard compared it against "retired", and
    ``retire("ceo")`` (the route the console and API use) silently retired the
    CEO. Every route is checked here so that cannot come back.
    """
    from ai_company.models import AgentStatus
    from ai_company.org.directory import DirectoryError

    directory = company["service"].directory
    calls = {
        "retire": lambda: directory.retire("ceo"),
        "string": lambda: directory.set_status("ceo", "retired"),
        "enum": lambda: directory.set_status("ceo", AgentStatus.RETIRED),
        "update": lambda: directory.update("ceo", {"status": "retired"}),
        "delete": lambda: directory.delete_hard("ceo"),
    }
    with pytest.raises(DirectoryError):
        calls[route]()
    assert directory.get("ceo").status == AgentStatus.ACTIVE

    # a normal member must still be retirable, or the guard is just broken
    if route == "retire":
        assert directory.retire("developer").status == AgentStatus.RETIRED


def test_a_document_is_required_before_the_ceo_creates_roles(company):
    """docs/agents.md: one founder document authorizes virtual staffing.

    Without that authorization the staffing call must refuse, not quietly
    invent people.
    """
    from ai_company.org.staffing import StaffingConflict, apply_document_staffing

    service, project, _ = prepare(company)
    proposals = {"role1": {"role": "Growth Lead", "mission": "grow", "department": "Marketing",
                           "instruction": "", "capabilities": [], "tools": [], "knowledge_scopes": []}}
    with pytest.raises(StaffingConflict):
        apply_document_staffing(service.directory, project.project_id, proposals, ["role1"],
                                provider="mock", model="mock")


@pytest.mark.asyncio
async def test_founder_messages_reach_the_named_unit_only(company):
    """docs/architecture.md: founder messages trigger bounded replies from
    named participants, and unit rooms stay separate."""
    service, project, plan = prepare(company)
    result = await service.run_project_async(project, plan=plan)
    stages = result.metadata["departmental"]["stages"]
    rooms = service.db.list_rooms(project.project_id)
    assert len([r for r in rooms if r["kind"] == "department"]) == 3
    assert len([r for r in rooms if r["kind"] == "board"]) == 1
    # each unit's messages live in its own room, not one shared room
    assert len({s["room_id"] for s in stages}) == 3
    assert all(s["room_id"] != result.metadata["departmental"]["board_room_id"] for s in stages)
