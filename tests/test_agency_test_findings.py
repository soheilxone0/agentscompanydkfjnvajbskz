"""Regressions for defects the Laylat al-Qadr agency test surfaced.

Three separate problems were found by running the product as an advertising
agency for a book publisher (docs/agency-test-2026-11-27):

1. ``authorize_agent`` returned one 403 for four different causes, so a founder
   whose real problem was "Blender has never been registered" was told the agent
   lacked access.
2. ``simulated`` was computed from the provider *name* alone, so a stand-in HTTP
   server reporting an OpenAI-compatible provider looked like a live model.
3. The departmental approval gate accepted a short quote lifted from a
   bookkeeping line as evidence for a whole deliverable.
"""
from __future__ import annotations

import pytest


@pytest.fixture()
def enabled(company):
    settings = company["settings"]
    settings.require_founder_token = True
    settings.founder_token = "founder-test-token"
    settings.native_apps_enabled = True
    return {"X-Founder-Token": settings.founder_token}


@pytest.fixture()
def scene_project(company):
    return company["service"].create_project(goal="A 3D project", team=["developer"])


def _blender(tmp_path):
    binary = tmp_path / "blender"
    binary.write_text("#!/bin/sh\nexit 0\n")
    binary.chmod(0o755)
    return binary


# --------------------------------------------------------------- native apps

def test_unregistered_app_says_it_is_unregistered_not_unauthorised(client, enabled, scene_project):
    """The real cause must be named; the earlier code blamed the allowlist."""
    response = client.post("/api/native-apps/blender/prepare", headers=enabled,
                           json={"agent_id": "developer", "project_id": scene_project.project_id,
                                 "brief": "A simple scene"})
    assert response.status_code == 403
    detail = response.json()["detail"]
    assert "has not been registered" in detail
    # The old, misleading wording must not come back for this cause.
    assert "not been granted access" not in detail


def test_registered_but_disabled_app_is_reported_as_disabled(client, enabled, scene_project, tmp_path):
    client.put("/api/native-apps/blender", headers=enabled,
               json={"executable_path": str(_blender(tmp_path)), "allowed_agents": ["developer"],
                     "enabled": False})
    response = client.post("/api/native-apps/blender/prepare", headers=enabled,
                           json={"agent_id": "developer", "project_id": scene_project.project_id,
                                 "brief": "A simple scene"})
    assert response.status_code == 403
    assert "disabled" in response.json()["detail"]


def test_registered_and_enabled_but_not_allowed_names_the_allowlist(client, enabled, scene_project, tmp_path):
    client.put("/api/native-apps/blender", headers=enabled,
               json={"executable_path": str(_blender(tmp_path)), "allowed_agents": ["ceo"],
                     "enabled": True})
    response = client.post("/api/native-apps/blender/prepare", headers=enabled,
                           json={"agent_id": "developer", "project_id": scene_project.project_id,
                                 "brief": "A simple scene"})
    assert response.status_code == 403
    detail = response.json()["detail"]
    assert "has not been granted access" in detail and "allowed agents" in detail


def test_the_three_causes_produce_three_different_messages(client, enabled, scene_project, tmp_path):
    """A single generic 403 is what made the original defect invisible."""
    def prepare():
        return client.post("/api/native-apps/blender/prepare", headers=enabled,
                           json={"agent_id": "developer", "project_id": scene_project.project_id,
                                 "brief": "A simple scene"}).json()["detail"]

    unregistered = prepare()
    client.put("/api/native-apps/blender", headers=enabled,
               json={"executable_path": str(_blender(tmp_path)), "allowed_agents": ["developer"],
                     "enabled": False})
    disabled = prepare()
    client.put("/api/native-apps/blender", headers=enabled,
               json={"executable_path": str(_blender(tmp_path)), "allowed_agents": ["ceo"],
                     "enabled": True})
    not_allowed = prepare()
    assert len({unregistered, disabled, not_allowed}) == 3


# ----------------------------------------------------------- model backend

def test_loopback_double_is_not_presented_as_a_verified_model():
    """A local stand-in must not read as a live model just because of its name."""
    from ai_company.core.llm import model_backend_report
    from ai_company.models import ModelConfig

    report = model_backend_report(ModelConfig(provider="openai-compatible",
                                              base_url="http://127.0.0.1:8700/v1"))
    assert report["simulated"] is False      # the name is not an offline one
    assert report["verified"] is False       # and "not simulated" is not "verified"
    assert report["destination"] == "loopback"
    assert any("test double" in warning for warning in report["warnings"])
    assert any("does not prove the model is live" in warning for warning in report["warnings"])


def test_offline_provider_is_reported_as_verified_simulated():
    from ai_company.core.llm import model_backend_report
    from ai_company.models import ModelConfig

    report = model_backend_report(ModelConfig(provider="mock", base_url=""))
    assert report["simulated"] is True and report["verified"] is True
    assert report["destination"] == "offline" and report["warnings"] == []


def test_missing_base_url_is_stated_plainly():
    from ai_company.core.llm import model_backend_report
    from ai_company.models import ModelConfig

    report = model_backend_report(ModelConfig(provider="openai", base_url=""))
    assert report["verified"] is False and report["destination"] == "unstated"
    assert report["warnings"]


def test_remote_endpoint_still_admits_it_was_not_verified():
    from ai_company.core.llm import model_backend_report
    from ai_company.models import ModelConfig

    report = model_backend_report(ModelConfig(provider="openai",
                                              base_url="https://api.example.invalid/v1"))
    assert report["destination"] == "remote" and report["verified"] is False
    assert any("No prompt was sent" in warning for warning in report["warnings"])


def test_config_endpoint_exposes_the_backend_report(client, enabled):
    body = client.get("/api/config", headers=enabled).json()
    assert "backend" in body
    assert {"simulated", "verified", "destination", "warnings"} <= set(body["backend"])


# ------------------------------------------------------------ review depth

def test_quote_of_only_the_bookkeeping_line_is_rejected():
    """The exact failure mode from the agency run: 80 chars of a WHO= label."""
    from ai_company.runtime.departmental import _evidence_depth_error

    artifact = (
        "WHO=Kian|Researcher|Insight UNIT=Research\n\n"
        "# Research · Laylat al-Qadr campaign\n\n"
        "## Market research\n\n"
        "Segment: Iranian readers aged 25-45 who buy literary fiction as gifts, plus\n"
        "secondary-school teachers building classroom libraries.\n"
    )
    error = _evidence_depth_error("WHO=Kian|Researcher|Insight UNIT=Research", artifact)
    assert "opening preamble" in error


def test_quote_from_the_body_is_accepted():
    from ai_company.runtime.departmental import _evidence_depth_error

    artifact = (
        "WHO=Kian|Researcher|Insight UNIT=Research\n\n"
        "# Research · Laylat al-Qadr campaign\n\n"
        "Segment: Iranian readers aged 25-45 who buy literary fiction as gifts.\n"
    )
    assert _evidence_depth_error(
        "Segment: Iranian readers aged 25-45 who buy literary fiction as gifts", artifact) == ""


def test_plain_markdown_without_labels_is_unaffected():
    """Ordinary output must not be penalised for a header it never had."""
    from ai_company.runtime.departmental import _evidence_depth_error

    artifact = "# Project deliverable\n\n## Summary\nWe commit to one beachhead segment.\n"
    assert _evidence_depth_error("We commit to one beachhead segment", artifact) == ""


def test_a_title_alone_cannot_approve_the_document():
    """Quoting only the heading is the same shallow behaviour, label or not."""
    from ai_company.runtime.departmental import _evidence_depth_error

    artifact = "# Project deliverable\n\n## Summary\nWe commit to one beachhead segment.\n"
    error = _evidence_depth_error("# Project deliverable", artifact)
    assert "opening preamble" in error


def test_a_short_quote_cannot_approve_a_long_deliverable():
    from ai_company.runtime.departmental import _evidence_depth_error

    long_artifact = "# Title\n\n" + ("A detailed paragraph of findings. " * 400)
    assert len(long_artifact) > 12000
    error = _evidence_depth_error("A detailed paragraph of findings.", long_artifact)
    assert "at least" in error and "body was read" in error


def test_a_proportionate_quote_for_a_long_deliverable_is_accepted():
    from ai_company.runtime.departmental import _evidence_depth_error

    sentence = "A detailed paragraph of findings about the gift market. "
    long_artifact = "# Title\n\n" + (sentence * 400)
    quote = sentence * 4                  # ~240 chars, above the capped 200
    assert quote in long_artifact
    assert _evidence_depth_error(quote, long_artifact.strip()) == ""
