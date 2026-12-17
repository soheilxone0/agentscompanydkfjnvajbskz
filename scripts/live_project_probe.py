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
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

GOAL = (
    "Build a Super Mario Bros copy: World 1-1 with a small red plumber, blue sky, "
    "brick ground, question blocks, green pipes, goomba enemies, coins, and a HUD "
    "showing MARIO/SCORE/WORLD 1-1/TIME. It must actually run in a browser."
)
REFERENCE = Path(__file__).resolve().parents[1] / "image-search" / "super-mario-bros-gameplay-screenshot-1-1-3.png"
def _project_timeout_from_env(value: str | None, default: int | None = None) -> int | None:
    """Parse an optional outer timeout; ``unlimited`` means no script deadline."""
    if value is None or not value.strip():
        return default
    if value.strip().casefold() in {"unlimited", "none", "off", "infinite", "-1"}:
        return None
    try:
        return max(1, int(value))
    except ValueError:
        return default


TIMEOUT_SECONDS = _project_timeout_from_env(os.getenv("PROJECT_TIMEOUT_SECONDS"))
OUTPUT_DIR = Path("/tmp/live-project-output")
# Do not end a live software project after an arbitrary number of revisions.
# Approval, explicit founder cancellation, or the hosted-runner ceiling ends it.
PROJECT_MAX_ROUNDS = -1
MAX_PACKAGE_FILES = 200
MAX_PACKAGE_BYTES = 20_000_000
HEARTBEAT_SECONDS = 30


def export_accepted_game(*, status: str, state: dict, build_dir: Path,
                         output_dir: Path = OUTPUT_DIR, project_id: str = "") -> dict:
    """Stage only a completed, objectively accepted game for the Actions artifact.

    The evidence artifact is the company's database. The user-facing output
    artifact is a separate folder rooted at index.html, with its actual local
    art files and a concise, machine-readable acceptance report.
    """
    from ai_company.core.software_acceptance import browser_is_required, is_game_request

    output_dir = Path(output_dir)
    shutil.rmtree(output_dir, ignore_errors=True)
    if status != "completed":
        return {"exported": False, "reason": f"project status is {status or 'unknown'}"}
    if (state or {}).get("acceptance_verified") is not True:
        return {"exported": False, "reason": "the departmental run did not verify software acceptance"}

    stages = (state or {}).get("stages") or []
    engineering = [stage for stage in stages if stage.get("kind") == "other:engineering"]
    candidates = engineering or [stage for stage in stages if isinstance(stage.get("build"), dict)]
    owner = next((stage for stage in candidates if isinstance(stage.get("build"), dict)), None)
    if owner is None:
        return {"exported": False, "reason": "no accepted implementation build was recorded"}
    build = owner.get("build") or {}
    if build.get("ok") is not True or build.get("built") is not True:
        return {"exported": False, "reason": str(build.get("run_text") or "the implementation build did not pass")}

    art = build.get("art_validation") or {}
    if is_game_request(GOAL) and (art.get("required") is not True or art.get("passed") is not True):
        return {"exported": False, "reason": str(art.get("reason") or "original game-art validation did not pass")}
    browser = build.get("browser_probe") or {}
    if browser_is_required(GOAL) and (
            browser.get("required") is not True or browser.get("probed") is not True
            or browser.get("passed") is not True):
        return {"exported": False, "reason": str(browser.get("reason") or "real browser acceptance did not pass")}

    root = Path(build_dir).resolve()
    manifest = build.get("files") or []
    paths = []
    total = 0
    for row in manifest:
        if not isinstance(row, dict) or not row.get("path"):
            continue
        rel = PurePosixPath(str(row["path"]).replace("\\", "/"))
        if rel.is_absolute() or any(part in {"", ".", ".."} for part in rel.parts):
            return {"exported": False, "reason": "the build manifest contains an unsafe file path"}
        source = root.joinpath(*rel.parts)
        if source.is_symlink() or not source.is_file():
            return {"exported": False, "reason": f"a recorded build file is missing: {rel.as_posix()}"}
        resolved = source.resolve()
        if root not in resolved.parents:
            return {"exported": False, "reason": f"a build file escaped its project folder: {rel.as_posix()}"}
        total += source.stat().st_size
        if len(paths) >= MAX_PACKAGE_FILES or total > MAX_PACKAGE_BYTES:
            return {"exported": False, "reason": "the accepted project exceeds output-package limits"}
        paths.append((rel, source))

    names = {rel.as_posix() for rel, _ in paths}
    if "index.html" not in names:
        return {"exported": False, "reason": "the accepted game has no index.html entry point"}
    if is_game_request(GOAL) and "assets/sprites.svg" not in names:
        return {"exported": False, "reason": "the accepted game package does not include assets/sprites.svg"}

    output_dir.mkdir(parents=True, exist_ok=True)
    for rel, source in paths:
        target = output_dir.joinpath(*rel.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

    screenshot_src = root / "browser-preview.png"
    screenshot_name = None
    if screenshot_src.is_file() and not screenshot_src.is_symlink():
        shutil.copy2(screenshot_src, output_dir / "browser-preview.png")
        screenshot_name = "browser-preview.png"

    report = {
        "project_id": project_id,
        "status": status,
        "acceptance_verified": True,
        "implementation_stage": owner.get("key"),
        "game_art": {"passed": art.get("passed"), "symbols": art.get("symbols"),
                     "missing": art.get("missing")},
        "browser": {key: browser.get(key) for key in (
            "required", "probed", "passed", "reason", "title", "visible_sprites",
            "player_x_before", "player_x_after", "console_errors", "page_errors")},
        "screenshot": screenshot_name,
        "files": sorted(names),
    }
    (output_dir / "acceptance.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "RUNNING.md").write_text(
        "# World 1-1 browser game\n\n"
        "Run a local static server from this directory, for example `python -m http.server 8000`, "
        "then open `http://127.0.0.1:8000/` in a browser. Keep the relative `assets/` folder "
        "next to `index.html`.\n\n"
        "Controls: Left/Right Arrow to move; Space or Up Arrow to jump. On touch screens, "
        "use the on-screen controls. `acceptance.json` records the automated checks; "
        "`browser-preview.png` is included when the real-browser probe saved a screenshot.\n",
        encoding="utf-8")
    return {"exported": True, "output_dir": str(output_dir),
            "files": sorted(names), "count": len(paths), "bytes": total,
            "screenshot": screenshot_name}


def summary(markdown: str) -> None:
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(markdown + "\n")
    print(markdown, flush=True)


def _progress_message(project, elapsed: int) -> str:
    """Compact heartbeat for a long model call; never emits credential data."""
    def field(obj, key, default=None):
        return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)

    raw_status = field(project, "status", "unknown")
    status = str(getattr(raw_status, "value", raw_status))
    parts = [f"elapsed={elapsed}s", f"project={status}"]
    metadata = field(project, "metadata", {}) or {}
    state = metadata.get("departmental", {}) if isinstance(metadata, dict) else {}
    stages = state.get("stages", []) if isinstance(state, dict) else []
    current = next((stage for stage in stages if stage.get("status") == "in_progress"), None)
    if current is None:
        current = next((stage for stage in reversed(stages)
                        if stage.get("status") == "needs_revision"), None)
    if current:
        parts.append(f"unit={current.get('name') or current.get('key') or 'unknown'}")
        parts.append(f"attempt={current.get('attempts', 0)}")
        build = current.get("build") or {}
        build_note = str(build.get("run_text") or build.get("reason") or "")
        if build_note:
            parts.append(f"build={build_note[:180]}")
    usage = field(project, "usage", {}) or {}
    if isinstance(usage, dict):
        for key in ("turns", "tokens", "seconds"):
            if usage.get(key) is not None:
                parts.append(f"{key}={usage[key]}")
    return "[live-project] heartbeat: " + " | ".join(parts)


async def _run_with_heartbeats(service, project_id: str, *, interval: float = HEARTBEAT_SECONDS):
    """Run the project while printing persisted department progress periodically."""
    task = asyncio.create_task(service.run_project_blocking(project_id))
    started = time.monotonic()
    try:
        while not task.done():
            done, _ = await asyncio.wait({task}, timeout=max(0.001, float(interval)))
            if done:
                break
            elapsed = int(time.monotonic() - started)
            try:
                project = service.get_project(project_id)
                message = _progress_message(project, elapsed) if project else (
                    f"[live-project] heartbeat: elapsed={elapsed}s | project record unavailable")
            except Exception as exc:
                message = (f"[live-project] heartbeat: elapsed={elapsed}s | "
                           f"progress read failed ({type(exc).__name__})")
            print(message, flush=True)
        return await task
    except BaseException:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise


def project_diagnostics(state: dict) -> list[str]:
    """Expose the implementation's final gate failures in the run summary.

    The previous live run spent 147 Engineering attempts but its Actions
    annotations only said "Engineering was not approved". Keep the final
    build/art/browser evidence visible even when the evidence ZIP cannot be
    downloaded from the runner environment.
    """
    lines = []
    for stage in (state or {}).get("stages") or []:
        if (stage.get("kind") != "other:engineering" and stage.get("key") != "engineering"
                and not isinstance(stage.get("build"), dict)):
            continue
        name = str(stage.get("name") or stage.get("key") or "implementation")
        lines.append(
            f"**Implementation:** {name}; status={stage.get('status')}; "
            f"attempts={stage.get('attempts', 0)}"
        )
        build = stage.get("build") or {}
        if build:
            text = str(build.get("run_text") or build.get("reason") or "no build note")
            lines.append(
                f"**Build gate:** built={build.get('built')}; accepted={build.get('ok')}; "
                f"{text[:700]}"
            )
            art = build.get("art_validation") or {}
            if art.get("required"):
                missing = ", ".join(str(item) for item in (art.get("missing") or [])) or "none"
                lines.append(
                    f"**Art gate:** passed={art.get('passed')}; missing={missing}; "
                    f"{str(art.get('reason') or '')[:500]}"
                )
            browser = build.get("browser_probe") or {}
            if browser.get("required"):
                failures = "; ".join(str(item) for item in (browser.get("failures") or [])[:6])
                lines.append(
                    f"**Browser gate:** probed={browser.get('probed')}; passed={browser.get('passed')}; "
                    f"{str(browser.get('reason') or failures or 'no reason recorded')[:700]}"
                )
        blocker_parts = []
        status_note = str(stage.get("status_note") or "").strip()
        if status_note:
            blocker_parts.append(status_note)
        escalation = stage.get("escalation") or {}
        blocker_parts.extend(str(item).strip() for item in (escalation.get("open_items") or [])
                             if str(item).strip())
        if blocker_parts:
            lines.append("**Last blocker:** " + " | ".join(blocker_parts)[:1400])
    return lines


async def main() -> int:
    shutil.rmtree(OUTPUT_DIR, ignore_errors=True)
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
        # Keep the reviewers' gates strict, but cap repeated attempts. Reaching
        # the cap fails closed with diagnostics instead of looping for hours.
        budget={"max_rounds": PROJECT_MAX_ROUNDS},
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
        await asyncio.wait_for(
            _run_with_heartbeats(service, project.project_id), timeout=TIMEOUT_SECONDS)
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
    summary(f"**Departmental software acceptance verified:** {state.get('acceptance_verified') is True}\n")
    summary("**Revision policy:** unlimited review rounds; the work remains blocked until approval.\n")
    for line in project_diagnostics(state):
        summary(line)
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

    from ai_company.core.build_lab import workspace_root
    build_dir = workspace_root(db, project.project_id)
    files = sorted(
        path.relative_to(build_dir).as_posix()
        for path in build_dir.rglob("*")
        if path.is_file() and not path.is_symlink()
        and "node_modules" not in path.parts
        and path.name not in {"browser-preview.png", "preview.png", "frame.png"}
        and not any(part.startswith(".") for part in path.relative_to(build_dir).parts)
    )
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
    package = export_accepted_game(status=status, state=state, build_dir=build_dir,
                                   output_dir=OUTPUT_DIR, project_id=project.project_id)
    if package.get("exported"):
        summary(f"\n**Game package:** accepted output staged at `{package['output_dir']}` "
                f"({package['count']} project files, {package['bytes']} bytes).\n")
        summary("**Package contents:** " + ", ".join(package["files"]) + "\n")
        if package.get("screenshot"):
            summary("**Browser screenshot:** " + package["screenshot"] + "\n")
    else:
        summary("\n**Game package:** not created — " + str(package.get("reason")) + "\n")
    db.close()
    return 0 if status == "completed" and state.get("acceptance_verified") is True \
        and package.get("exported") is True else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
