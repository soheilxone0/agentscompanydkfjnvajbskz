"""Acceptance and failure-reporting behavior for the live research probe."""
from __future__ import annotations

import json
from types import SimpleNamespace

from scripts.live_research_probe import MAX_PROJECT_TOKENS, _write_output


class FakeDB:
    def __init__(self, artifacts):
        self.artifacts = artifacts

    def get_artifact(self, artifact_id):
        return self.artifacts.get(artifact_id)



def test_incomplete_report_explains_latest_review_blockers(tmp_path):
    artifact = {
        "artifact_id": "art_latest",
        "author": "researcher",
        "content": "A saved but unapproved report draft.",
        "citations": [
            {"how": "page", "url": "https://one.example/source", "chunk_id": "P1", "title": "One"},
            {"how": "page", "url": "https://two.example/source", "chunk_id": "P2", "title": "Two"},
        ],
    }
    state = {
        "status": "needs_revision",
        "research": [{"required": True, "status": "complete", "read": 2}],
        "stages": [{
            "key": "stage_1", "name": "Research", "status": "needs_revision",
            "attempts": 3, "artifact_id": "art_latest", "producer": "researcher",
            "status_note": "Token budget stopped the review cycle.",
            "reviews": [
                {"artifact_id": "art_old", "reviewer": "qa", "lane": "quality control",
                 "verdict": "request_changes", "required_changes": ["old draft issue"]},
                {"artifact_id": "art_latest", "reviewer": "qa", "lane": "quality control",
                 "verdict": "request_changes", "required_changes": ["Add the source date."],
                 "gate_reasons": ["Explicit founder requirement was not met."],
                 "findings": ["The price page has no date."]},
            ],
        }],
    }
    project = SimpleNamespace(project_id="proj_test", usage={"tokens": 343_000}, metadata={
        "readiness_failures": {"ceo": {"status": "error", "stage": "review_model",
                                      "failure_kind": "provider_error", "reason": "Readiness model failed (HTTP 429)",
                                      "automatic_retries_total": 5, "retry_wait_seconds": 120}},
    })
    output = _write_output(
        db=FakeDB({"art_latest": artifact}), project=project, state=state,
        final_artifact={"artifact_id": "main", "content": "Unapproved assembled draft."},
        status="review", stop_reason="token budget insufficient for the next model input",
        provider="test", model="mock", budget_limit=MAX_PROJECT_TOKENS, output_dir=tmp_path,
    )

    assert output["accepted"] is False
    report = (tmp_path / "incomplete-run.md").read_text(encoding="utf-8")
    assert "Latest review blockers" in report
    assert "Add the source date." in report
    assert "Explicit founder requirement was not met." in report
    assert "Readiness blockers" in report
    assert "Readiness model failed (HTTP 429)" in report
    assert "old draft issue" not in report
    metadata = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))
    assert metadata["project_budget_tokens"] == MAX_PROJECT_TOKENS
    diagnostics = metadata["stage_review_diagnostics"][0]
    assert diagnostics["artifact_id"] == "art_latest"
    assert diagnostics["blockers"][0]["reviewer"] == "qa"
    assert diagnostics["note"] == "Token budget stopped the review cycle."
    assert metadata["readiness_failures"]["ceo"]["automatic_retries_total"] == 5
