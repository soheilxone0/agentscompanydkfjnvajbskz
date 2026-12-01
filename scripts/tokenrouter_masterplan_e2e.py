"""Run the actual main-branch masterplan through the live app/model workflow.

This is an explicitly approved, potentially billable end-to-end acceptance run.
It sends the repository's DOCX contents to the configured provider. It prints
only counts/status/usage metadata, never the key, prompts, document or replies.
"""
from __future__ import annotations

import asyncio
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
    message = json.dumps(data, ensure_ascii=True, sort_keys=True)
    print(message, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write(f"- `{message}`\n")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        safe = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        if data.get("ok") is False:
            print(f"::error title=masterplan-e2e::{safe[:3000]}", flush=True)
        elif data.get("stage") in {"document_progress", "pipeline_heartbeat"}:
            print(f"::notice title=masterplan-progress::{safe[:1000]}", flush=True)


def main() -> int:
    if not os.environ.get("COMPANY_LLM_API_KEY", "").strip():
        _emit(ok=False, error="required_actions_secret_missing")
        return 2
    args = sys.argv[1:]
    research_prechecked = "--github-research-prechecked" in args
    args = [arg for arg in args if arg != "--github-research-prechecked"]
    if len(args) != 1:
        _emit(ok=False, error="expected_docx_path_argument")
        return 2
    source = Path(args[0])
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
    last_heartbeat_at = time.monotonic()
    project_started_at = None
    project_id = None

    try:
        with TestClient(create_app()) as client:
            # Use a substantive per-call output allowance (8,192), not the
            # 64-token connectivity smoke. The cumulative project budget and
            # input context are separately widened for the full document.
            configured = client.put("/api/model/shared", headers=headers, json={
                "provider": settings.llm_provider,
                "model": settings.llm_model,
                "base_url": settings.llm_base_url,
                "max_tokens": 8192,
                "context_window": 1000000,
                "apply_to_all": True,
            })
            if configured.status_code != 200:
                _emit(ok=False, stage="model_config", status=configured.status_code)
                return 1

            # Exercise the application's real outbound GitHub research
            # adapter independently of model readiness, so a transient model
            # response cannot prevent the document pipeline from being tested.
            research_ok = None
            if research_prechecked:
                research_ok = True
                _emit(stage="researcher_github_search", ok=True,
                      verified_by="separate_workflow_step")
            elif settings.llm_provider not in {"mock", "offline", "deterministic"}:
                from ai_company.core.github_tools import GitHubDiscoveryError, search_repositories
                try:
                    found = asyncio.run(search_repositories("business plan", db=service.db))
                    research_ok = bool(found.get("results"))
                    _emit(stage="researcher_github_search", ok=research_ok,
                          result_count=len(found.get("results") or []), endpoint_reached=True)
                except GitHubDiscoveryError:
                    research_ok = False
                    _emit(ok=False, stage="researcher_github_search", error="github_request_failed")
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
            project_started_at = time.monotonic()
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
                synthesis = processing.get("synthesis") or {}
                progress = (phase, study.get("status"), study.get("cursor"),
                            study.get("total_chunks"), synthesis.get("level"),
                            synthesis.get("group"), synthesis.get("groups"))
                now = time.monotonic()
                if progress != last_phase:
                    _emit(stage="document_progress", phase=phase,
                          study_status=study.get("status"), chunks_done=study.get("cursor"),
                          chunks_total=study.get("total_chunks"), status=project.get("status"),
                          synthesis_level=synthesis.get("level"),
                          synthesis_group=synthesis.get("group"),
                          synthesis_groups=synthesis.get("groups"))
                    last_phase = progress
                    last_heartbeat_at = now
                elif now - last_heartbeat_at >= 30:
                    _emit(stage="pipeline_heartbeat", phase=phase,
                          elapsed_seconds=int(now - (project_started_at or now)),
                          study_status=study.get("status"), chunks_done=study.get("cursor"),
                          chunks_total=study.get("total_chunks"),
                          synthesis_level=synthesis.get("level"),
                          synthesis_group=synthesis.get("group"),
                          synthesis_groups=synthesis.get("groups"),
                          usage=service.db.usage_totals(project_id=project_id))
                    last_heartbeat_at = now
                if not service.is_running(project_id) and project.get("status") not in {
                        "draft", "planning", "running"}:
                    usage = service.db.usage_totals(project_id=project_id)
                    intake = (project.get("metadata") or {}).get("ceo_intake") or {}
                    artifacts = service.db.list_artifacts(project_id)
                    document_passed = (study.get("status") == "completed"
                                       and study.get("cursor") == study.get("total_chunks")
                                       and phase == "planned"
                                       and intake.get("upload_sha256") == digest
                                       and bool(processing.get("digest")))
                    passed = document_passed and research_ok is not False
                    _emit(stage="masterplan_e2e_finished", ok=passed,
                          document_pipeline_ok=document_passed, github_research_ok=research_ok,
                          document_chars=intake.get("characters"), document_pages=intake.get("pages"),
                          chunks_done=study.get("cursor"), chunks_total=study.get("total_chunks"),
                          study_batches=study.get("batches"), phase=phase,
                          project_status=project.get("status"),
                          stop_reason=project.get("stop_reason", ""),
                          artifact_count=len(artifacts), usage=usage,
                          max_output_tokens=8192, model_context_window=1000000)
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
