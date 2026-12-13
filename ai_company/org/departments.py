"""Project-scoped departmental classification and manager selection.

These are routing heuristics, not a claim that an LLM has understood a job
or that a manager is qualified. The resulting assignments are recorded on the
project and can be inspected alongside the original profile and CEO plan.
"""
from __future__ import annotations

import re
from typing import Any


def department_kind(department: str, role: str = "") -> str:
    dept = (department or "").strip().casefold()
    role_text = (role or "").strip().casefold()
    # Route by the declared department first; do not put a research quality
    # controller into an unrelated department merely because its title says QA.
    if any(s in dept for s in ("strateg", "استراتژ", "راهبرد")):
        return "strategy"
    if any(s in dept for s in ("research", "insight", "پژوهش", "تحقیق")):
        return "research"
    if any(s in dept for s in ("content", "marketing", "creative", "محتوا", "بازاریابی")):
        return "content"
    if dept in {"quality", "qa", "کنترل کیفیت"}:
        return "quality"
    if dept in {"", "general", "عمومی"}:
        if any(s in role_text for s in ("quality assurance", "quality control", "qa reviewer", "کنترل کیفیت")):
            return "quality"
        if any(s in role_text for s in ("research", "researcher", "پژوهش", "تحقیق")):
            return "research"
        if any(s in role_text for s in ("content", "copywrit", "art director", "graphic", "محتوا", "گرافیک")):
            return "content"
        if any(s in role_text for s in ("strateg", "استراتژ", "راهبرد")):
            return "strategy"
    # Keep other departments distinct rather than collapsing them into content.
    return "other:" + (dept or "general")


# What must exist before an officer can honestly certify it. A delivery unit
# asked to prove a working build before engineering has written one cannot
# succeed: in a real run it spent six rounds demanding an index.html that
# nobody had produced yet, and correctly refused to hand on a phantom.
_BUILD_ORDER = (
    # What to make.
    ("game design", "game-design", "game_design", "game designer", "level design",
     "game", "gamedev", "بازی", "طراحی بازی"),
    # How it looks and behaves. Creative departments are the common name for
    # this work and were falling through to the unclassified tail.
    ("design", "ux", "ui", "طراحی"),
    ("art", "artwork", "graphics", "visual", "creative", "illustration", "animation",
     "sprites", "3d", "هنر", "گرافیک", "خلاقیت"),
    # The build itself. The role matters as much as the department name: a
    # specialist is often filed under a general department ("R&D", "General").
    ("engineering", "development", "technology", "tech", "software", "engineer",
     "developer", "programmer", "r&d", "r & d", "rd", "technical", "مهندس", "برنامه"),
    # Handing the finished thing over.
    ("delivery", "release", "operations", "devops", "delivery manager", "تحویل"),
    # Officers who assess a finished thing. Ordered as a company would hear
    # them, not alphabetically.
    ("product", "product manager", "محصول"),
    ("legal", "compliance", "حقوقی"),
    ("finance", "financial", "accounting", "مالی"),
    ("content", "marketing", "copywrit", "writer", "محتوا", "بازاریابی"),
)
def department_rank(department: str, role: str = "") -> int:
    """Where a unit belongs in the order of work, not the alphabet.

    Units are built in the order the work can actually be done: what to make,
    what it looks like, then the build, then the delivery that hands it over,
    then the officers who assess what now exists. An unknown department sorts
    just before delivery, because unrecognized work is more likely to be making
    the thing than certifying it.
    """
    # The department decides when it says anything. Falling back to the role
    # only when the department is empty or generic is what stops "Product
    # Designer" from being filed as design work, and a Product group from
    # running before Art because one member's title mentioned design.
    dept_text = (department or "").casefold().strip()
    generic = dept_text in {"", "general", "عمومی", "other", "misc", "team"}
    text = dept_text if not generic else (role or "").casefold()
    if "strateg" in text or "راهبرد" in text:
        return -3
    if "research" in text or "insight" in text or "پژوهش" in text:
        return -2
    if "quality" in text or "کیفیت" in text:
        return -1
    for index, needles in enumerate(_BUILD_ORDER):
        if any(needle in text for needle in needles):
            return index
    # Unclassified: after the build, before delivery's certificate.
    return len(_BUILD_ORDER) - 3


def is_manager(role: str) -> bool:
    # An art director is a specialist creative lead, not automatically the
    # manager accountable for an entire content department.
    if re.search(r"\bart\s+director\b|مدیر هنری", role or "", re.I):
        return False
    return bool(re.search(r"\b(manager|director|head|lead|chief)\b|مدیر|سرپرست", role or "", re.I))


def member_kind(member: Any) -> str:
    if isinstance(member, dict):
        return department_kind(str(member.get("department") or ""), str(member.get("role") or ""))
    return department_kind(member.department, member.role)
