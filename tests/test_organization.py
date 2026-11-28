"""Organization: roster, CRUD, org chart, model configuration, YAML round-trip."""

from ai_company.models import AgentStatus, ModelConfig


def test_founding_roster_has_ceo_and_specialists(company):
    agents = company["directory"].list()
    ids = {a.agent_id for a in agents}
    assert "ceo" in ids
    expected = {
        "business_strategist", "researcher", "product_manager", "ux_designer",
        "software_architect", "developer", "copywriter", "marketing_specialist",
        "financial_analyst", "qa_reviewer", "project_manager", "legal_risk",
    }
    assert expected <= ids
    assert len(agents) >= 13
    ceo = company["directory"].get_ceo()
    assert ceo.is_ceo and ceo.reports_to is None
    assert all(a.instruction for a in agents), "every agent needs a seed instruction"


def test_org_chart_and_reporting_lines(company):
    summary = company["directory"].org_summary()
    assert "Executive" in summary["departments"]
    assert summary["reporting_lines"]["developer"] == "ceo"
    assert summary["founder"]["authority"].startswith("final approval")


def test_create_update_pause_and_retire_agent(company):
    directory = company["directory"]
    agent = directory.create(
        agent_id="growth_hacker", name="Tara", role="Growth Hacker", department="Marketing",
        capabilities=["growth loops"], knowledge_scopes=["shared", "marketing"],
        model={"provider": "mock", "model": "company-mock-1", "temperature": 0.2},
    )
    assert agent.agent_id == "growth_hacker"
    assert agent.model.provider == "mock" and agent.model.temperature == 0.2

    updated = directory.update("growth_hacker", {"mission": "Find one repeatable growth loop."})
    assert updated.mission == "Find one repeatable growth loop."

    paused = directory.set_status("growth_hacker", AgentStatus.PAUSED)
    assert paused.status == AgentStatus.PAUSED
    retired = directory.retire("growth_hacker")
    assert retired.status == AgentStatus.RETIRED
    assert "growth_hacker" not in {a.agent_id for a in directory.list()}


def test_ceo_cannot_be_deleted(company):
    import pytest

    from ai_company.org.directory import DirectoryError

    with pytest.raises(DirectoryError):
        company["directory"].delete_hard("ceo")


def test_agent_yaml_round_trip(company, tmp_path):
    directory = company["directory"]
    original = directory.get("researcher")
    path = tmp_path / "researcher.yaml"
    path.write_text(directory.to_yaml(original), encoding="utf-8")
    directory.update("researcher", {"mission": "temporary"})
    restored = directory.import_yaml(path, overwrite=True)
    assert restored.mission == original.mission
    assert restored.agent_id == "researcher"


def test_per_agent_model_can_be_overridden(company):
    directory = company["directory"]
    directory.update("ceo", {"model": ModelConfig(provider="openai-compatible",
                                                  model="llama3.1:8b",
                                                  base_url="http://localhost:11434/v1").model_dump()})
    ceo = directory.get("ceo")
    assert ceo.model.base_url.endswith("/v1")
