"""Weighted rubric handling. Model judgments are estimates, not ground truth."""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple


# A single QA call is bounded so one enormous document cannot exceed a model's
# context window. This is *not* a cap on the deliverable: a longer artifact is
# split into consecutive segments and every segment is reviewed, so the whole
# document is covered. Nothing is dropped and no length is refused.
MAX_REVIEW_ARTIFACT_CHARS = 6000
# The minimum worth reading. Below this a paragraph or two is a complete unit.
_MIN_REVIEW_CHUNK = 800


def review_window_for(context_window: Optional[int]) -> int:
    """How much of one deliverable a single review call may carry.

    The review window follows the model the founder configured. A model with a
    large context window gets a proportionally larger segment, so a capable
    model reads more of the document in fewer calls; a small local model keeps
    the conservative default instead of being sent a prompt it cannot hold.
    The whole document is reviewed either way -- this only decides how many
    calls that takes.
    """
    if not context_window or context_window < 2048:
        return MAX_REVIEW_ARTIFACT_CHARS
    # A conservative share of the window: the artifact, the rubric, the system
    # prompt and the answer all have to fit, and characters are not tokens.
    # ~4 characters per token, half the window reserved for the artifact, then
    # a further halving for safety, never below the default and never above
    # what even a very large model should receive in one review.
    share = int(context_window * 4 * 0.25)
    return max(MAX_REVIEW_ARTIFACT_CHARS, min(share, 200_000))


def review_chunks(artifact_text: str, limit: Optional[int] = None) -> List[Tuple[int, int, str]]:
    """Split an artifact into consecutive, non-overlapping review segments.

    Every character of the artifact lands in exactly one segment, so the union
    of the segments is the artifact itself. Cuts prefer a paragraph break and
    then a line break, so a segment rarely starts mid-sentence; when no break
    exists near the limit the cut is hard, because losing text would be worse
    than splitting a word.
    """
    text = artifact_text or ""
    if not text:
        return []
    limit = max(_MIN_REVIEW_CHUNK, int(limit if limit is not None else MAX_REVIEW_ARTIFACT_CHARS))
    if len(text) <= limit:
        return [(0, len(text), text)]
    chunks: List[Tuple[int, int, str]] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + limit)
        if end < len(text):
            # Look back for a natural boundary without ever returning an empty
            # or tiny tail segment.
            floor = start + max(_MIN_REVIEW_CHUNK, limit // 2)
            window = text[floor:end]
            cut = window.rfind("\n\n")
            if cut >= 0:
                end = floor + cut + 2
            else:
                cut = window.rfind("\n")
                end = floor + cut + 1 if cut >= 0 else end
        chunks.append((start, end, text[start:end]))
        start = end
    # A short tail cannot be reviewed on its own: a segment smaller than the
    # required quote length has no verbatim evidence to give, so it would fail
    # every time. Merge such a tail into its predecessor instead of leaving a
    # permanently un-reviewable stub. The split stays lossless either way.
    if len(chunks) > 1 and len(chunks[-1][2]) < _MIN_REVIEW_CHUNK:
        prev_start, _, prev_text = chunks[-2]
        last_start, last_end, last_text = chunks[-1]
        chunks[-2:] = [(prev_start, last_end, prev_text + last_text)]
    return chunks


def review_artifact_excerpt(artifact_text: str, start: int = 0,
                            limit: Optional[int] = None) -> Tuple[str, str]:
    """Return one review segment and the coverage note for the gate.

    The note is empty only when the segment really is the whole artifact. A
    partial segment is labelled so the caller must cover the rest too; the
    gate then refuses to approve on a prefix alone.
    """
    chunks = review_chunks(artifact_text, limit)
    total = len(artifact_text or "")
    if len(chunks) == 1:
        return chunks[0][2], ""
    index = max(0, min(int(start), len(chunks) - 1))
    begin, end, text = chunks[index]
    return text, (
        f"Only the first {end} of {total} deliverable characters were supplied to QA; "
        f"the remainder must be reviewed in {len(chunks)} segments."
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


# --- relevance: does the deliverable answer the founder's actual request? ----

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "have", "has", "will",
    "must", "should", "about", "into", "over", "than", "then", "they", "them",
    "their", "there", "which", "what", "when", "where", "while", "would",
    "could", "very", "much", "more", "most", "some", "such", "only", "also",
    "your", "yours", "our", "ours", "each", "every", "both", "after", "before",
    "being", "been", "were", "was", "are", "is", "it", "its", "a", "an", "of",
    "to", "in", "on", "at", "by", "as", "or", "if", "do", "does", "did", "not",
    "no", "yes", "be", "am", "we", "you", "i", "he", "she", "his", "her",
    "can", "may", "make", "made", "like", "just", "want", "need", "please",
}


def request_terms(text: str, limit: int = 30) -> List[str]:
    """The content words of a request, lowercased and deduplicated.

    Deliberately crude: this is a gate, not natural-language understanding. It
    asks whether the words the founder used to describe what they wanted appear
    anywhere in what the company produced.
    """
    import re

    words = re.findall(r"[a-z0-9][a-z0-9\-']{2,}", (text or "").lower())
    seen: List[str] = []
    for word in words:
        word = word.strip("-'")
        if len(word) < 3 or word in _STOPWORDS or word in seen:
            continue
        seen.append(word)
        if len(seen) >= limit:
            break
    return seen


# A request word counts as addressed when the work uses it, or uses a word that
# means the same thing in this context. Exact matching rejected good work:
# a strategy about "players who want a dense modern city to drive through" was
# failed because it never said the literal word "game".
_SYNONYMS = {
    "game": {"game", "games", "gameplay", "play", "players", "player", "prototype"},
    "build": {"build", "built", "construct", "create", "make", "implement", "code"},
    "gta": {"gta", "crime", "open-world", "city", "urban"},
    "third-person": {"third-person", "behind", "camera", "character", "follow"},
    "open": {"open", "free", "roam", "explore", "sandbox"},
    "night": {"night", "dark", "neon", "lights", "evening"},
    "wet": {"wet", "rain", "reflection", "reflective", "gloss", "puddle"},
    "reflective": {"reflective", "reflection", "mirror", "wet", "gloss"},
    "streets": {"street", "streets", "road", "roads", "asphalt", "pavement"},
    "neon": {"neon", "glow", "signs", "lights", "magenta", "bloom"},
    "trees": {"tree", "trees", "palm", "palms", "foliage"},
    "traffic": {"traffic", "cars", "vehicles", "drivers"},
    "car": {"car", "cars", "vehicle", "driving", "drive"},
    "drivable": {"drivable", "drive", "driving", "steer", "controlled"},
    "hud": {"hud", "score", "counter", "interface", "stars"},
    "run": {"run", "runs", "running", "works", "load", "browser", "launch"},
    "browser": {"browser", "html", "canvas", "page", "web"},
    "wanted": {"wanted", "police", "stars", "level"},
    "city": {"city", "urban", "downtown", "block", "street"},
    "realistic": {"realistic", "detailed", "high-detail", "rendered", "3d"},
}


def _addressed(term: str, body: str) -> bool:
    family = _SYNONYMS.get(term) or {term}
    return any(word in body for word in family)


def relevance_gap(request: str, deliverable: str, *, minimum: float = 0.15) -> Dict[str, Any]:
    """Report whether a deliverable is about what was asked for.

    This exists because a real run produced a strategy document about
    literary-fiction gift buyers for a request to build a driving game, and every
    reviewer approved it: reviewers were asked about objective, evidence and
    contradictions, never "is this the thing that was asked for".

    The first version of this check matched literal words, which then rejected
    good work that used different but equivalent language. It now accepts a term
    when the deliverable uses that term or a close equivalent from a small,
    explicit synonym set. The set is part of the code, reviewable and arguable;
    it is not a language model making a judgement that cannot be examined.

    The threshold is deliberately low. A unit has its own remit: asking a
    strategy unit to mention neon signs and palm trees would fail good work for
    not doing another unit's job. What must fail is work about an entirely
    different subject -- a book campaign for a game -- which lands near zero.
    So this catches "wrong subject", and does not measure coverage of the brief.

    Passing means the work is *about* the request. It says nothing about quality.
    """
    terms = request_terms(request)
    if not terms:
        return {"measured": False, "reason": "the request has no content words to check",
                "matched": [], "missing": [], "coverage": 1.0, "passes": True}
    body = (deliverable or "").lower()
    matched = [t for t in terms if _addressed(t, body)]
    missing = [t for t in terms if t not in matched]
    coverage = len(matched) / len(terms)
    return {
        "measured": True,
        "coverage": round(coverage, 3),
        "matched": matched[:20],
        "missing": missing[:20],
        "threshold": minimum,
        "passes": coverage >= minimum,
        "reason": ("" if coverage >= minimum else
                   f"the deliverable does not address the request: "
                   f"{len(matched)}/{len(terms)} of its subjects appear "
                   f"(needs {minimum:.0%}). Never addressed: "
                   f"{', '.join(missing[:8])}"),
    }
