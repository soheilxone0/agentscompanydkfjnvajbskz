"""Weighted rubric handling. Model judgments are estimates, not ground truth."""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple


MAX_REVIEW_ARTIFACT_CHARS = 6000


def review_artifact_excerpt(artifact_text: str) -> Tuple[str, str]:
    """Bound the QA input and explain when the review cannot cover the whole artifact.

    The gate must never treat an approval of a prefix as a review of the entire
    deliverable. The limit is in characters, not model tokens or bytes.
    """
    excerpt = artifact_text[:MAX_REVIEW_ARTIFACT_CHARS]
    if len(excerpt) == len(artifact_text):
        return excerpt, ""
    return excerpt, (
        f"Only the first {len(excerpt)} of {len(artifact_text)} deliverable characters were supplied to QA; "
        "the remainder was not supplied. Shorten the deliverable or use a complete review workflow."
    )


def normalize_goals(items: List[Any]) -> List[Dict[str, Any]]:
    goals = []
    for item in items:
        if isinstance(item, str):
            name, weight, threshold = item.strip(), 1.0, 7.0
        elif isinstance(item, dict):
            name = str(item.get("name") or item.get("metric") or "").strip()
            weight = float(item.get("weight", 1))
            threshold = float(item.get("threshold", 7))
        else:
            raise ValueError("Each goal must be a string or an object")
        if not name or len(name) > 500 or not math.isfinite(weight) or not 0 < weight <= 100:
            raise ValueError("Each goal needs a name and a positive weight")
        if not math.isfinite(threshold) or not 0 <= threshold <= 10:
            raise ValueError("Goal thresholds must be between 0 and 10")
        goals.append({"id": f"criterion_{len(goals) + 1}", "name": name,
                      "weight": weight, "threshold": threshold})
    return goals


def model_review_verdict(review: Dict[str, Any]) -> str:
    """Record a normalized model decision without treating it as the gate decision."""
    value = review.get("verdict")
    if isinstance(value, str) and value.lower() in {"approve", "request_changes"}:
        return value.lower()
    return "invalid_or_missing"


def review_verdict(review: Dict[str, Any], goals_pass: bool) -> str:
    """Fail closed on contradictory or malformed model review decisions."""
    changes = review.get("required_changes")
    blocking = review.get("blocking", False)
    if (model_review_verdict(review) != "approve" or not goals_pass
            or not isinstance(changes, list) or any(str(item).strip() for item in changes)
            or not isinstance(blocking, bool) or blocking):
        return "request_changes"
    return "approve"


def review_gate_reasons(review: Dict[str, Any], scores: List[Dict[str, Any]]) -> List[str]:
    """Explain validation failures without pretending to independently review the work.

    These reasons describe the model's review and the deterministic gate. A
    missing quote, for example, does not itself prove the deliverable is wrong.
    """
    reasons: List[str] = []
    if model_review_verdict(review) != "approve":
        reasons.append("The QA model did not return an approve verdict.")
    changes = review.get("required_changes")
    if not isinstance(changes, list):
        reasons.append("The QA model did not supply a valid required_changes list.")
    elif any(str(item).strip() for item in changes):
        reasons.append("The QA model listed required changes.")
    blocking = review.get("blocking", False)
    if not isinstance(blocking, bool):
        reasons.append("The QA model's blocking flag was not boolean.")
    elif blocking:
        reasons.append("The QA model marked the review as blocking.")
    if not scores:
        reasons.append("No evaluation criteria were available.")
    issues = {
        "invalid_score": "the QA score is missing or not a number from 0 to 10",
        "missing_evidence": "the QA evidence is missing or a placeholder",
        "ungrounded_evidence": "the passing score lacks a matching artifact quote of at least 12 characters",
    }
    for row in scores:
        label = f"{row['id']} ({str(row['name'])[:300]})"
        problem = row.get("validation_error")
        if problem:
            reasons.append(f"{label}: {issues.get(problem, 'the QA score or evidence is invalid')}.")
        elif row.get("score") is None:
            reasons.append(f"{label}: the QA score or evidence is invalid.")
        elif row["score"] < row["threshold"]:
            reasons.append(f"{label}: QA scored {row['score']} below the {row['threshold']} threshold.")
    return reasons


def grade_goals(goals: List[Dict[str, Any]], review: Dict[str, Any], *,
                artifact_text: Optional[str] = None) -> Tuple[List[Dict[str, Any]], float | None, bool]:
    """Require a score and concrete evidence for each goal.

    When an artifact is supplied, a passing score requires an exact, non-trivial
    quote from that artifact. This catches a model copying a prompt placeholder;
    it does not establish that the quote actually proves the criterion.
    """
    raw = review.get("criteria_scores")
    supplied = {str(item.get("id")): item for item in raw if isinstance(item, dict)} if isinstance(raw, list) else {}
    rows, total, weight = [], 0.0, 0.0
    complete, meets = bool(goals), bool(goals)
    for goal in goals:
        result = supplied.get(goal["id"], {})
        evidence = str(result.get("evidence") or "").strip()[:1000]
        score = result.get("score")
        normalized = re.sub(r"\s+", " ", evidence).strip().casefold()
        placeholder = normalized in {"specific observation", "specific evidence", "evidence", "example", "n/a", "none", "..."}
        valid_score = (not isinstance(score, bool) and isinstance(score, (int, float))
                       and math.isfinite(score) and 0 <= score <= 10)
        if valid_score and score >= float(goal["threshold"]) and artifact_text is not None:
            artifact_normalized = re.sub(r"\s+", " ", artifact_text).strip().casefold()
            # The excerpt must be substantive and actually present; do not
            # treat the model's paraphrase or the JSON example as evidence.
            grounded = len(normalized) >= 12 and normalized in artifact_normalized
        else:
            grounded = True
        if not valid_score:
            problem = "invalid_score"
        elif not evidence or placeholder:
            problem = "missing_evidence"
        elif not grounded:
            problem = "ungrounded_evidence"
        else:
            problem = ""
        if problem:
            score = None
            complete = meets = False
        else:
            score = float(score)
            total += score * float(goal["weight"])
            weight += float(goal["weight"])
            meets = meets and score >= float(goal["threshold"])
        rows.append({**goal, "score": score, "evidence": evidence, "validation_error": problem})
    return rows, round(total / weight, 2) if complete and weight else None, complete and meets
