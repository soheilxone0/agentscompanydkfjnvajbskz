"""The live workflow publishes the built game separately from database evidence."""
from __future__ import annotations

import json
from pathlib import Path

from scripts.live_project_probe import (PROJECT_MAX_ROUNDS, _progress_message,
                                        _project_timeout_from_env, _run_with_heartbeats,
                                        export_accepted_game, project_diagnostics)
from ai_company.core.software_acceptance import GAME_SPRITE_IDS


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
