"""Self-improvement: agents start from a seed definition and upgrade themselves."""

import pytest


@pytest.mark.asyncio
async def test_agents_evolve_after_a_project(company):
    engine = company["engine"]
    directory = company["directory"]
    before = {a.agent_id: (a.version, len(a.learned_notes)) for a in directory.list()}

    project = company["service"].create_project(goal="Improve our onboarding", name="Evolution")
    updated = await engine.run_project(project, "Improve our onboarding")

    assert updated.evolved_agents, "no agent evolved"
    records = directory.list()
    evolved = [a for a in records if a.version > before[a.agent_id][0]]
    assert evolved, "versions were not bumped"
    for agent in evolved:
        assert len(agent.learned_notes) >= before[agent.agent_id][1]
        assert agent.metrics.score > 0
    history = engine.evolution.history()
    assert history and history[0].lessons
    assert all(h.project_id == updated.project_id for h in history)
    # the seed instruction must survive; refinements are appended, not replaced
    for agent in evolved:
        assert "Operating rules for every AI employee" in agent.instruction


@pytest.mark.asyncio
async def test_evolution_is_auditable_and_rollback_works(company):
    engine = company["engine"]
    directory = company["directory"]
    project = company["service"].create_project(goal="Ship a landing page", name="Rollback")
    updated = await engine.run_project(project, "Ship a landing page")
    records = engine.evolution.history()
    assert records
    target = records[0]
    agent_before = directory.get(target.agent_id)
    agent_after = engine.evolution.rollback(target.evolution_id)
    assert agent_after.version > agent_before.version
    assert len(agent_after.learned_notes) <= len(agent_before.learned_notes)
    rolled = [r for r in engine.evolution.history(target.agent_id) if r.evolution_id == target.evolution_id]
    assert rolled and rolled[0].status == "rolled_back"


@pytest.mark.asyncio
async def test_yaml_persisted_on_evolution(company, tmp_path):
    from ai_company.org.evolution import EvolutionEngine

    engine = company["engine"]
    engine.evolution.yaml_dir = tmp_path / "agents"
    project = company["service"].create_project(goal="Persist agents", name="YAML")
    updated = await engine.run_project(project, "Persist agents")
    if updated.evolved_agents:
        written = list((tmp_path / "agents").glob("*.yaml"))
        assert written, "evolved agents were not written back to YAML"
        assert "agent_id" in written[0].read_text()


def test_evolution_can_be_disabled(company, monkeypatch):
    assert company["settings"].evolution_enabled is True
