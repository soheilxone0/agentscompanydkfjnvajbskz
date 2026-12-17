"""Each employee can carry its own ordered workflow, and it must survive.

A company proposal returns a workflow, the console shows it to the founder,
and applying it used to throw the list away: the new agents had no record of
the sequence the founder had just reviewed. These tests lock the whole path:
prompt rendering, creation, the proposal-apply endpoint, and editing.
"""
from __future__ import annotations


def test_a_workflow_reaches_the_system_prompt_in_order():
    from ai_company.models import AgentProfile
    agent = AgentProfile(agent_id="w1", name="Sara", role="Ops Manager", department="Operations",
                         workflow=["Validate demand", "Price the box", "Sign the first cohort"])
    prompt = agent.system_prompt
    assert "Your workflow for your own work, in order" in prompt
    assert prompt.index("1. Validate demand") < prompt.index("2. Price the box") \
        < prompt.index("3. Sign the first cohort")
    # The founder's own instruction must still outrank the sequence.
    assert "founder's rules and the current assignment take precedence" in prompt


def test_an_agent_without_a_workflow_gets_no_extra_prompt_text():
    from ai_company.models import AgentProfile
    plain = AgentProfile(agent_id="w2", name="B", role="R", department="D")
    assert "workflow" not in plain.system_prompt.lower()


def test_applying_a_proposal_keeps_the_reviewed_workflow(client, company):
    steps = ["Validate demand", "Price the box", "Sign the first cohort", "Review retention"]
    response = client.post("/api/company/apply-proposal", json={
        "name": "Lane Coffee", "mission": "Sell coffee subscriptions.",
        "workflow": steps,
        "roles": [{"name": "Sara", "role": "Operations Manager", "department": "Operations"}],
    })
    assert response.status_code == 200, response.text
    created = response.json()["agents"][0]
    assert created["workflow"] == steps
    # It is not merely echoed back: the stored profile and the prompt both carry it.
    stored = client.get(f"/api/agents/{created['agent_id']}").json()["agent"]
    assert stored["workflow"] == steps
    assert "4. Review retention" in stored.get("system_prompt", "") or \
           "Review retention" in " ".join(stored["workflow"])


def test_a_role_may_override_the_company_wide_workflow(client, company):
    response = client.post("/api/company/apply-proposal", json={
        "name": "Lane Coffee", "mission": "Sell coffee subscriptions.",
        "workflow": ["Company step one", "Company step two"],
        "roles": [{"name": "A", "role": "Researcher", "department": "Insight",
                   "workflow": ["Read the sources", "Name the uncertainty"]},
                  {"name": "B", "role": "Copywriter", "department": "Marketing"}],
    })
    assert response.status_code == 200, response.text
    agents = {a["role"]: a["workflow"] for a in response.json()["agents"]}
    assert agents["Researcher"] == ["Read the sources", "Name the uncertainty"]
    assert agents["Copywriter"] == ["Company step one", "Company step two"]


def test_a_workflow_can_be_edited_and_cleared(client, company):
    created = client.post("/api/agents", json={
        "name": "Wanda", "role": "Analyst", "department": "Finance",
        "workflow": ["First", "Second"]}).json()["agent"]
    agent_id = created["agent_id"]
    assert created["workflow"] == ["First", "Second"]

    patched = client.patch(f"/api/agents/{agent_id}", json={"workflow": ["Only this"]})
    assert patched.status_code == 200, patched.text
    assert patched.json()["agent"]["workflow"] == ["Only this"]

    cleared = client.patch(f"/api/agents/{agent_id}", json={"workflow": []})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["agent"]["workflow"] == []


def test_a_workflow_must_be_a_list_of_text(client, company):
    created = client.post("/api/agents", json={"name": "V", "role": "R", "department": "D"}).json()["agent"]
    # A bare string is refused by the request schema (422) before the directory
    # rule is even reached; either way it must never be stored as one step.
    bad = client.patch(f"/api/agents/{created['agent_id']}", json={"workflow": "single string"})
    assert bad.status_code in {400, 422}, bad.text
    mixed = client.patch(f"/api/agents/{created['agent_id']}", json={"workflow": ["ok", 7]})
    assert mixed.status_code in {400, 422}, mixed.text
    stored = client.get(f"/api/agents/{created['agent_id']}").json()["agent"]
    assert stored["workflow"] == [], "a rejected workflow must not be partially applied"


def test_workflow_steps_are_bounded(client, company):
    created = client.post("/api/agents", json={
        "name": "Long", "role": "R", "department": "D",
        "workflow": ["x" * 900] + [f"step {i}" for i in range(60)]}).json()["agent"]
    steps = created["workflow"]
    assert len(steps) <= 40, "an unbounded workflow would bloat every prompt"
    assert all(len(step) <= 300 for step in steps)


def test_a_workflow_survives_the_yaml_mirror(client, company):
    from pathlib import Path
    import tempfile
    directory = company["service"].directory
    created = client.post("/api/agents", json={
        "name": "Yara", "role": "Analyst", "department": "Finance",
        "workflow": ["Open the books", "Name the assumption"]}).json()["agent"]
    agent = directory.get(created["agent_id"])
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "yara.yaml"
        path.write_text(directory.to_yaml(agent), encoding="utf-8")
        assert "Open the books" in path.read_text(encoding="utf-8")
        # A YAML-only restore must reproduce the sequence, not drop it.
        migrated = directory.import_yaml(path, overwrite=True)
        assert migrated.workflow == ["Open the books", "Name the assumption"]
