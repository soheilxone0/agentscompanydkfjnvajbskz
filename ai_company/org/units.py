"""A unit is several agents with separate jobs, not one agent with a title.

The founder's correction: "a unit is not an agent -- a unit is made of several
agents". This company ships thirteen agents across eleven departments, so
department membership alone cannot produce a multi-agent unit: Strategy has one
member, Insight has one, Finance has one. Grouping by department produced
single-person units where the same person chaired the unit, wrote the
deliverable, and had that deliverable approved by an outsider who never read
the unit's intent.

The rule this module enforces, in one sentence: **every unit has a chair, a
producer and a reviewer, and they are three different agents, each doing real
work.** The reviewer is not decoration -- the unit review runs before quality
control, and the chair presents the result to the other units.

Where the organigram cannot supply a third member, the unit is staffed with a
peer lead (a declared manager from another unit) or, failing that, the quality
bench. Which one it was is recorded in ``source`` and shown to the founder
rather than blurred into "the team". Nothing here invents a person: if no
eligible agent exists, ``StaffingShortfall`` names the empty chair.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from .departments import is_manager


class StaffingShortfall(ValueError):
    """A unit cannot be given a distinct chair, producer and reviewer."""

    def __init__(self, message: str, *, department: str = "", missing: str = "",
                 available: int = 0):
        super().__init__(message)
        self.department = department
        self.missing = missing
        self.available = available


def _aid(value: Any) -> str:
    return value if isinstance(value, str) else str(getattr(value, "agent_id", "") or "")


def _role(agent_id: str, profiles: Dict[str, Any]) -> str:
    return str(getattr(profiles.get(agent_id), "role", "") or "")


def staff_squad(*, department: str, members: Iterable[Any], profiles: Dict[str, Any],
                ceo_id: str = "", peer_leads: Iterable[str] = (),
                peers: Iterable[str] = (), bench: Iterable[str] = (),
                declared_manager: str = "",
                producer: str = "", allow_understaffed: bool = False) -> Dict[str, Any]:
    """Give one unit a chair, a producer and a reviewer -- three distinct agents.

    ``members`` are the agents the organigram puts in this department.
    ``peer_leads`` are declared managers of other units, then ``peers`` are
    specialists from other units, then ``bench`` is quality control. The order
    matters: opening with the bench meant the same QA agent reviewed a unit
    twice, once as "unit review" and once as "quality control", so a
    single-agent unit still looked like two agents had signed off.
    """
    squad: List[str] = []
    for raw in members:
        agent_id = _aid(raw)
        if agent_id and agent_id not in squad:
            squad.append(agent_id)

    producer = _aid(producer) or next((m for m in squad), "")
    if producer and producer not in squad:
        squad.append(producer)

    # Chair: a declared manager inside the unit that is not the author. Failing
    # that the executive chairs, which is a real reporting line, not a peer.
    manager = _aid(declared_manager)
    if manager in {"", producer} or (manager and not is_manager(_role(manager, profiles))):
        manager = next((m for m in squad
                        if m != producer and is_manager(_role(m, profiles))), "")
    if not manager and ceo_id and ceo_id != producer:
        manager = ceo_id

    # Reviewer: a third agent, never the author and never the chair. Inside the
    # unit first, then a peer lead, then the quality bench.
    reviewer, source = "", ""
    for candidate in squad:
        if candidate not in {producer, manager}:
            reviewer, source = candidate, "unit member"
            break
    for label, pool in (("peer lead", peer_leads), ("peer specialist", peers),
                        ("quality bench", bench)):
        if reviewer:
            break
        for candidate in pool:
            candidate = _aid(candidate)
            if candidate and candidate not in {producer, manager}:
                reviewer, source = candidate, label
                break

    # Report the first empty chair in reading order, so the same shortfall
    # produces the same sentence whether the unit is raised or merely audited.
    missing = next((name for name, filled in
                    (("producer", producer), ("manager", manager), ("reviewer", reviewer))
                    if not filled), "")
    if missing and not allow_understaffed:
        raise StaffingShortfall(
            f"Unit {department or '(unnamed)'} has no separate {missing}: "
            f"{len(squad)} member(s) ({', '.join(squad) or 'none'}) and no eligible "
            f"{missing} outside it.",
            department=department, missing=missing, available=len(squad))

    # Everyone in the unit who is neither chair nor reviewer feeds the draft.
    contributors = [m for m in squad if m not in {producer, reviewer}]
    assignable = list(dict.fromkeys(m for m in (*squad, manager, reviewer) if m))
    return {
        "department": department,
        "members": squad,
        "assigned": assignable,
        "size": len(assignable),
        "manager": manager,
        "producer": producer,
        "reviewer": reviewer,
        "reviewer_source": source,
        "contributors": contributors,
        "unit_leads": [] if not manager else [manager],
        "staffed": not missing,
        "shortfall": missing,
    }


def describe_squad(squad: Dict[str, Any]) -> str:
    """One plain sentence naming who does what, including where a role came from."""
    bits = []
    who = [("chair", "manager"), ("writes", "producer"), ("reviews", "reviewer")]
    for label, key in who:
        agent_id = squad.get(key)
        if agent_id:
            detail = ""
            if key == "reviewer" and squad.get("reviewer_source") not in {"", "unit member"}:
                detail = f" [{squad['reviewer_source']}]"
            bits.append(f"{label}: {agent_id}{detail}")
    extra = squad.get("contributors") or []
    text = f"{squad.get('department') or 'Unit'} unit ({squad.get('size', 0)} agents) -- " + ", ".join(bits)
    if extra:
        text += f", contributing: {', '.join(extra)}"
    if not squad.get("staffed"):
        text += f" -- SHORT ONE {squad.get('shortfall') or 'role'}"
    return text


def audit_squads(squads: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Say plainly whether every unit really is several agents.

    Read by readiness and by tests, so that a company of single-agent units
    cannot describe itself as departmental without the fact being reported.
    """
    findings = []
    for squad in squads:
        distinct = {squad.get(k) for k in ("manager", "producer", "reviewer") if squad.get(k)}
        if len(distinct) < 3:
            findings.append({
                "department": squad.get("department"),
                "distinct_agents": len(distinct),
                "problem": "a unit needs three different agents (chair, producer, reviewer)",
            })
    return {
        "units": len(squads),
        "multi_agent": len(squads) - len(findings),
        "single_agent": len(findings),
        "all_multi_agent": not findings,
        "findings": findings,
    }
