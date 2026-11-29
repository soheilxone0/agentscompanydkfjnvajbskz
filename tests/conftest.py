"""Test fixtures: every test gets an isolated company (temp sqlite + own dirs)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@pytest.fixture()
def company(tmp_path, monkeypatch):
    """Fresh company in a temp directory (no shared state between tests)."""
    monkeypatch.setenv("COMPANY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("COMPANY_AGENTS_DIR", str(tmp_path / "agents"))
    monkeypatch.setenv("COMPANY_FOUNDER_TOKEN", "test-founder")
    monkeypatch.setenv("COMPANY_REQUIRE_FOUNDER_TOKEN", "false")
    monkeypatch.setenv("COMPANY_LLM_PROVIDER", "mock")
    monkeypatch.setenv("COMPANY_MAX_ROUNDS", "4")
    # The same cap now includes two cold readiness calls per participant.
    monkeypatch.setenv("COMPANY_MAX_TURNS", "80")
    monkeypatch.setenv("COMPANY_MAX_SECONDS", "120")
    monkeypatch.setenv("COMPANY_EVOLUTION", "true")
    monkeypatch.setenv("OPENAGENTS_ENABLED", "false")

    for name in [
        "ai_company.core.config",
        "ai_company.core.db",
        "ai_company.core.bus",
        "ai_company.core.knowledge",
        "ai_company.org.directory",
        "ai_company.org.evolution",
        "ai_company.core.collaboration",
        "ai_company.runtime.company_service",
        "ai_company.runtime.departmental",
        "ai_company.api.app",
    ]:
        if name in sys.modules:
            importlib.reload(sys.modules[name])

    from ai_company.core import config as config_mod

    settings = config_mod.get_settings(refresh=True)
    settings.ensure_dirs()

    from ai_company.org import directory as directory_mod

    directory_mod.reset_directory()
    from ai_company.core import db as db_mod

    db_mod._db = None
    from ai_company.core import bus as bus_mod

    bus_mod.reset_bus()
    from ai_company.core import knowledge as knowledge_mod

    knowledge_mod.reset_knowledge()
    from ai_company.core import collaboration as collab_mod

    collab_mod.reset_engine()
    from ai_company.runtime import company_service as service_mod

    service_mod.reset_service()

    directory = directory_mod.get_directory()
    knowledge = knowledge_mod.get_knowledge()
    knowledge.seed_from_repo()
    service = service_mod.get_service()
    yield {"settings": settings, "directory": directory, "knowledge": knowledge,
           "service": service, "engine": service.engine}
    service.db.close()


@pytest.fixture()
def client(company):
    """HTTP client bound to the isolated company (no network, no uvicorn)."""
    from fastapi.testclient import TestClient

    from ai_company.api.app import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
