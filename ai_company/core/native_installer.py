"""Optional, explicit installation of a pinned official Blender portable archive.

No URL, archive path, command, or checksum comes from an agent or API caller.
The archive is hash-verified before bounded extraction under the company data
folder. Unity is intentionally not auto-installed or activated here.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import posixpath
import shutil
import stat
import tarfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict

import httpx

from ..models import new_id, now_ts
from .native_apps import NativeError
from .resource_limits import ResourceCapacityTimeout
from ..core.tls import client_options

VERSION = "5.2.5"
RELEASE_ROOT = "https://download.blender.org/release/Blender5.2/"
MAX_DOWNLOAD = 700_000_000
MAX_UNPACKED = 2_500_000_000
MAX_MEMBERS = 100_000
# Official Blender 5.2.5 checksum manifest, retrieved 2026-11-27. Updating a
# version requires reviewing the publisher manifest and code, not model input.
ARCHIVES: Dict[tuple[str, str], Dict[str, str]] = {
    ("linux", "x86_64"): {"file": "blender-5.2.5-linux-x64.tar.xz", "root": "blender-5.2.5-linux-x64",
                            "executable": "blender", "format": "tar.xz",
                            "sha256": "6a93f1316ea794dec3027129fbc05f48b368184be25a8f993dd0301a6020a204"},
    ("windows", "x86_64"): {"file": "blender-5.2.5-windows-x64.zip", "root": "blender-5.2.5-windows-x64",
                              "executable": "blender.exe", "format": "zip",
                              "sha256": "1fad54a676c3bb08fdcb5a2ae1eaaf02f8c492af02bd5ca292bcdbb28b6bb29a"},
    ("windows", "aarch64"): {"file": "blender-5.2.5-windows-arm64.zip", "root": "blender-5.2.5-windows-arm64",
                               "executable": "blender.exe", "format": "zip",
                               "sha256": "5d6fcd78410f181857651118222a2bd2e6950c641310a199b720efbcee7d1794"},
}


def supported_install() -> Dict[str, Any]:
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = "x86_64" if machine in {"x86_64", "amd64"} else "aarch64" if machine in {"aarch64", "arm64"} else machine
    spec = ARCHIVES.get((system, arch))
    return {"supported": bool(spec), "system": system, "architecture": arch, "version": VERSION,
            "source": RELEASE_ROOT + spec["file"] if spec else None,
            "note": "A large pinned archive is downloaded and verified; installation is not a security sandbox."}


def _archive_path(name: str, root: str) -> PurePosixPath:
    if not name or "\\" in name or "\x00" in name or name.startswith("/"):
        raise NativeError("Unsafe archive path")
    path = PurePosixPath(name)
    if not path.parts or path.parts[0] != root or any(part in {"..", "."} for part in path.parts):
        raise NativeError("Unsafe archive path")
    return path


def _safe_target(dest: Path, path: PurePosixPath) -> Path:
    result = dest.joinpath(*path.parts)
    if not result.resolve(strict=False).is_relative_to(dest.resolve()):
        raise NativeError("Unsafe archive path")
    return result


def _copy_limited(source, target, size: int) -> None:
    remaining = size
    while remaining:
        block = source.read(min(1024 * 1024, remaining))
        if not block:
            raise NativeError("Truncated archive member")
        target.write(block)
        remaining -= len(block)
    if source.read(1):
        raise NativeError("Archive member exceeded its declared size")


def extract_archive(archive: Path, dest: Path, spec: Dict[str, str]) -> None:
    """Extract regular files first; allow only internal links, created last."""
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    total, count = 0, 0
    links = []
    try:
        if spec["format"] == "zip":
            with zipfile.ZipFile(archive) as package:
                for member in package.infolist():
                    count += 1
                    total += member.file_size
                    if count > MAX_MEMBERS or total > MAX_UNPACKED:
                        raise NativeError("Archive exceeds extraction limits")
                    path = _archive_path(member.filename, spec["root"])
                    target = _safe_target(dest, path)
                    mode = member.external_attr >> 16
                    if stat.S_ISLNK(mode):
                        raise NativeError("Archive contains an unsupported link")
                    if member.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with package.open(member) as source, target.open("xb") as output:
                            _copy_limited(source, output, member.file_size)
                        if mode:
                            target.chmod((mode & 0o755) | 0o600)
        elif spec["format"] == "tar.xz":
            with tarfile.open(archive, "r:xz") as package:
                for member in package:
                    count += 1
                    total += member.size
                    if count > MAX_MEMBERS or total > MAX_UNPACKED:
                        raise NativeError("Archive exceeds extraction limits")
                    path = _archive_path(member.name, spec["root"])
                    target = _safe_target(dest, path)
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                    elif member.isfile():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        source = package.extractfile(member)
                        if source is None:
                            raise NativeError("Invalid archive member")
                        with source, target.open("xb") as output:
                            _copy_limited(source, output, member.size)
                        target.chmod((member.mode & 0o755) | 0o600)
                    elif member.issym() or member.islnk():
                        links.append((member, path))
                    else:
                        raise NativeError("Archive contains an unsupported file type")
            # Hardlinks are copied as regular files. Symlinks are last, so no
            # archive file is ever written through one. Both kinds must stay
            # within the extracted root; no special devices are allowed.
            for member, path in links:
                if not member.islnk():
                    continue
                source_path = _archive_path(member.linkname, spec["root"])
                source, target = _safe_target(dest, source_path), _safe_target(dest, path)
                if not source.is_file() or source.is_symlink():
                    raise NativeError("Invalid archive hard link")
                total += source.stat().st_size
                if total > MAX_UNPACKED:
                    raise NativeError("Archive exceeds extraction limits")
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open("rb") as reader, target.open("xb") as output:
                    shutil.copyfileobj(reader, output, 1024 * 1024)
                target.chmod((member.mode & 0o755) | 0o600)
            symlinks = []
            for member, path in links:
                if not member.issym():
                    continue
                link = member.linkname
                if not link or link.startswith("/") or "\\" in link or "\x00" in link:
                    raise NativeError("Unsafe archive link")
                joined = posixpath.normpath(str(path.parent / link))
                _archive_path(joined, spec["root"])
                target = _safe_target(dest, path)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(link, target)
                symlinks.append(target)
            for link in symlinks:
                if not link.resolve(strict=False).is_relative_to(dest.resolve() / spec["root"]):
                    raise NativeError("Unsafe archive link")
        else:
            raise NativeError("Unsupported archive format")
    except (OSError, EOFError, tarfile.TarError, zipfile.BadZipFile) as exc:
        raise NativeError("Could not safely extract the verified archive") from exc
    executable = dest / spec["root"] / spec["executable"]
    if not executable.is_file() or executable.is_symlink():
        raise NativeError("The archive does not contain the expected application")


async def _download(spec: Dict[str, str], target: Path, *, db=None) -> None:
    digest = hashlib.sha256()
    count = 0
    try:
        from .traffic import async_hooks
        async with httpx.AsyncClient(**client_options({"timeout": httpx.Timeout(120.0, connect=20.0), "follow_redirects": False, "event_hooks": async_hooks("native_download", db)})) as client:
            async with client.stream("GET", RELEASE_ROOT + spec["file"]) as response:
                if response.status_code != 200:
                    raise NativeError(f"Official download returned HTTP {response.status_code}")
                with target.open("xb") as output:
                    async for block in response.aiter_bytes():
                        count += len(block)
                        if count > MAX_DOWNLOAD:
                            raise NativeError("Download exceeded its size limit")
                        digest.update(block)
                        output.write(block)
    except NativeError:
        raise
    except (httpx.HTTPError, OSError) as exc:
        raise NativeError("Official download failed; check network and disk space") from exc
    if digest.hexdigest() != spec["sha256"]:
        raise NativeError("Official archive checksum did not match; nothing was installed")


def start_install(manager, *, manager_review: Dict[str, Any] | None = None) -> Dict[str, Any]:
    info = supported_install()
    spec = ARCHIVES.get((info["system"], info["architecture"]))
    if not spec:
        raise NativeError("No bundled portable installer for this OS and architecture; install Blender separately")
    # Bind a single review to the exact pinned artifact. A founder confirmation
    # is checked separately by the API; neither approval is a security sandbox.
    review = manager_review or {}
    reviewer = manager.service.directory.try_get(str(review.get("manager_id") or ""))
    if (review.get("verdict") != "approve" or review.get("source") != RELEASE_ROOT + spec["file"]
            or review.get("sha256") != spec["sha256"] or not reviewer or not reviewer.is_ceo
            or reviewer.status.value != "active" or not review.get("readiness_id")):
        raise NativeError("An active manager agent must approve this exact pinned download first")
    now = now_ts()
    job = {"job_id": new_id("nativejob"), "kind": "install", "app_id": "blender", "agent_id": None,
           "project_id": None, "status": "running", "stage": "downloading", "created_at": now,
           "updated_at": now, "error": "", "installed_path": "", "source": RELEASE_ROOT + spec["file"],
           "version": VERSION, "manager_review": review}
    inserted = manager.db.execute(
        "INSERT INTO native_jobs(job_id,kind,app_id,agent_id,project_id,status,data,created_at,updated_at) "
        "SELECT ?,?,?,?,?,?,?,?,? WHERE NOT EXISTS "
        "(SELECT 1 FROM native_jobs WHERE kind='install' AND app_id='blender' AND status='running')",
        (job["job_id"], job["kind"], job["app_id"], None, None, "running", json.dumps(job), now, now))
    if inserted.rowcount != 1:
        raise NativeError("A Blender installation is already running")
    task = asyncio.create_task(_install(manager, job, dict(spec)))
    manager.tasks[job["job_id"]] = task
    task.add_done_callback(lambda _: manager.tasks.pop(job["job_id"], None))
    return job


async def _install(manager, job: Dict[str, Any], spec: Dict[str, str]) -> None:
    root = (manager.settings.data_dir / "native-apps").resolve()
    staging = root / (".install-" + job["job_id"])
    def authorize():
        if not manager.settings.native_apps_enabled or not manager.settings.require_founder_token:
            raise NativeError("Native applications or founder authentication were disabled")
        review = job.get("manager_review") or {}
        reviewer = manager.service.directory.try_get(str(review.get("manager_id") or ""))
        if not reviewer or not reviewer.is_ceo or reviewer.status.value != "active":
            raise NativeError("The CEO manager is no longer active")
        from ..org.readiness import ReadinessError
        try:
            manager.service.engine.readiness.assert_ready(reviewer.agent_id, review.get("readiness_id"))
        except ReadinessError as exc:
            raise NativeError("The CEO manager's readiness changed before installation") from exc
    try:
        await manager.service.resources.wait_for_capacity()
        authorize()
        root.mkdir(parents=True, exist_ok=True)
        final = root / spec["root"]
        if final.exists():
            raise NativeError("This version already exists; register its executable instead")
        staging.mkdir(mode=0o700, exist_ok=False)
        archive = staging / spec["file"]
        await _download(spec, archive, db=manager.db)
        await manager.service.resources.wait_for_capacity()
        authorize()
        manager.update_job(job, "running", stage="extracting")
        # Shield the worker thread and wait for it even on shutdown before
        # removing staging. Threads cannot be killed safely mid-extraction.
        extraction = asyncio.create_task(asyncio.to_thread(extract_archive, archive, staging / "unpacked", spec))
        try:
            await asyncio.shield(extraction)
        except asyncio.CancelledError:
            await extraction
            raise
        authorize()
        installed = staging / "unpacked" / spec["root"]
        if final.exists():
            raise NativeError("Installation destination already exists")
        installed.rename(final)
        manager.update_job(job, "completed", stage="installed", installed_path=str(final / spec["executable"]))
    except asyncio.CancelledError:
        manager.update_job(job, "interrupted", error="Server stopped; inspect the installation before retrying")
        raise
    except ResourceCapacityTimeout as exc:
        manager.update_job(job, "failed", error=str(exc))
    except NativeError as exc:
        manager.update_job(job, "failed", error=str(exc))
    except Exception as exc:
        manager.update_job(job, "failed", error=f"Installation failed ({type(exc).__name__})")
    finally:
        await asyncio.to_thread(shutil.rmtree, staging, ignore_errors=True)
