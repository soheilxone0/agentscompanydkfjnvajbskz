"""Destructive smoke test for the frozen Windows EXE, using disposable local data.

Run on Windows after building: python tests/windows_exe_smoke.py dist/Ravinqa-Windows-x64.exe
A source-mode Linux/Windows development check is available via --source. Only
mock/stub models are used. This does not test a real AI model or real Workspace.
"""
from __future__ import annotations

import io
import ipaddress
import json
import os
import re
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
OPENER = build_opener(ProxyHandler({}))


def checkpoint(stage: str) -> None:
    # Fixed checkpoint labels make CI failures diagnosable when Actions' raw
    # log-download host is inaccessible. Never put tokens or URLs here.
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::notice title=Windows smoke checkpoint::{stage}", flush=True)



def report_ci(title: str, detail: str) -> None:
    """Surface failure detail without printing secrets, paths or tokens."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write(f"### {title}\n\n```\n{detail[-6000:]}\n```\n\n")

def annotate_failure(exc: Exception) -> None:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    frames = [frame for frame in traceback.extract_tb(exc.__traceback__)
              if Path(frame.filename).name == "windows_exe_smoke.py"]
    location = f"windows_exe_smoke.py:{frames[-1].lineno}" if frames else "unknown"
    browser = re.findall(r"(browser_[a-zA-Z0-9_-]+\.cjs):(\d+)(?::\d+)?", str(exc))[:3]
    browser_locations = ", ".join(f"{name}:{line}" for name, line in browser)
    suffix = f"; browser {browser_locations}" if browser_locations else ""
    # Do not put the exception message, browser output, or test token in an
    # annotation. The line number points to the failing assertion instead.
    print(f"::error title=Windows smoke failed::{type(exc).__name__} at {location}{suffix}", flush=True)


class StubModel(BaseHTTPRequestHandler):
    received: list[tuple[str, str]] = []

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.received.append((self.path, self.headers.get("Authorization", "")))
        assert json.loads(body)["model"] == "stub-model"
        payload = json.dumps({"choices": [{"message": {"role": "assistant", "content": "local stub replied"},
                                              "finish_reason": "stop"}],
                              "model": "stub-model", "usage": {"prompt_tokens": 5, "completion_tokens": 4}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args) -> None:
        pass


class TLSModel(BaseHTTPRequestHandler):
    received: list[tuple[str, str]] = []

    def do_GET(self) -> None:
        self.received.append((self.path, self.headers.get("Authorization", "")))
        valid = self.path == "/v1/models" and self.headers.get("Authorization") == "Bearer tls-test-key"
        payload = json.dumps({"data": [{"id": "tls/test-model"}]} if valid else {"error": "bad request"}).encode()
        self.send_response(200 if valid else 401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.received.append((self.path, self.headers.get("Authorization", "")))
        valid = (self.path == "/v1/chat/completions" and self.headers.get("Authorization") == "Bearer tls-test-key"
                 and body.get("model") == "tls/test-model")
        payload = json.dumps({"choices": [{"message": {"content": "local tls reply"}}],
                              "usage": {"prompt_tokens": 2, "completion_tokens": 1}}
                             if valid else {"error": "bad request"}).encode()
        self.send_response(200 if valid else 401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args) -> None:
        pass


def local_tls_model(root: Path) -> tuple[ThreadingHTTPServer, Path]:
    """Disposable HTTPS stub with a private CA; never contacts a provider."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Ravinqa smoke test CA")])
    ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
          .not_valid_after(now + timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .sign(ca_key, hashes.SHA256()))
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")]))
            .issuer_name(name).public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    ca_file, cert_file, key_file = root / "test-ca.pem", root / "test-server.pem", root / "test-server-key.pem"
    ca_file.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    cert_file.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                 serialization.NoEncryption()))
    server = ThreadingHTTPServer(("127.0.0.1", 0), TLSModel)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, ca_file


def request(base: str, path: str, *, method: str = "GET", token: str = "", payload=None,
            data: bytes | None = None, content_type: str | None = None, expected: int = 200, timeout: int = 10,
            headers: dict[str, str] | None = None):
    headers = dict(headers or {})
    if token:
        headers["X-Founder-Token"] = token
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    elif content_type:
        headers["Content-Type"] = content_type
    req = Request(base + path, data=data, headers=headers, method=method)
    try:
        with OPENER.open(req, timeout=timeout) as response:
            status, raw, kind = response.status, response.read(), response.headers.get("Content-Type", "")
    except HTTPError as error:
        status, raw, kind = error.code, error.read(), error.headers.get("Content-Type", "")
    if status != expected:
        raise AssertionError(f"{method} {path}: HTTP {status}, expected {expected}: {raw[:800]!r}")
    return json.loads(raw) if "json" in kind else raw


def multipart(filename: str, data: bytes, fields: dict[str, str] | None = None) -> tuple[bytes, str]:
    boundary = "ravinqa-smoke-boundary"
    chunks = []
    for key, value in (fields or {}).items():
        chunks.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'.encode(),
                       value.encode(), b"\r\n"])
    chunks.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                   'Content-Type: application/octet-stream\r\n\r\n'.encode(), data,
                   f"\r\n--{boundary}--\r\n".encode()])
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def documents() -> tuple[bytes, bytes]:
    # The runner's installed libraries are used only to prepare fixtures; the
    # executable must extract them using its own frozen dependencies.
    from docx import Document
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    word = Document()
    word.add_paragraph("A DOCX knowledge source from the Windows smoke test.")
    word_buffer = io.BytesIO()
    word.save(word_buffer)
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"):
                                                       DictionaryObject({NameObject("/F1"): font})})
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 72 720 Td (PDF knowledge source from the Windows smoke test.) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(content)
    pdf_buffer = io.BytesIO()
    writer.write(pdf_buffer)
    return word_buffer.getvalue(), pdf_buffer.getvalue()


def spreadsheet() -> bytes:
    """An XLSX fixture: proves openpyxl is frozen into the executable."""
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Smoke"
    sheet.append(["Line", "USD"])
    sheet.append(["Revenue", 1234])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def choose_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_ready(process: subprocess.Popen, base: str) -> None:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(f"Executable exited before startup (exit {process.returncode})")
        try:
            if request(base, "/api/health").get("status") == "ok":
                return
        except (OSError, URLError):
            pass
        time.sleep(0.25)
    raise AssertionError("Executable did not start within 90 seconds")


def stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        if process.returncode != 0:
            raise AssertionError(f"Executable unexpectedly exited {process.returncode}")
        return
    assert process.stdin is not None
    process.stdin.write(b"q\n")
    process.stdin.flush()
    try:
        code = process.wait(timeout=25)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
        else:
            process.kill()
        process.wait(timeout=10)
        raise AssertionError("Graceful Q+Enter shutdown timed out")
    if code != 0:
        raise AssertionError(f"Graceful shutdown returned {code}")


def run(executable: Path | None) -> None:
    source_mode = executable is None
    stub = ThreadingHTTPServer(("127.0.0.1", 0), StubModel)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    process = None
    tls_stub = None
    proxy_stub = None
    with tempfile.TemporaryDirectory(prefix="ravinqa-win-smoke-") as temp:
        root = Path(temp)
        work = root / "outside checkout"
        work.mkdir()
        if source_mode:
            command = [sys.executable, str(ROOT / "scripts" / "windows_entry.py")]
        else:
            copied = work / executable.name
            shutil.copy2(executable, copied)
            command = [str(copied)]
        env = dict(os.environ)
        for name in list(env):
            if name.startswith(("COMPANY_", "OPENAGENTS_", "RAVINQA_")) or name in {"PYTHONPATH", "HOST", "PORT", "SSL_CERT_FILE", "SSL_CERT_DIR"}:
                env.pop(name, None)
        env.update(NO_PROXY="127.0.0.1,localhost", LOCALAPPDATA=str(root / "localappdata"), RAVINQA_NO_BROWSER="1", RAVINQA_PORT=str(choose_port()),
                   COMPANY_LLM_PROVIDER="mock", COMPANY_EMBEDDING_PROVIDER="hashing", COMPANY_MAX_TURNS="120",
                   COMPANY_MAX_ROUNDS="1", COMPANY_MAX_SECONDS="120", COMPANY_EVOLUTION="true")
        if source_mode:
            env["PYTHONPATH"] = str(ROOT)
        home = Path(env["LOCALAPPDATA"]) / "Ravinqa"
        base = "http://127.0.0.1:" + env["RAVINQA_PORT"]
        log = root / "desktop.log"
        diag = subprocess.run(command + ["--diagnose"], env=env, cwd=work, capture_output=True, timeout=60, text=True)
        assert diag.returncode == 0 and "Package diagnostics passed" in diag.stdout, diag.stdout + diag.stderr
        assert not home.exists(), "diagnostics must not create a user database"
        with log.open("w+b") as output:
            def start():
                return subprocess.Popen(command, env=env, cwd=work, stdin=subprocess.PIPE, stdout=output, stderr=subprocess.STDOUT)
            try:
                process = start()
                wait_ready(process, base)
                token_file = home / "founder-token.txt"
                token = token_file.read_text(encoding="ascii").strip()
                assert len(token) >= 32 and token != "admin"
                request(base, "/api/agents", expected=403)
                request(base, "/api/agents", token="incorrect", expected=403)
                session = request(base, "/api/auth/session", method="POST", token=token, payload={})["token"]
                assert len(request(base, "/api/agents", token=session)["agents"]) == 13
                assert len(request(base, "/api/knowledge", token=token)["documents"]) == 12
                assert len(list((home / "agents").glob("*.yaml"))) == 13
                assert b"RAVINQA" in request(base, "/")
                for asset in ("app.js", "styles.css", "guide.html", "company-illustration.jpg"):
                    assert request(base, "/static/" + asset)
                if not source_mode:
                    assert b"Apache License" in request(base, "/static/licenses/LICENSE")
                    assert b"CPython" in request(base, "/static/licenses/THIRD-PARTY-NOTICES.txt")
                bundle = request(base, "/api/openagents/bundle", token=token)
                assert "class NetworkMod" in bundle["mod_files"]["mod.py"]
                created = request(base, "/api/agents", method="POST", token=token,
                                  payload={"agent_id": "windows_tester", "name": "Tester", "role": "Research Specialist"})
                assert created["agent"]["agent_id"] == "windows_tester"
                request(base, "/api/agents/windows_tester", method="PATCH", token=token,
                        payload={"mission": "Founder edited mission"})
                model_url = f"http://127.0.0.1:{stub.server_port}/v1"
                request(base, "/api/model/shared", method="PUT", token=token,
                        payload={"provider": "openai-compatible", "model": "stub-model", "base_url": model_url,
                                 "api_key": "not-a-real-api-key"})
                assert (home / "data" / ".vault.key").is_file()
                # Save a safe CPU cap and restart the real launcher. Startup must
                # retry application rather than merely reload the JSON policy.
                limited = request(base, "/api/resources/limits", method="PUT", token=token,
                                  payload={"cpu_percent": 75, "hard_enabled": True})
                assert limited["limits"]["cpu_percent"] == 75
                stop(process)
                process = start()
                wait_ready(process, base)
                assert token_file.read_text(encoding="ascii").strip() == token
                assert request(base, "/api/agents/windows_tester", token=token)["agent"]["mission"] == "Founder edited mission"
                assert request(base, "/api/model/shared", token=token)["has_shared_key"]
                resources = request(base, "/api/resources", token=token)
                assert resources["limits"]["cpu_percent"] == 75 and resources["hard"]["backend"] != "not_initialized"
                if os.environ.get("RAVINQA_EXPECT_WINDOWS_CPU_HARD") == "1":
                    assert resources["hard"]["cpu"]["active"], (
                        "Frozen launcher failed to reapply a CPU cap even though the independent OS probe succeeded", resources["hard"])
                if not resources["hard"]["cpu"]["active"]:
                    assert resources["hard"]["message"], "Hard-limit failure must be visible after restart"
                print("Resource CPU hard cap after restart:", "active" if resources["hard"]["cpu"]["active"] else "unavailable", resources["hard"]["backend"])
                if os.environ.get("GITHUB_ACTIONS") == "true":
                    print("::notice title=Frozen EXE resource restart::"
                          f"CPU hard cap active={resources['hard']['cpu']['active']}; backend={resources['hard']['backend']}")
                request(base, "/api/resources/limits", method="PUT", token=token, payload={})
                model_test = request(base, "/api/model/test", method="POST", token=token, payload={})
                assert model_test["ok"] and model_test["response"] == "local stub replied"
                assert StubModel.received[-1] == ("/v1/chat/completions", "Bearer not-a-real-api-key")
                overview = request(base, "/api/usage/overview", token=token)
                assert overview["tokens"]["tokens_in"] >= 5 and overview["tokens"]["tokens_out"] >= 4
                assert overview["network"]["transfers"] >= 1 and overview["network"]["received_bytes"] > 0
                assert "not-a-real-api-key" not in json.dumps(overview)
                resources = request(base, "/api/resources", token=token)
                assert resources["sample"]["rss_bytes"] > 0 and resources["sample"]["logical_cpus"] >= 1
                request(base, "/api/model/shared", method="PUT", token=token,
                        payload={"provider": "mock", "model": "company-mock-1", "clear_api_key": True})
                assert request(base, "/api/config")["simulated"] is True

                word, pdf = documents()
                # The universal extractor imports its parsers lazily, so a frozen
                # build silently loses them unless the spec bundles each one.
                # Exercise a format from every library before the upload tests.
                xlsx = spreadsheet()
                data, kind = multipart("sheet.xlsx", xlsx, {"scope": "shared"})
                book = request(base, "/api/knowledge/upload", method="POST", token=token,
                               data=data, content_type=kind)["document"]
                assert book["chunks"] > 0 and "Smoke" in book["preview"], book
                for name, content in (("smoke.docx", word), ("smoke.pdf", pdf)):
                    data, kind = multipart(name, content, {"scope": "shared"})
                    doc = request(base, "/api/knowledge/upload", method="POST", token=token,
                                  data=data, content_type=kind)["document"]
                    assert doc["chunks"] > 0 and "knowledge source" in doc["preview"]
                    if name.endswith(".pdf"):
                        assert doc["pages"] == 1
                        pdf_id = doc["doc_id"]
                checkpoint("shared_memory_map")
                # The packaged build must serve the founder-curated memory map
                # and the restricted MCP connector over real HTTP.
                point = request(base, "/api/memory/points", method="POST", token=token, payload={
                    "kind": "preference", "entity": "Reporting",
                    "content": "Founder prefers concise reports that cite each material source.",
                    "scope": "company", "confidence": 1.0})["item"]
                found = request(base, "/api/memory/search?q=concise+reports+source", token=token)
                assert found["items"] and found["items"][0]["memory_id"] == point["memory_id"]
                history = request(base, f"/api/memory/points/{point['memory_id']}/history", token=token)
                assert history["history"] and history["history"][0]["action"] == "created"
                request(base, "/api/memory/points", method="POST", payload={
                    "kind": "policy", "content": "A non-founder write must be refused."}, expected=403)
                listing = request(base, "/mcp", method="POST", payload={
                    "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    headers={"Authorization": "Bearer " + token})
                assert {tool["name"] for tool in listing["result"]["tools"]} == {
                    "memory_search", "vault_search", "memory_propose"}, listing
                called = request(base, "/mcp", method="POST", payload={
                    "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": "memory_search", "arguments": {
                        "query": "concise reports source", "agent_id": "researcher"}}},
                    headers={"Authorization": "Bearer " + token})
                assert called["result"]["structuredContent"]["items"], called
                vault = home / "data" / "vault" / "memory-map" / "company"
                assert list(vault.glob(point["memory_id"] + ".md")), "memory Markdown was not mirrored"

                study_id = request(base, "/api/document-studies", method="POST", token=token,
                                   payload={"doc_id": pdf_id, "agent_id": "researcher"})["study"]["study_id"]
                request(base, f"/api/document-studies/{study_id}/advance", method="POST", token=token,
                        payload={"max_calls": 1})
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    study = request(base, f"/api/document-studies/{study_id}", token=token)["study"]
                    if study["status"] != "running":
                        break
                    time.sleep(0.2)
                assert study["status"] == "completed" and study["cursor"] == study["total_chunks"], study

                data, kind = multipart("brief.txt", b"Build a small research service. Keep claims verifiable.",
                                       {"workflow_mode": "flat", "execution_mode": "local"})
                intake = request(base, "/api/ceo/document", method="POST", token=token, data=data, content_type=kind)
                assert intake["run"]["status"] == "running"
                project_id = intake["project"]["project_id"]
                deadline = time.monotonic() + 75
                while time.monotonic() < deadline:
                    report = request(base, f"/api/projects/{project_id}/report", token=token)
                    metadata = report["project"].get("metadata", {})
                    if metadata.get("reflection") and metadata.get("ceo_staffing"):
                        break
                    time.sleep(0.25)
                assert metadata.get("ceo_staffing", {}).get("simulated") is True, metadata
                coverage = report["founder_document_study"]
                assert coverage["status"] == "completed" and coverage["cursor"] == coverage["total_chunks"], coverage
                assert metadata["ceo_document_processing"]["phase"] == "planned"
                assert metadata["ceo_document_processing"]["digest"], metadata
                assert metadata["ceo_staffing"]["created"] or metadata["ceo_staffing"]["reused"], metadata
                assert metadata["reflection"]["updated"] and report["evolution"], metadata
                assert report["readiness"]["ceo"]["status"] == "passed"
                assert all(report["readiness"][aid]["status"] == "passed" for aid in report["project"]["team"])
                assert report["management_attempt"]["status"] in {"applied", "no_change", "invalid"}
                assert report["outputs_by_agent"] and report["agent_usage"]
                record = report["evolution"][0]
                assert record["simulated"] is True
                rolled = request(base, f"/api/agents/{record['agent_id']}/rollback/{record['evolution_id']}",
                                 method="POST", token=token)
                assert rolled["agent"]["learning_strategies"] == record["before_state"]["learning_strategies"]
                if os.environ.get("RAVINQA_BROWSER_SMOKE") == "1":
                    browser_env = dict(os.environ, COMPANY_UI_URL=base, COMPANY_FOUNDER_TOKEN=token)
                    for script in ("browser_model_settings.cjs", "browser_document_workflow.cjs", "browser_readiness_usage.cjs",
                                   "browser_departmental.cjs", "browser_recovery_layout.cjs", "browser_live_document.cjs",
                                   "browser_memory_map.cjs", "ui_harness_selftest.cjs",
                                   "ui_knowledge_upload.cjs", "ui_media_console.cjs",
                                   "ui_local_model.cjs", "ui_cloud_key.cjs",
                                   "ui_workflow_mode.cjs", "ui_agent_workflow.cjs"):
                        checkpoint(f"starting {script}")
                        browser = subprocess.run(["node", str(ROOT / "tests" / script)],
                                                 cwd=ROOT, env=browser_env, capture_output=True, text=True, timeout=180)
                        browser_output = (browser.stdout or "") + (browser.stderr or "")
                        report_ci(f"{script} (exit {browser.returncode})", browser_output)
                        diagnostics = ROOT / "build" / "smoke-diagnostics"
                        diagnostics.mkdir(parents=True, exist_ok=True)
                        (diagnostics / f"{script}.log").write_text(
                            f"exit={browser.returncode}\n{browser_output}", encoding="utf-8", errors="replace")
                        if browser.returncode != 0:
                            if os.environ.get("GITHUB_ACTIONS") == "true":
                                safe = browser_output.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")[:2500]
                                print(f"::error title={script} exit {browser.returncode}::{safe}", flush=True)
                            raise AssertionError(f"{script} failed with exit {browser.returncode}:\n{browser_output[-4000:]}")
                        checkpoint(f"passed {script}")
                        print(browser_output.strip())
                # Verify that the actual launcher enforces TLS, reports an
                # untrusted certificate safely, and accepts the same local
                # endpoint only after an explicitly trusted test CA is set.
                checkpoint("starting untrusted certificate diagnostic")
                TLSModel.received.clear()
                tls_stub, test_ca = local_tls_model(root)
                tls_body = {"provider": "tokenrouter-com", "base_url": f"https://127.0.0.1:{tls_stub.server_port}/v1",
                            "api_key": "  Bearer tls-test-key  "}
                failure = request(base, "/api/model/discover", method="POST", token=token, payload=tls_body, expected=502)
                assert failure["code"] == "tls_error" and "tls-test-key" not in json.dumps(failure)
                diagnostic = failure["diagnostics"]
                assert (diagnostic["peer"], diagnostic["tcp"], diagnostic["tls"], diagnostic["http"]) == (
                    "destination", "ok", "error", "not_reached"), diagnostic
                assert diagnostic["failure_reason"] == "certificate_untrusted", diagnostic
                assert diagnostic["windows_proxy"]["platform"] == ("windows" if os.name == "nt" else "other")
                assert not TLSModel.received
                checkpoint("passed untrusted certificate diagnostic")
                stop(process)
                env["SSL_CERT_FILE"] = str(test_ca)
                process = start()
                wait_ready(process, base)
                listed = request(base, "/api/model/discover", method="POST", token=token, payload=tls_body)
                assert listed["models"][0]["id"] == "tls/test-model" and "tls-test-key" not in json.dumps(listed)
                assert TLSModel.received == [("/v1/models", "Bearer tls-test-key")]
                # Real loopback tunnels prove the packaged HTTP and SOCKS5
                # transports work for both discovery and the saved chat call.
                # The CA and proxy are test-only, and cannot reach the internet.
                from model_proxy_stubs import TunnelServer
                proxy_stub = TunnelServer(tls_stub.server_port)
                clean_body = {"provider": "tokenrouter-com", "base_url": tls_body["base_url"]}
                for scheme in ("direct", "http", "socks5"):
                    checkpoint(f"starting {scheme} route")
                    route = scheme if scheme == "direct" else f"{scheme}://127.0.0.1:{proxy_stub.port}"
                    check = request(base, "/api/model/connection-check", method="POST", token=token,
                                    payload={**clean_body, "network_route": route})
                    assert check["reached"] and check["upstream_status"] == 401, check
                    d = check["diagnostics"]
                    assert (d["peer"], d["tcp"], d["proxy"], d["tls"], d["http"], d["http_status"]) == (
                        "destination" if scheme == "direct" else "proxy", "ok",
                        "not_used" if scheme == "direct" else "ok", "ok", "response", 401), d
                    assert d["dns_probe"]["result"] == "ip_literal" and d["trace_observed"]
                    assert d["proxy_http_status"] == (200 if scheme == "http" else None)
                    assert route not in json.dumps(d) and tls_body["base_url"] not in json.dumps(d)
                    assert TLSModel.received[-1] == ("/v1/models", ""), "diagnostic must not send a key"
                    listed = request(base, "/api/model/discover", method="POST", token=token,
                                     payload={**tls_body, "network_route": route})
                    assert listed["models"][0]["id"] == "tls/test-model"
                    saved = request(base, "/api/model/shared", method="PUT", token=token,
                                    payload={**tls_body, "model": "tls/test-model", "network_route": route})
                    assert saved["model"]["network_route"] == route
                    tested = request(base, "/api/model/test", method="POST", token=token, payload={})
                    assert tested["ok"] and tested["response"] == "local tls reply", tested
                    assert TLSModel.received[-1] == ("/v1/chat/completions", "Bearer tls-test-key")
                    checkpoint(f"passed {scheme} route")
                assert sum(item[0] == "http" for item in proxy_stub.requests) >= 3
                assert sum(item[0] == "socks5" for item in proxy_stub.requests) >= 3
                # A bound but non-listening port reliably refuses locally; the
                # app must identify the proxy as the failed first peer.
                checkpoint("starting refused proxy diagnostic")
                with socket.socket() as closed_proxy:
                    closed_proxy.bind(("127.0.0.1", 0))
                    port = closed_proxy.getsockname()[1]
                    refused = request(base, "/api/model/discover", method="POST", token=token, expected=502,
                                      payload={**tls_body, "network_route": f"http://127.0.0.1:{port}"})
                    d = refused["diagnostics"]
                    assert (d["peer"], d["tcp"], d["proxy"], d["tls"], d["http"]) == (
                        "proxy", "error", "not_reached", "not_reached", "not_reached"), d
                    assert d["failure_reason"] == "connection_refused" and "tls-test-key" not in json.dumps(refused)
                checkpoint("passed refused proxy diagnostic")
                # A SOCKS listener that never responds must not hang the frozen
                # app indefinitely (some httpcore SOCKS reads lack a deadline).
                from model_proxy_stubs import SilentProxyServer
                checkpoint("starting stalled SOCKS diagnostic")
                silent = SilentProxyServer()
                try:
                    count = len(TLSModel.received)
                    stalled = request(base, "/api/model/connection-check", method="POST", token=token, timeout=30,
                                      payload={**clean_body, "network_route": f"socks5://127.0.0.1:{silent.port}"})
                    d = stalled["diagnostics"]
                    assert stalled["code"] == "timeout" and not stalled["reached"], stalled
                    assert (d["peer"], d["tcp"], d["proxy"], d["tls"], d["http"]) == (
                        "proxy", "ok", "timeout", "not_reached", "not_reached"), d
                    assert silent.greetings == [b"\x05\x01\x00"] and len(TLSModel.received) == count
                finally:
                    silent.close()
                checkpoint("passed stalled SOCKS diagnostic")
                print("PASS: stage diagnostics, bounded SOCKS stall, TLS and discovery/chat through local HTTP/SOCKS5 tunnels.")
                stop(process)
                # Confirm the packaged SDK is discoverable when Workspace is
                # enabled; no live Workspace server or credentials are used.
                env.update(OPENAGENTS_WORKSPACE_ENABLED="true", OPENAGENTS_WORKSPACE_AGENTS_ENABLED="true",
                           OPENAGENTS_WORKSPACE_URL="http://127.0.0.1:1", OPENAGENTS_WORKSPACE_ID="test-only",
                           OPENAGENTS_WORKSPACE_TOKEN="not-a-real-workspace-token",
                           OPENAGENTS_WORKSPACE_OWNER_EMAIL="test@example.invalid")
                process = start()
                wait_ready(process, base)
                workspace = request(base, "/api/openagents/workspace/status", token=token)
                assert workspace["agents_enabled"] and not workspace["agents_error"], workspace
                assert not workspace["reachable"], workspace
                stop(process)
                process = None
                target = "source launcher" if source_mode else "frozen executable"
                print(f"PASS: {target}, auth, assets, persistence, agent editing, stub model/vault, PDF/DOCX, "
                      "document study, mock CEO staffing/reflection, rollback, SDK discovery and graceful shutdown.")
            except Exception as exc:
                report_ci(f"desktop smoke: {type(exc).__name__}", traceback.format_exc())
                if process and process.poll() is None:
                    try:
                        stop(process)
                    except Exception:
                        pass
                output.flush()
                print("--- disposable desktop log ---", file=sys.stderr)
                print(log.read_text(encoding="utf-8", errors="replace")[-16000:], file=sys.stderr)
                raise
            finally:
                if proxy_stub:
                    proxy_stub.close()
                if tls_stub:
                    tls_stub.shutdown()
                    tls_stub.server_close()
                stub.shutdown()
                stub.server_close()


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Pass the Windows executable path or --source")
    target = None if sys.argv[1] == "--source" else Path(sys.argv[1]).resolve()
    if target is not None and not target.is_file():
        raise SystemExit("Executable not found")
    try:
        run(target)
    except Exception as exc:
        annotate_failure(exc)
        raise


if __name__ == "__main__":
    main()
