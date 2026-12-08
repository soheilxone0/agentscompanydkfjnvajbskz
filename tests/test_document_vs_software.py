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
