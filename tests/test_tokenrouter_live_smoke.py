from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace


def _load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "tokenrouter_live_smoke.py"
    spec = importlib.util.spec_from_file_location("tokenrouter_live_smoke", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_live_smoke_refuses_to_run_without_secret(monkeypatch, capsys):
    monkeypatch.delenv("COMPANY_LLM_API_KEY", raising=False)
    script = _load_script()
    assert script.main() == 2
    output = capsys.readouterr().out
    assert "secret is missing" in output
    assert "TOKEN" not in output


def test_live_smoke_uses_one_small_retry_free_completion_and_hides_key(monkeypatch, capsys):
    from ai_company.core import config, db, llm

    api_key = "synthetic-secret-do-not-print"
    monkeypatch.setenv("COMPANY_LLM_API_KEY", api_key)
    monkeypatch.setenv("COMPANY_DATA_DIR", "/tmp/never-created-tokenrouter-live-test")
    settings = SimpleNamespace(ensure_dirs=lambda: None)
    monkeypatch.setattr(config, "get_settings", lambda refresh=False: settings)
    fake_db = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(db, "get_db", lambda refresh=False: fake_db)
    captured = {}
    monkeypatch.setattr(llm, "build_llm", lambda given, cfg, db: captured.update(
        settings=given, config=cfg, db=db) or object())

    async def fake_call(model, messages, **kwargs):
        captured.update(messages=messages, kwargs=kwargs)
        return SimpleNamespace(error="", text="RAVINQA_TOKENROUTER_OK", tokens_in=12,
                               tokens_out=5, estimated=False)

    monkeypatch.setattr(llm, "call_llm", fake_call)
    script = _load_script()
    assert script.main() == 0
    output = capsys.readouterr().out
    assert '"ok": true' in output and script.MODEL in output
    assert api_key not in output and script.MARKER not in output
    assert captured["config"].provider == script.PROVIDER
    assert captured["config"].model == script.MODEL
    assert captured["config"].base_url == script.BASE_URL
    assert captured["config"].max_tokens == 64
    assert captured["kwargs"]["retries"] == 0 and captured["kwargs"]["max_tokens"] == 64
