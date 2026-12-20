from __future__ import annotations

from ai_company.core.research_standards import (
    MARKET_RESEARCH_SECTIONS,
    is_market_research_request,
    market_research_standard,
    validate_market_research_report,
)


def _professional_report() -> str:
    citations = " ".join(f"[P{i}]" for i in range(1, 9))
    sections = []
    for index, (title, _aliases) in enumerate(MARKET_RESEARCH_SECTIONS, 1):
        analysis = (
            f"تحلیل بخش {index}: دامنه و دوره روشن است. دادهٔ منبع از برآورد محاسباتی جدا شده، "
            "و هرجا شواهد کافی نیست محدودیت، اثر تصمیم و دادهٔ لازم برای راستی‌آزمایی توضیح داده شده است. "
            f"مشاهدات، مفروضات، ریسک‌ها و پیامد تجاری با ارجاع به صفحه‌های بازشده گزارش می‌شوند: {citations}. "
        )
        sections.append(f"## {title}\n\n" + analysis * 6)
    return "# گزارش مارکت ریسرچ\n\n" + "\n\n".join(sections)


def _opened_sources():
    return [
        {"chunk_id": f"P{i}", "title": f"Source {i}",
         "url": f"https://publisher{i}.example/evidence/{i}", "how": "page"}
        for i in range(1, 9)
    ]


def test_market_research_standard_requires_decision_grade_sections_and_opened_evidence():
    report = _professional_report()
    assert len(report) >= 20_000
    assert is_market_research_request("گزارش مارکت ریسرچ سس مایونز ایران")
    assert "market size" in market_research_standard().lower()
    result = validate_market_research_report(
        report, searches=0, page_reads=8, sources=_opened_sources())
    assert result["passed"] is True
    assert result["missing_sections"] == []
    assert result["cited_page_ids"] == [f"P{i}" for i in range(1, 9)]
    assert result["distinct_sources"] == 8
    assert len(result["source_domains"]) == 8


def test_short_report_snippets_and_unopened_citations_cannot_pass():
    report = _professional_report()[:12_000].replace("[P8]", "[S1]")
    sources = _opened_sources()[:7] + [
        {"chunk_id": "S1", "title": "Search result only",
         "url": "https://search.example/result", "how": "search"},
    ]
    result = validate_market_research_report(
        report, searches=99, page_reads=7, sources=sources)
    assert result["passed"] is False
    assert any("characters" in blocker for blocker in result["blockers"])
    assert any("full page reads" in blocker for blocker in result["blockers"])
    assert any("opened HTTPS source pages" in blocker for blocker in result["blockers"])
    assert any("Citation IDs do not match opened" in blocker for blocker in result["blockers"])
    assert result["distinct_sources"] == 7  # search-result snippet is not an opened source
    assert "S1" in result["invalid_citation_ids"]


def test_report_with_a_missing_professional_section_fails_even_when_long_and_sourced():
    report = _professional_report().replace("## منابع و دفتر شواهد", "## منابع")
    result = validate_market_research_report(
        report, page_reads=8, sources=_opened_sources())
    assert result["passed"] is False
    assert "منابع و دفتر شواهد" in result["missing_sections"]
