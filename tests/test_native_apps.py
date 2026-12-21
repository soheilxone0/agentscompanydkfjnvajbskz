"""Native process contracts using a fake executable and tiny fake archives.

These tests do not prove Blender/Unity or Windows/GB10 is installed or works.
"""
import io
import json
import os
import sys
import tarfile
import time
import zipfile
from pathlib import Path

import httpx
import pytest


def enable(company):
    settings = company["settings"]
    settings.require_founder_token = True
    settings.founder_token = "founder-test-token"
    settings.native_apps_enabled = True
    return {"X-Founder-Token": settings.founder_token}


def project(company):
    return company["service"].create_project(goal="A 3D project", team=["developer"])


def fake_blender(path: Path):
    path.write_text(f'''#!{sys.executable}
import json, os, pathlib, sys
out = pathlib.Path.cwd()
(out/'args.json').write_text(json.dumps(sys.argv[1:]))
(out/'environment.json').write_text(json.dumps(dict(os.environ)))
(out/'scene.blend').write_bytes(b'BLENDER-test')
(out/'render.png').write_bytes(b'\\x89PNG\\r\\n\\x1a\\n-test')
''', encoding="utf-8")
    path.chmod(0o700)
    return path


def wait_job(client, headers, job_id):
    for _ in range(300):
        job = client.get(f"/api/native-apps/jobs/{job_id}", headers=headers).json()["job"]
        if job["status"] not in {"running"}:
            return job
        time.sleep(0.02)
    raise AssertionError("native job did not finish")


def test_native_apps_fail_closed_without_auth_opt_in_or_grant(client, company, tmp_path):
    binary = fake_blender(tmp_path / "blender")
    assert client.get("/api/native-apps").json()["apps"] == []
    response = client.put("/api/native-apps/blender", json={"executable_path":str(binary),"allowed_agents":["developer"]})
    assert response.status_code == 403
    headers = enable(company)
    company["settings"].native_apps_enabled = False
    assert client.put("/api/native-apps/blender", headers=headers, json={"executable_path":str(binary)}).status_code == 403
    company["settings"].native_apps_enabled = True
    assert client.put("/api/native-apps/blender", headers=headers, json={"executable_path":"/bin/sh"}).status_code == 400
    assert client.put("/api/native-apps/blender", headers=headers, json={"executable_path":str(binary),"allowed_agents":["missing"]}).status_code == 400
    assert client.put("/api/native-apps/blender", headers=headers, json={"executable_path":str(binary),"allowed_agents":[]}).status_code == 200
    p = project(company)
    res = client.post("/api/native-apps/blender/prepare", headers=headers,
                      json={"agent_id":"developer", "project_id":p.project_id, "brief":"A simple scene"})
    assert res.status_code == 403
    assert client.post("/api/native-apps/blender/install", headers=headers, json={}).status_code == 400


def test_approved_agent_can_propose_and_execute_bounded_blender_job(client, company, tmp_path, monkeypatch):
    headers = enable(company)
    monkeypatch.setenv("COMPANY_LLM_API_KEY", "do-not-pass-to-child")
    monkeypatch.setenv("OPENAGENTS_WORKSPACE_TOKEN", "also-secret")
    binary = fake_blender(tmp_path / "blender")
    p = project(company)
    res = client.put("/api/native-apps/blender", headers=headers, json={"executable_path":str(binary),"allowed_agents":["developer"]})
    assert res.status_code == 200 and len(res.json()["app"]["sha256"]) == 64
    res = client.post("/api/native-apps/blender/prepare", headers=headers,
                      json={"agent_id":"developer", "project_id":p.project_id, "brief":"A simple purple cube"})
    assert res.status_code == 200, res.text
    job = res.json()["job"]
    assert job["status"] == "prepared" and job["simulated"] and job["scene"]["objects"][0]["kind"] == "cube"
    jid = job["job_id"]
    assert client.post(f"/api/native-apps/jobs/{jid}/run", headers=headers, json={}).status_code == 400
    assert client.post(f"/api/native-apps/jobs/{jid}/run", headers=headers, json={"confirmed":True}).status_code == 200
    assert client.post(f"/api/native-apps/jobs/{jid}/run", headers=headers, json={"confirmed":True}).status_code == 409
    finished = wait_job(client, headers, jid)
    assert finished["status"] == "completed", finished
    directory = company["settings"].data_dir / "native-jobs" / jid
    args = json.loads((directory / "args.json").read_text())
    assert "--background" in args and "--disable-autoexec" in args and "--python-exit-code" in args
    assert "do-not-pass-to-child" not in (directory / "environment.json").read_text()
    assert "also-secret" not in (directory / "environment.json").read_text()
    assert client.get(f"/api/native-apps/jobs/{jid}/files/scene.blend").status_code == 403
    output = client.get(f"/api/native-apps/jobs/{jid}/files/scene.blend", headers=headers)
    assert output.status_code == 200 and output.content.startswith(b"BLENDER")
    assert client.get(f"/api/native-apps/jobs/{jid}/files/args.json", headers=headers).status_code == 404
    assert client.get("/api/native-apps/jobs", headers=headers, params={"project_id":p.project_id}).json()["jobs"][0]["job_id"] == jid


def test_grant_revocation_and_executable_changes_fail_closed(client, company, tmp_path):
    headers = enable(company)
    binary = fake_blender(tmp_path / "blender")
    p = project(company)
    def register(agents):
        return client.put("/api/native-apps/blender", headers=headers, json={"executable_path":str(binary), "allowed_agents":agents})
    assert register(["developer"]).status_code == 200
    def prepare():
        return client.post("/api/native-apps/blender/prepare", headers=headers,
                    json={"agent_id":"developer","project_id":p.project_id,"brief":"scene"}).json()["job"]["job_id"]
    revoked = prepare()
    assert register([]).status_code == 200
    assert client.post(f"/api/native-apps/jobs/{revoked}/run", headers=headers, json={"confirmed":True}).status_code == 409
    assert register(["developer"]).status_code == 200
    changed = prepare()
    binary.write_text(binary.read_text() + "\n# changed after registration\n")
    assert client.post(f"/api/native-apps/jobs/{changed}/run", headers=headers, json={"confirmed":True}).status_code == 200
    finished = wait_job(client, headers, changed)
    assert finished["status"] == "failed" and "changed" in finished["error"]
    assert not (company["settings"].data_dir / "native-jobs" / changed).exists()


@pytest.mark.parametrize("response_text,finish_reason", [
    ('{"title":"test","background":"#111111","objects":[{"kind":"cube","position":[0,0,0],"size":1,"color":"#222222","python":"bad"}]}', "stop"),
    ('{"title":"test","background":"#111111","objects":[{"kind":"cube","position":[0,0,0],"size":1,"color":"#222222"}]}', "length"),
    ('not JSON', "stop"),
])
def test_invalid_or_truncated_model_proposal_creates_no_job(client, company, tmp_path, monkeypatch, response_text, finish_reason):
    import ai_company.api.native_apps as routes
    from ai_company.core.llm import LLMResponse
    headers = enable(company)
    binary = fake_blender(tmp_path / "blender")
    p = project(company)
    assert client.put("/api/native-apps/blender", headers=headers,
                      json={"executable_path": str(binary), "allowed_agents": ["developer"]}).status_code == 200
    async def fake_model(*args, **kwargs):
        return LLMResponse(text=response_text, provider="test", model="test",
                           raw={"choices": [{"finish_reason": finish_reason}]})
    monkeypatch.setattr(routes, "call_llm", fake_model)
    response = client.post("/api/native-apps/blender/prepare", headers=headers,
                           json={"agent_id":"developer", "project_id":p.project_id, "brief":"A scene"})
    assert response.status_code == 502
    assert client.get("/api/native-apps/jobs", headers=headers).json()["jobs"] == []
    assert not (company["settings"].data_dir / "native-jobs").exists()


def test_prepared_job_is_not_run_if_feature_disabled_or_project_cancelled(client, company, tmp_path):
    headers = enable(company)
    binary = fake_blender(tmp_path / "blender")
    p = project(company)
    assert client.put("/api/native-apps/blender", headers=headers,
                      json={"executable_path": str(binary), "allowed_agents": ["developer"]}).status_code == 200
    response = client.post("/api/native-apps/blender/prepare", headers=headers,
                           json={"agent_id":"developer", "project_id":p.project_id, "brief":"A scene"})
    jid = response.json()["job"]["job_id"]
    company["settings"].native_apps_enabled = False
    assert client.post(f"/api/native-apps/jobs/{jid}/run", headers=headers, json={"confirmed":True}).status_code == 403
    company["settings"].native_apps_enabled = True
    assert client.post(f"/api/projects/{p.project_id}/cancel", headers=headers).status_code == 200
    assert client.post(f"/api/native-apps/jobs/{jid}/run", headers=headers, json={"confirmed":True}).status_code == 409
    assert not (company["settings"].data_dir / "native-jobs").exists()


def test_cancel_during_native_readiness_returns_conflict_without_job(client, company, tmp_path, monkeypatch):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor
    import ai_company.org.readiness as readiness_module
    original = readiness_module.call_llm
    entered, release = threading.Event(), threading.Event()
    async def delayed(llm, messages, **kwargs):
        if kwargs.get("kind") == "readiness_answer":
            entered.set()
            await asyncio.to_thread(release.wait, 5)
        return await original(llm, messages, **kwargs)
    monkeypatch.setattr(readiness_module, "call_llm", delayed)
    headers = enable(company)
    binary = fake_blender(tmp_path / "blender")
    p = project(company)
    assert client.put("/api/native-apps/blender", headers=headers,
                      json={"executable_path": str(binary), "allowed_agents": ["developer"]}).status_code == 200
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, "/api/native-apps/blender/prepare", headers=headers,
                              json={"agent_id": "developer", "project_id": p.project_id, "brief": "A scene"})
        assert entered.wait(5)
        assert client.post(f"/api/projects/{p.project_id}/cancel", headers=headers).status_code == 200
        release.set()
        result = pending.result(timeout=10)
    assert result.status_code == 409 and "cancelled" in result.text
    assert client.get("/api/native-apps/jobs", headers=headers).json()["jobs"] == []


@pytest.mark.parametrize("change", ["revoke", "cancel", "mission"])
def test_change_during_proposal_capacity_wait_stops_model_call(client, company, tmp_path, monkeypatch, change):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor
    headers = enable(company)
    binary = fake_blender(tmp_path / "blender")
    p = project(company)
    register = lambda agents: client.put("/api/native-apps/blender", headers=headers,
                                         json={"executable_path": str(binary), "allowed_agents": agents})
    assert register(["developer"]).status_code == 200
    assert client.post("/api/agents/developer/readiness/retry", headers=headers).status_code == 200
    before = company["service"].db.usage_totals()["calls"]
    entered, release = threading.Event(), threading.Event()
    async def wait():
        entered.set()
        await asyncio.to_thread(release.wait, 5)
    monkeypatch.setattr(company["service"].resources, "wait_for_capacity", wait)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, "/api/native-apps/blender/prepare", headers=headers,
                              json={"agent_id": "developer", "project_id": p.project_id, "brief": "A scene"})
        try:
            assert entered.wait(5)
            if change == "revoke":
                assert register([]).status_code == 200
            elif change == "cancel":
                assert client.post(f"/api/projects/{p.project_id}/cancel", headers=headers).status_code == 200
            else:
                assert client.patch("/api/agents/developer", headers=headers, json={"mission": "Changed mission"}).status_code == 200
        finally:
            release.set()
        result = pending.result(timeout=10)
    assert result.status_code in {403, 409}
    assert company["service"].db.usage_totals()["calls"] == before
    assert client.get("/api/native-apps/jobs", headers=headers).json()["jobs"] == []


@pytest.mark.parametrize("change", ["revoke", "cancel", "mission"])
def test_change_during_executable_hash_stops_process_launch(client, company, tmp_path, monkeypatch, change):
    import threading
    import ai_company.core.native_apps as module
    headers = enable(company)
    binary = fake_blender(tmp_path / "blender")
    p = project(company)
    register = lambda agents: client.put("/api/native-apps/blender", headers=headers,
                                         json={"executable_path": str(binary), "allowed_agents": agents})
    assert register(["developer"]).status_code == 200
    prepared = client.post("/api/native-apps/blender/prepare", headers=headers,
                           json={"agent_id": "developer", "project_id": p.project_id, "brief": "A scene"})
    jid = prepared.json()["job"]["job_id"]
    entered, release = threading.Event(), threading.Event()
    original = module.file_sha256
    def delayed(path):
        if not entered.is_set():
            entered.set()
            release.wait(5)
        return original(path)
    monkeypatch.setattr(module, "file_sha256", delayed)
    try:
        assert client.post(f"/api/native-apps/jobs/{jid}/run", headers=headers, json={"confirmed": True}).status_code == 200
        assert entered.wait(5)
        if change == "revoke":
            assert register([]).status_code == 200
        elif change == "cancel":
            assert client.post(f"/api/projects/{p.project_id}/cancel", headers=headers).status_code == 200
        else:
            assert client.patch("/api/agents/developer", headers=headers, json={"mission": "A changed mission"}).status_code == 200
    finally:
        release.set()
    finished = wait_job(client, headers, jid)
    assert finished["status"] == "failed", finished
    assert not (company["settings"].data_dir / "native-jobs" / jid).exists()


def test_stale_readiness_cannot_claim_a_prepared_scene(client, company, tmp_path):
    from ai_company.core.native_apps import NativeError
    headers = enable(company)
    binary = fake_blender(tmp_path / "blender")
    p = project(company)
    assert client.put("/api/native-apps/blender", headers=headers,
                      json={"executable_path": str(binary), "allowed_agents": ["developer"]}).status_code == 200
    prepared = client.post("/api/native-apps/blender/prepare", headers=headers,
                           json={"agent_id": "developer", "project_id": p.project_id, "brief": "A scene"})
    assert prepared.status_code == 200
    jid = prepared.json()["job"]["job_id"]
    company["service"].directory.update("developer", {"mission": "Changed after preparation"})
    manager = client.app.state.native_manager
    with pytest.raises(NativeError, match="readiness changed"):
        manager.claim_scene(jid)
    assert manager.job(jid)["status"] == "prepared"
    # The founder-confirmed path automatically reassesses before claiming.
    result = client.post(f"/api/native-apps/jobs/{jid}/run", headers=headers, json={"confirmed": True})
    assert result.status_code == 200 and wait_job(client, headers, jid)["status"] == "completed"


def test_only_one_blender_scene_can_run_at_a_time(client, company, tmp_path):
    headers = enable(company)
    binary = fake_blender(tmp_path / "blender")
    p = project(company)
    assert client.put("/api/native-apps/blender", headers=headers,
                      json={"executable_path": str(binary), "allowed_agents": ["developer"]}).status_code == 200
    def prepare():
        response = client.post("/api/native-apps/blender/prepare", headers=headers,
                               json={"agent_id":"developer", "project_id":p.project_id, "brief":"A scene"})
        assert response.status_code == 200
        return response.json()["job"]
    first, second = prepare(), prepare()
    manager = client.app.state.native_manager
    claimed = manager.claim_scene(first["job_id"])["job"]
    assert claimed["status"] == "running"
    response = client.post(f"/api/native-apps/jobs/{second['job_id']}/run", headers=headers, json={"confirmed": True})
    assert response.status_code == 409 and "already running" in response.text
    assert manager.job(second["job_id"])["status"] == "prepared"
    manager.update_job(claimed, "interrupted")
    assert client.post(f"/api/native-apps/jobs/{second['job_id']}/run", headers=headers, json={"confirmed":True}).status_code == 200
    assert wait_job(client, headers, second["job_id"])["status"] == "completed"


def test_restart_marks_native_jobs_interrupted_without_replaying(client, company, tmp_path):
    headers = enable(company)
    binary = fake_blender(tmp_path / "blender")
    p = project(company)
    assert client.put("/api/native-apps/blender", headers=headers,
                      json={"executable_path": str(binary), "allowed_agents": ["developer"]}).status_code == 200
    job = client.post("/api/native-apps/blender/prepare", headers=headers,
                      json={"agent_id":"developer", "project_id":p.project_id, "brief":"A scene"}).json()["job"]
    manager = client.app.state.native_manager
    manager.update_job(job, "running")  # emulate a crash after the job was claimed
    manager.recover_interrupted()
    assert manager.job(job["job_id"])["status"] == "interrupted"
    assert client.post(f"/api/native-apps/jobs/{job['job_id']}/run", headers=headers,
                       json={"confirmed": True}).status_code == 409
    assert not (company["settings"].data_dir / "native-jobs").exists()


def test_scene_schema_rejects_code_paths_nan_and_excess_objects():
    from pydantic import ValidationError
    from ai_company.core.native_apps import SceneSpec
    good = {"title":"test", "background":"#abcdef", "objects":[{"kind":"cube", "position":[0,0,0], "size":1,"color":"#111111"}]}
    assert SceneSpec.model_validate(good)
    for changed in [
        {**good, "python":"import os"},
        {**good, "objects":[{**good["objects"][0], "kind":"../script"}]},
        {**good, "objects":[{**good["objects"][0], "position":[float("nan"), 0, 0]}]},
        {**good, "objects":good["objects"]*9},
    ]:
        with pytest.raises(ValidationError):
            SceneSpec.model_validate(changed)


def test_fake_windows_zip_extraction_and_limits(tmp_path, monkeypatch):
    import stat
    import ai_company.core.native_installer as installer
    spec = {"root":"blender-test", "executable":"blender.exe", "format":"zip"}
    archive = tmp_path / "good.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("blender-test/blender.exe", b"not a real executable")
        package.writestr("blender-test/data/readme.txt", b"test")
    installer.extract_archive(archive, tmp_path / "good", spec)
    assert (tmp_path / "good/blender-test/blender.exe").read_bytes() == b"not a real executable"

    unsafe = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(unsafe, "w") as package:
        package.writestr("blender-test/../../escape", b"bad")
    with pytest.raises(installer.NativeError, match="Unsafe"):
        installer.extract_archive(unsafe, tmp_path / "unsafe", spec)
    assert not (tmp_path / "escape").exists()

    link = tmp_path / "link.zip"
    info = zipfile.ZipInfo("blender-test/link")
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(link, "w") as package:
        package.writestr(info, "../../escape")
    with pytest.raises(installer.NativeError, match="link"):
        installer.extract_archive(link, tmp_path / "link", spec)

    monkeypatch.setattr(installer, "MAX_UNPACKED", 5)
    with pytest.raises(installer.NativeError, match="limits"):
        installer.extract_archive(archive, tmp_path / "large", spec)


def test_supported_installer_platforms_are_explicit(monkeypatch):
    import ai_company.core.native_installer as installer
    for system, machine, expected in [("Linux", "x86_64", True), ("Linux", "aarch64", False),
                                      ("Windows", "AMD64", True), ("Windows", "ARM64", True),
                                      ("Darwin", "arm64", False)]:
        monkeypatch.setattr(installer.platform, "system", lambda: system)
        monkeypatch.setattr(installer.platform, "machine", lambda: machine)
        info = installer.supported_install()
        assert info["supported"] is expected
        assert bool(info["source"]) is expected


def tiny_archive(path: Path, *, name="blender-test/blender", content=b"#!/bin/sh\nexit 0\n", link=None):
    with tarfile.open(path, "w:xz") as tf:
        info = tarfile.TarInfo(name)
        info.mode = 0o755
        if link is not None:
            info.type = tarfile.SYMTYPE
            info.linkname = link
            tf.addfile(info)
        else:
            info.size = len(content)
            tf.addfile(info, io.BytesIO(content))


def test_pinned_install_verifies_and_extracts_but_does_not_grant_agents(client, company, tmp_path, monkeypatch):
    import hashlib
    import ai_company.core.native_installer as installer
    headers = enable(company)
    archive = tmp_path / "test.tar.xz"
    tiny_archive(archive)
    content = archive.read_bytes()
    spec = {"file":"test.tar.xz", "root":"blender-test", "executable":"blender", "format":"tar.xz", "sha256":hashlib.sha256(content).hexdigest()}
    monkeypatch.setattr(installer, "supported_install", lambda: {"supported":True,"system":"linux","architecture":"x86_64","version":"test"})
    monkeypatch.setitem(installer.ARCHIVES, ("linux", "x86_64"), spec)
    original = httpx.AsyncClient
    def handler(request):
        assert str(request.url) == installer.RELEASE_ROOT + "test.tar.xz"
        return httpx.Response(200, content=content)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: original(*a, transport=httpx.MockTransport(handler), **kw))
    response = client.post("/api/native-apps/blender/install", headers=headers, json={"confirmed":True})
    assert response.status_code == 200, response.text
    job = wait_job(client, headers, response.json()["job"]["job_id"])
    assert job["status"] == "completed", job
    assert job["manager_review"]["manager_id"] == "ceo" and job["manager_review"]["verdict"] == "approve"
    assert job["manager_review"]["simulated"] is True  # not a real security review
    assert Path(job["installed_path"]).read_bytes() == b"#!/bin/sh\nexit 0\n"
    assert company["service"].db.query("SELECT * FROM native_apps") == []  # explicit registration/grant still required


@pytest.mark.parametrize("change", ["pause_ceo", "disable_native"])
def test_install_rechecks_authorization_after_download_capacity_wait(client, company, tmp_path, monkeypatch, change):
    import asyncio
    import hashlib
    import threading
    import ai_company.core.native_installer as installer
    headers = enable(company)
    archive = tmp_path / "test.tar.xz"
    tiny_archive(archive)
    content = archive.read_bytes()
    spec = {"file": "test.tar.xz", "root": "blender-test", "executable": "blender", "format": "tar.xz",
            "sha256": hashlib.sha256(content).hexdigest()}
    monkeypatch.setattr(installer, "supported_install", lambda: {"supported": True, "system": "linux",
                                                                    "architecture": "x86_64", "version": "test"})
    monkeypatch.setitem(installer.ARCHIVES, ("linux", "x86_64"), spec)
    assert client.post("/api/agents/ceo/readiness/retry", headers=headers).status_code == 200
    entered, release, calls = threading.Event(), threading.Event(), 0
    async def wait():
        nonlocal calls
        calls += 1
        if calls == 3:  # review, initial install admission, then post-download admission
            entered.set()
            await asyncio.to_thread(release.wait, 5)
    async def download(_spec, target, **_kwargs):
        target.write_bytes(content)  # synthetic archive; no outbound network
    monkeypatch.setattr(company["service"].resources, "wait_for_capacity", wait)
    monkeypatch.setattr(installer, "_download", download)
    response = client.post("/api/native-apps/blender/install", headers=headers, json={"confirmed": True})
    assert response.status_code == 200, response.text
    jid = response.json()["job"]["job_id"]
    try:
        assert entered.wait(5)
        if change == "pause_ceo":
            assert client.post("/api/agents/ceo/pause", headers=headers).status_code == 200
        else:
            company["settings"].native_apps_enabled = False
    finally:
        release.set()
    job = wait_job(client, headers, jid)
    assert job["status"] == "failed", job
    assert not (company["settings"].data_dir / "native-apps" / "blender-test").exists()


def test_bad_checksum_and_unsafe_archive_do_not_escape(client, company, tmp_path, monkeypatch):
    import ai_company.core.native_installer as installer
    headers = enable(company)
    archive = tmp_path / "evil.tar.xz"
    tiny_archive(archive, name="blender-test/../../outside", content=b"evil")
    spec = {"file":"test.tar.xz", "root":"blender-test", "executable":"blender", "format":"tar.xz", "sha256":"0"*64}
    monkeypatch.setattr(installer, "supported_install", lambda: {"system":"linux","architecture":"x86_64","supported":True})
    monkeypatch.setitem(installer.ARCHIVES, ("linux", "x86_64"), spec)
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: original(*a, transport=httpx.MockTransport(lambda r: httpx.Response(200, content=archive.read_bytes())), **kw))
    res = client.post("/api/native-apps/blender/install", headers=headers, json={"confirmed":True})
    job = wait_job(client, headers, res.json()["job"]["job_id"])
    assert job["status"] == "failed" and "checksum" in job["error"]
    assert not (company["settings"].data_dir / "native-apps" / "blender-test").exists()
    with pytest.raises(installer.NativeError, match="Unsafe"):
        installer.extract_archive(archive, tmp_path / "extract", spec)
    assert not (tmp_path / "outside").exists()
    link_archive = tmp_path / "link.tar.xz"
    tiny_archive(link_archive, name="blender-test/link", link="/etc/passwd")
    with pytest.raises(installer.NativeError, match="Unsafe"):
        installer.extract_archive(link_archive, tmp_path / "extract-link", spec)


def test_agent_manager_rejection_or_missing_review_blocks_download(client, company, monkeypatch):
    import ai_company.api.native_apps as api_native
    import ai_company.core.native_installer as installer
    from ai_company.core.llm import LLMResponse
    headers = enable(company)
    monkeypatch.setattr(installer, "supported_install", lambda: {
        "supported": True, "system": "linux", "architecture": "x86_64", "version": "test"})
    monkeypatch.setitem(installer.ARCHIVES, ("linux", "x86_64"), {
        "file": "safe-test.tar.xz", "root": "test", "executable": "blender", "format": "tar.xz", "sha256": "0" * 64})
    launched = []
    monkeypatch.setattr(installer, "start_install", lambda *args, **kwargs: launched.append(True))
    async def reject(*args, **kwargs):
        return LLMResponse(text='{"verdict":"reject","reason":"Insufficient disk capacity"}',
                           provider="mock", model="scripted", tokens_in=1, tokens_out=1)
    monkeypatch.setattr(api_native, "call_llm", reject)
    result = client.post("/api/native-apps/blender/install", headers=headers, json={"confirmed": True})
    assert result.status_code == 409 and not launched
    async def invalid(*args, **kwargs):
        return LLMResponse(text='{"verdict":"approve"}', provider="mock", model="scripted", tokens_in=1, tokens_out=1)
    monkeypatch.setattr(api_native, "call_llm", invalid)
    result = client.post("/api/native-apps/blender/install", headers=headers, json={"confirmed": True})
    assert result.status_code == 409 and not launched
    client.post("/api/agents/ceo/pause", headers=headers)
    result = client.post("/api/native-apps/blender/install", headers=headers, json={"confirmed": True})
    assert result.status_code == 409 and not launched
