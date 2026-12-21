"""Acceptance and failure-reporting behavior for the live research probe."""
from __future__ import annotations

import json
from types import SimpleNamespace

from scripts.live_research_probe import MAX_PROJECT_TOKENS, _write_output
from ai_company.core.research_standards import MARKET_RESEARCH_SECTIONS


class FakeDB:
    def __init__(self, artifacts):
        self.artifacts = artifacts

    def get_artifact(self, artifact_id):
        return self.artifacts.get(artifact_id)


def _decision_grade_report() -> str:
    citations = " ".join(f"[P{i}]" for i in range(1, 9))
    parts = []
    for index, (title, _aliases) in enumerate(MARKET_RESEARCH_SECTIONS, 1):
        analysis = (
            f"تحلیل بخش {index}: شواهد، دامنه و دوره به‌روشنی تفکیک شده‌اند. دادهٔ منبع از برآورد "
            "جداست و شکاف، پیامد تجاری، فرضیه و راه راستی‌آزمایی توضیح داده شده است. "
            f"استنتاج‌ها فقط به صفحه‌های بازشده ارجاع می‌دهند: {citations}. "
        )
        parts.append(f"## {title}\n\n" + analysis * 7)
    return "# گزارش بازار\n\n" + "\n\n".join(parts)


def _opened_page_citations():
    return [
        {"how": "page", "url": f"https://publisher{i}.example/report/{i}",
         "chunk_id": f"P{i}", "title": f"Opened evidence {i}"}
        for i in range(1, 9)
    ]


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
    project = SimpleNamespace(project_id="proj_test", goal="", usage={"tokens": 343_000}, metadata={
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


def test_final_status_and_model_approval_cannot_accept_a_short_market_report(tmp_path):
    citations = _opened_page_citations()
    artifact = {"artifact_id": "art_short", "author": "researcher",
                "content": "An extremely short draft.", "citations": citations}
    project = SimpleNamespace(
        project_id="proj_market", goal="گزارش مارکت ریسرچ سس مایونز ایران",
        usage={"tokens": 450_000}, metadata={})
    state = {
        "status": "approved",
        "research": [{"stage": "stage_1", "required": True, "status": "complete", "read": 8}],
        "stages": [{"key": "stage_1", "name": "Research", "status": "approved",
                    "approved_artifact_id": "art_short", "producer": "researcher"}],
    }
    output = _write_output(
        db=FakeDB({"art_short": artifact}), project=project, state=state,
        final_artifact={"artifact_id": "main", "content": "An extremely short draft."},
        status="completed", stop_reason="", provider="test", model="live",
        budget_limit=MAX_PROJECT_TOKENS, output_dir=tmp_path,
    )

    assert output["accepted"] is False
    assert output["quality"]["passed"] is False
    assert any("characters" in blocker for blocker in output["quality"]["blockers"])
    assert (tmp_path / "incomplete-run.md").exists()
    assert "گیت ساختاری" in (tmp_path / "incomplete-run.md").read_text(encoding="utf-8")
    metadata = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))
    assert metadata["accepted_as_final"] is False
    assert metadata["market_research_quality"]["distinct_sources"] == 8


def test_well_sourced_structured_report_can_pass_final_probe_gate(tmp_path):
    citations = _opened_page_citations()
    report = _decision_grade_report()
    assert len(report) >= 20_000
    artifact = {"artifact_id": "art_report", "author": "researcher",
                "content": report, "citations": citations}
    project = SimpleNamespace(
        project_id="proj_market_ok", goal="گزارش مارکت ریسرچ سس مایونز ایران",
        usage={"tokens": 470_000}, metadata={})
    state = {
        "status": "approved",
        "research": [{"stage": "stage_1", "required": True, "status": "complete", "read": 8}],
        "stages": [{"key": "stage_1", "name": "Research", "status": "approved",
                    "approved_artifact_id": "art_report", "producer": "researcher"}],
    }
    output = _write_output(
        db=FakeDB({"art_report": artifact}), project=project, state=state,
        final_artifact={"artifact_id": "main", "content": report},
        status="completed", stop_reason="", provider="test", model="live",
        budget_limit=MAX_PROJECT_TOKENS, output_dir=tmp_path,
    )

    assert output["accepted"] is True
    assert output["quality"]["passed"] is True
    assert (tmp_path / "market-research-report.md").exists()
    metadata = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))
    assert metadata["accepted_as_final"] is True
    assert metadata["market_research_quality"]["cited_page_ids"] == [f"P{i}" for i in range(1, 9)]
