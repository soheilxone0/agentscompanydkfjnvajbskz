"""Run the founder's request through the real company, with the real model.

Called from .github/workflows/live-model-check.yml. It starts the company, sends
the Mario brief, waits, then reports the complete saved document from every
stage alongside unit verdicts, the build result, rendered frame, and visual match.

It exits non-zero when the company did not finish, so a green job means the
model really built the thing -- not that a script ran without raising.
"""
from __future__ import annotations

import asyncio
import html
import json
import os
import re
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
STAGE_OUTPUT_DIR = Path("/tmp/live-project-stage-outputs")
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


def _stage_document(record: dict) -> str:
    """Render a stage's saved artifact as a readable, provenance-labelled document."""
    name = html.escape(str(record.get("name") or record.get("key") or "Unnamed stage"))
    status = html.escape(str(record.get("status") or "unknown"))
    lines = [f"# {name} — {status} (snapshot)", ""]
    if record.get("artifact_id"):
        lines.append(f"**Artifact:** `{record['artifact_id']}`")
    lines.append(f"**Stage key:** `{record.get('key') or 'unknown'}`")
    lines.append(f"**Attempts:** {record.get('attempts', 0)}")
    if record.get("version") is not None:
        lines.append(f"**Artifact version:** {record['version']}")
    if record.get("author"):
        lines.append(f"**Author:** `{record['author']}`")
    if record.get("title"):
        lines.append(f"**Artifact title:** {html.escape(str(record['title']))}")
    if record.get("manager") or record.get("producer"):
        lines.append(f"**Manager / author:** `{record.get('manager') or 'unknown'}` / `{record.get('producer') or record.get('author') or 'unknown'}`")
    if record.get("board_review_assignment"):
        lines.append(f"**Board review handling:** `{record['board_review_assignment']}`")
    if record.get("approved"):
        lines.append("**Approval at capture:** approved for handoff")
    elif record.get("artifact_id"):
        lines.append("**Approval at capture:** not yet recorded; this is the latest saved output")
    if record.get("note"):
        lines.extend(["", "**Stage blocker:** " + str(record["note"])])
    if record.get("open_items"):
        lines.extend(["", "**Open items:** " + " · ".join(str(item) for item in record["open_items"])])
    if record.get("reviews"):
        lines.extend(["", "## Reviews of this artifact", ""])
        for review in record["reviews"]:
            reviewer = review.get("reviewer") or "unknown reviewer"
            lane = review.get("lane") or "review"
            verdict = review.get("verdict") or "unknown"
            lines.append(f"- **{lane} — {reviewer}: `{verdict}`**")
            for reason in review.get("gate_reasons") or []:
                lines.append(f"  - Gate: {reason}")
            for item in review.get("required_changes") or []:
                lines.append(f"  - Required change: {item}")
            for finding in review.get("findings") or []:
                lines.append(f"  - Finding: {finding}")
    lines.extend(["", "## Document content (verbatim)", ""])
    content = record.get("content")
    document = "\n".join(lines) + "\n"
    if content:
        body = str(content)
        document += body
        if not body.endswith("\n"):
            document += "\n"
    else:
        document += "No saved document content is available for this stage.\n"
        if record.get("note"):
            document += "\n**Recorded note:** " + str(record["note"]) + "\n"
    return document


def _workflow_command_data(value: str) -> str:
    """Escape model text before embedding it in one GitHub workflow-command line."""
    return str(value).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _emit_stage_document_annotations(record: dict, *, chunk_chars: int = 6000) -> None:
    """Publish a full stage document as live GitHub annotations, in safe chunks."""
    document = _stage_document(record)
    size = max(1000, int(chunk_chars))
    chunks = [document[index:index + size] for index in range(0, len(document), size)] or [""]
    stage_number = int(record.get("index") or 0)
    for part, chunk in enumerate(chunks, start=1):
        title = f"Department output {stage_number} part {part}/{len(chunks)}"
        print(f"::notice title={title}::{_workflow_command_data(chunk)}", flush=True)


def collect_stage_outputs(db, project_id: str, state: dict) -> list[dict]:
    """Read the exact latest/approved departmental artifacts from the project DB."""
    artifacts = db.list_artifacts(project_id)
    by_id = {}
    by_key = {}
    for artifact in artifacts or []:
        if not isinstance(artifact, dict):
            continue
        artifact_id = str(artifact.get("artifact_id") or "")
        key = str(artifact.get("key") or "")
        if artifact_id:
            by_id[artifact_id] = artifact
        if key:
            by_key.setdefault(key, []).append(artifact)

    def artifact_order(item):
        try:
            version = int(item.get("version") or 0)
        except (TypeError, ValueError):
            version = 0
        try:
            updated_at = int(item.get("updated_at") or item.get("created_at") or 0)
        except (TypeError, ValueError):
            updated_at = 0
        return version, updated_at, str(item.get("artifact_id") or "")

    records = []
    for index, stage in enumerate((state or {}).get("stages") or [], start=1):
        if not isinstance(stage, dict):
            continue
        key = str(stage.get("key") or f"stage-{index}")
        approved_id = str(stage.get("approved_artifact_id") or "")
        current_id = str(stage.get("artifact_id") or "")
        artifact = by_id.get(approved_id or current_id)
        if artifact is None:
            candidates = by_key.get(f"department_{key}") or []
            artifact = max(candidates, key=artifact_order) if candidates else None
        artifact = artifact or {}
        artifact_id = str(artifact.get("artifact_id") or approved_id or current_id)
        escalation = stage.get("escalation") or {}
        note = str(stage.get("status_note") or escalation.get("reason") or "")
        latest_reviews = []
        for review in stage.get("reviews") or []:
            if not isinstance(review, dict):
                continue
            review_artifact = str(review.get("artifact_id") or "")
            if artifact_id and review_artifact and review_artifact != artifact_id:
                continue
            latest_reviews.append({
                "reviewer": str(review.get("reviewer") or ""),
                "lane": str(review.get("lane") or ""),
                "verdict": str(review.get("verdict") or "unknown"),
                "model_verdict": str(review.get("model_verdict") or ""),
                "findings": [str(item)[:300] for item in (review.get("findings") or [])[:4]],
                "required_changes": [str(item)[:400] for item in (review.get("required_changes") or [])[:6]],
                "gate_reasons": [str(item)[:400] for item in (review.get("gate_reasons") or [])[:6]],
            })
        name = str(stage.get("name") or key)
        records.append({
            "index": index,
            "key": key,
            "name": name,
            "status": str(stage.get("status") or "unknown"),
            "attempts": stage.get("attempts", 0),
            "artifact_id": artifact_id,
            "approved": bool(approved_id and artifact_id == approved_id),
            "title": str(artifact.get("title") or ""),
            "author": str(artifact.get("author") or ""),
            "manager": str(stage.get("manager") or ""),
            "producer": str(stage.get("producer") or ""),
            "board_review_assignment": str(stage.get("board_review_assignment") or ""),
            "version": artifact.get("version"),
            "content": str(artifact.get("content") or ""),
            "citations": artifact.get("citations") or [],
            "reviews": latest_reviews[-16:],
            "open_items": [str(item)[:800] for item in (stage.get("open_items") or [])[:12]],
            "note": note,
            "file_name": f"{index:02d}-{re.sub(r'[^A-Za-z0-9._-]+', '-', key).strip('.-') or 'stage'}.md",
        })
    return records


def persist_stage_outputs(records: list[dict], project_id: str, output_dir: Path = STAGE_OUTPUT_DIR) -> dict:
    """Write a durable, human-readable snapshot for the Actions artifact."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    expected = {record["file_name"] for record in records}
    expected.update({"README.md", "manifest.json"})
    for path in output_dir.glob("*.md"):
        if path.name not in expected and path.is_file() and not path.is_symlink():
            path.unlink()

    manifest_stages = []
    for record in records:
        (output_dir / record["file_name"]).write_text(
            _stage_document(record), encoding="utf-8")
        manifest_stages.append({key: value for key, value in record.items() if key != "content"})
    manifest = {"project_id": project_id, "stages": manifest_stages}
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "README.md").write_text(
        "# Department stage outputs\n\n"
        "Each numbered Markdown file contains the complete saved artifact body for one stage, "
        "without shortening it. Approved outputs are identified as approved; otherwise the file "
        "contains the latest saved output and clearly states that approval was not recorded. "
        "`manifest.json` records stage status, artifact provenance, citations, blocker notes, and the latest review requests for the saved artifact.\n",
        encoding="utf-8")
    return {"output_dir": str(output_dir), "count": len(records),
            "documents": sum(bool(record.get("content")) for record in records)}


def publish_stage_outputs(db, project_id: str, state: dict, *,
                          output_dir: Path = STAGE_OUTPUT_DIR,
                          announced: set[str] | None = None,
                          include_missing: bool = False) -> list[dict]:
    """Persist every stage snapshot and publish each new full document to the job summary."""
    records = collect_stage_outputs(db, project_id, state)
    persist_stage_outputs(records, project_id, output_dir)
    if announced is None:
        announced = set()
    had_announcements = bool(announced)

    new_records = []
    for record in records:
        identity = record.get("artifact_id") or (
            f"missing:{record.get('key')}:{record.get('status')}" if include_missing else "")
        if not identity or identity in announced:
            continue
        if not record.get("artifact_id") and not include_missing:
            continue
        announced.add(identity)
        new_records.append(record)
    if new_records:
        path = os.getenv("GITHUB_STEP_SUMMARY")
        heading = "## Department deliverables (complete saved outputs)\n\n" if not had_announcements else ""
        rendered = "\n" + heading + "\n".join(_stage_document(record) for record in new_records)
        if path:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(rendered + "\n")
        else:
            # Outside Actions, show the same full text in the terminal. In Actions
            # it goes only to the Markdown summary, never back through log commands.
            print(rendered, flush=True)
        for record in new_records:
            _emit_stage_document_annotations(record)
            print("[live-project] stage output published: "
                  f"{record.get('name')} | status={record.get('status')} | "
                  f"artifact={record.get('artifact_id') or 'none'} | "
                  f"characters={len(record.get('content') or '')}", flush=True)
    return records


def _progress_message(project, elapsed: int, active_calls: list[dict] | None = None) -> str:
    """Compact heartbeat for a long call; never emits prompts or credential data."""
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
    for call in (active_calls or [])[:3]:
        if not isinstance(call, dict):
            continue
        agent = str(call.get("agent_id") or "unknown").replace(" ", "_")[:80]
        kind = str(call.get("kind") or "model").replace(" ", "_")[:80]
        try:
            age = max(0, int(time.time() - float(call.get("started_at") or time.time())))
        except (TypeError, ValueError, OverflowError):
            age = 0
        activity_type = str(call.get("activity_type") or "model").replace(" ", "_")[:32]
        identity = f"{agent}/{kind}" if activity_type == "model" else f"{activity_type}/{agent}/{kind}"
        label = f"in_flight={identity} age={age}s"
        try:
            timeout = float(call.get("timeout_seconds"))
        except (TypeError, ValueError):
            timeout = 0
        if timeout > 0:
            label += f" deadline={timeout:g}s"
        parts.append(label)
    return "[live-project] heartbeat: " + " | ".join(parts)


async def _run_with_heartbeats(service, project_id: str, *, interval: float = HEARTBEAT_SECONDS,
                              stage_announcements: set[str] | None = None,
                              stage_output_dir: Path = STAGE_OUTPUT_DIR,
                              plan: dict | None = None):
    """Run the project, preserving and publishing departmental outputs as they appear."""
    runner = (service.run_project_blocking(project_id, plan=plan)
              if plan is not None else service.run_project_blocking(project_id))
    task = asyncio.create_task(runner)
    from ai_company.core.activity import get_activity_tracker
    started = time.monotonic()
    announcements = stage_announcements if stage_announcements is not None else set()
    try:
        while not task.done():
            done, _ = await asyncio.wait({task}, timeout=max(0.001, float(interval)))
            if done:
                break
            elapsed = int(time.monotonic() - started)
            try:
                project = service.get_project(project_id)
                active_calls = get_activity_tracker().snapshot(project_id)
                message = _progress_message(project, elapsed, active_calls=active_calls) if project else (
                    f"[live-project] heartbeat: elapsed={elapsed}s | project record unavailable")
                if project:
                    metadata = (project.get("metadata", {}) if isinstance(project, dict)
                                else getattr(project, "metadata", {})) or {}
                    state = metadata.get("departmental", {}) if isinstance(metadata, dict) else {}
                    db = getattr(service, "db", None)
                    if db is not None and isinstance(state, dict):
                        publish_stage_outputs(
                            db, project_id, state, output_dir=stage_output_dir,
                            announced=announcements, include_missing=False)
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
    shutil.rmtree(STAGE_OUTPUT_DIR, ignore_errors=True)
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
        # Keep reviewer gates strict and do not impose a local revision-round cap.
        budget={"max_rounds": PROJECT_MAX_ROUNDS},
        metadata={"ceo_intake": {"autonomous_roles_authorized": True},
                  "visual_reference": {"path": str(REFERENCE), "source": "Super Mario Bros World 1-1"}},
    )
    summary(f"## Live project\n\n**Goal:** {GOAL}\n\n**Project:** `{project.project_id}`\n")
    summary(f"**Model:** `{settings.llm_model}` via `{settings.llm_base_url}`\n")
    # The caps this run actually received. A report that says "time budget
    # exhausted" without the number cannot be checked against the configured
    # limit, and a limit that silently did not arrive looks like a slow model.
    caps = (getattr(project, "budget", None) or {})
    display_caps = ", ".join(f"{k}={'unlimited' if v == -1 else v}" for k, v in caps.items())
    summary("**Budget:** " + display_caps + "\n")
    summary(f"**Server caps:** max_seconds={settings.max_seconds}, max_rounds={settings.max_rounds}, "
            f"max_turns={settings.max_turns}\n")

    started = time.time()
    stage_announcements: set[str] = set()
    try:
        await asyncio.wait_for(
            _run_with_heartbeats(service, project.project_id,
                                 stage_announcements=stage_announcements,
                                 stage_output_dir=STAGE_OUTPUT_DIR),
            timeout=TIMEOUT_SECONDS)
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
    stage_records = []
    try:
        stage_records = publish_stage_outputs(
            db, project.project_id, state, output_dir=STAGE_OUTPUT_DIR,
            announced=stage_announcements, include_missing=True)
        document_count = sum(bool(record.get("content")) for record in stage_records)
        summary(f"**Stage deliverables:** {document_count}/{len(stage_records)} saved document(s) "
                f"published in full to this summary and `{STAGE_OUTPUT_DIR}`.\n")
    except Exception as exc:
        summary(f"**Stage deliverables:** could not be read ({type(exc).__name__}); "
                "see the company evidence database artifact.\n")
    summary(f"**Departmental software acceptance verified:** {state.get('acceptance_verified') is True}\n")
    summary("**Revision policy:** unlimited review rounds; the work remains blocked until approval.\n")
    for line in project_diagnostics(state):
        summary(line)
    rows = ["| Unit | Status | Attempts | Artifact | Document characters |",
            "|---|---|---|---|---:|"]
    output_by_key = {record.get("key"): record for record in stage_records}
    for stage in state.get("stages") or []:
        record = output_by_key.get(stage.get("key"), {})
        rows.append(f"| {stage.get('name')} | {stage.get('status')} | {stage.get('attempts')} "
                    f"| `{stage.get('approved_artifact_id') or stage.get('artifact_id') or '-'}` "
                    f"| {len(record.get('content') or '')} |")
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
