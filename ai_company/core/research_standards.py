"""Decision-grade acceptance standards for market-research deliverables.

Workflow completion and model approval are not proof that a market report is
substantive. This module gives the planner, author, reviewers and exporter one
shared brief and a deterministic minimum-quality gate. The gate checks shape
and evidence provenance; it cannot independently verify a source's truth.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable
from urllib.parse import urlsplit


MARKET_RESEARCH_MIN_CHARS = 20_000
MARKET_RESEARCH_MIN_PAGE_READS = 8
MARKET_RESEARCH_MIN_SOURCES = 8
MARKET_RESEARCH_MIN_DOMAINS = 5
MARKET_RESEARCH_MIN_CITED_SOURCES = 6

# Aliases are matched against Markdown headings, not stray keywords in prose.
MARKET_RESEARCH_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("خلاصهٔ مدیریتی", ("خلاصه مدیریتی", "خلاصه اجرایی", "executive summary")),
    ("دامنه، تعریف و روش‌شناسی", (
        "تعریف بازار", "دامنه و روش", "روش شناسی", "market definition", "scope and methodology")),
    ("اندازهٔ بازار و چشم‌انداز", (
        "اندازه بازار", "حجم بازار", "ارزش بازار", "market size", "market outlook")),
    ("بخش‌بندی و رفتار مصرف‌کننده", (
        "بخش بندی بازار", "رفتار مصرف کننده", "consumer behavior", "customer segments")),
    ("عرضه، تولید و زنجیرهٔ ارزش", (
        "زنجیره ارزش", "تولید و عرضه", "value chain", "supply and production")),
    ("رقابت و برندها", (
        "تحلیل رقبا", "رقابت و برند", "competitive landscape", "competitor analysis")),
    ("قیمت، بسته‌بندی و اقتصاد واحد", (
        "قیمت و بسته", "قیمت گذاری", "اقتصاد واحد", "pricing and pack", "unit economics")),
    ("کانال‌ها و توزیع", (
        "کانال ها", "توزیع", "channels and distribution", "route to market")),
    ("مقررات و استانداردها", (
        "مقررات", "استاندارد", "regulatory landscape", "standards and compliance")),
    ("جذابیت صنعت و ریسک‌ها", (
        "پنج نیروی پورتر", "تحلیل swot", "تحلیل pestle", "industry attractiveness", "risk analysis")),
    ("گزینه‌های رشد و توصیه‌های اجرایی", (
        "پیشنهادهای اجرایی", "استراتژی ورود", "go to market", "growth recommendations")),
    ("محدودیت‌ها و شکاف داده", (
        "محدودیت ها", "شکاف داده", "data gaps", "limitations and validation")),
    ("منابع و دفتر شواهد", (
        "دفتر منابع", "دفتر شواهد", "منابع و مراجع", "source appendix", "evidence register")),
)


def is_market_research_request(text: str) -> bool:
    """Recognize market-research reports that need the full report standard."""
    folded = _normalize(text)
    return any(term in folded for term in (
        "market research", "market-research", "market analysis", "market study",
        "market report", "تحلیل بازار", "بررسی بازار", "مارکت ریسرچ",
        "مارکت‌ریسرچ", "گزارش بازار", "مطالعه بازار",
    ))


def market_research_standard() -> str:
    """Shared writer's brief for a decision-grade market study."""
    sections = "\n".join(
        f"{index}. {title}" for index, (title, _) in enumerate(MARKET_RESEARCH_SECTIONS, 1))
    return (
        "PROFESSIONAL MARKET-RESEARCH REPORT STANDARD — deliver a decision-grade report, "
        "not a short chat answer or a bibliography. Write the report in Persian, with these "
        "distinct Markdown sections and substantive analysis in each:\n"
        f"{sections}\n"
        "Triangulate market size with top-down and bottom-up evidence where possible. Distinguish "
        "mayonnaise from broader sauces/condiments, and state geography, period, units, source and "
        "calculation assumptions. If no defensible market-size or share figure is available, say so "
        "prominently, do not invent one, identify the exact missing dataset, and show a transparent "
        "scenario framework without fabricated inputs. Compare named brands, formats, prices and "
        "channels only where this run's opened evidence supports the comparison. For prices, state "
        "observed pack size, seller/channel, price and any displayed date/availability; never generalize "
        "one seller to the national market. Cover consumer segments, value chain, production/input "
        "risks, regulation, competitive dynamics and route-to-market; where evidence is absent, mark the "
        "gap rather than filling it from general model knowledge.\n"
        "For every material current or numeric claim, cite the exact page ID [P#] supplied in this run. "
        "Citations must refer only to fully opened pages, never search snippets. Separate source facts, "
        "company statements, transparent calculations, analyst interpretations and hypotheses. Include "
        "a source ledger with publisher, title, URL, date/period if shown, geography, claim supported and "
        "limitations. Prioritize official/primary and peer-reviewed evidence; clearly flag retailer snapshots, "
        "single-channel observations, paywalls, broad category proxies and stale data. End with ranked "
        "recommendations linked to evidence, risks, assumptions, owners by role and measurable low-cost "
        "validation steps. Do not pad the report: use the length for analysis, comparison, implications and "
        "a clear account of what is not known. If the requested evidence cannot be obtained, mark the report "
        "incomplete rather than pretending that structural coverage proves substantive completeness.\n"
        f"Substantive acceptance floor: at least {MARKET_RESEARCH_MIN_CHARS:,} characters; all "
        f"{len(MARKET_RESEARCH_SECTIONS)} sections above; {MARKET_RESEARCH_MIN_PAGE_READS} usable full-page "
        f"reads; {MARKET_RESEARCH_MIN_SOURCES} distinct opened HTTPS sources across at least "
        f"{MARKET_RESEARCH_MIN_DOMAINS} domains; and at least {MARKET_RESEARCH_MIN_CITED_SOURCES} distinct "
        "opened-page IDs actually cited in the report. The number of searches or model approvals is not a "
        "substitute for analysis or evidence quality."
    )


def market_research_review_brief() -> str:
    """Concise independent reviewer rubric for the substantive report."""
    return (
        "QA market-research rubric: check all required sections are substantive; verify the report does "
        "not confuse mayonnaise with the broader condiment category; check all [P#] citations exist in the "
        "opened-page evidence supplied to this project; challenge numeric/current claims and date, geography, "
        "unit, method and source; reject fabricated market size/share or national price conclusions; inspect "
        "source quality, source concentration and conflicts; distinguish facts, estimates and hypotheses; "
        "and ensure recommendations follow from evidence and disclose validation needs. Model review is not "
        "independent human or factual verification."
    )


def _normalize(text: str) -> str:
    value = unicodedata.normalize("NFKC", str(text or "")).casefold()
    value = value.translate(str.maketrans({"ك": "ک", "ي": "ی", "ى": "ی"}))
    value = re.sub(r"[\u064b-\u065f\u0670\u200c\u200d\ufeff]", "", value)
    value = re.sub(r"[^\w]+", " ", value, flags=re.UNICODE)
    return " ".join(value.split())


def _source_url(source: Any) -> str:
    if not isinstance(source, dict) or str(source.get("how") or "").casefold() != "page":
        return ""
    raw = source.get("url")
    try:
        parsed = urlsplit(str(raw or "").strip())
    except ValueError:
        return ""
    if parsed.scheme.casefold() != "https" or not parsed.hostname or parsed.username or parsed.password:
        return ""
    # Fragments do not make distinct evidence pages. Retain path and query,
    # since two product pages on one publisher can be separate observations.
    return parsed._replace(fragment="").geturl()


def _source_id(source: Any) -> str:
    if not isinstance(source, dict):
        return ""
    return str(source.get("chunk_id") or source.get("id") or "").strip()


def validate_market_research_report(content: str, *, searches: int = 0, page_reads: int,
                                    sources: Iterable[Any]) -> dict[str, Any]:
    """Return deterministic structural/provenance blockers for a market report.

    This is a conservative quality floor, not a factuality detector. It counts
    only distinct HTTPS URLs and citation IDs that identify pages actually
    opened in this run. Search result snippets and model approvals do not count.
    """
    report = str(content or "").strip()
    source_rows = list(sources or ())
    source_by_url: dict[str, Any] = {}
    for row in source_rows:
        url = _source_url(row)
        if url:
            source_by_url.setdefault(url, row)
    source_urls = set(source_by_url)
    domains = {
        (urlsplit(url).hostname or "").casefold().removeprefix("www.")
        for url in source_urls
    }
    opened_ids = {_source_id(row) for row in source_by_url.values() if _source_id(row)}

    headings = "\n".join(
        line.strip().lstrip("#").strip()
        for line in report.splitlines()
        if line.lstrip().startswith("#"))
    normalized_headings = _normalize(headings)
    missing_sections = [
        title for title, aliases in MARKET_RESEARCH_SECTIONS
        if not any(_normalize(alias) in normalized_headings for alias in (title, *aliases))
    ]
    citation_tokens = set(re.findall(r"\[((?:P|S)\d+)\]", report, flags=re.IGNORECASE))
    citation_tokens = {token.upper() for token in citation_tokens}
    cited_page_ids = citation_tokens & opened_ids
    invalid_citations = sorted(citation_tokens - opened_ids)
    blockers = []
    if len(report) < MARKET_RESEARCH_MIN_CHARS:
        blockers.append(
            f"Report is {len(report):,} characters; at least {MARKET_RESEARCH_MIN_CHARS:,} are required for this comprehensive brief")
    if missing_sections:
        blockers.append("Missing required sections: " + ", ".join(missing_sections))
    if int(page_reads or 0) < MARKET_RESEARCH_MIN_PAGE_READS:
        blockers.append(
            f"Only {int(page_reads or 0)} usable full page reads; at least {MARKET_RESEARCH_MIN_PAGE_READS} are required")
    if len(source_urls) < MARKET_RESEARCH_MIN_SOURCES:
        blockers.append(
            f"Only {len(source_urls)} distinct opened HTTPS source pages; at least {MARKET_RESEARCH_MIN_SOURCES} are required")
    if len(domains) < MARKET_RESEARCH_MIN_DOMAINS:
        blockers.append(
            f"Sources cover {len(domains)} domains; at least {MARKET_RESEARCH_MIN_DOMAINS} are required")
    if len(cited_page_ids) < MARKET_RESEARCH_MIN_CITED_SOURCES:
        blockers.append(
            f"Only {len(cited_page_ids)} distinct opened-page IDs are cited in the report; "
            f"at least {MARKET_RESEARCH_MIN_CITED_SOURCES} are required")
    if invalid_citations:
        blockers.append("Citation IDs do not match opened full-page sources: " + ", ".join(invalid_citations))
    evidence_coverage_passed = (
        int(page_reads or 0) >= MARKET_RESEARCH_MIN_PAGE_READS
        and len(source_urls) >= MARKET_RESEARCH_MIN_SOURCES
        and len(domains) >= MARKET_RESEARCH_MIN_DOMAINS)
    return {
        "passed": not blockers,
        "evidence_coverage_passed": evidence_coverage_passed,
        "blockers": blockers,
        "report_chars": len(report),
        "searches": max(0, int(searches or 0)),
        "page_reads": max(0, int(page_reads or 0)),
        "distinct_sources": len(source_urls),
        "source_domains": sorted(domains),
        "opened_page_ids": sorted(opened_ids),
        "cited_page_ids": sorted(cited_page_ids),
        "invalid_citation_ids": invalid_citations,
        "required_sections": [title for title, _ in MARKET_RESEARCH_SECTIONS],
        "missing_sections": missing_sections,
    }
