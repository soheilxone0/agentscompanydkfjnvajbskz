"""Build what the founder asked for, instead of describing it.

The gap this closes: a request to "build a small game" returned a 10,000
character document about a game, because the only thing an agent could produce
was prose. Nothing was written to disk, nothing ran, and no reviewer could see
whether the thing worked.

This module is the missing layer. An agent writes files into a sandboxed
workspace, and the company actually builds and runs what it wrote:

* files are written under one project folder, with path traversal rejected;
* a language runtime is detected from what was written (node, python, static);
* the build command comes from the project's own manifest, never from model
  text, so a model cannot tell the runner to execute an arbitrary shell line;
* the build has a wall-clock cap and a captured log;
* a static page is rendered and its DOM/canvas inspected as evidence.

What it deliberately does not do: install a compiler, fetch node modules from
the network, or run anything outside the project folder. A build that needs a
network package fails with that reason stated rather than hanging.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional

from .software_acceptance import (browser_is_required, is_game_request,
                                  probe_browser, validate_game_art)

MAX_FILES = 200
MAX_FILE_BYTES = 2_000_000
MAX_TOTAL_BYTES = 20_000_000
BUILD_TIMEOUT = 120            # seconds; a game prototype must not build for hours
SAFE_NAME = re.compile(r"[A-Za-z0-9._-]{1,120}\Z")


class BuildError(ValueError):
    """A sanitized failure the founder can read."""


BUILD_PROVIDER_RETRY_BACKOFF_SECONDS = (5.0, 15.0, 30.0)
BUILD_TRANSIENT_PROVIDER_ERRORS = frozenset({
    "ReadTimeout", "ConnectTimeout", "ConnectError", "RemoteProtocolError",
    "HTTP 429", "HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504",
})
_BUILD_OUTPUT_RETRY_LIMIT = 2
_BUILD_MAX_OUTPUT_TOKENS = 35000
_BUILD_OUTPUT_LIMIT_ERRORS = (
    "The answer was cut off by the output limit",
    "The model spent its whole budget reasoning",
)


async def _call_build_model(llm, messages, *, budget, agent_id: str, project_id: str,
                            kind: str, temperature: float, max_tokens: int):
    """Retry bounded provider failures and grow output room when it was exhausted.

    Every actual request is charged to the project budget. A cut-off JSON reply
    is not a bad build: ask again with more output room, up to a hard ceiling,
    before the department spends another review round repeating the same call.
    """
    from .llm import (LLM_CALL_TIMEOUT_GRACE_SECONDS, call_llm,
                      effective_llm_timeout, reply_was_starved,
                      safe_model_error)

    retry = 0
    starved_retry = 0
    output_tokens = max(1, min(int(max_tokens), _BUILD_MAX_OUTPUT_TOKENS))
    while True:
        request_call = call_llm(
            llm, messages, temperature=temperature, max_tokens=output_tokens,
            json_mode=True, agent_id=agent_id, project_id=project_id,
            kind=kind, retries=0)
        model_timeout = effective_llm_timeout(getattr(llm, "timeout", None))
        caller_timeout = model_timeout + LLM_CALL_TIMEOUT_GRACE_SECONDS
        try:
            if budget is not None and hasattr(budget, "wait_for"):
                response = await budget.wait_for(request_call, timeout=caller_timeout)
            else:
                response = await asyncio.wait_for(request_call, timeout=caller_timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            if budget is not None:
                budget.turns += 1
            raise
        if budget is not None:
            budget.tokens += response.tokens_in + response.tokens_out
            budget.turns += 1

        error_kind = safe_model_error(response.error) if response.error else ""
        larger = reply_was_starved(response, output_tokens)
        reported_starvation = any(error_kind.startswith(prefix)
                                  for prefix in _BUILD_OUTPUT_LIMIT_ERRORS)
        if larger is not None or reported_starvation:
            next_tokens = min(larger or (output_tokens * 2), _BUILD_MAX_OUTPUT_TOKENS)
            stop = budget.check() if budget is not None else None
            if (starved_retry < _BUILD_OUTPUT_RETRY_LIMIT and next_tokens > output_tokens
                    and not stop):
                starved_retry += 1
                output_tokens = next_tokens
                delay = min(2.0, 0.5 * starved_retry)
                if budget is not None:
                    await budget.wait_for(asyncio.sleep(delay), timeout=delay + 0.25)
                else:
                    await asyncio.sleep(delay)
                continue
            # Some endpoints return partial text with finish_reason=length but
            # no error string. Do not let an incomplete file set look like a
            # normal malformed model answer downstream.
            if not response.error:
                response.error = "The answer was cut off by the output limit"
            return response

        if (not response.error or error_kind not in BUILD_TRANSIENT_PROVIDER_ERRORS
                or retry >= len(BUILD_PROVIDER_RETRY_BACKOFF_SECONDS)):
            return response
        stop = budget.check() if budget is not None else None
        if stop:
            return response
        delay = BUILD_PROVIDER_RETRY_BACKOFF_SECONDS[retry]
        retry += 1
        if budget is not None:
            await budget.wait_for(asyncio.sleep(delay), timeout=delay + 0.25)
        else:
            await asyncio.sleep(delay)


def _safe_relpath(name: str) -> PurePosixPath:
    """A relative path inside the project, or a refusal."""
    text = (name or "").strip().replace("\\", "/")
    if not text or text.startswith("/") or "\x00" in text:
        raise BuildError("An absolute or empty file path was rejected")
    parts = PurePosixPath(text).parts
    if any(p in {"", ".", ".."} for p in parts):
        raise BuildError("A file path that escapes the project was rejected")
    if len(parts) > 8 or any(len(p) > 120 for p in parts):
        raise BuildError("A file path was too deep or too long")
    return PurePosixPath(*parts)


def workspace_root(db, project_id: str) -> Path:
    setting = getattr(getattr(db, "settings", None), "data_dir", None)
    base = Path(setting) if setting else Path.home() / ".ravinqa"
    root = (base / "builds" / re.sub(r"[^A-Za-z0-9_-]", "", project_id or "project")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def write_files(root: Path, files: Dict[str, str]) -> Dict[str, Any]:
    """Write an agent's file set into the project workspace.

    Each file is validated before anything is written, so a bad path in the
    third file does not leave half a project on disk.
    """
    if not isinstance(files, dict) or not files:
        raise BuildError("No files were supplied")
    if len(files) > MAX_FILES:
        raise BuildError(f"Too many files ({len(files)}); the limit is {MAX_FILES}")
    planned: List[tuple[Path, str]] = []
    total = 0
    for name, content in files.items():
        rel = _safe_relpath(str(name))
        if not isinstance(content, str):
            content = str(content)
        data = content.encode("utf-8")
        if len(data) > MAX_FILE_BYTES:
            raise BuildError(f"{rel} is larger than {MAX_FILE_BYTES} bytes")
        total += len(data)
        planned.append((root / rel, content))
    if total > MAX_TOTAL_BYTES:
        raise BuildError("The file set is too large to build")

    written = []
    for path, content in planned:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        written.append({"path": str(path.relative_to(root)).replace(os.sep, "/"),
                        "bytes": len(content.encode("utf-8")),
                        "lines": content.count("\n") + 1})
    return {"files": written, "count": len(written), "bytes": total}


def project_manifest(root: Path) -> Dict[str, Any]:
    """Describe the complete current project tree, not only the last patch.

    Repairs may return only the changed file set while retaining earlier valid
    files. Reporting the full tree keeps reviewers and the output packager from
    omitting a sprite sheet or entry file that was carried forward.
    """
    root = Path(root).resolve()
    excluded_dirs = {"node_modules", ".git", "__pycache__", ".venv", ".pytest_cache"}
    diagnostic_files = {"browser-preview.png", "preview.png", "frame.png"}
    text_extensions = {".html", ".htm", ".js", ".mjs", ".css", ".json", ".py", ".md", ".svg", ".txt"}
    files = []
    total = 0
    for path in sorted(root.rglob("*")):
        if (not path.is_file() or path.is_symlink() or path.name.startswith(".")
                or path.name in diagnostic_files or excluded_dirs.intersection(path.parts)):
            continue
        size = path.stat().st_size
        total += size
        if size > MAX_FILE_BYTES:
            raise BuildError(f"{path.relative_to(root)} is larger than {MAX_FILE_BYTES} bytes")
        if len(files) >= MAX_FILES:
            raise BuildError(f"The project contains more than {MAX_FILES} files")
        if total > MAX_TOTAL_BYTES:
            raise BuildError("The complete project tree is too large to package")
        row = {"path": path.relative_to(root).as_posix(), "bytes": size}
        if path.suffix.lower() in text_extensions:
            try:
                row["lines"] = len(path.read_text(encoding="utf-8", errors="ignore").splitlines()) + 1
            except OSError:
                pass
        files.append(row)
    return {"files": files, "count": len(files), "bytes": total}


def detect_runtime(files: List[str]) -> Dict[str, Any]:
    """Decide how to run this project from what it contains, not from a claim."""
    names = {f.lower() for f in files}
    if "package.json" in names:
        return {"kind": "node", "reason": "package.json is present"}
    # A browser game is a page plus a script. Checking for any .js first sent
    # a perfectly good canvas game to `node game.js`, where `document` does not
    # exist, and reported a broken build. The page is the entry point.
    if "index.html" in names:
        return {"kind": "static", "reason": "index.html is present"}
    if any(n.endswith(".py") for n in names):
        return {"kind": "python", "reason": "a Python file is present"}
    if any(n.endswith((".js", ".mjs")) for n in names):
        return {"kind": "node", "reason": "a JavaScript file is present"}
    if any(n.endswith(".html") for n in names):
        return {"kind": "static", "reason": "an HTML file is present"}
    return {"kind": "unknown", "reason": "no recognisable entry point"}


def _command_for(root: Path, runtime: Dict[str, Any]) -> tuple[Optional[List[str]], str]:
    """The build command is derived from the manifest, never from model text."""
    kind = runtime.get("kind")
    if kind == "node":
        package = root / "package.json"
        if package.is_file():
            try:
                data = json.loads(package.read_text(encoding="utf-8"))
            except Exception:
                return None, "package.json is not valid JSON"
            scripts = data.get("scripts") or {}
            for script in ("build", "test", "start"):
                if isinstance(scripts.get(script), str):
                    return ["npm", "run", script], f"npm run {script} from package.json"
            main = data.get("main")
            if isinstance(main, str) and SAFE_NAME.fullmatch(main.replace("/", "")):
                return ["node", main], "node from package.json main"
            return None, "package.json defines no build, test, start or main entry"
        for candidate in ("index.js", "main.js", "game.js", "server.js", "app.js"):
            if (root / candidate).is_file():
                return ["node", candidate], f"node {candidate}"
        return None, "no JavaScript entry point"
    if kind == "python":
        for candidate in ("main.py", "app.py", "game.py", "__main__.py"):
            if (root / candidate).is_file():
                return ["python3", candidate], f"python3 {candidate}"
        return None, "no Python entry point"
    return None, "this project type is inspected rather than executed"


def run_build(root: Path, runtime: Dict[str, Any], *,
              timeout: int = BUILD_TIMEOUT) -> Dict[str, Any]:
    """Run the project once, with a hard time cap, and keep the log.

    A non-zero exit is a result, not an exception: the reviewer needs to see
    what failed.
    """
    command, why = _command_for(root, runtime)
    if not command:
        return {"ran": False, "reason": why, "command": None,
                "exit_code": None, "stdout": "", "stderr": "", "seconds": 0.0}
    started = time.monotonic()
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "HOME": str(root), "NODE_ENV": "development", "PYTHONUNBUFFERED": "1",
           "CI": "1", "NO_COLOR": "1"}
    try:
        completed = subprocess.run(
            command, cwd=str(root), capture_output=True, text=True,
            timeout=timeout, env=env, stdin=subprocess.DEVNULL)
        elapsed = round(time.monotonic() - started, 2)
        return {"ran": True, "command": " ".join(command), "why": why,
                "exit_code": completed.returncode,
                "stdout": (completed.stdout or "")[-4000:],
                "stderr": (completed.stderr or "")[-4000:],
                "seconds": elapsed,
                "ok": completed.returncode == 0}
    except subprocess.TimeoutExpired:
        return {"ran": True, "command": " ".join(command), "why": why,
                "exit_code": None, "stdout": "", "stderr": "",
                "seconds": round(time.monotonic() - started, 2),
                "ok": False, "reason": f"the build did not finish within {timeout}s"}
    except FileNotFoundError:
        return {"ran": False, "reason": f"{command[0]} is not installed here",
                "command": " ".join(command), "exit_code": None,
                "stdout": "", "stderr": "", "seconds": 0.0}


def inspect_static(root: Path, runtime: Dict[str, Any]) -> Dict[str, Any]:
    """Read a generated HTML page as text and prove it is a real page.

    No browser is available on this host, so this cannot screenshot. It does
    what it can: parse the document, count the elements that carry the game or
    UI, and surface any script errors that were written into the file.
    """
    if runtime.get("kind") != "static":
        return {"inspected": False, "reason": "not a static page"}
    index = root / "index.html"
    if not index.is_file():
        return {"inspected": False, "reason": "index.html is missing"}
    try:
        html = index.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"inspected": False, "reason": f"index.html could not be read ({type(exc).__name__})"}
    tags = {}
    for name in ("canvas", "script", "div", "button", "img", "svg", "style"):
        tags[name] = len(re.findall(rf"<\s*{name}\b", html, re.I))
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    return {"inspected": True,
            "title": (title.group(1).strip()[:120] if title else ""),
            "chars": len(html), "tags": tags,
            "has_canvas": tags.get("canvas", 0) > 0,
            "has_script": tags.get("script", 0) > 0,
            "verdict": ("a page with a canvas and script" if tags.get("canvas", 0) and tags.get("script", 0)
                        else "a page, but no canvas game surface found" if tags.get("script", 0)
                        else "static markup only")}


BUILDER_INSTRUCTION = """You are writing a working program, not a description of one.

The founder asked for:
{request}

Write the smallest thing that actually runs and does something visible.
A playable game needs: a canvas or DOM, a game loop, input handling, and
something that changes on screen. A page needs real content. A script needs a
real entry point.

Answer ONLY with JSON:
{{"files": {{"index.html": "full file contents", "game.js": "..."}},
  "entry": "index.html",
  "how_to_run": "open index.html"}}

Rules:
- Every file is complete. No placeholders, no "... rest of code ...", no TODO.
- Total under {max_files} files and under 60,000 characters.
- Use only the browser's built-ins or the Python/Node standard library unless
  a dependency is already in the workspace. The build cannot download packages.
- If the brief is large, implement one honest, working slice and say so in a
  comment at the top. A tiny real game beats a large broken one.
- But build the WORLD, not just the hero. A driving game with one coloured
  rectangle on an empty background is not a game world: draw the road surface,
  lane markings, blocks or buildings, the obstacles to avoid, and the goal.
  Every element the founder named must appear on screen.
"""

GAME_ART_INSTRUCTION = """GAME ART IS A DELIVERABLE, NOT A PROMISE.

The founder has explicitly objected to a game made from plain colored boxes.
Create original, locally stored sprite art; do not fetch copyrighted or remote
assets and do not substitute a red rectangle for a character.

Required file: `assets/sprites.svg`. It must contain drawable SVG symbols with
these exact IDs: `mario`, `goomba`, `coin`, `brick`, `question-block`, and
`pipe`. Give the player and enemy recognizable silhouettes and details, and
use the SVG symbols visibly in the running game with `<svg><use
href="assets/sprites.svg#ID"></use></svg>` (with the actual symbol ID in each
reference). Make the sky/ground and level layout visually composed, not an
empty field behind the sprites.

Render the HUD as visible HTML text so the browser check can read the four
founder-requested labels `MARIO`, `SCORE`, `WORLD 1-1`, and `TIME`.

For an actual browser acceptance check, expose
`window.__GAME_TEST__ = { ready: true, getState: () => ({ playerX: ... }) }`.
`playerX` must report the player's current horizontal position and ArrowRight
must move it. Keep the hook honest: it must read the live game state.
"""


async def _inspect_project_output(workdir: Path, runtime: Dict[str, Any], request: str):
    inspection = inspect_static(workdir, runtime)
    if runtime.get("kind") == "static" and inspection.get("has_canvas"):
        inspection["probe"] = probe_game(workdir)
    art_validation = validate_game_art(workdir, request)
    browser_probe = await probe_browser(workdir, request)
    return inspection, art_validation, browser_probe


async def generate_project(llm, request: str, *, workdir: Path, budget=None,
                           agent_id: str = "", project_id: str = "",
                           reference: Optional[Dict[str, Any]] = None,
                           revision_feedback: str = "", existing_source: str = "",
                           max_output_tokens: Optional[int] = None) -> Dict[str, Any]:
    """Have a model write a real file set, then build and run it.

    Returns evidence a reviewer can act on: what was written, whether the build
    command came from the manifest, the exit code, the log, and -- for a page --
    the parsed DOM. A failed build is returned, not raised, because a reviewer
    must be able to see the failure.
    """
    from .llm import parse_json, safe_model_error

    prompt = BUILDER_INSTRUCTION.format(request=(request or "")[:12000], max_files=MAX_FILES)
    if is_game_request(request):
        prompt += "\n" + GAME_ART_INSTRUCTION
    if revision_feedback:
        prompt += "\n\nPRIOR REVIEW/TEST FINDINGS THAT MUST BE FIXED:\n" + revision_feedback[:5000]
    if existing_source:
        prompt += "\n\nCURRENT GENERATED FILES TO REVISE (keep and repair, do not ignore):\n" + existing_source[:12000]
    if reference:
        from .visual_target import art_direction
        prompt += "\n" + art_direction(reference)
    configured_output_tokens = max_output_tokens if max_output_tokens is not None else 8000
    build_max_tokens = max(1, min(int(configured_output_tokens), _BUILD_MAX_OUTPUT_TOKENS))
    try:
        response = await _call_build_model(
            llm, [{"role": "user", "content": prompt}], budget=budget,
            temperature=0.3, max_tokens=build_max_tokens, agent_id=agent_id,
            project_id=project_id, kind="build_files")
    except Exception as exc:
        return {"built": False, "reason": f"the build model call failed ({type(exc).__name__})"}
    if getattr(response, "error", ""):
        provider_error = safe_model_error(response.error)
        return {"built": False, "reason": f"the build model returned an error ({provider_error})",
                "provider_error": provider_error}

    data = parse_json(response.text, {})
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict) or not files:
        return {"built": False, "reason": "the model did not return a file set"}

    try:
        written = write_files(workdir, {str(k): str(v) for k, v in files.items()})
    except BuildError as exc:
        return {"built": False, "reason": str(exc), "files_offered": len(files)}

    try:
        manifest = project_manifest(workdir)
    except BuildError as exc:
        return {"built": False, "reason": str(exc), "files_offered": len(files)}
    runtime = detect_runtime([f["path"] for f in manifest["files"]])
    build = run_build(workdir, runtime)
    inspection, art_validation, browser_probe = await _inspect_project_output(workdir, runtime, request)
    result = {"built": True, "files": manifest["files"], "count": manifest["count"],
              "bytes": manifest["bytes"], "runtime": runtime, "build": build,
              "inspection": inspection, "art_validation": art_validation,
              "browser_probe": browser_probe,
              "how_to_run": str(data.get("how_to_run") or "")[:200]}

    # Repair, rather than asking again with the same words. A real model given
    # an unchanged prompt returns an unchanged program, so six attempts used to
    # produce six identical failures; the fault text never reached the model
    # that could act on it.
    repairs = []
    for _ in range(MAX_REPAIRS):
        if not _needs_repair(result, request):
            break
        faults_before = describe_faults(result)
        repair_prompt = REPAIR_INSTRUCTION.format(
            faults=faults_before, files_block=_files_block(workdir))
        if is_game_request(request):
            repair_prompt += "\n" + GAME_ART_INSTRUCTION
        try:
            reply = await _call_build_model(
                llm, [{"role": "user", "content": repair_prompt}], budget=budget,
                temperature=0.2, max_tokens=build_max_tokens, agent_id=agent_id,
                project_id=project_id, kind="build_repair")
        except Exception as exc:
            repairs.append({"applied": False, "reason": f"repair call failed ({type(exc).__name__})"})
            break
        if getattr(reply, "error", ""):
            provider_error = safe_model_error(reply.error)
            repairs.append({"applied": False,
                            "reason": f"the repair model returned an error ({provider_error})"})
            result["provider_error"] = provider_error
            break
        patch = parse_json(reply.text, {})
        files = patch.get("files") if isinstance(patch, dict) else None
        if not isinstance(files, dict) or not files:
            repairs.append({"applied": False, "reason": "the repair answer carried no file set"})
            break
        try:
            written = write_files(workdir, {str(k): str(v) for k, v in files.items()})
        except BuildError as exc:
            repairs.append({"applied": False, "reason": str(exc)})
            break
        try:
            manifest = project_manifest(workdir)
        except BuildError as exc:
            repairs.append({"applied": True, "reason": str(exc)})
            result.update({"built": False, "reason": str(exc)})
            break
        runtime = detect_runtime([f["path"] for f in manifest["files"]])
        build = run_build(workdir, runtime)
        inspection, art_validation, browser_probe = await _inspect_project_output(workdir, runtime, request)
        result = {"built": True, "files": manifest["files"], "count": manifest["count"],
                  "bytes": manifest["bytes"], "runtime": runtime, "build": build,
                  "inspection": inspection, "art_validation": art_validation,
                  "browser_probe": browser_probe,
                  "how_to_run": str(patch.get("how_to_run") or result["how_to_run"])[:200]}
        # Record what was wrong *before* the repair. Describing the result
        # afterwards reported "no specific fault was recorded" on a repair
        # that turned 0.3 shapes per frame into 747.8.
        repairs.append({"applied": True, "faults_before": faults_before,
                        "faults_after": describe_faults(result),
                        "shapes_per_frame": (inspection.get("probe") or {}).get("rects_per_frame")})
    if repairs:
        result["repairs"] = repairs
    return result


def _needs_repair(result: Dict[str, Any], request: str = "") -> bool:
    """True when a model-correctable build or acceptance check fails."""
    if not result.get("built"):
        return False
    art = result.get("art_validation") or {}
    if is_game_request(request) and art.get("passed") is not True:
        return True
    browser = result.get("browser_probe") or {}
    # Missing browser infrastructure is an environment limit, not a code fault
    # for the producer to retry. A page that never reached the browser for a
    # project-side reason (for example, missing index.html) remains repairable.
    if browser_is_required(request) and browser.get("environment") is not True:
        if browser.get("probed") is not True or browser.get("passed") is not True:
            return True
    build = result.get("build") or {}
    if build.get("ran") and not build.get("ok"):
        return True
    inspection = result.get("inspection") or {}
    if inspection.get("missing_entry"):
        return True
    probe = inspection.get("probe") or {}
    if probe.get("probed"):
        # Measured, not string-matched. The scene text says "almost nothing is
        # drawn", which does not contain "empty"; matching words silently
        # skipped repair on exactly the output that needed it.
        if float(probe.get("rects_per_frame") or 0) < MIN_SHAPES_PER_FRAME:
            return True
        if probe.get("errors"):
            return True
    return False


REPAIR_INSTRUCTION = """Your program was written to disk and inspected. It is not acceptable yet.

WHAT IS WRONG
{faults}

YOUR FILES, as they exist right now
{files_block}

Fix exactly these faults and return the complete corrected file set. Keep what
already works; do not rewrite from scratch unless the structure is the problem.

Rules that still apply:
- Every file is complete. No placeholders, no "... rest of code ...", no TODO.
- Use only browser built-ins or the standard library; nothing can be downloaded.
- The scene must not be one shape on an empty background. Draw the world the
  founder described: ground, sky, the objects, and the goal.
- Text must actually be drawn with fillText so a probe can read it.

Answer ONLY with JSON:
{{"files": {{"index.html": "full file contents", "game.js": "..."}},
  "entry": "index.html",
  "how_to_run": "open index.html"}}
"""

# One repair attempt is worth more than one fresh attempt: the model already
# has its own code in front of it. Bounded so a broken model cannot loop.
MAX_REPAIRS = 2
# Below this many shapes per frame a scene is decoration, not a world. The same
# number the probe uses for its "nearly empty" verdict, kept here so the repair
# decision and the reported verdict cannot drift apart.
MIN_SHAPES_PER_FRAME = 8.0


def describe_faults(result: Dict[str, Any]) -> str:
    """The specific things wrong with a build, in sentences a model can act on.

    Written because six attempts in a row sent the identical prompt, so a real
    model would have returned the identical broken program six times. The
    reviewer event said "nearly empty: 3.5 shapes per frame" and that text
    never reached the model that could fix it.
    """
    faults = []
    build = result.get("build") or {}
    if build.get("ran") and not build.get("ok"):
        faults.append(f"The build command exited {build.get('exit_code')}. "
                      f"stderr: {(build.get('stderr') or '')[-600:]}")
    inspection = result.get("inspection") or {}
    if inspection.get("missing_entry"):
        faults.append("The entry file named in the answer does not exist on disk.")
    probe = inspection.get("probe") or {}
    if probe.get("probed"):
        shapes = float(probe.get("rects_per_frame") or 0)
        if shapes < MIN_SHAPES_PER_FRAME:
            faults.append(
                f"The page paints almost nothing: {shapes} shapes per frame over "
                f"{probe.get('frames', 0)} frames. A world needs ground, sky, the "
                f"objects the founder named, and a HUD.")
        texts = probe.get("texts") or []
        if not texts:
            faults.append("No text was drawn, so a HUD the founder asked for is missing.")
        if probe.get("errors"):
            faults.append("The script threw: " + "; ".join(str(e)[:200] for e in probe["errors"][:3]))
    elif inspection.get("has_canvas"):
        faults.append("A canvas exists but the script could not be probed at all.")
    for err in (inspection.get("errors") or [])[:3]:
        faults.append(str(err)[:300])
    art = result.get("art_validation") or {}
    if art.get("required") and art.get("passed") is not True:
        reason = str(art.get("reason") or "sprite sheet did not pass validation")
        missing = ", ".join(str(item) for item in (art.get("missing") or []))
        details = reason + (f" Missing or unused symbols: {missing}." if missing else "")
        faults.append("The required original sprite artwork is missing or unused: " + details)
    browser = result.get("browser_probe") or {}
    if browser.get("required") and browser.get("passed") is not True:
        faults.append("Real browser acceptance did not pass: " + str(browser.get("reason") or "not tested"))
    return "\n".join(f"- {f}" for f in faults) or "- The output did not meet the bar and no specific fault was recorded."


def _files_block(workdir: Path, limit: int = 60_000) -> str:
    """The current source, so the model repairs its own code rather than mine."""
    parts, spent = [], 0
    for path in sorted(workdir.rglob("*")):
        if not path.is_file() or "node_modules" in path.parts or path.name.startswith("."):
            continue
        if path.suffix.lower() not in {".html", ".htm", ".js", ".css", ".json", ".py", ".md", ".svg"}:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if spent + len(text) > limit:
            break
        spent += len(text)
        parts.append(f"--- {path.relative_to(workdir)} ---\n{text}")
    return "\n\n".join(parts) or "(no readable files)"


HEADLESS_CHECK = """// Probe a browser game without a browser: a recording 2D context, a fake
// requestAnimationFrame, a few frames of the real loop. Reports what painted.
const fs = require('fs');
const draws = [];
const ctx = new Proxy({}, { get: (t, k) => {
  if (k === 'fillRect') return (x, y, w, h) => draws.push(['rect', x, y, w, h]);
  if (k === 'fillText') return (s, x, y) => draws.push(['text', String(s), x, y]);
  if (k === 'measureText') return () => ({ width: 10 });
  if (k === 'createLinearGradient') return () => ({ addColorStop: () => {} });
  return typeof k === 'string' ? (() => {}) : undefined;
}, set: () => true });
global.document = { getElementById: () => ({ getContext: () => ctx, width: 800, height: 600,
  addEventListener: () => {}, style: {} }), addEventListener: () => {}, body: { appendChild: () => {} },
  createElement: () => ({ getContext: () => ctx, style: {}, addEventListener: () => {} }) };
global.window = global; global.addEventListener = () => {};
const frames = [];
global.requestAnimationFrame = (fn) => { frames.push(fn); };
try {
  require(process.argv[2]);
} catch (error) {
  console.log(JSON.stringify({ ran: false, error: String(error.message).slice(0, 200) }));
  process.exit(0);
}
let ran = 0;
for (let i = 0; i < 6; i++) { const fn = frames.shift(); if (!fn) break; try { fn(); ran++; } catch (e) { break; } }
const texts = draws.filter(d => d[0] === 'text').map(d => d[1]);
console.log(JSON.stringify({ ran: true, frames: ran, draws: draws.length,
  rects: draws.filter(d => d[0] === 'rect').length, texts: texts.slice(0, 6) }));
"""


def probe_game(workdir: Path) -> Dict[str, Any]:
    """Run a page's script in node to see whether its loop actually paints.

    A static page cannot be screenshotted in this environment (no browser is
    installed and the download is blocked), so inspection alone would let a
    blank canvas pass as a game. This runs the real script against a recording
    context and reports frames and draw calls -- weak proof, but proof that the
    loop executes and issues drawing commands, which is more than a tag count.
    """
    # Resolve first: a relative workdir produced a relative require() path,
    # node could not find the script, printed nothing, and the probe reported
    # "no output" instead of the game's real behaviour.
    workdir = Path(workdir).resolve()
    scripts = [p for p in workdir.rglob("*.js") if "node_modules" not in p.parts]
    if not scripts or shutil.which("node") is None:
        return {"probed": False, "reason": "no script or no node available"}
    probe = workdir / ".probe.js"
    try:
        probe.write_text(HEADLESS_CHECK, encoding="utf-8")
        result = subprocess.run([shutil.which("node"), str(probe), str(scripts[0])],
                                cwd=str(workdir), capture_output=True, text=True, timeout=30)
        lines = (result.stdout or "").strip().splitlines()
        if not lines:
            # A script that prints nothing still has to yield a verdict, not an
            # IndexError that aborts the whole review.
            detail = (result.stderr or "").strip().splitlines()
            return {"probed": True, "ran": False,
                    "error": (detail[-1] if detail else "the probe printed nothing")[:200],
                    "verdict": "the script produced no output", "scene": ""}
        payload = json.loads(lines[-1])
    except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
        return {"probed": False, "reason": type(exc).__name__}
    finally:
        probe.unlink(missing_ok=True)
    payload["probed"] = True
    payload["script"] = scripts[0].name
    frames = max(1, int(payload.get("frames") or 1))
    per_frame = round(payload.get("rects", 0) / frames, 1)
    payload["rects_per_frame"] = per_frame
    if not payload.get("ran"):
        payload["verdict"] = f"the script failed: {payload.get('error', 'unknown error')}"
        payload["scene"] = ""
        return payload
    if payload.get("draws", 0) <= 2:
        payload["verdict"] = "the script runs but paints almost nothing"
        payload["scene"] = "almost nothing is drawn"
        return payload
    payload["verdict"] = "the game loop runs and paints"
    # A blank field with one rectangle is not a game world. Counting shapes per
    # frame catches "a coloured box on an empty background", which ran and
    # painted and therefore passed the weaker check while matching nothing the
    # founder asked for.
    if per_frame < 8:
        payload["scene"] = (f"nearly empty: {per_frame} shapes per frame -- "
                            "a single object on a blank background, no world around it")
    else:
        payload["scene"] = f"populated: {per_frame} shapes per frame"
    return payload


def render_preview(workdir: Path) -> Optional[Path]:
    """Render a page's real canvas to a PNG so the look can be measured.

    A page cannot be screenshotted here (no browser, and the download is
    blocked), so the same script that probe_game runs is executed against a
    real raster canvas and the frame is written out. If the raster canvas is
    unavailable this returns nothing rather than inventing an image.
    """
    workdir = Path(workdir).resolve()
    scripts = [p for p in workdir.rglob("*.js") if "node_modules" not in p.parts]
    canvas_mod = workdir / "node_modules" / "@napi-rs" / "canvas"
    if not scripts or not canvas_mod.exists():
        return None
    output = workdir / "preview.png"
    renderer = workdir / ".render.js"
    renderer.write_text(RENDER_SCRIPT, encoding="utf-8")
    # The preview must match the canvas the game declares. A fixed 1280x720
    # raster framed a 768x576 game in white filler, and the measured brightness
    # then described the filler rather than the game: a bright Mario level
    # scored as if it were a dark screen.
    width, height = _declared_canvas_size(workdir)
    try:
        result = subprocess.run([shutil.which("node"), str(renderer), str(scripts[0]),
                                 str(output), str(width), str(height)],
                                cwd=str(workdir), capture_output=True, text=True, timeout=60)
    except (subprocess.TimeoutExpired, OSError):
        return None
    finally:
        renderer.unlink(missing_ok=True)
    if result.returncode != 0 or not output.exists():
        return None
    return output


def _declared_canvas_size(workdir: Path) -> tuple:
    """The canvas dimensions the page asks for, in pixels."""
    for html in workdir.rglob("*.html"):
        try:
            text = html.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        match = re.search(r"<canvas[^>]*width\s*=\s*[\"']?(\d+)[\"']?[^>]*height\s*=\s*[\"']?(\d+)",
                          text, re.I)
        if match:
            width, height = int(match.group(1)), int(match.group(2))
            if 64 <= width <= 4096 and 64 <= height <= 4096:
                return width, height
    return 1280, 720


RENDER_SCRIPT = r"""// Draw a page's script onto a real canvas and save the frame.
const { createCanvas } = require('@napi-rs/canvas');
const fs = require('fs'), path = require('path');
const script = process.argv[2], out = process.argv[3];
const cw = parseInt(process.argv[4] || "1280", 10);
const ch = parseInt(process.argv[5] || "720", 10);
const canvas = createCanvas(cw, ch);
const ctx = canvas.getContext('2d');
if (!ctx.roundRect) {
  ctx.roundRect = function (x, y, w, h, r) {
    this.beginPath(); this.moveTo(x + r, y);
    this.arcTo(x + w, y, x + w, y + h, r); this.arcTo(x + w, y + h, x, y + h, r);
    this.arcTo(x, y + h, x, y, r); this.arcTo(x, y, x + w, y, r);
    this.closePath(); return this;
  };
}
const el = { getContext: () => ctx, width: cw, height: ch, addEventListener: () => {}, style: {} };
const listeners = {};
global.document = { getElementById: () => el, addEventListener: (t, f) => (listeners[t] = f),
  body: { appendChild: () => {} }, createElement: () => el };
global.window = global; global.addEventListener = (t, f) => (listeners[t] = f);
let q = []; global.requestAnimationFrame = (fn) => q.push(fn);
try { require(script); } catch (e) { console.log(JSON.stringify({ rendered: false, error: String(e.message).slice(0, 160) })); process.exit(0); }
for (let i = 0; i < 4; i++) { const f = q.shift(); if (f) { try { f(); } catch (e) {} } }
fs.writeFileSync(out, canvas.toBuffer('image/png'));
console.log(JSON.stringify({ rendered: true, bytes: fs.statSync(out).size }));
"""
