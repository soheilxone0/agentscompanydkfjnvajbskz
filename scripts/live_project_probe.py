"""Run the founder's request through the real company, with the real model.

Called from .github/workflows/live-model-check.yml. It starts the company, sends
the Mario brief, waits, then reports exactly what the company produced: unit
verdicts, the build result, a rendered frame, and the measured visual match.

It exits non-zero when the company did not finish, so a green job means the
model really built the thing -- not that a script ran without raising.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

GOAL = (
    "Build a Super Mario Bros copy: World 1-1 with a small red plumber, blue sky, "
    "brick ground, question blocks, green pipes, goomba enemies, coins, and a HUD "
    "showing MARIO/SCORE/WORLD 1-1/TIME. It must actually run in a browser."
)
REFERENCE = Path(__file__).resolve().parents[1] / "image-search" / "super-mario-bros-gameplay-screenshot-1-1-3.png"
TIMEOUT_SECONDS = int(os.getenv("PROJECT_TIMEOUT_SECONDS", "2700"))


def summary(markdown: str) -> None:
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(markdown + "\n")
    print(markdown)


async def main() -> int:
    from ai_company.core.config import get_settings
    from ai_company.core.db import get_db
    from ai_company.runtime.company_service import CompanyService

    # The company reads its data directory through a cached singleton and a
    # cached database. A probe that builds its own Settings object writes to one
    # place and then looks for the output in another.
    settings = get_settings(refresh=True)
    db = get_db(refresh=True)
    service = CompanyService(settings=settings, db=db)
    project = service.create_project(
        goal=GOAL,
        name="Super Mario Copy",
        workflow_mode="departmental",
        # Review rounds are not an approval shortcut. Keep revising until every
        # reviewer approves; the independent turn/time/token guards remain in
        # force as operational safety limits.
        budget={"max_rounds": -1},
        metadata={"ceo_intake": {"autonomous_roles_authorized": True},
                  "visual_reference": {"path": str(REFERENCE), "source": "Super Mario Bros World 1-1"}},
    )
    summary(f"## Live project\n\n**Goal:** {GOAL}\n\n**Project:** `{project.project_id}`\n")
    # The caps this run actually received. A report that says "time budget
    # exhausted" without the number cannot be checked against the configured
    # limit, and a limit that silently did not arrive looks like a slow model.
    caps = (getattr(project, "budget", None) or {})
    display_caps = ", ".join(f"{k}={'unlimited' if v == -1 else v}" for k, v in caps.items())
    summary("**Budget:** " + display_caps + "\n")
    summary(f"**Server caps:** max_seconds={settings.max_seconds}, max_rounds={settings.max_rounds}, "
            f"max_turns={settings.max_turns}\n")

    started = time.time()
    try:
        await asyncio.wait_for(service.run_project_blocking(project.project_id), timeout=TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        summary("\n**Timed out** before the company finished.\n")
    except Exception as exc:  # the company reports its own failures too
        summary(f"\n**The run raised:** `{type(exc).__name__}: {exc}`\n")

    finished = service.get_project(project.project_id)
    raw_status = getattr(finished, "status", "") if finished else ""
    status = str(getattr(raw_status, "value", raw_status))
    elapsed = int(time.time() - started)
    summary(f"\n**Status:** `{status}` after {elapsed}s\n")

    # A failed project already knows why it stopped. Reporting only "failed"
    # sends the reader hunting through a log they may not be able to open.
    stop_reason = str(getattr(finished, "stop_reason", "") or "")
    if stop_reason:
        summary(f"**Stopped because:** {stop_reason}\n")
    problems = (getattr(finished, "metadata", {}) or {}).get("problems") or []
    for problem in problems[:5]:
        summary(f"- problem: {problem}")
    metadata = getattr(finished, "metadata", {}) or {}
    for key in ("error", "failure", "last_error", "ceo_document_processing"):
        value = metadata.get(key)
        if value:
            summary(f"- {key}: {str(value)[:400]}")
    # The database holds the company's own account of what it was doing. Read
    # the last agent and system messages and print the ones that admit a
    # problem -- never paraphrase, never invent a reason.
    try:
        rows = db.query(
            "SELECT data FROM messages WHERE project_id=? ORDER BY rowid DESC LIMIT 40",
            (project.project_id,))
        said = []
        for row in rows:
            data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
            body = str(data.get("content") or "")
            who = str(data.get("sender") or data.get("sender_kind") or "?")
            if body and any(word in body.lower() for word in
                            ("error", "fail", "refus", "blocked", "truncat",
                             "exceed", "cannot", "unable", "invalid")):
                said.append(f"- {who}: {body[:300]}")
        for line in said[:6]:
            summary(line)
    except Exception as exc:
        summary(f"- (could not read the message log: {type(exc).__name__})")

    state = (getattr(finished, "metadata", {}) or {}).get("departmental", {})
    rows = ["| Unit | Status | Attempts | Artifact |", "|---|---|---|---|"]
    for stage in state.get("stages") or []:
        rows.append(f"| {stage.get('name')} | {stage.get('status')} | {stage.get('attempts')} "
                    f"| `{stage.get('approved_artifact_id') or stage.get('artifact_id') or '-'}` |")
    # The order the work actually ran in, and why, so a wrong sequence is
    # visible in the report rather than inferred from a log nobody can open.
    order = ", ".join(f"{s.get('name')}(rank {s.get('order_rank', '?')})"
                      for s in (state.get("stages") or []))
    if order:
        summary(f"**Order run:** {order}\n")
    summary("\n".join(rows))

    # A unit that failed was rejected for stated reasons. Those reasons are the
    # only useful thing in the report if the work stopped, so print them rather
    # than leaving the reader with "needs_revision" and a guess.
    for stage in state.get("stages") or []:
        if stage.get("status") == "approved":
            continue
        summary(f"\n**{stage.get('name')} was not approved.**")
        for review in (stage.get("reviews") or [])[-4:]:
            verdict = review.get("verdict") or "?"
            changes = "; ".join(str(c) for c in (review.get("required_changes") or []))[:400]
            findings = "; ".join(str(f) for f in (review.get("findings") or []))[:400]
            summary(f"- {review.get('reviewer')} ({review.get('lane')}) said {verdict}: "
                    f"{changes or findings or 'no reason recorded'}")
        # gate_reasons is the recorded cause of the verdict: a missing quote,
        # a citation, a truncated reply. That is the fact to report.
        for review in (stage.get("reviews") or [])[-4:]:
            for reason in (review.get("gate_reasons") or [])[:6]:
                summary(f"- gate: {reason}")

    build_dir = Path(str(settings.data_dir)) / "builds" / project.project_id
    files = sorted(p.name for p in build_dir.glob("*") if p.is_file()) if build_dir.exists() else []
    summary(f"\n**Build files:** {', '.join(files) or 'none'}\n")

    # Photograph the game and measure it against the founder's reference.
    score_line = "no frame was rendered"
    if (build_dir / "index.html").exists():
        try:
            from ai_company.core.build_lab import render_preview
            from ai_company.core.visual_target import profile_image, score_render
            render_dir = os.getenv("RENDER_DIR")
            if render_dir:
                module_dir = build_dir / "node_modules" / "@napi-rs"
                module_dir.mkdir(parents=True, exist_ok=True)
                target = module_dir / "canvas"
                # In CI the module is installed under $GITHUB_WORKSPACE/node_modules
                # by `npm install`, not under RENDER_DIR; check both.
                candidates = [Path(render_dir) / "node_modules" / "@napi-rs" / "canvas",
                              ROOT / "node_modules" / "@napi-rs" / "canvas",
                              Path("/tmp/render") / "node_modules" / "@napi-rs" / "canvas"]
                source = next((c for c in candidates if c.exists()), None)
                if source and not target.exists():
                    target.symlink_to(source.resolve())
            frame = render_preview(build_dir)
            if not frame:
                # Say which of the three reasons actually applied; a bare
                # "no frame" sent the last reader hunting through the wrong file.
                if not shutil.which("node"):
                    score_line = "not photographed: node is not on PATH in this job"
                elif not (build_dir / "node_modules" / "@napi-rs" / "canvas").exists():
                    score_line = "not photographed: the raster canvas module is not installed"
                else:
                    score_line = "the renderer ran but produced no frame"
            if frame and REFERENCE.exists():
                result = score_render(profile_image(REFERENCE), str(frame))
                score_line = f"**{result['score']}/100** -- {result['verdict']}"
                summary(f"\n**Visual match:** {score_line}\n")
                for gap in result.get("gaps") or []:
                    summary(f"- {gap}")
                print(f"FRAME {frame}")
                shutil.copy(frame, "/tmp/frame.png")
            elif frame:
                score_line = "rendered, but the reference image is missing"
        except Exception as exc:
            score_line = f"could not be measured ({type(exc).__name__}: {exc})"

    summary(f"\n**Visual match summary:** {score_line}\n")
    db.close()
    return 0 if status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
