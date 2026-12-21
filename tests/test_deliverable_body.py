"""A real model wraps its deliverable in chat and a fence; the founder must not see that.

Found while running a full departmental project against a model that behaves like
a hosted chat model instead of a strict JSON API: every draft came back as

    Here is the Strategy unit deliverable.

    ```markdown
    # Strategy
    ...
    ```

    Let me know if you want changes.

and the raw text — fence markers, chatty opener and closer included — was stored
as the artifact body and shown in the dashboard. The QA gate then reviewed the
wrapper as if it were the work. These tests pin the unwrapping rules, including
the cases where unwrapping must *not* happen.
"""
from __future__ import annotations

from ai_company.core.llm import extract_body

FENCED = """Here is the Strategy unit deliverable.

```markdown
# Strategy

## Strategy analysis

Segment: Iranian readers aged 25-45 who buy literary fiction as gifts.
Point 2: the channel test must name a metric and a kill rule before spend.
```

Let me know if you want changes."""


def test_fence_and_chat_wrapper_are_removed():
    body = extract_body(FENCED)
    assert body.startswith("# Strategy")
    assert body.rstrip().endswith("before spend.")
    for wrapper in ("Here is the", "```", "Let me know"):
        assert wrapper not in body


def test_plain_markdown_is_untouched():
    plain = "# Report\n\nAn ordinary paragraph with no wrapper at all.\n\n## Next\nDo the thing."
    assert extract_body(plain) == plain


def test_a_truncated_fence_keeps_its_partial_body():
    """Truncated output must not be silently cut down to nothing."""
    truncated = "```markdown\n# Report\n\nBody starts here and then the model ran out of tok"
    assert extract_body(truncated) == truncated


def test_a_fence_in_the_middle_is_not_an_outer_wrapper():
    doc = "# Title\n\nText before.\n\n```python\nprint(1)\n```\n\nText after."
    assert extract_body(doc) == doc


def test_chatty_opening_without_a_fence_is_removed():
    body = extract_body("Here's the plan.\n\n# Plan\n\nStep one: research. Step two: test with an owner.")
    assert body.startswith("# Plan")


def test_a_long_paragraph_is_content_even_if_it_opens_conversationally():
    """The length bound protects real prose from being mistaken for chatter."""
    line = "Here is why the margin assumption matters: " + ("detail " * 60)
    body = extract_body(line + "\n\nSecond paragraph.")
    assert body.startswith("Here is why")
    assert "Second paragraph." in body


def test_a_reply_that_is_only_chatter_is_still_returned():
    """An empty artifact would hide the failure; QA should judge the text."""
    only = "Sure! Let me know if you want changes."
    assert extract_body(only) == only


def test_empty_input_is_empty():
    assert extract_body("") == ""
    assert extract_body("   \n\n ") == ""


# ---------------------------------------------------- review window follows the model

def test_review_window_grows_with_the_model_context_window():
    """The segment cap comes from the configured model, not a fixed number."""
    from ai_company.core.evaluation import MAX_REVIEW_ARTIFACT_CHARS, review_window_for

    # No configured window, or one too small to trust: keep the default.
    assert review_window_for(None) == MAX_REVIEW_ARTIFACT_CHARS
    assert review_window_for(512) == MAX_REVIEW_ARTIFACT_CHARS
    assert review_window_for(4096) == MAX_REVIEW_ARTIFACT_CHARS
    # A larger model reads a larger slice per call.
    assert review_window_for(32768) > review_window_for(8192) > MAX_REVIEW_ARTIFACT_CHARS
    # Absurdly large windows are still bounded per call.
    assert review_window_for(2_000_000) == 200_000


def test_a_large_model_reads_a_46k_deliverable_in_fewer_calls():
    """Same document, same coverage; only the number of review calls changes."""
    from ai_company.core.evaluation import review_chunks

    text = ("Paragraph about the campaign.\n\n" * 1600)[:46_000]
    small = review_chunks(text, limit=6000)
    large = review_chunks(text, limit=46_000)
    assert len(small) > len(large)
    for chunks in (small, large):
        assert "".join(c[2] for c in chunks) == text
