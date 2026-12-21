"""A report must not be built, and a build must not be a report.

Both directions were wrong in real runs. A market report on fruit yogurt was
answered with a driving game and blocked for six attempts, and every unit spent
the round looking up ffmpeg releases. The reverse -- treating "build a Mario
copy" as a document -- would silently skip the deliverable.
"""
from __future__ import annotations

import pytest

from ai_company.core.research_loop import NO_EVIDENCE_NOTICE, render, wants_software


@pytest.mark.parametrize("request_text", [
    "Prepare a market research report on fruit yogurt in Iran",
    "یه گزارش مارکت ریسرچ از ماست میوه‌ای در ایران بساز",
    "Write a go-to-market strategy for our dairy brand",
    "Build a report on the mobile game market in Iran",
    "Prepare a report on dairy farm software vendors",
    "برای مدرسه یک پروپوزال مدیریت و تولید محتوا تهیه کن",
])
def test_documents_are_not_built(request_text):
    assert wants_software(request_text) is False


@pytest.mark.parametrize("request_text", [
    "Build a Super Mario Bros copy: World 1-1 with a red plumber",
    "مرحله اول سوپرماریو رو بساز",
    "Build a Super Mario Bros copy and write a strategy report",
    "Build a dashboard app that shows yogurt sales",
])
def test_software_is_built(request_text):
    assert wants_software(request_text) is True


def test_a_request_with_no_deliverable_noun_is_software():
    assert wants_software("make me a snake game") is True
    assert wants_software("") is False


def test_empty_research_tells_the_writer_there_is_no_evidence():
    """The prompt must carry the absence, not an empty string.

    render() used to return "" when nothing was gathered. A model reads an
    empty research block as "research complete" and writes confident prose;
    a real run produced a market report with no sources at all.
    """
    block = render({"sources": [], "evidence": []})
    assert block.strip(), "an empty research round must not render as nothing"
    assert NO_EVIDENCE_NOTICE in block
    assert "do not write it" in block
    assert "nothing was retrieved" in block


def test_partial_research_warns_that_snippets_are_not_measurements():
    block = render({"sources": [{"id": "S1", "url": "https://example.com", "title": "t",
                                 "snippet": "a snippet"}],
                    "evidence": []})
    assert "unverified links" in block
    assert NO_EVIDENCE_NOTICE not in block


def test_a_page_row_without_a_snippet_does_not_crash():
    block = render({"sources": [{"id": "S1", "url": "https://example.com", "title": "t",
                                 "how": "page"}],
                    "evidence": [{"id": "P1", "url": "https://example.com", "title": "T",
                                  "text": "body text"}]})
    assert "[P1] T" in block
    assert "body text" in block


def test_a_prose_reply_is_not_thrown_away():
    """A model that answers in Markdown still did the work.

    A live model asked to "produce the Strategy unit's deliverable" answers in
    prose. The dispatch used to replace any non-JSON reply with "Nadia has no
    contribution this round", so the deliverable became that sentence and the
    relevance gate then failed it for not addressing the request -- two
    failures from one discarded answer.
    """
    import json
    from ai_company.core.llm import extract_body

    def keeps(text: str) -> bool:
        clean = extract_body(text or "")
        stripped = clean.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                json.loads(stripped)
            except (ValueError, TypeError):
                pass
            else:
                clean = ""
        return bool(clean)

    assert keeps("## Strategy\n\nWorld 1-1: blue sky, brick ground, pipes, goombas, HUD.")
    assert keeps("Here is the plan:\n\n1. Draw the level.\n2. Add gravity.")
    # A bare structured answer carries no deliverable prose.
    assert not keeps('{"verdict": "approve", "score": 8}')
    assert not keeps("{}")


# --------------------------------------------------------------- live setup
def test_a_key_alone_configures_a_live_provider(monkeypatch):
    """A credential with no provider must not run the company on the mock.

    The failure this pins: RAVINQA_LIVE_API_KEY was set, the offline model
    answered every turn, and nothing said so. A founder reads a healthy UI and
    concludes the key is broken.
    """
    import importlib
    import ai_company.core.config as config

    for name in ("COMPANY_LLM_PROVIDER", "COMPANY_LLM_BASE_URL", "COMPANY_LLM_MODEL",
                 "COMPANY_LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RAVINQA_LIVE_API_KEY", "sk-live-abcdef123456")
    importlib.reload(config)
    try:
        settings = config.Settings()
        assert settings.llm_provider == "openai-compatible", settings.llm_provider
        assert settings.llm_base_url == "https://api.tokenrouter.com/v1"
        assert "deepseek" in settings.llm_model
        assert "sk-live-abcdef123456" not in repr(settings), "the key must not print"
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_an_explicit_offline_choice_still_wins(monkeypatch):
    import importlib
    import ai_company.core.config as config

    monkeypatch.delenv("COMPANY_LLM_BASE_URL", raising=False)
    monkeypatch.setenv("COMPANY_LLM_PROVIDER", "mock")
    monkeypatch.setenv("RAVINQA_LIVE_API_KEY", "sk-live-abcdef123456")
    importlib.reload(config)
    try:
        assert config.Settings().llm_provider == "mock"
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_nothing_configured_stays_offline(monkeypatch):
    import importlib
    import ai_company.core.config as config

    for name in config.LLM_KEY_VARS + config.LLM_BASE_URL_VARS + ("COMPANY_LLM_PROVIDER",):
        monkeypatch.delenv(name, raising=False)
    importlib.reload(config)
    try:
        settings = config.Settings()
        assert settings.llm_provider == "mock"
        assert settings.llm_base_url == ""
    finally:
        monkeypatch.undo()
        importlib.reload(config)
