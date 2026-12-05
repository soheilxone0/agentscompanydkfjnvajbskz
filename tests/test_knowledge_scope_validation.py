"""A knowledge scope that no agent can read must be rejected at upload time.

The upload used to accept any string as a scope ("company", "nonsense-xyz",
a project id that does not exist). The document was indexed, reported as
saved, and then no agent could ever retrieve it: nobody's ``knowledge_scopes``
contained that value and ``document_study`` refused the file. The founder saw
a successful upload of a document that was silently unreachable.
"""
from __future__ import annotations

import pytest


def test_unknown_scope_is_rejected_instead_of_silently_stranding_the_document(client, company):
    response = client.post("/api/knowledge/upload", data={"scope": "nonsense-xyz"},
        files={"file": ("note.txt", b"A real source body for the test.", "text/plain")})
    assert response.status_code == 400, response.text
    assert "nonsense-xyz" in response.json()["detail"]
    assert client.get("/api/knowledge", params={"scope": "nonsense-xyz"}).json()["documents"] == []


def test_scope_naming_a_missing_agent_or_project_is_rejected(client, company):
    for scope, label in (("agent:does_not_exist", "agent"), ("project:proj_missing", "project")):
        response = client.post("/api/knowledge/upload", data={"scope": scope},
            files={"file": ("note.txt", b"Another body of readable text.", "text/plain")})
        assert response.status_code == 400, response.text
        assert label in response.json()["detail"]


def test_scopes_agents_can_actually_read_are_accepted(client, company):
    agents = client.get("/api/agents").json()["agents"]
    scopes = sorted({s for a in agents for s in (a.get("knowledge_scopes") or [])} |
                    {f"agent:{a['agent_id']}" for a in agents})
    assert "shared" in scopes
    for scope in ["shared", scopes[0]]:
        response = client.post("/api/knowledge/upload", data={"scope": scope},
            files={"file": ("note.txt", b"Readable body that an agent may study.", "text/plain")})
        assert response.status_code == 200, (scope, response.text)
        assert response.json()["document"]["scope"] == scope


def test_text_endpoint_applies_the_same_rule(client, company):
    response = client.post("/api/knowledge/text",
        json={"title": "Orphan", "text": "Body that would never be read.", "scope": "made-up"})
    assert response.status_code == 400, response.text
