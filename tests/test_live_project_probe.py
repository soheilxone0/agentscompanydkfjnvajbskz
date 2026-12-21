"""The live workflow publishes the built game separately from database evidence."""
from __future__ import annotations

import json
import time
from pathlib import Path

from scripts.live_project_probe import (PROJECT_MAX_ROUNDS, _progress_message,
                                        _project_timeout_from_env, _run_with_heartbeats,
                                        _emit_stage_document_annotations,
                                        export_accepted_game, project_diagnostics,
                                        publish_stage_outputs)
from ai_company.core.software_acceptance import GAME_SPRITE_IDS
from scripts.live_research_probe import MAX_PROJECT_TOKENS


def _accepted_state():
    return {
        "acceptance_verified": True,
        "stages": [{
            "key": "engineering",
            "kind": "other:engineering",
            "build": {
                "ok": True,
                "built": True,
                "files": [
                    {"path": "index.html"},
                    {"path": "game.js"},
                    {"path": "assets/sprites.svg"},
                ],
                "art_validation": {"required": True, "passed": True,
                                   "symbols": list(GAME_SPRITE_IDS), "missing": []},
                "browser_probe": {"required": True, "probed": True, "passed": True,
                                  "title": "World 1-1", "visible_sprites": {
                                      sprite: True for sprite in GAME_SPRITE_IDS},
                                  "player_x_before": 10, "player_x_after": 20,
                                  "console_errors": [], "page_errors": []},
            },
        }],
    }


def test_live_project_has_no_script_deadline_or_review_round_cap():
    assert PROJECT_MAX_ROUNDS == -1
    assert _project_timeout_from_env("unlimited") is None
    assert _project_timeout_from_env("-1") is None
    assert _project_timeout_from_env("120", default=None) == 120
    assert _project_timeout_from_env(None) is None


def test_live_project_reports_the_actual_blocking_gate():
    state = {"stages": [{
        "key": "engineering", "kind": "other:engineering", "name": "Engineering",
        "status": "needs_revision", "attempts": 9,
        "status_note": "The actual software output failed its browser check.",
        "escalation": {"open_items": ["ArrowRight did not move the player"]},
        "build": {
            "built": True, "ok": False,
            "run_text": "Browser acceptance failed: ArrowRight did not move the player",
            "art_validation": {"required": True, "passed": True, "missing": []},
            "browser_probe": {"required": True, "probed": True, "passed": False,
                              "reason": "ArrowRight did not move the player"},
        },
    }]}

    report = "\\n".join(project_diagnostics(state))
    assert "attempts=9" in report
    assert "accepted=False" in report
    assert "**Art gate:** passed=True" in report
    assert "**Browser gate:** probed=True; passed=False" in report
    assert "ArrowRight did not move the player" in report


def test_progress_heartbeat_reports_the_live_department_and_budget():
    message = _progress_message({
        "status": "running",
        "metadata": {"departmental": {"stages": [{
            "name": "Engineering", "key": "engineering", "status": "in_progress",
            "attempts": 3, "build": {"run_text": "Waiting for model output"},
        }]}},
        "usage": {"turns": 12, "tokens": 3400, "seconds": 90},
    }, 91)
    assert "elapsed=91s" in message
    assert "unit=Engineering" in message
    assert "attempt=3" in message
    assert "turns=12" in message
    assert "Waiting for model output" in message


def test_progress_heartbeat_labels_inflight_tool_operations_without_payloads():
    message = _progress_message(
        {"status": "running", "usage": {"turns": 4, "tokens": 900}}, 120,
        active_calls=[{"agent_id": "researcher", "kind": "research_page_read",
                       "activity_type": "tool", "started_at": time.time() - 32,
                       "timeout_seconds": 45, "url": "must never be printed"}],
    )
    assert "in_flight=tool/researcher/research_page_read age=32s deadline=45s" in message
    assert "must never be printed" not in message


def test_progress_heartbeat_identifies_the_current_model_request_and_deadline():
    message = _progress_message(
        {"status": "running", "usage": {"turns": 22, "tokens": 60593, "seconds": 607.55}},
        7320,
        active_calls=[{"agent_id": "researcher", "kind": "department_deliverable",
                       "started_at": time.time() - 7210, "timeout_seconds": 300,
                       "prompt": "must never be printed"}],
    )
    assert "turns=22" in message and "tokens=60593" in message
    assert "in_flight=researcher/department_deliverable age=7210s deadline=300s" in message
    assert "must never be printed" not in message


async def test_long_project_prints_heartbeats_while_awaiting_the_model(capsys):
    import asyncio

    class SlowService:
        def get_project(self, _project_id):
            return {"status": "running", "metadata": {"departmental": {"stages": []}}}

        async def run_project_blocking(self, _project_id):
            await asyncio.sleep(0.03)
            return "finished"

    result = await _run_with_heartbeats(SlowService(), "proj_test", interval=0.005)
    assert result == "finished"
    assert "[live-project] heartbeat" in capsys.readouterr().out


def test_live_workflow_exports_only_the_accepted_project_files(tmp_path):
    build_dir = tmp_path / "build"
    output_dir = tmp_path / "output"
    (build_dir / "assets").mkdir(parents=True)
    (build_dir / "index.html").write_text("<title>World 1-1</title>", encoding="utf-8")
    (build_dir / "game.js").write_text("window.__GAME_TEST__ = {};", encoding="utf-8")
    (build_dir / "assets" / "sprites.svg").write_text("<svg/>", encoding="utf-8")
    (build_dir / "browser-preview.png").write_bytes(b"screenshot")
    (build_dir / "company.db").write_bytes(b"must not be in the game package")

    result = export_accepted_game(status="completed", state=_accepted_state(),
                                  build_dir=build_dir, output_dir=output_dir,
                                  project_id="proj_test")

    assert result["exported"] is True, result
    assert (output_dir / "index.html").is_file()
    assert (output_dir / "game.js").is_file()
    assert (output_dir / "assets" / "sprites.svg").is_file()
    assert (output_dir / "browser-preview.png").is_file()
    assert (output_dir / "RUNNING.md").is_file()
    assert (output_dir / "acceptance.json").is_file()
    assert not (output_dir / "company.db").exists()
    report = json.loads((output_dir / "acceptance.json").read_text(encoding="utf-8"))
    assert report["acceptance_verified"] is True
    assert report["browser"]["passed"] is True
    assert report["game_art"]["passed"] is True


def test_live_workflow_never_publishes_a_stale_or_unverified_game(tmp_path):
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    (output_dir / "stale-game.html").write_text("old output", encoding="utf-8")
    result = export_accepted_game(status="completed", state={"acceptance_verified": False},
                                  build_dir=tmp_path / "missing-build", output_dir=output_dir)
    assert result["exported"] is False
    assert "did not verify" in result["reason"]
    assert not output_dir.exists()


def test_live_workflow_blocks_download_when_a_recorded_asset_is_missing(tmp_path):
    build_dir = tmp_path / "build"
    output_dir = tmp_path / "output"
    build_dir.mkdir()
    (build_dir / "index.html").write_text("<title>World 1-1</title>", encoding="utf-8")
    result = export_accepted_game(status="completed", state=_accepted_state(),
                                  build_dir=build_dir, output_dir=output_dir)
    assert result["exported"] is False
    assert "recorded build file is missing" in result["reason"]
    assert not output_dir.exists()


def test_departmental_documents_are_published_in_full_and_preserved(tmp_path, monkeypatch, capsys):
    strategy_text = "STRATEGY FULL TEXT START\n" + ("A concrete strategy decision. " * 120) + "\nSTRATEGY FULL TEXT END"
    research_text = "Research output with explicit assumptions and evidence."

    class FakeDB:
        def list_artifacts(self, project_id):
            assert project_id == "proj_test"
            return [
                {"artifact_id": "art_strategy_v1", "project_id": project_id,
                 "key": "department_strategy", "title": "Strategy · v1", "version": 1,
                 "content": "Old draft; must not replace the approved text."},
                {"artifact_id": "art_strategy_v2", "project_id": project_id,
                 "key": "department_strategy", "title": "Strategy · v2", "author": "agent-strategy",
                 "version": 2, "content": strategy_text,
                 "citations": [{"title": "Market source", "url": "https://example.test/source"}]},
                {"artifact_id": "art_research_v1", "project_id": project_id,
                 "key": "department_research", "title": "Research · v1", "version": 1,
                 "content": research_text},
            ]

    state = {"stages": [
        {"key": "strategy", "name": "Strategy", "status": "approved", "attempts": 2,
         "artifact_id": "art_strategy_v2", "approved_artifact_id": "art_strategy_v2"},
        {"key": "research", "name": "Research", "status": "needs_revision", "attempts": 1,
         "artifact_id": "art_research_v1", "status_note": "Reviewer feedback is still open.",
         "reviews": [{"artifact_id": "art_research_v1", "reviewer": "qa_reviewer",
                      "lane": "quality control", "verdict": "request_changes",
                      "gate_reasons": ["Missing a dated price observation."],
                      "required_changes": ["Label the price date as unavailable."]}]},
        {"key": "engineering", "name": "Engineering", "status": "pending", "attempts": 0},
    ]}
    summary_path = tmp_path / "job-summary.md"
    output_dir = tmp_path / "stage-outputs"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))
    announcements = set()

    records = publish_stage_outputs(FakeDB(), "proj_test", state, output_dir=output_dir,
                                    announced=announcements, include_missing=True)

    report = summary_path.read_text(encoding="utf-8")
    strategy_file = (output_dir / "01-strategy.md").read_text(encoding="utf-8")
    research_file = (output_dir / "02-research.md").read_text(encoding="utf-8")
    assert strategy_text in report
    assert strategy_text in strategy_file
    assert "Old draft; must not replace the approved text." not in report
    assert research_text in report
    assert "Reviewer feedback is still open." in report
    assert "Missing a dated price observation." in report
    assert "Label the price date as unavailable." in report
    assert "No saved document content is available for this stage." in report
    assert len(strategy_text) > 3000
    assert records[0]["artifact_id"] == "art_strategy_v2"
    assert records[0]["approved"] is True
    assert records[1]["approved"] is False
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["project_id"] == "proj_test"
    assert manifest["stages"][0]["citations"][0]["title"] == "Market source"
    assert manifest["stages"][1]["reviews"][0]["reviewer"] == "qa_reviewer"
    assert (output_dir / "README.md").is_file()
    assert "[live-project] stage output published" in capsys.readouterr().out


async def test_project_heartbeat_flushes_new_department_document(tmp_path, monkeypatch):
    import asyncio

    body = "Complete Strategy memo visible while the project is still running."
    summary_path = tmp_path / "summary.md"
    output_dir = tmp_path / "stage-outputs"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))

    class FakeDB:
        def list_artifacts(self, _project_id):
            return [{"artifact_id": "art_strategy", "key": "department_strategy",
                     "title": "Strategy", "version": 1, "content": body}]

    class SlowService:
        db = FakeDB()

        def get_project(self, _project_id):
            return {"status": "running", "metadata": {"departmental": {"stages": [{
                "key": "strategy", "name": "Strategy", "status": "in_progress",
                "attempts": 1, "artifact_id": "art_strategy",
            }]}}}

        async def run_project_blocking(self, _project_id):
            await asyncio.sleep(0.03)
            return "finished"

    result = await _run_with_heartbeats(
        SlowService(), "proj_test", interval=0.005,
        stage_output_dir=output_dir, stage_announcements=set())
    assert result == "finished"
    assert body in summary_path.read_text(encoding="utf-8")
    assert body in (output_dir / "01-strategy.md").read_text(encoding="utf-8")


def test_stage_output_annotations_escape_multiline_model_text(capsys):
    _emit_stage_document_annotations({
        "index": 1, "key": "strategy", "name": "Strategy", "status": "approved",
        "attempts": 1, "artifact_id": "art_test", "approved": True,
        "content": "first line\n::error title=Injected::not a workflow command %0A second line",
    })
    output = capsys.readouterr().out
    assert output.count("\\n") == 0
    assert output.count("\n") == 1
    assert "::notice title=Department output 1 part 1/1::" in output
    assert "%0A::error title=Injected::" in output
    assert "%250A" in output


def test_live_workflow_pins_the_requested_tokenrouter_model_and_publishes_docs():
    workflow = (Path(__file__).resolve().parents[1] /
                ".github" / "workflows" / "live-model-check.yml").read_text(encoding="utf-8")
    assert "deepseek/deepseek-v4.1-flash-1214-free" in workflow
    assert "https://api.tokenrouter.com/v1" in workflow
    assert "COMPANY_LLM_MODEL: deepseek/deepseek-v4.1-flash-1214-free" in workflow
    assert 'COMPANY_LLM_MAX_TOKENS: "35000"' in workflow
    assert 'COMPANY_LLM_TIMEOUT: "300"' in workflow
    assert 'PROJECT_TIMEOUT_SECONDS: "unlimited"' in workflow
    assert MAX_PROJECT_TOKENS == 500_000
    assert f'COMPANY_MAX_TOKENS: "{MAX_PROJECT_TOKENS}"' in workflow
    assert 'COMPANY_AGENT_RESEARCH: "1"' in workflow
    assert "Verify public web search and page-reading access" in workflow
    assert "COMPANY_LLM_MODEL: ${{ github.event.inputs.model" not in workflow
    assert "deepseek-v4.1-flash-1017-free" not in workflow
    assert "name: live-project-stage-outputs" in workflow
    assert "path: /tmp/live-project-stage-outputs" in workflow
