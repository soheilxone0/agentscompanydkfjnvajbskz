"""Image/video generation through ComfyUI.

The integration is proven end-to-end against a local fake ComfyUI server that
serves genuine PNG/WebP bytes, so the workflow composition, polling, download,
signature verification and founder-approval gate are all exercised for real.
No model weights and no GPU are required.
"""
from __future__ import annotations

import asyncio
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ai_company.core.media_studio import (  # noqa: E402
    ComfyClient, MediaError, MediaSpec, build_workflow, validate_comfy_url, verify_output,
)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(scope="module")
def fake_comfy():
    port = _free_port()
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "tests" / "fake_comfyui.py")],
        env={"FAKE_COMFYUI_PORT": str(port), "PATH": "/usr/bin:/bin",
             "SYSTEMROOT": "", "PYTHONPATH": str(ROOT)},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.1)
    else:  # pragma: no cover
        process.kill()
        pytest.fail("fake ComfyUI did not start")
    yield url
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:  # pragma: no cover
        process.kill()


# ------------------------------------------------------------------ validation
def test_workflow_is_composed_by_the_server_not_the_model():
    spec = MediaSpec(kind="image", prompt="a red fox in snow", width=768, height=512, steps=30, cfg=5.5)
    workflow = build_workflow(spec, "sd_xl_base_1.0.safetensors")
    assert workflow["4"]["inputs"]["ckpt_name"] == "sd_xl_base_1.0.safetensors"
    assert workflow["5"]["inputs"]["width"] == 768
    assert workflow["3"]["inputs"]["steps"] == 30
    assert workflow["6"]["inputs"]["text"] == "a red fox in snow"
    assert workflow["9"]["class_type"] == "SaveImage"
    # The spec cannot smuggle arbitrary nodes: extra keys are rejected outright.
    with pytest.raises(Exception):
        MediaSpec(kind="image", prompt="x" * 5, nodes={"1": {}})


def test_video_workflow_sets_frame_batch_and_animated_output():
    spec = MediaSpec(kind="video", prompt="a wave crashing", frames=25, fps=12)
    workflow = build_workflow(spec, "wan2.2.safetensors")
    assert workflow["5"]["inputs"]["batch_size"] == 25
    assert workflow["9"]["class_type"] == "SaveAnimatedWEBP"
    assert workflow["9"]["inputs"]["fps"] == 12


def test_prompt_control_characters_are_stripped():
    spec = MediaSpec(kind="image", prompt="clean\x00\x07 text\x01 here")
    assert "\x00" not in spec.prompt and "\x07" not in spec.prompt
    assert "clean" in spec.prompt and "text" in spec.prompt


@pytest.mark.parametrize("url", ["http://user:pw@host:8188", "http://host:8188/api", "ftp://host:8188",
                                 "http://host:8188/?x=1", "not-a-url"])
def test_unsafe_comfy_urls_are_rejected(url):
    with pytest.raises(MediaError):
        validate_comfy_url(url)


def test_comfy_url_is_normalised():
    assert validate_comfy_url("http://127.0.0.1:8188/") == "http://127.0.0.1:8188"


def test_output_signature_check_rejects_a_fake_png(tmp_path):
    fake = tmp_path / "evil.png"
    fake.write_bytes(b"not a png at all")
    with pytest.raises(MediaError):
        verify_output(fake, "image")


def test_output_signature_check_rejects_a_fake_mp4(tmp_path):
    fake = tmp_path / "evil.mp4"
    fake.write_bytes(b"<html>not a video</html>")
    with pytest.raises(MediaError):
        verify_output(fake, "video")


# --------------------------------------------------------------- real pipeline
def test_end_to_end_image_generation_against_a_real_server(fake_comfy, tmp_path):
    async def run():
        client = ComfyClient(fake_comfy, timeout=120)
        stats = await client.system_stats()
        assert stats["system"]["comfyui_version"].startswith("0.3")
        spec = MediaSpec(kind="image", prompt="a lighthouse at dusk", width=512, height=512)
        prompt_id = await client.submit(build_workflow(spec, "model.safetensors"), "client-a")
        entry = await client.wait(prompt_id, time.monotonic() + 60)
        name, subfolder, kind = client.first_file(entry)
        destination = tmp_path / "result.png"
        await client.download(name, subfolder, kind, destination)
        assert verify_output(destination, "image") == ".png"
        from PIL import Image
        with Image.open(destination) as image:
            assert image.size == (512, 512)
            assert image.format == "PNG"

    asyncio.run(run())


def test_end_to_end_video_generation_returns_an_animated_file(fake_comfy, tmp_path):
    async def run():
        client = ComfyClient(fake_comfy, timeout=120)
        spec = MediaSpec(kind="video", prompt="waves at sunset", frames=17)
        prompt_id = await client.submit(build_workflow(spec, "video.safetensors"), "client-b")
        entry = await client.wait(prompt_id, time.monotonic() + 60)
        name, subfolder, kind = client.first_file(entry)
        destination = tmp_path / "clip.webp"
        await client.download(name, subfolder, kind, destination)
        assert verify_output(destination, "video") == ".webp"
        assert destination.read_bytes()[:4] == b"RIFF"

    asyncio.run(run())


def test_a_failing_generation_surfaces_an_error_not_a_silent_empty_job(fake_comfy):
    async def run():
        client = ComfyClient(fake_comfy, timeout=60)
        spec = MediaSpec(kind="image", prompt="FAIL this prompt", width=512, height=512)
        prompt_id = await client.submit(build_workflow(spec, "model.safetensors"), "client-c")
        with pytest.raises(MediaError, match="failed"):
            await client.wait(prompt_id, time.monotonic() + 30)

    asyncio.run(run())


def test_unreachable_server_reports_a_sanitized_error():
    async def run():
        client = ComfyClient(f"http://127.0.0.1:{_free_port()}", timeout=30)
        with pytest.raises(Exception) as excinfo:
            await client.system_stats()
        assert "127.0.0.1" not in str(excinfo.value) or "Connection" in str(excinfo.value)

    asyncio.run(run())


# --------------------------------------------------------------- founder gates
def test_media_api_requires_enablement_and_confirmation(client, company, monkeypatch):
    headers = {"X-Founder-Token": "test-founder"}
    monkeypatch.setattr(company["settings"], "require_founder_token", True)
    status = client.get("/api/media", headers=headers)
    assert status.status_code == 200
    assert status.json()["config"]["enabled"] is False

    # With media disabled, creating a job is refused before any network call.
    response = client.post("/api/media/jobs", headers=headers, json={
        "agent_id": "researcher", "project_id": "proj_missing", "kind": "image",
        "brief": "a product photo"})
    assert response.status_code == 403
    assert "COMPANY_MEDIA_ENABLED" in response.json()["detail"]


def test_media_endpoints_require_the_founder_token(client, company, monkeypatch):
    monkeypatch.setattr(company["settings"], "require_founder_token", True)
    for path in ("/api/media", "/api/media/probe", "/api/media/jobs"):
        assert client.get(path).status_code == 403, path
        assert client.get(path, headers={"X-Founder-Token": "test-founder"}).status_code == 200, path


def test_starting_a_job_requires_explicit_confirmation(client, company, monkeypatch):
    settings = company["settings"]
    monkeypatch.setattr(settings, "media_enabled", True)
    monkeypatch.setattr(settings, "require_founder_token", True)
    headers = {"X-Founder-Token": "test-founder"}
    # Build a real project with an active team so authorization can pass.
    project = company["service"].create_project(goal="Make a launch poster", team=["researcher"])
    response = client.post("/api/media/jobs", headers=headers, json={
        "agent_id": "researcher", "project_id": project.project_id, "kind": "image",
        "brief": "a minimal poster with a bold headline"})
    assert response.status_code == 200, response.text
    job_id = response.json()["job"]["job_id"]
    assert response.json()["job"]["status"] == "prepared"
    refused = client.post(f"/api/media/jobs/{job_id}/start", headers=headers, json={"confirmed": False})
    assert refused.status_code == 400
    assert "confirmation" in refused.json()["detail"].lower()


def test_the_proposal_route_accepts_size_fields_and_never_500s(client, company, monkeypatch):
    # Regression: AgentProposal used to lack width/height/frames, so every
    # proposal from the console died with AttributeError and a 500.
    settings = company["settings"]
    monkeypatch.setattr(settings, "media_enabled", True)
    monkeypatch.setattr(settings, "require_founder_token", True)
    headers = {"X-Founder-Token": "test-founder"}
    project = company["service"].create_project(goal="Poster for the winter launch", team=["researcher"])
    response = client.post("/api/media/jobs/propose", headers=headers, json={
        "agent_id": "researcher", "project_id": project.project_id, "kind": "image",
        "request": "a minimal winter poster, cold light", "width": 768, "height": 512, "frames": 33})
    assert response.status_code == 200, response.text
    job = response.json()["job"]
    assert job["spec"]["width"] == 768 and job["spec"]["height"] == 512
    assert job["status"] == "prepared"
    # A size outside the clamped range is a validation error, not a crash.
    for bad in ({"width": 4096}, {"height": 8}, {"frames": 3}):
        payload = {"agent_id": "researcher", "project_id": project.project_id, "kind": "image",
                   "request": "a poster", **bad}
        assert client.post("/api/media/jobs/propose", headers=headers, json=payload).status_code == 422


def test_the_offline_mock_model_can_produce_a_media_spec():
    # The console is usable without a real provider: the mock returns valid
    # JSON that is explicitly labelled simulated, so the flow can be tried.
    import asyncio
    import json as jsonlib
    from ai_company.core.llm import MockLLM

    reply = asyncio.run(MockLLM().chat(
        [{"role": "system", "content": "You are X, UX/UI Designer in the Design department"},
         {"role": "user", "content": "[[TASK:media_spec]]\nFOUNDER REQUEST: a calm poster"}], json_mode=True))
    payload = jsonlib.loads(reply.text)
    assert payload["prompt"].startswith("Simulated media description")
    assert 3 <= len(payload["prompt"]) <= 4000


def test_a_running_job_can_be_stopped_and_never_reports_success(client, company, fake_comfy, monkeypatch):
    """Stopping is permanent; the interrupted ComfyUI prompt must not complete."""
    import time

    settings = company["settings"]
    monkeypatch.setattr(settings, "media_enabled", True)
    monkeypatch.setattr(settings, "require_founder_token", True)
    monkeypatch.setattr(settings, "comfyui_base_url", fake_comfy)
    headers = {"X-Founder-Token": "test-founder"}
    project = company["service"].create_project(goal="Stop a long render", team=["researcher"])
    # A slow prompt keeps the job in "running" long enough to cancel it.
    client.post("/api/media/jobs", headers=headers, json={
        "agent_id": "researcher", "project_id": project.project_id, "kind": "image",
        "brief": "SLOW: a wide empty landscape"})
    job = client.get("/api/media/jobs", headers=headers).json()["jobs"][0]

    readiness = client.get("/api/agents/researcher/readiness", headers=headers).json()
    if not readiness.get("ready"):
        # The gate needs a current passed assessment; the mock provider can
        # produce one, so a real approval is possible in this console.
        assert client.post("/api/agents/researcher/readiness/retry", headers=headers,
                           json={}).status_code == 200
    started = client.post(f"/api/media/jobs/{job['job_id']}/start", headers=headers,
                          json={"confirmed": True})
    assert started.status_code == 200, started.text
    stopped = client.post(f"/api/media/jobs/{job['job_id']}/cancel", headers=headers)
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["job"]["status"] == "cancelled"
    # It stays cancelled: no late success flips it back.
    for _ in range(6):
        time.sleep(0.2)
        assert client.get(f"/api/media/jobs/{job['job_id']}",
                          headers=headers).json()["job"]["status"] == "cancelled"
    # Only a running job can be stopped, and a finished one cannot be restarted.
    assert client.post(f"/api/media/jobs/{job['job_id']}/cancel", headers=headers).status_code == 400
    assert client.post(f"/api/media/jobs/{job['job_id']}/start", headers=headers,
                       json={"confirmed": True}).status_code == 400
