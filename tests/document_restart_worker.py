"""Private subprocess worker for the abrupt document-run recovery regression.

Only a disposable mock data directory may be used. The first process exits
without cleanup while its second model call is waiting; the second process
starts the application again and explicitly continues the saved project.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import sys
import time

from fastapi.testclient import TestClient

from ai_company.api.app import create_app
from ai_company.core import document_study
from ai_company.core.knowledge import get_knowledge
from ai_company.runtime.company_service import get_service

marker = Path(sys.argv[2])
mode = sys.argv[1]
service = get_service()
original = document_study.call_llm
attempts = []


async def capture(llm, messages, **kwargs):
    ids = re.findall(r"\[chunk=([^ ]+)", messages[-1]["content"])
    attempts.append(ids)
    if mode == "crash" and len(attempts) == 2:
        await asyncio.sleep(3600)
    return await original(llm, messages, **kwargs)


document_study.call_llm = capture
if mode == "crash":
    get_knowledge().seed_from_repo()
    with TestClient(create_app()) as client:
        text = "\n\n".join(f"Section {i} — requirement {i}. " + "A verifiable constraint. " * 24 for i in range(90))
        response = client.post("/api/ceo/document", data={"auto_retry": "true"},
            files={"file": ("crash-test.txt", text.encode("utf-8"), "text/plain")})
        assert response.status_code == 200, response.text
        pid, doc = response.json()["project"]["project_id"], response.json()["document"]["doc_id"]
        for _ in range(600):
            report = client.get(f"/api/projects/{pid}/report").json()
            study = report["founder_document_study"]
            if study.get("cursor", 0) > 0 and len(attempts) >= 2:
                marker.write_text(json.dumps({"project_id": pid, "doc_id": doc,
                    "study_id": study["study_id"], "cursor": study["cursor"], "first": attempts[0]}), encoding="utf-8")
                # Simulate abrupt process loss rather than normal cancellation.
                os._exit(0)
            time.sleep(0.05)
        raise AssertionError("No in-flight second batch after the first committed batch")

elif mode == "restart":
    saved = json.loads(marker.read_text(encoding="utf-8"))
    pid, sid = saved["project_id"], saved["study_id"]
    with TestClient(create_app()) as client:
        report = client.get(f"/api/projects/{pid}/report").json()
        assert report["founder_document_study"]["status"] == "interrupted", report
        assert report["founder_document_study"]["cursor"] == saved["cursor"]
        assert not report["project"]["metadata"]["ceo_document_processing"].get("auto_retry_once")
        assert report["document_resume"]["available"], report["document_resume"]
        snapshot = client.get("/api/activity").json()
        assert not snapshot["active"]
        assert any(p["project_id"] == pid and not p["running"] for p in snapshot["projects"])
        first = client.get(f"/api/document-studies/{sid}").json()["study"]["results"][0]
        assert first["chunk_ids"] == saved["first"]
        time.sleep(0.2)
        assert not attempts, "A restarted server must not replay the uncertain batch automatically"
        resumed = client.post(f"/api/projects/{pid}/resume-document", json={"auto_retry": True})
        assert resumed.status_code == 200, resumed.text
        for _ in range(800):
            report = client.get(f"/api/projects/{pid}/report").json()
            if not service.is_running(pid) and report["project"]["status"] not in {"draft", "planning", "running"}:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("Resumed project did not stop")
        assert report["founder_document_study"]["status"] == "completed", report["project"]["stop_reason"]
        assert report["project"]["metadata"]["ceo_document_processing"]["phase"] == "planned"
        indexed = [r["chunk_id"] for r in service.db.query(
            "SELECT chunk_id FROM knowledge_chunks WHERE doc_id=? ORDER BY rowid", (saved["doc_id"],))]
        assert saved["first"] + [item for batch in attempts for item in batch] == indexed
        assert client.get(f"/api/document-studies/{sid}").json()["study"]["results"][0] == first
else:
    raise AssertionError("Unknown mode")
