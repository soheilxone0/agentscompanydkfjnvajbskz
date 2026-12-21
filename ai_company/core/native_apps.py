"""Native application registration and a deliberately narrow Blender adapter.

Native programs are host processes, not an OS security sandbox. They run only
on an authenticated, explicitly opted-in host. Founder-selected binaries are
hashed at registration and verified again before execution. No model-generated
code, commands, source files or paths are executed by the adapter.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import re
import shutil
import signal
from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..models import AgentStatus, ProjectStatus, new_id, now_ts
from .resource_limits import ResourceCapacityTimeout

MAX_JOB_SECONDS = 300


class NativeError(ValueError):
    """A sanitized user-facing native application error."""


Coordinate = Annotated[float, Field(ge=-4, le=4, allow_inf_nan=False, strict=True)]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


class SceneObject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["cube", "sphere", "cylinder", "cone", "torus"]
    position: List[Coordinate] = Field(min_length=3, max_length=3)
    size: float = Field(ge=0.1, le=2.0, allow_inf_nan=False, strict=True)
    color: Color


class SceneSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    background: Color
    objects: List[SceneObject] = Field(min_length=1, max_length=8)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_executable(app_id: str, supplied: str) -> Path:
    if app_id not in {"blender", "unity"}:
        raise NativeError("Unsupported native application")
    path = Path(supplied).expanduser()
    names = {"blender": {"blender", "blender.exe"}, "unity": {"unity", "unity.exe"}}
    if not path.is_absolute() or path.name.lower() not in names[app_id]:
        raise NativeError("Enter an absolute path to the actual Blender or Unity executable")
    try:
        resolved = path.resolve(strict=True)
        if not resolved.is_file() or not os.access(resolved, os.X_OK):
            raise NativeError("The executable is missing or not executable by the server account")
    except OSError as exc:
        raise NativeError("The executable is missing or inaccessible") from exc
    return resolved


def minimal_environment(job_dir: Path) -> Dict[str, str]:
    # Exclude founder/model/Workspace keys and Python environment variables.
    # The process can still read host files or network using its OS privileges.
    keys = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "SystemRoot", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    env["BLENDER_USER_CONFIG"] = str(job_dir / "blender-config")
    env["BLENDER_USER_SCRIPTS"] = str(job_dir / "blender-scripts")
    return env


async def run_executable(args: List[str], cwd: Path, timeout: int = MAX_JOB_SECONDS) -> int:
    kwargs: Dict[str, Any] = {"cwd": str(cwd), "env": minimal_environment(cwd),
                              "stdout": asyncio.subprocess.DEVNULL, "stderr": asyncio.subprocess.DEVNULL}
    if os.name == "posix":
        kwargs["start_new_session"] = True
    elif os.name == "nt":
        import subprocess
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        process = await asyncio.create_subprocess_exec(*args, **kwargs)
    except OSError as exc:
        raise NativeError("Could not start the registered executable") from exc
    try:
        return await asyncio.wait_for(process.wait(), timeout=timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except (OSError, ProcessLookupError):
            pass
        await process.wait()
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise NativeError("Native application timed out") from exc


def _valid_output(path: Path, magic: bytes, maximum: int) -> bool:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
            return False
        with path.open("rb") as file:
            return file.read(len(magic)) == magic
    except OSError:
        return False


class NativeManager:
    def __init__(self, service, settings):
        self.service, self.settings, self.db = service, settings, service.db
        self.tasks: Dict[str, asyncio.Task] = {}

    def app(self, app_id: str) -> Dict[str, Any] | None:
        rows = self.db.query("SELECT data FROM native_apps WHERE app_id=?", (app_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def apps(self) -> List[Dict[str, Any]]:
        entries = []
        for app_id, label in (("blender", "Blender"), ("unity", "Unity Editor")):
            config = self.app(app_id)
            # Detection only looks for a path; it does not launch or install.
            detected = shutil.which("blender" if app_id == "blender" else "Unity")
            entries.append({"app_id": app_id, "name": label, "config": config,
                            "detected_path": detected, "scene_adapter": app_id == "blender",
                            "description": ("Founder-approved, limited primitive scenes and renders" if app_id == "blender"
                                            else "Registration only; project editing and builds are not implemented")})
        return entries

    def register(self, app_id: str, executable_path: str, allowed_agents: List[str], enabled: bool = True) -> Dict[str, Any]:
        path = validate_executable(app_id, executable_path)
        for agent_id in allowed_agents:
            if not self.service.directory.try_get(agent_id):
                raise NativeError("An allowed agent does not exist")
        try:
            digest = file_sha256(path)
        except OSError as exc:
            raise NativeError("Could not read the executable") from exc
        config = {"app_id": app_id, "executable_path": str(path), "sha256": digest,
                  "allowed_agents": list(dict.fromkeys(allowed_agents)), "enabled": bool(enabled), "updated_at": now_ts()}
        self.db.execute("INSERT INTO native_apps (app_id,data,updated_at) VALUES (?,?,?) "
                        "ON CONFLICT(app_id) DO UPDATE SET data=excluded.data,updated_at=excluded.updated_at",
                        (app_id, json.dumps(config, ensure_ascii=False), now_ts()))
        return config

    def authorize_agent(self, app_id: str, agent_id: str, project_id: str) -> Dict[str, Any]:
        # Keep the four causes distinct. Collapsing them into "no access" tells
        # a founder whose real problem is that Blender was never registered to
        # go looking for an agent-allowlist mistake instead.
        app = self.app(app_id) if app_id in {"blender", "unity"} else None
        if not app:
            raise NativeError(
                f"{app_id.title()} has not been registered on this server yet. "
                f"Register the executable first, then grant the agent access.")
        if not app.get("enabled"):
            raise NativeError(
                f"{app_id.title()} is registered but disabled. Enable it before an agent can use it.")
        if agent_id not in app.get("allowed_agents", []):
            raise NativeError(
                f"The agent has not been granted access to {app_id.title()}. "
                f"Add it to the application's allowed agents.")
        agent = self.service.directory.try_get(agent_id)
        if not agent or agent.status != AgentStatus.ACTIVE:
            raise NativeError("The selected agent is not active")
        try:
            project = self.service.get_project(project_id)
        except KeyError as exc:
            raise NativeError("Project not found") from exc
        if project.status == ProjectStatus.CANCELLED or agent_id not in project.team:
            raise NativeError("The agent must be a member of a non-cancelled project")
        return app

    def create_scene_job(self, *, agent_id: str, project_id: str, scene: SceneSpec,
                         provider: str, model: str) -> Dict[str, Any]:
        self.authorize_agent("blender", agent_id, project_id)
        now = now_ts()
        job = {"job_id": new_id("nativejob"), "kind": "scene", "app_id": "blender", "agent_id": agent_id,
               "project_id": project_id, "status": "prepared", "scene": scene.model_dump(),
               "provider": provider, "model": model, "simulated": provider.lower() in {"mock", "offline", "deterministic"},
               "created_at": now, "updated_at": now, "files": [], "error": ""}
        self.db.execute("INSERT INTO native_jobs(job_id,kind,app_id,agent_id,project_id,status,data,created_at,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?)", (job["job_id"], job["kind"], job["app_id"], agent_id,
                        project_id, job["status"], json.dumps(job, ensure_ascii=False), now, now))
        return job

    def job(self, job_id: str) -> Dict[str, Any] | None:
        rows = self.db.query("SELECT data FROM native_jobs WHERE job_id=?", (job_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def jobs(self, project_id: str | None = None) -> List[Dict[str, Any]]:
        if project_id:
            rows = self.db.query("SELECT data FROM native_jobs WHERE project_id=? ORDER BY created_at DESC, rowid DESC LIMIT 100", (project_id,))
        else:
            rows = self.db.query("SELECT data FROM native_jobs ORDER BY created_at DESC, rowid DESC LIMIT 100")
        return [json.loads(row["data"]) for row in rows]

    def update_job(self, job: Dict[str, Any], status: str, **changes: Any) -> None:
        job.update(status=status, updated_at=now_ts(), **changes)
        self.db.execute("UPDATE native_jobs SET status=?,data=?,updated_at=? WHERE job_id=?",
                        (status, json.dumps(job, ensure_ascii=False), job["updated_at"], job["job_id"]))

    def recover_interrupted(self) -> None:
        # Single-server deployment only. Never automatically replay a host
        # operation after a crash; subprocess or thread side effects may remain.
        rows = self.db.query("SELECT data FROM native_jobs WHERE status='running'")
        for row in rows:
            job = json.loads(row["data"])
            job.update(status="interrupted", updated_at=now_ts(),
                       error="Server restarted; inspect the host and output before trying again")
            self.db.execute("UPDATE native_jobs SET status='interrupted',data=?,updated_at=? "
                            "WHERE job_id=? AND status='running'",
                            (json.dumps(job, ensure_ascii=False), job["updated_at"], job["job_id"]))

    def claim_scene(self, job_id: str, *, readiness_id: str | None = None) -> Dict[str, Any]:
        # Claim and authorization recheck share a write transaction. Revoking
        # access after this point cannot undo an already-started host process.
        with self.db.transaction() as conn:
            row = conn.execute("SELECT data,status FROM native_jobs WHERE job_id=?", (job_id,)).fetchone()
            if not row or row["status"] != "prepared":
                raise NativeError("Job is not awaiting approval or was already started")
            # Blender rendering can be CPU/memory intensive. Keep a single
            # running scene at a time; a second proposal remains prepared and
            # can be approved later. The check and claim are one transaction.
            if conn.execute("SELECT 1 FROM native_jobs WHERE kind='scene' AND app_id='blender' AND status='running' LIMIT 1").fetchone():
                raise NativeError("Another Blender scene is already running; try again after it finishes")
            job = json.loads(row["data"])
            app_row = conn.execute("SELECT data FROM native_apps WHERE app_id='blender'").fetchone()
            agent_row = conn.execute("SELECT data,status FROM agents WHERE agent_id=?", (job["agent_id"],)).fetchone()
            project_row = conn.execute("SELECT data,status FROM projects WHERE project_id=?", (job["project_id"],)).fetchone()
            app = json.loads(app_row["data"]) if app_row else {}
            project = json.loads(project_row["data"]) if project_row else {}
            if (not app.get("enabled") or job["agent_id"] not in app.get("allowed_agents", []) or
                not agent_row or agent_row["status"] != "active" or not project_row or
                project_row["status"] == "cancelled" or job["agent_id"] not in project.get("team", [])):
                raise NativeError("Application access, active agent or project membership changed")
            from ..org.readiness import ReadinessError
            try:
                ready = self.service.engine.readiness.assert_ready(job["agent_id"], readiness_id)
            except ReadinessError as exc:
                raise NativeError("Agent readiness changed before the job was started") from exc
            job.update(status="running", readiness_id=ready["assessment_id"], updated_at=now_ts())
            conn.execute("UPDATE native_jobs SET status='running',data=?,updated_at=? WHERE job_id=?",
                         (json.dumps(job, ensure_ascii=False), job["updated_at"], job_id))
        return {"job": job, "app": app}

    def start_scene(self, job_id: str, *, readiness_id: str | None = None) -> Dict[str, Any]:
        claimed = self.claim_scene(job_id, readiness_id=readiness_id)
        task = asyncio.create_task(self._run_scene(claimed["job"], claimed["app"]))
        self.tasks[job_id] = task
        task.add_done_callback(lambda _: self.tasks.pop(job_id, None))
        return claimed["job"]

    async def _run_scene(self, job: Dict[str, Any], app: Dict[str, Any]) -> None:
        try:
            # A claimed job waits without launching a process while the soft
            # resource gate is closed. Cancellation/access are checked again.
            await self.service.resources.wait_for_capacity()
            if not self.settings.native_apps_enabled or not self.settings.require_founder_token:
                raise NativeError("Native applications or founder authentication were disabled")
            current = self.authorize_agent("blender", job["agent_id"], job["project_id"])
            if current.get("sha256") != app.get("sha256") or current.get("executable_path") != app.get("executable_path"):
                raise NativeError("Application registration changed before the job started")
            scene = SceneSpec.model_validate(job["scene"])
            executable = validate_executable("blender", app["executable_path"])
            digest = await asyncio.to_thread(file_sha256, executable)
            if digest != app["sha256"]:
                raise NativeError("The registered executable changed; re-register it before running")
            # The hash is computed in another thread. Revocation, cancellation
            # or a new app registration during that wait must stop the launch.
            current = self.authorize_agent("blender", job["agent_id"], job["project_id"])
            if (not self.settings.native_apps_enabled or not self.settings.require_founder_token or
                    current.get("sha256") != app.get("sha256") or
                    current.get("executable_path") != app.get("executable_path")):
                raise NativeError("Application authorization or registration changed before execution")
            from ..org.readiness import ReadinessError
            try:
                self.service.engine.readiness.assert_ready(job["agent_id"], job.get("readiness_id"))
            except ReadinessError as exc:
                raise NativeError("Agent readiness changed before execution") from exc
            root = (self.settings.data_dir / "native-jobs").resolve()
            root.mkdir(parents=True, exist_ok=True)
            directory = root / job["job_id"]
            directory.mkdir(mode=0o700, exist_ok=False)
            (directory / "scene.json").write_text(scene.model_dump_json(), encoding="utf-8")
            script = Path(__file__).resolve().parents[1] / "native" / "blender_scene.py"
            args = [str(executable), "--factory-startup", "--disable-autoexec", "--background",
                    "--python-exit-code", "1", "--python", str(script), "--", str(directory / "scene.json"), str(directory)]
            code = await run_executable(args, directory)
            if code != 0:
                raise NativeError(f"Blender exited with code {code}")
            if (not _valid_output(directory / "scene.blend", b"BLENDER", 200_000_000)
                    or not _valid_output(directory / "render.png", b"\x89PNG\r\n\x1a\n", 30_000_000)):
                raise NativeError("Blender did not produce valid expected files")
            self.update_job(job, "completed", files=["scene.blend", "render.png"], error="")
        except asyncio.CancelledError:
            self.update_job(job, "interrupted", error="Server stopped; the host process may not have stopped completely")
            raise
        except ResourceCapacityTimeout as exc:
            self.update_job(job, "failed", error=str(exc))
        except NativeError as exc:
            self.update_job(job, "failed", error=str(exc))
        except Exception as exc:
            self.update_job(job, "failed", error=f"Native job failed ({type(exc).__name__})")

    def output_path(self, job_id: str, filename: str) -> Path:
        if filename not in {"scene.blend", "render.png"} or not re.fullmatch(r"nativejob_[a-f0-9]{10}", job_id):
            raise NativeError("Unknown output file")
        job = self.job(job_id)
        if not job or job.get("status") != "completed" or filename not in job.get("files", []):
            raise NativeError("Output file is not available")
        root = (self.settings.data_dir / "native-jobs").resolve()
        candidate = root / job_id / filename
        try:
            if candidate.is_symlink() or not candidate.is_file() or not candidate.resolve().is_relative_to(root):
                raise NativeError("Output file is not available")
        except OSError as exc:
            raise NativeError("Output file is not available") from exc
        return candidate
