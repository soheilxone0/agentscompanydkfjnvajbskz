#!/usr/bin/env python3
"""A fake, local ComfyUI server for tests and offline verification.

It implements just enough of the real API surface — ``/system_stats``,
``/prompt``, ``/history/{id}`` and ``/view`` — to exercise the media studio
without a GPU or model weights. The generated "image" is a real PNG so the
signature check is meaningful; the "video" is a real WebP.

This exists so the integration can be *proven* in an environment with no
diffusion models. It is never started automatically and never contacted
unless the operator points ``COMPANY_COMFYUI_BASE_URL`` at it.
"""
from __future__ import annotations

import io
import json
import os
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

JOBS: dict[str, dict] = {}
FILES: dict[str, bytes] = {}


def make_png(label: str) -> bytes:
    """A real PNG whose pixels depend on the prompt, so content is verifiable."""
    try:
        from PIL import Image, ImageDraw
        image = Image.new("RGB", (512, 512), (28, 24, 48))
        draw = ImageDraw.Draw(image)
        draw.rectangle([40, 40, 472, 472], outline=(140, 120, 255), width=6)
        draw.text((70, 220), label[:44], fill=(240, 238, 255))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()
    except ImportError:  # pragma: no cover
        return b"\x89PNG\r\n\x1a\n" + b"\x00" * 2048


def make_webp(label: str) -> bytes:
    try:
        from PIL import Image, ImageDraw
        frames = []
        for index in range(6):
            image = Image.new("RGB", (320, 192), (20, 24, 40))
            draw = ImageDraw.Draw(image)
            draw.rectangle([10 + index * 12, 60, 120 + index * 12, 130], fill=(120, 100, 255))
            draw.text((14, 12), label[:34], fill=(235, 235, 255))
            frames.append(image)
        buffer = io.BytesIO()
        frames[0].save(buffer, format="WEBP", save_all=True, append_images=frames[1:], duration=80, loop=0)
        return buffer.getvalue()
    except ImportError:  # pragma: no cover
        return b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 1024


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # keep the test output clean
        pass

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/system_stats":
            self._json(200, {"system": {"comfyui_version": "0.3.40-fake", "python_version": "3.11"},
                             "devices": [{"name": "fake-gpu", "type": "cuda", "vram_total": 24 * 1024**3,
                                          "vram_free": 20 * 1024**3}]})
            return
        if parsed.path.startswith("/history/"):
            job_id = parsed.path.split("/")[-1]
            entry = JOBS.get(job_id)
            if not entry:
                self._json(200, {})
                return
            if entry.get("interrupted"):
                # Real ComfyUI marks an interrupted prompt as an error; the
                # client must never treat that as a successful generation.
                self._json(200, {job_id: {"status": {"status_str": "error", "completed": False},
                                          "outputs": {}}})
                return
            if time.time() < entry["ready_at"]:
                self._json(200, {})
                return
            # A second poll reports the failure branch when the prompt says so.
            if entry.get("fail"):
                self._json(200, {job_id: {"status": {"status_str": "error", "completed": False}, "outputs": {}}})
                return
            self._json(200, {job_id: {"status": {"status_str": "success", "completed": True},
                                      "outputs": {"9": {"images": [
                                          {"filename": entry["filename"], "subfolder": "", "type": "output"}]}}}})
            return
        if parsed.path == "/view":
            query = parse_qs(parsed.query)
            name = (query.get("filename") or [""])[0]
            data = FILES.get(name)
            if not data:
                self._json(404, {"error": "not found"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._json(404, {"error": "unknown endpoint"})

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/interrupt":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                body = {}
            prompt_id = body.get("prompt_id")
            if prompt_id in JOBS:
                JOBS[prompt_id]["interrupted"] = True
            self._json(200, {})
            return
        if parsed.path != "/prompt":
            self._json(404, {"error": "unknown endpoint"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._json(400, {"error": "invalid json"})
            return
        prompt = body.get("prompt") or {}
        if not isinstance(prompt, dict) or "9" not in prompt:
            self._json(400, {"error": {"message": "missing output node"},
                             "node_errors": {"9": {"errors": [{"message": "missing output node"}]}}})
            return
        try:
            text = prompt["6"]["inputs"]["text"]
            batch = prompt["5"]["inputs"]["batch_size"]
        except (KeyError, TypeError):
            self._json(400, {"error": {"message": "workflow is missing required nodes"}})
            return
        job_id = uuid.uuid4().hex
        is_video = batch > 1 or prompt.get("9", {}).get("class_type") == "SaveAnimatedWEBP"
        ext = "webp" if is_video else "png"
        filename = f"ravinqa_{job_id[:8]}.{ext}"
        FILES[filename] = make_webp(str(text)) if is_video else make_png(str(text))
        # "SLOW" keeps a prompt unfinished so cancellation can be exercised.
        delay = 30.0 if "SLOW" in str(text).upper() else 0.4
        JOBS[job_id] = {"filename": filename, "ready_at": time.time() + delay,
                        "fail": "FAIL" in str(text).upper()}
        self._json(200, {"prompt_id": job_id, "number": 1, "node_errors": {}})


def main() -> int:
    port = int(os.environ.get("FAKE_COMFYUI_PORT", "8188"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"fake ComfyUI listening on http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
