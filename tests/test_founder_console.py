"""End-to-end contracts for the founder console and real provider plumbing.

Remote services are replaced by HTTP-level test servers; they are never presented
as evidence that a live external provider or Ollama is available.
"""
import asyncio
import json
import os

import httpx
import pytest


def _mock_http(monkeypatch, handler):
    original = httpx.AsyncClient

    def scripted(request):
        # Exercise the real HTTP adapter and preserve each test's observations,
        # while supplying a valid simulated assessment for the new cold gate.
        # Deliberate provider failures still pass through unchanged.
        response = handler(request)
        if request.method != "POST" or not request.url.path.endswith("/chat/completions") or response.status_code >= 400:
            return response
        body = json.loads(request.content)
        prompt = body["messages"][-1]["content"]
        from ai_company.core.llm import MockLLM
        if "[[TASK:readiness_answer]]" in prompt:
            answer = MockLLM._readiness_answer(prompt)
        elif "[[TASK:readiness_review]]" in prompt:
            answer = MockLLM._readiness_review(prompt)
        else:
            return response
        payload = response.json()
        payload["choices"][0]["message"]["content"] = answer
        return httpx.Response(response.status_code, json=payload)

    transport = httpx.MockTransport(scripted)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: original(*a, transport=transport, **kw))


def _auth(company):
    company["settings"].require_founder_token = True
    company["settings"].founder_token = "test-owner-only"
    return {"X-Founder-Token": "test-owner-only"}


def test_shared_and_per_agent_keys_reach_real_http_adapter_without_leaks(client, company, monkeypatch):
    seen = []
    def handler(request):
        seen.append((str(request.url), request.headers.get("authorization"), json.loads(request.content)))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"content":"Connected successfully", "intent":"answer"}'}}],
                                         "usage": {"prompt_tokens": 12, "completion_tokens": 7}})
    _mock_http(monkeypatch, handler)
    headers = _auth(company)
    shared = "shared-credential-not-for-logs"
    personal = "personal-credential-not-for-logs"
    result = client.put("/api/model/shared", headers=headers, json={"provider":"ollama", "model":"llama3.1:8b",
                         "base_url":"http://model-server:11434/v1", "api_key":shared, "apply_to_all":False})
    assert result.status_code == 200, result.text
    assert shared not in result.text
    assert client.post("/api/model/test", headers=headers, json={}).json()["ok"]
    assert seen[-1][0] == "http://model-server:11434/v1/chat/completions"
    assert seen[-1][1] == f"Bearer {shared}"
    assert seen[-1][2]["model"] == "llama3.1:8b"

    patched = client.patch("/api/agents/researcher/settings", headers=headers,
                           json={"api_key":personal, "creativity":0.8})
    assert patched.status_code == 200, patched.text
    assert personal not in patched.text
    answer = client.post("/api/consult", headers=headers, json={"agent_id":"researcher", "question":"Please respond"})
    assert answer.status_code == 200, answer.text
    assert seen[-1][1] == f"Bearer {personal}"
    assert seen[-1][2]["temperature"] == 1.6
    assert seen[-1][2]["model"] == "llama3.1:8b"
    assert client.post("/api/model/test", headers=headers, json={"agent_id":"ceo"}).json()["ok"]
    assert seen[-1][1] == f"Bearer {shared}"
    detail = client.get("/api/agents/researcher", headers=headers)
    assert personal not in detail.text and shared not in detail.text
    assert detail.json()["usage"]["tokens_in"] == 36  # two readiness calls plus consultation
    assert detail.json()["readiness"]["ready"] is True
    ciphertext = b"".join(bytes(row["ciphertext"]) for row in company["service"].db.query("SELECT ciphertext FROM credentials"))
    assert shared.encode() not in ciphertext and personal.encode() not in ciphertext
    assert (company["settings"].data_dir / ".vault.key").stat().st_mode & 0o077 == 0
    yaml = client.get("/api/agents/researcher/yaml", headers=headers).text
    assert shared not in yaml and personal not in yaml
    # Clearing an agent key makes it inherit the shared key.
    client.patch("/api/agents/researcher/settings", headers=headers, json={"clear_api_key":True})
    assert client.post("/api/model/test", headers=headers, json={"agent_id":"researcher"}).json()["ok"]
    assert seen[-1][1] == f"Bearer {shared}"


def test_credentials_require_auth_and_all_company_reads_are_protected(client, company):
    assert client.put("/api/model/shared", json={"provider":"openai-compatible", "model":"m", "api_key":"secret"}).status_code == 403
    assert client.patch("/api/agents/researcher/settings", json={"api_key":"secret"}).status_code == 403
    headers = _auth(company)
    assert client.get("/api/dashboard").status_code == 403
    assert client.get("/api/knowledge").status_code == 403
    assert client.get("/api/stream").status_code == 403
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/dashboard", headers=headers).status_code == 200
    assert client.post("/api/auth/session", headers=headers, json={"hours":1}).status_code == 200


def test_connection_errors_are_visible_and_do_not_become_mock(client, company, monkeypatch, caplog):
    # A provider may echo sensitive information in an error body. Only expose
    # the useful status category in API responses, project events and logs.
    sensitive = "unexpected-private-provider-response"
    def handler(request):
        return httpx.Response(401, json={"error": sensitive})
    _mock_http(monkeypatch, handler)
    assert client.put("/api/model/shared", json={"provider":"ollama", "model":"real-model", "base_url":"http://llm:11434/v1"}).status_code == 200
    check = client.post("/api/model/test", json={}).json()
    assert check["ok"] is False and check["simulated"] is False and check["error"] == "HTTP 401"
    proposal = client.post("/api/company/propose", json={"description": "A small research company"})
    # The CEO's readiness gate now fails before a company proposal is attempted.
    assert proposal.status_code == 409 and "HTTP 401" in proposal.text and sensitive not in proposal.text
    project = client.post("/api/projects", json={"goal":"This should fail honestly", "run":False}).json()["project"]
    response = client.post(f"/api/projects/{project['project_id']}/run?background=false")
    assert response.status_code == 502 and sensitive not in response.text
    report = client.get(f"/api/projects/{project['project_id']}").json()
    assert report["project"]["status"] == "failed"
    assert "HTTP 401" in report["project"]["stop_reason"]
    assert sensitive not in json.dumps(report) and sensitive not in caplog.text
    assert not report["artifacts"]


def test_company_proposal_requires_confirmation_and_custom_roles_join_project(client, company, monkeypatch):
    proposal = {"name":"Research Lab", "mission":"Research local markets", "analysis":"Evidence first",
                "roles":[{"name":"Amin", "role":"Community researcher", "department":"Insight",
                          "mission":"Interview the community", "instruction":"Cite sources"}],
                "workflow":["Research", "Review"], "goals":["Cite a source"]}
    def handler(request):
        return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(proposal)}}],
                                         "usage":{"prompt_tokens":20,"completion_tokens":30}})
    _mock_http(monkeypatch, handler)
    client.put("/api/model/shared", json={"provider":"openai-compatible", "model":"test", "base_url":"http://model/v1"})
    before = client.get("/api/agents").json()["count"]
    result = client.post("/api/company/propose", json={"description":"A research company serving local markets"})
    assert result.status_code == 200, result.text
    assert result.json()["simulated"] is False
    assert result.json()["proposal"]["roles"][0]["role"] == "Community researcher"
    assert client.get("/api/agents").json()["count"] == before
    applied = client.post("/api/company/apply-proposal", json={"name":proposal["name"], "mission":proposal["mission"],
                          "roles":proposal["roles"]}).json()
    new_id = applied["agents"][0]["agent_id"]
    assert "Operating rules" in applied["agents"][0]["instruction"]
    assert client.get("/api/agents").json()["count"] == before + 1
    client.put("/api/model/shared", json={"provider":"mock", "model":"company-mock-1"})
    project = client.post("/api/projects", json={"goal":"Investigate local communities", "team":[new_id], "run":False}).json()["project"]
    finished = client.post(f"/api/projects/{project['project_id']}/run?background=false").json()["project"]
    messages = client.get(f"/api/projects/{project['project_id']}/messages").json()["messages"]
    assert new_id in finished["team"]
    assert any(m["sender_id"] == new_id for m in messages)
    assert any(m.get("metadata", {}).get("kind") == "plan" for m in messages)
    assert any(t["owner"] == new_id for t in finished["workflow"])


def test_rubric_requires_complete_evidence_and_weighted_scores():
    from ai_company.core.evaluation import grade_goals, normalize_goals
    goals = normalize_goals([{"name":"Accuracy", "weight":3, "threshold":7}, {"name":"Clarity", "weight":1, "threshold":5}])
    scores, overall, passed = grade_goals(goals, {"criteria_scores":[{"id":"criterion_1", "score":8, "evidence":"cited paragraph"},
                                                                    {"id":"criterion_2", "score":6, "evidence":"clear owners"}]})
    assert passed and overall == 7.5 and len(scores) == 2
    _, overall, passed = grade_goals(goals, {"criteria_scores":[{"id":"criterion_1", "score":10, "evidence":""}]})
    assert overall is None and not passed
    with pytest.raises(ValueError):
        normalize_goals([{"name":"Bad", "weight":-1}])


def test_project_criteria_and_evaluations_are_recorded(client):
    project = client.post("/api/projects", json={"goal":"Build an evidence-based plan", "goals":[
        {"name":"Every claim has evidence", "weight":3, "threshold":7},
        {"name":"Owners are identified", "weight":1, "threshold":7}], "run":False}).json()["project"]
    pid = project["project_id"]
    result = client.post(f"/api/projects/{pid}/run?background=false")
    assert result.status_code == 200, result.text
    report = client.get(f"/api/projects/{pid}/report").json()
    assert len(report["project"]["goals"]) == 2
    assert report["evaluations"]
    evaluation = report["evaluations"][0]
    assert evaluation["simulated"] is True
    assert [s["name"] for s in evaluation["scores"]] == ["Every claim has evidence", "Owners are identified"]
    assert evaluation["overall"] is not None
    assert all(s["evidence"] for s in evaluation["scores"])
    for task in report["tasks"]:
        if task["status"] == "approved":
            assert task["review_notes"] and task["review_notes"][-1]["verdict"] == "approve"


@pytest.mark.asyncio
async def test_pausing_in_flight_does_not_get_overwritten(company, monkeypatch):
    from ai_company.core import collaboration as module
    from ai_company.core.collaboration import BudgetState, GuardrailError
    from ai_company.core.llm import LLMResponse
    from ai_company.models import Room
    entered, release = asyncio.Event(), asyncio.Event()
    class SlowModel:
        async def chat(self, *args, **kwargs):
            entered.set(); await release.wait()
            return LLMResponse(text='{"content":"Done", "intent":"answer"}', provider="test", model="slow")
    monkeypatch.setattr(module, "build_llm", lambda *a, **kw: SlowModel())
    service, engine = company["service"], company["engine"]
    project = service.create_project(goal="Check pause behavior")
    room = Room(name="test", project_id=project.project_id)
    service.db.save_room(room)
    agent = company["directory"].get("researcher")
    job = asyncio.create_task(engine.run_turn(agent, project, room, instructions="work", round_no=1, budget=BudgetState()))
    await entered.wait()
    company["directory"].set_status("researcher", "paused")
    release.set()
    with pytest.raises(GuardrailError, match="no longer active"):
        await job
    assert company["directory"].get("researcher").status == "paused"
    assert not service.db.list_project_agent_messages(project.project_id, "researcher")
    with pytest.raises(GuardrailError):
        await engine.run_turn(agent, project, room, instructions="work again", round_no=2, budget=BudgetState())


def test_multiple_http_sources_are_read_for_only_authorized_agent(client, company, monkeypatch):
    requests = []
    def handler(request):
        requests.append((str(request.url), request.headers.get("authorization"), request.content))
        if request.url.host == "sales":
            return httpx.Response(200, text="Sales source reports 123 orders")
        if request.url.host == "inventory":
            return httpx.Response(200, text="Inventory source reports 42 items")
        return httpx.Response(200, json={"choices":[{"message":{"content":'{"content":"I used the sources", "intent":"answer"}'}}]})
    _mock_http(monkeypatch, handler)
    headers = _auth(company)
    client.put("/api/model/shared", headers=headers, json={"provider":"openai-compatible", "model":"test", "base_url":"http://model/v1"})
    one = client.post("/api/integrations", headers=headers, json={"name":"Sales", "url":"http://sales/report", "allowed_agents":["researcher"], "api_key":"app-secret"})
    two = client.post("/api/integrations", headers=headers, json={"name":"Inventory", "url":"http://inventory/report", "allowed_agents":["researcher"]})
    assert one.status_code == two.status_code == 200
    assert "app-secret" not in one.text
    assert client.post(f"/api/integrations/{one.json()['integration']['app_id']}/test", headers=headers).json()["ok"]
    response = client.post("/api/consult", headers=headers, json={"agent_id":"researcher", "question":"Summarize sales and inventory"})
    assert response.status_code == 200, response.text
    assert len(response.json()["message"]["metadata"]["app_sources"]) == 2
    assert any(url.startswith("http://sales/") and auth == "Bearer app-secret" for url,auth,_ in requests)
    model_call = next(body for url,_,body in reversed(requests) if url.startswith("http://model/"))
    prompt = json.loads(model_call)["messages"][-1]["content"]
    assert "123 orders" in prompt and "42 items" in prompt and "app-secret" not in prompt
    requests.clear()
    client.post("/api/consult", headers=headers, json={"agent_id":"developer", "question":"Check data"})
    assert not any(url.startswith(("http://sales/", "http://inventory/")) for url,_,_ in requests)


def test_two_thousand_private_documents_import_and_retrieval(client):
    docs = [{"title":f"Document {i}", "text":f"Knowledge record {i} unique_term_{i}", "scope":"agent:researcher"}
            for i in range(2000)]
    response = client.post("/api/knowledge/import", json={"documents":docs})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["imported"] == 2000 and not result["failed"]
    assert result["stats"]["documents"] >= 2000
    mine = client.get("/api/knowledge/search", params={"q":"unique_term_1999", "agent_id":"researcher", "top_k":5}).json()["hits"]
    other = client.get("/api/knowledge/search", params={"q":"unique_term_1999", "scope":"agent:researcher", "agent_id":"developer", "top_k":5}).json()["hits"]
    assert any(h["title"] == "Document 1999" for h in mine)
    assert not any(h["scope"] == "agent:researcher" for h in other)


def test_agent_ids_cannot_escape_the_agent_directory(client):
    bad = client.post("/api/agents", json={"agent_id":"../../escape", "name":"Bad", "role":"Bad"})
    assert bad.status_code == 400


def test_model_keys_are_never_inherited_across_provider_or_endpoint(client, company, monkeypatch):
    """Keys are bound to the destination, including a later config change."""
    seen = []
    def handler(request):
        seen.append((str(request.url), request.headers.get('authorization'), request.headers.get('x-api-key')))
        return httpx.Response(200, json={'choices': [{'message': {'content': 'OK'}}],
                                         'usage': {'prompt_tokens': 1, 'completion_tokens': 1}})
    _mock_http(monkeypatch, handler)
    settings = company['settings']
    settings.llm_provider = 'openai-compatible'
    settings.llm_base_url = 'https://environment.example/v1'
    settings.llm_api_key = 'env-secret'
    headers = _auth(company)
    shared = {'provider': 'openai-compatible', 'model': 'm', 'base_url': 'https://shared.example/v1', 'apply_to_all': False}
    assert client.put('/api/model/shared', headers=headers, json={**shared, 'api_key': 'shared-secret'}).status_code == 200
    assert client.post('/api/model/test', headers=headers, json={}).json()['ok']
    assert seen[-1][1] == 'Bearer shared-secret'

    # Different URL, same provider: neither the shared nor environment key travels.
    assert client.patch('/api/agents/researcher/settings', headers=headers,
                        json={'base_url': 'https://agent.example/v1'}).status_code == 200
    assert client.post('/api/model/test', headers=headers, json={'agent_id': 'researcher'}).json()['ok']
    assert seen[-1][0].startswith('https://agent.example/') and seen[-1][1:] == (None, None)
    # Different provider: a missing key fails locally, not by forwarding another provider's key.
    assert client.patch('/api/agents/researcher/settings', headers=headers,
                        json={'provider': 'anthropic', 'base_url': 'https://other.example/v1'}).status_code == 200
    previous = len(seen)
    failed = client.post('/api/model/test', headers=headers, json={'agent_id': 'researcher'})
    assert failed.status_code == 400 and len(seen) == previous

    # An explicitly saved agent key works at its bound destination, not after a change.
    assert client.patch('/api/agents/researcher/settings', headers=headers,
                        json={'provider': 'openai-compatible', 'base_url': 'https://agent.example/v1',
                              'api_key': 'personal-secret'}).status_code == 200
    assert client.post('/api/model/test', headers=headers, json={'agent_id': 'researcher'}).json()['ok']
    assert seen[-1][1] == 'Bearer personal-secret'
    assert client.patch('/api/agents/researcher/settings', headers=headers,
                        json={'base_url': 'https://changed.example/v1'}).status_code == 200
    previous = len(seen)
    failed = client.post('/api/model/test', headers=headers, json={'agent_id': 'researcher'})
    assert failed.status_code == 400 and 're-enter' in failed.text and len(seen) == previous

    # A shared key cannot follow the company to a different endpoint either.
    assert client.put('/api/model/shared', headers=headers,
                      json={**shared, 'base_url': 'https://new-shared.example/v1'}).status_code == 200
    previous = len(seen)
    failed = client.post('/api/model/test', headers=headers, json={})
    assert failed.status_code == 400 and 're-enter' in failed.text and len(seen) == previous
    assert client.put('/api/model/shared', headers=headers,
                      json={**shared, 'base_url': 'https://new-shared.example/v1', 'api_key': 'new-secret'}).status_code == 200
    assert client.post('/api/model/test', headers=headers, json={}).json()['ok']
    assert seen[-1][1] == 'Bearer new-secret'


def test_environment_model_key_is_bound_and_unbound_legacy_vault_keys_fail_closed(company):
    from ai_company.core.llm import build_llm, resolve_model_config
    from ai_company.core.vault import Vault, VaultError
    from ai_company.models import ModelConfig
    settings, db = company['settings'], company['service'].db
    settings.llm_provider, settings.llm_base_url, settings.llm_api_key = (
        'openai-compatible', 'https://env.example/v1', 'environment-secret')
    cfg = resolve_model_config(settings)
    assert build_llm(settings, cfg, db=db).api_key == 'environment-secret'
    cfg = resolve_model_config(settings, ModelConfig(base_url='https://elsewhere.example/v1'))
    assert build_llm(settings, cfg, db=db).api_key == ''
    cfg = resolve_model_config(settings, ModelConfig(provider='anthropic', base_url='https://other.example/v1'))
    with pytest.raises(ValueError, match='requires an API key'):
        build_llm(settings, cfg, db=db)
    vault = Vault(settings, db)
    vault.put('company', 'legacy-unbound-secret')  # pre-binding ciphertext
    cfg = resolve_model_config(settings, company={'default_model': {'api_key_ref': 'company'}})
    with pytest.raises(VaultError, match='re-enter'):
        build_llm(settings, cfg, db=db)


def test_openai_compatible_provider_requires_an_explicit_base_url(company):
    from ai_company.core.llm import build_llm
    from ai_company.models import ModelConfig
    with pytest.raises(ValueError, match='base URL'):
        build_llm(company['settings'], ModelConfig(provider='openai-compatible', model='m'))


@pytest.mark.parametrize('review,passed,expected', [
    ({'verdict': 'approve', 'required_changes': [], 'blocking': False}, True, 'approve'),
    ({'verdict': 'approve', 'required_changes': ['Fix unsupported pricing']}, True, 'request_changes'),
    ({'verdict': 'approve', 'required_changes': [], 'blocking': True}, True, 'request_changes'),
    ({'verdict': 'approve', 'required_changes': 'fix it'}, True, 'request_changes'),
    ({'verdict': 'approve'}, True, 'request_changes'),
    ({'verdict': 'approve', 'required_changes': [], 'blocking': 'false'}, True, 'request_changes'),
    ({'verdict': 'approve', 'required_changes': []}, False, 'request_changes'),
    ({'verdict': 'request_changes', 'required_changes': []}, True, 'request_changes'),
])
def test_qa_verdict_rejects_contradictory_or_malformed_approval(review, passed, expected):
    from ai_company.core.evaluation import review_verdict
    assert review_verdict(review, passed) == expected


def test_shared_and_agent_sampling_settings_are_validated_and_honored(client, company, monkeypatch):
    calls = []
    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={
            'choices': [{'message': {'content': json.dumps({
                'content': 'A practical research response',
                'roles': [{'role': 'Research Lead', 'name': 'Research Lead'}],
            })}}], 'usage': {'prompt_tokens': 10, 'completion_tokens': 10},
        })
    _mock_http(monkeypatch, handler)
    shared = {'provider': 'openai-compatible', 'model': 'test', 'base_url': 'http://model/v1', 'apply_to_all': False}
    saved = client.put('/api/model/shared', json={**shared, 'temperature': 0.25, 'max_tokens': 150})
    assert saved.status_code == 200
    assert client.get('/api/model/shared').json()['configured']['temperature'] == 0.25
    proposal = client.post('/api/company/propose', json={'description': 'A research company serving communities'})
    assert proposal.status_code == 200, proposal.text
    assert calls[-1]['temperature'] == 0.25 and calls[-1]['max_tokens'] == 150
    personal = client.patch('/api/agents/researcher/settings', json={'temperature': 0.8, 'max_tokens': 80})
    assert personal.status_code == 200
    answer = client.post('/api/consult', json={'agent_id': 'researcher', 'question': 'Give a brief answer'})
    assert answer.status_code == 200, answer.text
    assert calls[-1]['temperature'] == 0.8 and calls[-1]['max_tokens'] == 80
    # Omitted optional values are preserved; explicit null resets them.
    assert client.put('/api/model/shared', json=shared).json()['model']['max_tokens'] == 150
    reset = client.put('/api/model/shared', json={**shared, 'temperature': None, 'max_tokens': None}).json()['model']
    assert reset['temperature'] is None and reset['max_tokens'] is None
    assert client.put('/api/model/shared', json={**shared, 'temperature': 3}).status_code == 422
    assert client.put('/api/model/shared', json={**shared, 'max_tokens': 0}).status_code == 422
