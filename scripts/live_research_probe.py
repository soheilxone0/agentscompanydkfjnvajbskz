"""Run and export a real departmental market-research project.

This is the research counterpart to ``live_project_probe.py``. It is intended
for the GitHub Actions live-model workflow, where the founder's API credential
is injected as an Actions secret. It refuses to silently fall back to the mock
provider, records the cumulative project-token ceiling, and only labels the
report final when the company run completed with mandatory web research and
page-read citations saved on the actual departmental artifacts.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.live_project_probe import (  # noqa: E402
    _project_timeout_from_env,
    _run_with_heartbeats,
    publish_stage_outputs,
    summary,
)

GOAL = """یک گزارش جامع، مستقل و مستندِ مارکت ریسرچ دربارهٔ بازار سس مایونز در ایران تهیه کن. این «بررسی بازار» و «تحلیل بازار» باید به فارسی نوشته شود و وضعیت را تا تاریخ اجرای پروژه گزارش کند.

پوشش موردنیاز:
1. تعریف بازار و تفکیک مایونز از سس‌های سالاد/چاشنی‌های مشابه؛ هرجا منابع تعریف یکسان ندارند اختلاف را توضیح بده.
2. اندازه و ارزش بازار، حجم/رشد، مصرف سرانه یا نفوذ خانوار فقط اگر دادهٔ قابل‌ردیابی پیدا شد. سال، واحد، روش برآورد و محدودیت را کنار هر عدد بیاور؛ سهم بازار یا عدد ملی را حدس نزن.
3. عرضه و تولید، زنجیرهٔ تأمین و مواد اولیه، برندها و رقابت، محصولات/اندازه بسته، قیمت‌های مشاهده‌شده و کانال‌های خرده‌فروشی، آنلاین و خدمات غذایی. قیمت را با تاریخ، واحد و محل/کانال مشاهده بنویس؛ قیمت یک فروشگاه را نمایندهٔ کل کشور جا نزن.
4. رفتار مصرف‌کننده و روندها (از جمله حساسیت به قیمت، سلامت/ترکیبات، بسته‌بندی و کاربردها) فقط در حد شواهد قابل‌ارجاع.
5. مقررات و استانداردهای مرتبط در ایران، ریسک‌های بازار و فرصت‌های رشد؛ فقط با منبع واقعی و مرتبط.
6. جمع‌بندی اجرایی، ماتریس فرصت/تهدید، پیشنهادهای اولویت‌بندی‌شده برای ورود/رشد، و برنامهٔ اعتبارسنجی داده‌هایی که در منابع عمومی پیدا نشدند.

قواعد شواهد: از منابعی که همین اجرای شرکت واقعاً باز و خوانده است استفاده کن؛ ادعاهای عددی و ادعاهای جاری را با شناسهٔ منبع همان‌طور که در متن شواهد آمده (مثل [P1]) ارجاع بده. اولویت با منابع اولیه و معتبر ایرانی (نهادهای رسمی، استاندارد/مقررات، گزارش شرکت‌ها، آمار منتشرشده) و سپس منابع تجاری معتبر است. تاریخ انتشار/دسترسی را ذکر کن هرگاه در صفحه موجود باشد. بین دادهٔ منبع، برآورد تحلیلی و فرضیه تمایز روشن بگذار. اگر دادهٔ عمومی معتبر برای اندازهٔ بازار، سهم برند یا روند پیدا نشد، این را صریحاً بگو، از ساختن عدد خودداری کن و دقیقاً بگو برای محاسبه چه داده‌ای لازم است. هیچ منبع یا citation نساز و search snippet را معادل صفحهٔ خوانده‌شده معرفی نکن."""

def _reference_date() -> str:
    configured = os.getenv("PROJECT_AS_OF_DATE", "").strip()
    try:
        parsed = datetime.strptime(configured, "%Y-%m-%d").date()
        if parsed.isoformat() == configured:
            return configured
    except ValueError:
        pass
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


REFERENCE_DATE = _reference_date()
GOAL = os.getenv("PROJECT_GOAL", "").strip() or GOAL
GOAL += (
    f"\n\nتاریخ مرجع گزارش: {REFERENCE_DATE} UTC. "
    "منبعی که تاریخ انتشارش بعد از تاریخ مرجع است را برای ادعای به‌روز به‌کار نبر؛ "
    "برای صفحهٔ قیمت‌فروشی که تاریخ اعتبار قیمت ندارد، صریحاً بنویس تاریخ/اعتبار درج نشده "
    "و آن را فقط نمونهٔ مشاهده‌شده بدان، نه قیمت قطعی بازار."
)
PROJECT_NAME = "گزارش مارکت ریسرچ سس مایونز در ایران"
# This is a founder-selected, compact team—not synthetic output. It keeps the
# actual researcher, an independent strategy peer, QA reviewer and CEO chair,
# while avoiding standalone strategy/content departments and repeated readiness calls.
RESEARCH_TEAM = ["business_strategist", "researcher", "qa_reviewer"]
RESEARCH_PLAN = {
    "team": list(RESEARCH_TEAM),
    "tasks": [
        {"role": "business_strategist", "title": "بازبینی تحلیلی مستقل",
         "description": "تفکیک شواهد از فرضیه‌ها و بازبینی منطق پیشنهادهای اجرایی."},
        {"role": "researcher", "title": "تحقیق بازار مایونز ایران",
         "description": "صفحات منبع را بخوان، گزارش مستند فارسی را با citationهای واقعی تهیه کن."},
        {"role": "qa_reviewer", "title": "بازبینی شواهد و ادعاها",
         "description": "صحت ارجاع‌ها، تفکیک داده از برآورد و محدودیت‌ها را بررسی کن."},
    ],
    "success_criteria": [
        "گزارش فارسی مستند، با حداقل دو صفحه‌خوانی واقعی و بدون عدد یا citation ساختگی",
    ],
    "_selection_source": "founder",
}
# Direct, public HTTPS pages seed the mandatory research pass when search-engine
# HTML is blocked by the hosted runner. The company still opens and stores each
# cited page itself; these are candidates, not claims or pre-written evidence.
RESEARCH_SEED_URLS = [
    "https://www.emro.who.int/emhj-volume-27-2021/volume-27-issue-5/comparative-study-of-salt-total-fat-and-sugar-contents-of-mayonnaise-and-salad-dressings-from-the-iranian-market-in-2017-and-2019.html",
    "https://mahramco.com/product/mayonnaise/?lang=en",
    "https://mahramco.com/product/b-mayonnaise/?lang=en",
    "https://mahramco.com/about-us/?lang=en",
    "https://foodresearch.tabrizu.ac.ir/article_16359.html?lang=en",
    "https://www.indexbox.io/blog/mixed-condiment-sause-and-seasoning-middle-east-market-overview-2024-10/",
    "https://measomarket.com/product/%D8%B3%D8%B3-%D9%85%D8%A7%DB%8C%D9%88%D9%86%D8%B2-%DA%A9%D9%85-%DA%86%D8%B1%D8%A8-%D8%A8%D9%87%D8%B1%D9%88%D8%B2-1410-%DA%AF%D8%B1%D9%85%DB%8C",
    "https://shop.okcs.com/category/%D8%B3%D8%B3-%D9%85%D8%A7%DB%8C%D9%88%D9%86%D8%B2",
    "https://shahrvand.ir/fa/product/86384-%D8%B3%D8%B3-%D9%85%D8%A7%DB%8C%D9%88%D9%86%D8%B2-240-%DA%AF%D8%B1%D9%85%DB%8C-%D8%A8%D9%87%D8%B1%D9%88%D8%B2.html",
]
MAX_PROJECT_TOKENS = 500_000
OUTPUT_DIR = Path(os.getenv("RESEARCH_OUTPUT_DIR", "/tmp/live-research-output"))
STAGE_OUTPUT_DIR = Path(os.getenv("RESEARCH_STAGE_OUTPUT_DIR", "/tmp/live-project-stage-outputs"))
TIMEOUT_SECONDS = _project_timeout_from_env(os.getenv("PROJECT_TIMEOUT_SECONDS"))
HEARTBEAT_SECONDS = 30


def _status(value) -> str:
    return str(getattr(value, "value", value or "unknown"))


def _https_url(value: object) -> str:
    url = str(value or "").strip()
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ""
    if parsed.scheme.lower() != "https" or not parsed.netloc or parsed.username or parsed.password:
        return ""
    return url


def _artifact_for_stage(db, stage: dict) -> dict:
    artifact_id = str(stage.get("approved_artifact_id") or stage.get("artifact_id") or "")
    if not artifact_id:
        return {}
    try:
        return db.get_artifact(artifact_id) or {}
    except Exception:
        return {}


def _source_records(db, state: dict) -> tuple[list[dict], list[dict]]:
    """Collect opened-page citations with their department/artifact provenance."""
    by_stage = []
    unique = {}
    for stage in (state or {}).get("stages") or []:
        if not isinstance(stage, dict):
            continue
        artifact = _artifact_for_stage(db, stage)
        citations = []
        for citation in artifact.get("citations") or []:
            if not isinstance(citation, dict) or citation.get("how") != "page":
                continue
            url = _https_url(citation.get("url"))
            if not url:
                continue
            row = {
                "chunk_id": str(citation.get("chunk_id") or ""),
                "title": str(citation.get("title") or "").strip(),
                "url": url,
                "how": "page",
                "department": str(stage.get("name") or stage.get("key") or ""),
                "stage_key": str(stage.get("key") or ""),
                "artifact_id": str(artifact.get("artifact_id") or ""),
            }
            citations.append(row)
            unique.setdefault(url, row)
        if citations:
            by_stage.append({
                "department": str(stage.get("name") or stage.get("key") or ""),
                "stage_key": str(stage.get("key") or ""),
                "artifact_id": str(artifact.get("artifact_id") or ""),
                "sources": citations,
            })
    return list(unique.values()), by_stage


def _source_appendix(by_stage: list[dict]) -> str:
    if not by_stage:
        return "## منابعِ صفحه‌خوانی‌شده در همین اجرای شرکت\n\nدر artifactهای این اجرا هیچ citation از صفحهٔ واقعاً بازشده با پیوند HTTPS ثبت نشده است."
    lines = ["## منابعِ صفحه‌خوانی‌شده در همین اجرای شرکت", "",
             "شناسه‌های زیر همان شناسه‌هایی هستند که در شواهد هر واحد به مدل داده شدند. فهرست به تفکیک واحد است تا شناسه‌های تکراری مثل [P1] با هم اشتباه نشوند.", ""]
    for group in by_stage:
        lines.append(f"### {group['department']} · artifact `{group['artifact_id']}`")
        lines.append("")
        seen = set()
        for source in group["sources"]:
            key = (source["chunk_id"], source["url"])
            if key in seen:
                continue
            seen.add(key)
            label = f"[{source['chunk_id']}] " if source["chunk_id"] else ""
            title = source["title"] or source["url"]
            lines.append(f"- {label}{title} — <{source['url']}>")
        lines.append("")
    return "\n".join(lines).rstrip()


def _stage_review_diagnostics(state: dict) -> list[dict]:
    """Keep the latest artifact's actual review blockers in the human report."""
    diagnostics = []
    for stage in (state or {}).get("stages") or []:
        if not isinstance(stage, dict):
            continue
        artifact_id = str(stage.get("artifact_id") or stage.get("approved_artifact_id") or "")
        latest = []
        for review in stage.get("reviews") or []:
            if not isinstance(review, dict):
                continue
            review_artifact = str(review.get("artifact_id") or "")
            if artifact_id and review_artifact and review_artifact != artifact_id:
                continue
            latest.append({
                "reviewer": str(review.get("reviewer") or "unknown"),
                "lane": str(review.get("lane") or "review"),
                "verdict": str(review.get("verdict") or "unknown"),
                "model_verdict": str(review.get("model_verdict") or ""),
                "required_changes": [str(x)[:400] for x in (review.get("required_changes") or [])[:6]],
                "gate_reasons": [str(x)[:400] for x in (review.get("gate_reasons") or [])[:6]],
                "findings": [str(x)[:300] for x in (review.get("findings") or [])[:4]],
            })
        blockers = []
        for review in latest:
            if review["verdict"] == "approve":
                continue
            details = list(dict.fromkeys(
                review["required_changes"] + review["gate_reasons"] + review["findings"]))
            blockers.append({"reviewer": review["reviewer"], "lane": review["lane"],
                             "verdict": review["verdict"], "details": details[:12] or
                             ["Review failed without a specific recorded reason"]})
        status = str(stage.get("status") or "unknown")
        note = str(stage.get("status_note") or (stage.get("escalation") or {}).get("reason") or "")
        if status != "approved" and not blockers and not note:
            note = "No review result was recorded for the latest saved artifact."
        diagnostics.append({
            "stage": str(stage.get("name") or stage.get("key") or "Department"),
            "stage_key": str(stage.get("key") or ""),
            "status": status,
            "artifact_id": artifact_id,
            "attempts": stage.get("attempts", 0),
            "board_review_assignment": str(stage.get("board_review_assignment") or ""),
            "reviews": latest[-16:],
            "blockers": blockers[:12],
            "note": note[:1000],
        })
    return diagnostics


def _render_stage_review_diagnostics(diagnostics: list[dict]) -> str:
    unresolved = [row for row in diagnostics
                  if row.get("status") != "approved" or row.get("blockers") or row.get("note")]
    if not unresolved:
        return ""
    lines = ["## Latest review blockers and execution notes", ""]
    for row in unresolved:
        lines.append(f"### {row.get('stage') or 'Department'} — `{row.get('status')}` · "
                     f"attempts: {row.get('attempts', 0)} · artifact: `{row.get('artifact_id') or 'none'}`")
        for blocker in row.get("blockers") or []:
            detail = "; ".join(blocker.get("details") or []) or "No specific change was recorded."
            lines.append(f"- {blocker.get('reviewer')} ({blocker.get('lane')}): {detail}")
        if row.get("note"):
            lines.append(f"- Execution note: {row['note']}")
        if not row.get("blockers") and not row.get("note"):
            lines.append("- No review blocker was recorded for the latest artifact.")
        lines.append("")
    return "\n".join(lines).rstrip()


def _render_readiness_failures(failures: dict) -> str:
    if not failures:
        return ""
    lines = ["## Readiness blockers", ""]
    for agent_id, raw in failures.items():
        row = raw if isinstance(raw, dict) else {}
        details = [str(row.get("reason") or "Readiness assessment did not pass")[:400]]
        if row.get("stage"):
            details.append(f"stage={row['stage']}")
        if row.get("failure_kind"):
            details.append(f"kind={row['failure_kind']}")
        if row.get("automatic_retries_total") is not None:
            details.append(f"retries={row['automatic_retries_total']}")
        if row.get("retry_wait_seconds"):
            details.append(f"last_wait={row['retry_wait_seconds']}s")
        lines.append(f"- `{agent_id}` ({row.get('status') or 'unknown'}): " + "; ".join(details))
    return "\n".join(lines)


def _write_output(*, db, project, state: dict, final_artifact: dict | None,
                  status: str, stop_reason: str, provider: str, model: str,
                  budget_limit: int, output_dir: Path = OUTPUT_DIR) -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    research_rows = [row for row in (state or {}).get("research") or []
                     if isinstance(row, dict) and row.get("required") is True]
    complete_rows = [row for row in research_rows
                     if row.get("status") == "complete" and int(row.get("read") or 0) >= 2]
    search_errors = list(dict.fromkeys(
        str(error) for row in research_rows for error in (row.get("errors") or [])
        if str(error).startswith("search:")
    ))
    unique_sources, sources_by_stage = _source_records(db, state)
    usage = getattr(project, "usage", {}) or {}
    if not isinstance(usage, dict):
        try:
            usage = usage.model_dump()
        except Exception:
            usage = {}
    try:
        token_count = int(usage.get("tokens") or 0)
    except (TypeError, ValueError):
        token_count = 0
    final_content = str((final_artifact or {}).get("content") or "").strip()
    stage_diagnostics = _stage_review_diagnostics(state)
    project_metadata = getattr(project, "metadata", {}) or {}
    readiness_failures = (project_metadata.get("readiness_failures", {})
                          if isinstance(project_metadata, dict) else {})
    if not isinstance(readiness_failures, dict):
        readiness_failures = {}
    accepted = (
        status == "completed"
        and (state or {}).get("status") == "approved"
        and bool(final_content)
        and bool(complete_rows)
        and len(unique_sources) >= 2
    )
    run_date = REFERENCE_DATE
    search_note = (
        "موتورهای جست‌وجوی عمومی خروجی قابل‌استفاده ندادند؛ شرکت از صفحات HTTPS مستقیم که خودش باز کرد استفاده کرد."
        if search_errors else "جست‌وجوی زنده و صفحه‌خوانی در اجرای شرکت ثبت شد."
    )
    project_id = str(getattr(project, "project_id", "") or "")
    name = "market-research-report.md" if accepted else "incomplete-run.md"
    metadata = {
        "project_id": project_id,
        "project_name": PROJECT_NAME,
        "goal": GOAL,
        "status": status,
        "departmental_status": str((state or {}).get("status") or "unknown"),
        "final_artifact_id": str((final_artifact or {}).get("artifact_id") or ""),
        "final_report_chars": len(final_content),
        "research_required_passes": len(research_rows),
        "research_complete_passes": len(complete_rows),
        "research_page_reads": sum(max(0, int(row.get("read") or 0)) for row in research_rows),
        "search_errors": search_errors,
        "research_source_mode": "direct_seed_pages_with_live_search_attempt" if search_errors else "live_search_and_pages",
        "unique_opened_https_sources": len(unique_sources),
        "opened_source_urls": [row["url"] for row in unique_sources],
        "stage_review_diagnostics": stage_diagnostics,
        "readiness_failures": readiness_failures,
        "accepted_as_final": accepted,
        "acceptance_rule": "completed + approved departmental workflow + main deliverable + at least one mandatory research pass with >=2 page reads + >=2 distinct opened HTTPS sources",
        "model_provider": provider,
        "model": model,
        "project_budget_tokens": budget_limit,
        "tokens_used": token_count,
        "usage": usage,
        "stop_reason": stop_reason,
        "report_reference_date_utc": run_date,
    }
    (output_dir / "run.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "sources.json").write_text(
        json.dumps({"project_id": project_id, "sources_by_department": sources_by_stage},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    if accepted:
        header = (
            f"# {PROJECT_NAME}\n\n"
            f"**تاریخ مرجع گزارش (UTC):** {run_date}  \n"
            f"**وضعیت پروژه:** تکمیل‌شده و تأییدشده در گردش‌کار دپارتمانی شرکت  \n"
            f"**شناسهٔ پروژه:** `{project_id}`  \n"
            f"**مدل اجرا:** `{provider} · {model}`  \n"
            f"**مصرف ثبت‌شده:** {token_count:,} از سقف تجمعی {budget_limit:,} توکن پروژه  \n"
            f"**صفحات وب خوانده‌شده در پاس‌های پژوهش اجباری:** "
            f"{metadata['research_page_reads']}  \n"
            f"**منابع HTTPS متمایزِ بازشده و ثبت‌شده در citationها:** {len(unique_sources)}  \n"
            f"**وضعیت جست‌وجوی زنده:** {search_note}\n\n"
            "> این گزارش از خروجی واقعی اجرای شرکت و منابعی ساخته شده که همان اجرا باز کرده است. تأییدهای دپارتمانی، بازبینی مستقلِ صحت همهٔ واقعیت‌ها نیستند؛ برای تصمیم‌های مالی/تنظیمی، منابع پیوندشده را بررسی کنید.\n\n---\n\n"
        )
        body = header + final_content + "\n\n---\n\n" + _source_appendix(sources_by_stage) + "\n"
    else:
        diagnostic_text = _render_stage_review_diagnostics(stage_diagnostics)
        readiness_text = _render_readiness_failures(readiness_failures)
        header = (
            f"# اجرای پژوهش کامل نشد — {PROJECT_NAME}\n\n"
            f"**تاریخ مرجع:** {run_date} UTC  \n**شناسهٔ پروژه:** `{project_id}`  \n"
            f"**وضعیت:** `{status}` · گردش‌کار: `{(state or {}).get('status') or 'unknown'}`  \n"
            f"**مصرف ثبت‌شده:** {token_count:,} از سقف {budget_limit:,} توکن  \n"
            f"**پاس‌های پژوهش اجباریِ کامل:** {len(complete_rows)}/{len(research_rows)}  \n"
            f"**صفحات خوانده‌شده:** {metadata['research_page_reads']} · منابع HTTPS ثبت‌شده: {len(unique_sources)}  \n"
            f"**وضعیت جست‌وجوی زنده:** {search_note}\n\n"
            f"**مانع ثبت‌شده:** {stop_reason or 'شرایط پذیرش گزارش نهایی برآورده نشد.'}\n\n"
            "این فایل گزارش نهایی نیست. خروجی‌های مرحله‌ایِ موجود، در artifact جداگانهٔ دپارتمان‌ها حفظ شده‌اند.\n"
        )
        diagnostic_sections = "\n\n".join(
            section for section in (readiness_text, diagnostic_text) if section)
        if final_content:
            body = (header + (diagnostic_sections + "\n\n---\n\n" if diagnostic_sections else "")
                    + "## محتوای موجود (هنوز نهایی/پذیرفته‌شده نیست)\n\n" + final_content)
        else:
            body = header + ("\n" + diagnostic_sections + "\n" if diagnostic_sections else "")
    (output_dir / name).write_text(body, encoding="utf-8")
    (output_dir / "README.md").write_text(
        "# خروجی اجرای مارکت ریسرچ\n\n"
        f"- `{name}`: " + ("گزارش نهاییِ پذیرفته‌شده و دارای منابعِ ثبت‌شده.\n" if accepted
                            else "تشخیص/گزارش ناقص؛ گزارش نهایی تولید نشده است.\n")
        + "- `run.json`: وضعیت پروژه، سقف و مصرف واقعی توکن، معیار پذیرش و موانع بازبینی آخرین artifact.\n"
        + "- `sources.json`: منابع بازشده، شناسه‌های citation و artifactهای دپارتمانی مبدأ.\n",
        encoding="utf-8")
    return {"accepted": accepted, "report": str(output_dir / name),
            "project_id": project_id, "tokens_used": token_count,
            "sources": len(unique_sources), "research_complete": len(complete_rows)}


async def main() -> int:
    shutil.rmtree(OUTPUT_DIR, ignore_errors=True)
    shutil.rmtree(STAGE_OUTPUT_DIR, ignore_errors=True)
    from ai_company.core.config import get_settings
    from ai_company.core.db import get_db
    from ai_company.runtime.company_service import CompanyService

    settings = get_settings(refresh=True)
    if not settings.llm_api_key or settings.llm_provider == "mock" or settings.llm_model == "company-mock-1":
        summary("## Market-research project preflight\n\n**Project not started:** no live model credential/configuration is available; refusing mock-provider output.\n")
        return 2
    if int(settings.max_tokens_budget) != MAX_PROJECT_TOKENS:
        summary(f"## Market-research project preflight\n\n**Project not started:** configured cumulative token ceiling is {settings.max_tokens_budget}, expected {MAX_PROJECT_TOKENS:,}.\n")
        return 2

    db = get_db(refresh=True)
    service = CompanyService(settings=settings, db=db)
    requested_budget = {
        "max_rounds": -1,
        "max_turns": -1,
        "max_seconds": -1,
        "max_tokens": MAX_PROJECT_TOKENS,
    }
    project = service.create_project(
        goal=GOAL,
        name=PROJECT_NAME,
        team=list(RESEARCH_TEAM),
        workflow_mode="departmental",
        budget=requested_budget,
        metadata={"ceo_intake": {"source": "founder_request",
                                 "autonomous_roles_authorized": False},
                  "compact_research_workflow": True,
                  "research_seed_pages": list(RESEARCH_SEED_URLS)},
    )
    actual_budget = dict(getattr(project, "budget", {}) or {})
    if int(actual_budget.get("max_tokens", -1)) != MAX_PROJECT_TOKENS:
        summary(f"## Market-research project preflight\n\n**Project not started:** the created project did not receive the exact {MAX_PROJECT_TOKENS:,}-token cumulative budget.\n")
        db.close()
        return 2

    summary(
        f"## Live Iranian mayonnaise market-research project\n\n"
        f"**Goal:** {GOAL}\n\n**Project:** `{project.project_id}`\n"
    )
    summary(f"**Live model:** `{settings.llm_provider} / {settings.llm_model}` via `{settings.llm_base_url}`\n")
    summary("**Execution path:** founder-selected researcher, strategy peer and independent QA reviewer; CEO readiness/review remains enabled. Standalone strategy/content departments and redundant CEO team-planning calls are omitted.\n")
    summary(f"**Cumulative project budget:** {MAX_PROJECT_TOKENS:,} tokens (shared by all agents and project stages).\n")
    summary(f"**Per-completion output ceiling:** {settings.llm_max_tokens} tokens.\n")

    started = time.time()
    stage_announcements: set[str] = set()
    run_error = ""
    try:
        task = _run_with_heartbeats(
            service, project.project_id,
            interval=HEARTBEAT_SECONDS,
            stage_announcements=stage_announcements,
            stage_output_dir=STAGE_OUTPUT_DIR,
            plan=RESEARCH_PLAN,
        )
        if TIMEOUT_SECONDS is None:
            await task
        else:
            await asyncio.wait_for(task, timeout=TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        run_error = f"Outer probe timeout after {TIMEOUT_SECONDS}s"
    except Exception as exc:
        run_error = f"{type(exc).__name__}: {exc}"
    elapsed = int(time.time() - started)
    finished = service.get_project(project.project_id)
    status = _status(getattr(finished, "status", "unknown")) if finished else "unknown"
    stop_reason = str(getattr(finished, "stop_reason", "") or "") if finished else "project record unavailable"
    if run_error:
        summary(f"\n**The run raised:** `{run_error}`\n")
    summary(f"\n**Status:** `{status}` after {elapsed}s\n")
    if stop_reason:
        summary(f"**Stopped because:** {stop_reason}\n")

    metadata = getattr(finished, "metadata", {}) or {} if finished else {}
    state = metadata.get("departmental", {}) if isinstance(metadata, dict) else {}
    stages = publish_stage_outputs(
        db, project.project_id, state, output_dir=STAGE_OUTPUT_DIR,
        announced=stage_announcements, include_missing=True,
    )
    final_artifact = db.find_artifact(project.project_id, "main_deliverable")
    result = _write_output(
        db=db, project=finished or project, state=state, final_artifact=final_artifact,
        status=status, stop_reason=stop_reason or run_error,
        provider=settings.llm_provider, model=settings.llm_model,
        budget_limit=MAX_PROJECT_TOKENS,
    )
    research_rows = [row for row in (state or {}).get("research") or []
                     if isinstance(row, dict) and row.get("required") is True]
    complete_rows = [row for row in research_rows if row.get("status") == "complete"]
    usage = getattr(finished or project, "usage", {}) or {}
    if not isinstance(usage, dict):
        try:
            usage = usage.model_dump()
        except Exception:
            usage = {}
    summary(f"**Required web research:** {len(complete_rows)}/{len(research_rows)} complete pass(es).\n")
    summary(f"**Opened HTTPS sources:** {result['sources']} · **tokens used:** {result['tokens_used']}/{MAX_PROJECT_TOKENS}.\n")
    readiness_failures = metadata.get("readiness_failures", {}) if isinstance(metadata, dict) else {}
    if isinstance(readiness_failures, dict):
        for agent_id, failure in readiness_failures.items():
            row = failure if isinstance(failure, dict) else {}
            detail = str(row.get("reason") or "Readiness assessment did not pass")[:800]
            summary(f"**Readiness blocker:** `{agent_id}` — {detail}\n")
    for diagnostic in _stage_review_diagnostics(state):
        if diagnostic.get("status") == "approved" and not diagnostic.get("blockers") and not diagnostic.get("note"):
            continue
        details = []
        for blocker in diagnostic.get("blockers") or []:
            detail = "; ".join(blocker.get("details") or []) or "no specific change recorded"
            details.append(f"{blocker.get('reviewer')} ({blocker.get('lane')}): {detail}")
        if diagnostic.get("note"):
            details.append(diagnostic["note"])
        message = " | ".join(details) or "No review result was recorded for the latest artifact."
        summary(f"**Review blocker:** {diagnostic.get('stage')} — {message[:1200]}\n")
    summary(f"**Final report:** {'accepted and saved' if result['accepted'] else 'not accepted; see incomplete-run.md'} at `{result['report']}`.\n")
    summary(f"**Stage outputs:** {len(stages)} departmental snapshot(s) saved under `{STAGE_OUTPUT_DIR}`.\n")

    db.close()
    return 0 if result["accepted"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
