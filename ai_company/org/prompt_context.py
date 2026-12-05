"""Fit evidence-bearing requests without cutting JSON or identifiers.

Both direct model calls and signed Workspace work requests use this bound.
Truncated excerpts are explicitly labelled and changes may cite only evidence
actually offered to the model. This is a size guard, not prompt-injection
protection or a guarantee that an excerpt is representative.
"""
from __future__ import annotations

from typing import Any, Callable, Optional, Sequence, TypeVar

from ..core.prompt_limits import WORKSPACE_MESSAGE_LIMIT

T = TypeVar("T")
MIN_EXCERPT = 32


def evidence_excerpt(message: dict[str, Any], limit: int, *, include_intent: bool = False) -> dict[str, Any]:
    """Keep the exact message ID; label omitted leading or trailing text."""
    original = str(message.get("text") or "")
    trimmed = original.lstrip()
    shown = trimmed[:limit]
    result = {"message_id": str(message["message_id"]), "text": shown,
              "text_truncated": trimmed != original or len(shown) < len(trimmed)}
    if include_intent:
        intent = str(message.get("intent") or "")
        result["intent"] = intent[:min(64, limit)]
        result["intent_truncated"] = len(result["intent"]) < len(intent)
    return result


def fit_evidence_prompt(
    candidates: Sequence[T],
    render: Callable[[Sequence[T], int], tuple[str, Any]],
    *,
    max_excerpt: int,
) -> Optional[tuple[str, Any]]:
    """Return a complete, size-bounded prompt and the exact offered context.

    Candidates are ordered by priority. An item whose indispensable metadata
    alone cannot fit is excluded; if needed lower-priority items are then
    omitted. Binary search preserves as much text per excerpt as fits even
    when JSON escaping expands the untrusted text. The renderer must preserve
    IDs/practice lists and make its output length monotonic in excerpt size.
    """
    minimum = min(MIN_EXCERPT, max_excerpt)
    if minimum < 1:
        raise ValueError("max_excerpt must be positive")
    fitting = [item for item in candidates
               if len(render([item], minimum)[0]) <= WORKSPACE_MESSAGE_LIMIT]
    for count in range(len(fitting), 0, -1):
        selected = fitting[:count]
        low, high = minimum, max_excerpt
        best = None
        while low <= high:
            size = (low + high) // 2
            result = render(selected, size)
            if len(result[0]) <= WORKSPACE_MESSAGE_LIMIT:
                best = result
                low = size + 1
            else:
                high = size - 1
        if best is not None:
            return best
    return None
