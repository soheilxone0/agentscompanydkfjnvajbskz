"""Run the actual main-branch masterplan through the live app/model workflow.

This is an explicitly approved, potentially billable end-to-end acceptance run.
It sends the repository's DOCX contents to the configured provider. It prints
only counts/status/usage metadata, never the key, prompts, document or replies.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _emit(**data) -> None:
    print(json.dumps(data, ensure_ascii=True, sort_keys=True), flush=True)


def main() -> int:
    if not os.environ.get("COMPANY_LLM_API_KEY", "").strip():
        _emit(ok=False, error="required_actions_secret_missing")
        return 2
    if len(sys.argv) != 2:
        _emit(ok=False, error="expected_docx_path_argument")
        return 2
    source = Path(sys.argv[1])
    if source.suffix.lower() != ".docx" or not source.is_file():
        _emit(ok=False, error="masterplan_docx_missing")
        return 2
    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()

    # A clean, isolated company uses the current API/provider settings and the
    # real DOCX intake route, not a test double or a custom extraction path.
    from ai_company.core.config import get_settings
    settings = get_settings(refresh=True)
    settings.ensure_dirs()
    from ai_company.org.directory import get_directory
    from ai_company.core.knowledge import get_knowledge
    from ai_company.runtime.company_service import get_service
    directory = get_directory()
    directory.seed_if_empty()
    knowledge = get_knowledge()
    knowledge.seed_from_repo()
    service = get_service()

    from fastapi.testclient import TestClient
    from ai_company.api.app import create_app
    token = settings.founder_token
    if not token or len(token) < 24:
        _emit(ok=False, error="founder_auth_not_configured")
        return 2
    headers = {"X-Founder-Token": token}
    timeout_at = time.monotonic() + max(60, settings.max_seconds + 300)
    last_phase = None
    project_id = None

    try:
        with TestClient(create_app()) as client:
            # Use the largest output allowance supported by the current app
            # configuration, not the 64-token connectivity-smoke setting.
            configured = client.put("/api/model/shared", headers=headers, json={
                "provider": settings.llm_provider,
                "model": settings.llm_model,
                "base_url": settings.llm_base_url,
                "max_tokens": 131072,
                "context_window": 1000000,
                "apply_to_all": True,
            })
            if configured.status_code != 200:
                _emit(ok=False, stage="model_config", status=configured.status_code)
                return 1

            # Exercise the actual researcher-to-GitHub discovery route on the
            # live provider run. Mock-only local harness runs skip external IO.
            if settings.llm_provider not in {"mock", "offline", "deterministic"}:
                ready = client.post("/api/agents/researcher/readiness/retry", headers=headers,
                                    json={"split_questions": True})
                if ready.status_code != 200:
                    _emit(ok=False, stage="researcher_readiness", status=ready.status_code)
                    return 1
                search = client.post("/api/tools/github/search", headers=headers,
                                     json={"agent_id": "researcher", "query": "business plan"})
                if search.status_code != 200:
                    _emit(ok=False, stage="researcher_github_search", status=search.status_code)
                    return 1
                results = (search.json().get("results") or [])
                _emit(stage="researcher_github_search", ok=bool(results), result_count=len(results),
                      endpoint_reached=True)
                if not results:
                    return 1
            else:
                _emit(stage="researcher_github_search", ok=None, skipped="mock_provider")

            upload = client.post("/api/ceo/document", headers=headers,
                data={"execution_mode": "local", "workflow_mode": "departmental", "auto_retry": "true"},
                files={"file": (source.name, raw,
                                  "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
            if upload.status_code != 200:
                _emit(ok=False, stage="document_upload", status=upload.status_code)
                return 1
            project_id = upload.json()["project"]["project_id"]
            _emit(stage="document_uploaded", ok=True, sha256=digest,
                  bytes=len(raw), project_id=project_id)

            while time.monotonic() < timeout_at:
                response = client.get(f"/api/projects/{project_id}/report", headers=headers)
                if response.status_code != 200:
                    _emit(ok=False, stage="project_poll", status=response.status_code,
                          project_id=project_id)
                    return 1
                report = response.json()
                project = report.get("project") or {}
                study = report.get("founder_document_study") or {}
                processing = (project.get("metadata") or {}).get("ceo_document_processing") or {}
                phase = processing.get("phase")
                progress = (phase, study.get("status"), study.get("cursor"), study.get("total_chunks"))
                if progress != last_phase:
                    _emit(stage="document_progress", phase=phase,
                          study_status=study.get("status"), chunks_done=study.get("cursor"),
                          chunks_total=study.get("total_chunks"), status=project.get("status"))
                    last_phase = progress
                if not service.is_running(project_id) and project.get("status") not in {
                        "draft", "planning", "running"}:
                    usage = service.db.usage_totals(project_id=project_id)
                    intake = (project.get("metadata") or {}).get("ceo_intake") or {}
                    artifacts = service.db.list_artifacts(project_id)
                    passed = (study.get("status") == "completed"
                              and study.get("cursor") == study.get("total_chunks")
                              and phase == "planned"
                              and intake.get("upload_sha256") == digest
                              and bool(processing.get("digest")))
                    _emit(stage="masterplan_e2e_finished", ok=passed,
                          document_chars=intake.get("characters"), document_pages=intake.get("pages"),
                          chunks_done=study.get("cursor"), chunks_total=study.get("total_chunks"),
                          study_batches=study.get("batches"), phase=phase,
                          project_status=project.get("status"),
                          stop_reason=project.get("stop_reason", ""),
                          artifact_count=len(artifacts), usage=usage,
                          max_output_tokens=131072, model_context_window=1000000)
                    return 0 if passed else 1
                time.sleep(2)

            # Stop the isolated run cleanly rather than leave provider calls
            # running beyond the explicitly configured project deadline.
            client.post(f"/api/projects/{project_id}/cancel", headers=headers)
            _emit(ok=False, stage="project_timeout", project_id=project_id,
                  deadline_seconds=settings.max_seconds)
            return 1
    finally:
        service.db.close()


if __name__ == "__main__":
    raise SystemExit(main())
