"""LLM access layer.

Three modes, one interface:

* ``mock``               - fully offline deterministic engine used by tests and demos.
* ``openai-compatible``  - any /chat/completions endpoint: OpenAI, Ollama
                           (http://localhost:11434/v1), vLLM, LM Studio,
                           OpenRouter, Together, Groq, DeepSeek...
* ``anthropic``          - Claude messages API (optional).

Completed attempts and best-effort interruption records are metered for
budgeting and dashboards. Provider-reported, estimated, failed, or interrupted
usage can be incomplete; these records are not a billing guarantee.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from .config import DEFAULT_MODEL_OUTPUT_TOKENS, Settings, get_settings
from ..models import ModelConfig, UsageRecord
from ..core.tls import client_options

logger = logging.getLogger(__name__)

# ``COMPANY_LLM_TIMEOUT=unlimited`` means the project has no model deadline,
# not that one provider request may keep a project alive forever. This hard
# ceiling is deliberately separate from the project's total-run budget.
MAX_LLM_CALL_SECONDS = 300.0
# A caller-side guard sits just beyond the adapter deadline so the adapter can
# return its typed timeout result before an equal outer timer cancels it.
LLM_CALL_TIMEOUT_GRACE_SECONDS = 0.01


def effective_llm_timeout(value: Optional[float]) -> float:
    """Return a finite per-request deadline, even for an unlimited setting.

    A request timeout is an operational safety limit, not a project budget.
    ``None`` and non-finite values therefore use the hard ceiling; explicit
    finite values remain configurable up to that ceiling.
    """
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return MAX_LLM_CALL_SECONDS
    if not math.isfinite(seconds):
        return MAX_LLM_CALL_SECONDS
    if seconds <= 0:
        return 0.001
    return min(seconds, MAX_LLM_CALL_SECONDS)


@dataclass
class LLMResponse:
    text: str
    model: str = ""
    provider: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)
    error: str = ""
    estimated: bool = False

    @property
    def json_text(self) -> str:
        """Best-effort extraction of a JSON object from the response."""
        return extract_json(self.text)


class ModelCallTimeout(TimeoutError):
    """A bounded model operation elapsed; remote usage may be unknown."""

    def __init__(self, timeout_seconds: float, *, phase: str = "provider"):
        self.timeout_seconds = float(timeout_seconds)
        self.phase = phase
        if phase == "resource_capacity":
            message = (f"Model-call resource capacity remained blocked for "
                       f"{self.timeout_seconds:g}s; no provider request was sent")
        else:
            message = (f"Model request exceeded its {self.timeout_seconds:g}s per-call deadline; "
                       "provider usage may be unknown")
        super().__init__(message)


def _consume_cancelled_task(task: asyncio.Task) -> None:
    """Retrieve a detached adapter task's eventual exception after timeout."""
    try:
        task.exception()
    except (asyncio.CancelledError, Exception):
        pass


async def _await_model_chat(llm, messages, *, timeout: float, **kwargs) -> LLMResponse:
    """Enforce an absolute deadline without waiting forever for cancellation.

    HTTP libraries cooperate with cancellation, but arbitrary adapters may not.
    The supervisor must still return at the deadline; an uncooperative adapter
    is detached and its eventual exception is consumed rather than blocking the
    project shutdown path.
    """
    task = asyncio.create_task(llm.chat(messages, **kwargs))
    try:
        done, _ = await asyncio.wait({task}, timeout=timeout)
    except asyncio.CancelledError:
        if not task.done():
            task.cancel()
            task.add_done_callback(_consume_cancelled_task)
        raise
    if task not in done:
        if task.done():
            return task.result()
        task.cancel()
        task.add_done_callback(_consume_cancelled_task)
        raise ModelCallTimeout(timeout)
    return task.result()


def _parse_retry_after(value: object) -> Optional[float]:
    """Parse an HTTP Retry-After value, capped to a bounded provider wait."""
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
    except ValueError:
        try:
            target = parsedate_to_datetime(raw)
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            seconds = (target - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return None
    if not math.isfinite(seconds):
        return None
    return min(300.0, max(0.0, seconds))


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def model_output_truncated(result: LLMResponse) -> Optional[bool]:
    """Interpret known provider stop reasons; None means the provider did not say.

    A normal stop does not prove an answer is correct or complete. Never infer
    truncation solely from a token count or copy provider response bodies into
    project metadata.
    """
    raw = result.raw if isinstance(result.raw, dict) else {}
    choices = raw.get("choices")
    reason = (choices[0].get("finish_reason") if isinstance(choices, list) and choices
              and isinstance(choices[0], dict) else raw.get("stop_reason"))
    if not isinstance(reason, str):
        return None
    reason = reason.lower()
    if reason in {"length", "max_tokens", "max_output_tokens"}:
        return True
    if reason in {"stop", "end_turn", "stop_sequence"}:
        return False
    return None


# Providers report an oversized prompt in many different ways: OpenAI says
# "maximum context length", Anthropic "prompt is too long", Ollama "context
# length exceeded", gateways just say "too many tokens". These are the only
# patterns we trust; anything else stays an opaque provider error and is never
# guessed at.
# How aggressively to shrink a prompt that the provider rejected as too large.
# Each step is tried in order until the model accepts the request.
_SHRINK_STEPS = (0.75, 0.5, 0.3, 0.15, 0.06)

_CONTEXT_OVERFLOW = re.compile(
    r"context[ _-]?(?:length|window)|prompt is too long|too many tokens|"
    r"input is too long|exceeds? (?:the )?(?:model'?s? )?(?:context|token)|"
    r"maximum (?:context|tokens)|reduce the length|num_ctx",
    re.I)


def looks_like_context_overflow(result: LLMResponse) -> bool:
    """True when the provider rejected the *prompt* for being too large.

    Only the provider's own error text is inspected, and only for the narrow
    patterns above. A genuine bad-request error must never be retried as if it
    were a size problem, so an unrecognised body returns False.
    """
    if not result or not result.error:
        return False
    body = ""
    raw = result.raw if isinstance(result.raw, dict) else {}
    detail = raw.get("error")
    if isinstance(detail, dict):
        body = " ".join(str(detail.get(k) or "") for k in ("message", "type", "code"))
    elif isinstance(detail, str):
        body = detail
    body = f"{body} {raw.get('message') or ''} {raw.get('detail') or ''}"
    if not body.strip():
        # Some servers put the reason only in the HTTP error text we preserved.
        body = result.error
    return bool(_CONTEXT_OVERFLOW.search(body))


class LearnedWindows:
    """Remember the real context window of a model after the provider tells us.

    A founder should never have to look up "how many tokens does this model
    take". When a request is rejected for being too large, the accepted size
    is recorded for that provider/model/base_url, and later reviews start below
    it — so the same mistake is not paid for twice. The value only ever moves
    down from an observed rejection, never up from a guess.
    """

    KEY = "learned_context_windows"

    def __init__(self, db=None):
        self.db = db

    @staticmethod
    def _id(model: str, base_url: str) -> str:
        return f"{(base_url or '').rstrip('/')}|{model}"

    def get(self, model: str, base_url: str) -> Optional[int]:
        db = self.db
        if db is None or not hasattr(db, "get_company"):
            return None
        try:
            # Stored under its own company key: it is runtime observation, not
            # founder configuration, and must survive a profile edit.
            stored = (db.get_company(self.KEY) or {})
            value = stored.get(self._id(model, base_url))
            return int(value) if isinstance(value, (int, float)) and value > 0 else None
        except Exception:
            return None

    def record(self, model: str, base_url: str, accepted_chars: int) -> None:
        """Store the largest request size the provider has actually accepted."""
        db = self.db
        if db is None or accepted_chars <= 0 or not hasattr(db, "get_company"):
            return
        try:
            stored = dict(db.get_company(self.KEY) or {})
            key = self._id(model, base_url)
            previous = stored.get(key)
            # Never raise the ceiling from a guess; only lower it when a request
            # was rejected, and only raise it to a size truly seen to succeed.
            if isinstance(previous, (int, float)) and previous >= accepted_chars:
                return
            stored[key] = int(accepted_chars)
            db.execute(
                "INSERT INTO company (key, data) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET data=excluded.data",
                (self.KEY, json.dumps(stored)))
        except Exception:
            return


def fit_messages(messages: List[Dict[str, Any]], budget_chars: int) -> Optional[List[Dict[str, Any]]]:
    """Shrink the conversation until it fits, keeping the newest content.

    The last user message carries the actual task and is only shortened as a
    final resort; earlier context is dropped oldest-first. Returns None when
    even the task alone cannot fit, so the caller can shrink the artifact
    instead of sending a prompt that will be rejected again.
    """
    if budget_chars <= 0:
        return None
    total = sum(len(str(m.get("content") or "")) for m in messages)
    if total <= budget_chars:
        return messages
    fitted = [dict(m) for m in messages]
    # Drop whole earlier messages first: they are context, not the task.
    while len(fitted) > 1 and sum(len(str(m.get("content") or "")) for m in fitted) > budget_chars:
        fitted.pop(0)
    remaining = budget_chars - sum(len(str(m.get("content") or "")) for m in fitted[:-1])
    if remaining < 200:
        return None
    last = str(fitted[-1].get("content") or "")
    if len(last) > remaining:
        head = last[:max(0, remaining // 4)]
        tail = last[-(remaining - len(head) - 80):] if remaining > len(head) + 80 else ""
        fitted[-1] = {**fitted[-1], "content": (
            head + "\n\n[content shortened to fit the model window]\n\n" + tail) if tail else head}
    return fitted


# The most a retry may ask for after a starved reply. This bounds the cost of a
# retry without pretending to know what a given provider allows.
_RETRY_TOKEN_CEILING = 32768


def reply_was_starved(result: LLMResponse, asked_tokens: int) -> Optional[int]:
    """A larger budget when the limit, not the model, ended the answer.

    Returns the budget to retry with, or None when the model simply answered
    (or refused) on its own terms. A thinking model spends part of the budget
    before writing anything; repeating the same limit just reproduces the
    same empty reply. This never exceeds four times what was asked for, so a
    misconfigured cheap model cannot quietly become expensive.
    """
    raw = result.raw if isinstance(result.raw, dict) else {}
    choices = raw.get("choices") or []
    finish = str((choices[0] or {}).get("finish_reason") or "") if choices else ""
    message = ((choices[0] or {}).get("message") or {}) if choices else {}
    reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
    starved = finish in {"length", "max_tokens", "max_output_tokens"} or (
        not result.text.strip() and bool(reasoning))
    if not starved:
        return None
    # The ceiling follows what was asked for: a caller already using a large
    # window gets a proportional increase rather than a bump to a limit it
    # passed long ago. Without this, a company configured for 24576 tokens was
    # retried at 32768 -- barely more room for a model that had just spent
    # everything it was given.
    ceiling = max(_RETRY_TOKEN_CEILING, asked_tokens * 2)
    bigger = min(max(asked_tokens * 2, asked_tokens + 1024), ceiling)
    return bigger if bigger > asked_tokens else None


def safe_model_error(error: str) -> str:
    """Return a useful category without exposing untrusted provider bodies or URLs."""
    match = re.match(r"^(ReadTimeout|ConnectTimeout|ConnectError|RemoteProtocolError|HTTP [45][0-9]{2})\b", error or "")
    if match:
        return match.group(0)
    if error == "The model returned no text":
        return error
    if error.startswith("The answer was cut off by the output limit"):
        return error
    if error.startswith("The model spent its whole budget reasoning"):
        return error
    return "provider error"


# Only these documented Arena codes are safe to expose from an untrusted
# provider body. Never echo arbitrary error messages, links, or trace IDs.
_ARENA_FUNDING_CODES = {"paid_credits_required", "out_of_credits",
                        "insufficient_credits_for_request", "insufficient_credits"}


def safe_model_error_code(result: LLMResponse) -> str:
    if (result.provider.lower() != "arena" or safe_model_error(result.error) != "HTTP 402"
            or not isinstance(result.raw, dict)):
        return ""
    detail = result.raw.get("error")
    code = detail.get("code") if isinstance(detail, dict) else None
    return code if isinstance(code, str) and code in _ARENA_FUNDING_CODES else ""


def extract_json(text: str) -> str:
    """Pull the first balanced JSON object out of a model response."""
    if not text:
        return ""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text).strip()
    start = text.find("{")
    if start < 0:
        return ""
    depth = 0
    in_str = False
    escape = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start: idx + 1]
    return ""


MIN_REDACTABLE_SECRET = 12


def redact_secret(text: str, secret: str) -> str:
    """Remove a real credential from model output, without mangling prose.

    The bug this fixes: ``text.replace(api_key, "[REDACTED]")`` with a short
    key corrupts the answer itself. A test key of ``x`` turned the filename
    ``index.html`` into ``inde[REDACTED].html``, so a generated project could
    never be built and the cause was invisible.

    A credential is only redacted when it is long enough to be a credential.
    Shorter values are not secrets in any provider's format, and redacting them
    destroys content. The Authorization header still carries the real key; this
    function only ever touches text returned to the caller.
    """
    if not secret or len(secret) < MIN_REDACTABLE_SECRET:
        return text
    return text.replace(secret, "[REDACTED]")


def parse_json(text: str, default: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Lenient JSON parse with a hard default (LLMs are not always compliant)."""
    candidate = extract_json(text)
    if not candidate:
        return dict(default or {})
    try:
        parsed = json.loads(candidate)
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list):
            return {"items": parsed}
    except json.JSONDecodeError:
        pass
    # last resort: strip trailing commas
    fixed = re.sub(r",(\s*[}\]])", r"\1", candidate)
    try:
        parsed = json.loads(fixed)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    return dict(default or {})


# A deliverable is prose. Real models still wrap prose in a fence and add
# chatty lines around it ("Here is the report", "Let me know if you want
# changes"), and a founder reading the artifact should not see that wrapper.
# These patterns are deliberately conservative: each one must match a whole
# line, and the body is only unwrapped when doing so leaves real content.
_FENCE_OPEN = re.compile(r"^\s*```[A-Za-z0-9_+-]*\s*$")
_CHAT_LEAD = re.compile(
    r"^\s*(?:sure|certainly|of course|great|absolutely)?[,.!—–-]*\s*"
    r"(?:here(?:'s| is)|below is|i've written|i have written|this is)\b.*$", re.I)
_CHAT_TAIL = re.compile(
    r"^\s*(?:let me know|i hope this|hope this helps|would you like|feel free|"
    r"if you(?:'d| would) like|anything else|happy to (?:revise|adjust|update)|"
    r"shall i)\b.*$", re.I)
_MIN_UNWRAPPED = 40
_MIN_CHAT_LINE = 200


def extract_body(text: str) -> str:
    """Return the deliverable itself, without chat wrapper or code fences.

    Safe on ordinary Markdown: when the text carries no fence and no chatty
    opening/closing line, the original is returned unchanged (only outer
    blank lines trimmed). A leading fence is unwrapped only when it closes,
    so truncated output is never silently cut.
    """
    if not text:
        return ""
    original = text.strip()
    if not original:
        return ""
    lines = original.splitlines()

    def _drop_lead():
        while lines and (not lines[0].strip() or
                         (len(lines[0]) <= _MIN_CHAT_LINE and _CHAT_LEAD.match(lines[0]))):
            lines.pop(0)

    def _drop_tail():
        while lines and (not lines[-1].strip() or
                         (len(lines[-1]) <= _MIN_CHAT_LINE and _CHAT_TAIL.match(lines[-1]))):
            lines.pop()

    # A chatty opener often sits *before* the fence, so remove it first or the
    # fence never becomes the first line and the wrapper survives.
    _drop_lead()
    if len(lines) >= 3 and _FENCE_OPEN.match(lines[0]):
        closing = next((i for i in range(len(lines) - 1, 0, -1)
                        if lines[i].strip().startswith("```")), None)
        if closing is not None and closing >= len(lines) - 3:
            inner = "\n".join(lines[1:closing]).strip()
            if len(inner) >= _MIN_UNWRAPPED:
                lines = inner.splitlines()
    # Drop any chatty lines left inside/behind the wrapper. A long line is
    # content, not chatter, so the length bound keeps real prose from being
    # deleted just because it begins with a conversational phrase.
    _drop_lead()
    _drop_tail()
    body = "\n".join(lines).strip()
    # Never return nothing: a model reply that is *only* chatter is still the
    # only output we have, and the QA gate should judge it rather than see "".
    return body if body else original


# --------------------------------------------------------------------------- mock
_ROLE_VOICE: Dict[str, Dict[str, List[str]]] = {
    "ceo": {
        "open": [
            "Here is how I read the founder's request and how we will execute it.",
            "Let me frame the objective, the plan and who owns what.",
        ],
        "points": [
            "Objective for this round: settle the customer, the offer and the economics before we write any marketing.",
            "I will not sign off on a positioning claim that the researcher cannot back with evidence.",
            "Budget guardrail: nobody spends or publishes before the founder approves.",
            "Escalation path: if two of you still disagree after the next round, I decide with the evidence on the table.",
        ],
    },
    "business_strategist": {
        "open": [
            "Strategy view: the wedge matters more than the platform story.",
            "Let me pressure-test the business logic before we invest in execution.",
        ],
        "points": [
            "Target a beachhead segment with acute pain (mid-size ops teams drowning in manual reporting) and win it completely before expanding.",
            "Differentiation must be a proprietary data loop, not a feature checklist; otherwise incumbents match us in one quarter.",
            "Sequence: (1) wedge product, (2) proof of value with 3 design partners, (3) land-and-expand into adjacent teams.",
            "Positioning: 'the fastest path from messy operational data to a decision' - measurable in days, not quarters.",
            "Assumption to test first: buyers will pay a subscription for time-to-insight, not for more dashboards.",
        ],
    },
    "researcher": {
        "open": [
            "Evidence first - here is what the data actually supports.",
            "I checked the claims in the proposal against the sources we have on file.",
        ],
        "points": [
            "Market evidence: the segment shows consistent double-digit growth, but spending is concentrated in the top quartile of companies.",
            "Comparable vendors charge per seat and report long onboarding - that is the gap our wedge targets.",
            "Careful: the 'customers want AI-first' claim is only supported by vendor surveys, not by buyer-side studies.",
            "Benchmark from our knowledge base: teams that reduce reporting time by 40% report materially higher retention.",
            "Open question worth one more research pass: what is the real switching cost from the incumbent tool?",
        ],
    },
    "product_manager": {
        "open": [
            "Translating strategy into something buildable this cycle.",
            "Product framing, then I will flag what must be cut to ship on time.",
        ],
        "points": [
            "MVP scope: one ingestion path, one decision-ready report, one approval flow - nothing else in v1.",
            "Success metric: a design partner reaches their first automated insight in under 30 minutes.",
            "Cut from v1: custom dashboards, mobile app, marketplace integrations. They add surface area without proving the core loop.",
            "Acceptance criteria must be written before engineering starts, otherwise QA has nothing objective to test.",
            "Risk: the onboarding flow is the product - if it needs a human, the unit economics collapse.",
        ],
    },
    "ux_designer": {
        "open": [
            "From the user's seat, here is where the experience breaks.",
            "I mapped the journey and the friction points that decide adoption.",
        ],
        "points": [
            "First-run experience: a blank screen is the biggest drop-off; ship with a guided sample workspace.",
            "The approval step must be visible in-context - users should approve where the work appears, not in a separate tab.",
            "Accessibility: keyboard navigation and clear focus states for every action that changes company state.",
            "Copy is UI: replace 'run workflow' with 'send to the team for review'.",
            "Mobile check is non-negotiable: founders approve from a phone between meetings.",
        ],
    },
    "software_architect": {
        "open": [
            "Architecture view: keep the seams clean so we can scale without a rewrite.",
            "Here are the technical constraints that will bite us later if we ignore them now.",
        ],
        "points": [
            "Single source of truth: the collaboration log is the database of record, projections are derived views.",
            "Boundaries: the LLM layer must be swappable (local Ollama, vLLM, hosted) behind one interface with metering.",
            "Failure mode that concerns me: unbounded agent loops - enforce turn, time and token budgets at the engine, not in prompts.",
            "Observability: every agent action is an event with project, agent and cost attached; otherwise debugging multi-agent behaviour is guesswork.",
            "Data isolation: project-scoped knowledge and a hard rule that agents cannot delete company data without founder approval.",
        ],
    },
    "developer": {
        "open": [
            "Implementation plan and the parts I can start on right now.",
            "Here is what I would actually build first, and how I would test it.",
        ],
        "points": [
            "Build order: event-sourced collaboration log -> agent turn loop -> budget guard -> API + live feed.",
            "I will ship the smallest vertical slice end to end (request -> team -> discussion -> artifact) rather than half of five layers.",
            "Tests: a contract test per tool, a deterministic mock model for CI, and one end-to-end scenario that must show disagreement and critique.",
            "Performance: the live feed uses server-sent events, so the UI never polls and the server stays stateless per connection.",
            "I will not merge code that bypasses the budget guard or writes secrets into the repository.",
        ],
    },
    "copywriter": {
        "open": [
            "Messaging draft, built on the positioning we just agreed.",
            "Here is the copy skeleton and the voice rules I would lock.",
        ],
        "points": [
            "Headline: 'Your operations data already knows the answer. We make it say so.'",
            "Proof line: 'First insight in 30 minutes, reviewed by your team, not by a black box.'",
            "Voice: concrete, low-hype, zero buzzword stacking; every claim paired with a number or a named source.",
            "Avoid: 'revolutionary', 'AI-powered everything', 'seamless'. Show the workflow instead.",
            "One CTA per page: 'Bring one messy dataset. Leave with a decision.'",
        ],
    },
    "marketing_specialist": {
        "open": [
            "Go-to-market view and the first experiments I would run.",
            "Distribution plan, sized to what a small team can actually execute.",
        ],
        "points": [
            "First channel: founder-led content in the two communities where our buyers already ask for help.",
            "Experiment 1: a 15-minute teardown video of a real messy dataset; measure qualified demo requests, not views.",
            "Pricing anchor: publish a starting tier so inbound leads self-qualify before a call.",
            "CAC guardrail: any channel that cannot reach payback in nine months gets cut, regardless of vanity metrics.",
            "Launch checklist must include legal review of every claim we publish.",
        ],
    },
    "financial_analyst": {
        "open": [
            "Numbers view - and there are assumptions here I will not sign off on yet.",
            "Unit economics check before anyone commits to a plan.",
        ],
        "points": [
            "The revenue model in the proposal assumes 3% conversion on free trials; our comparable data supports closer to 1.5%, which halves year-one revenue.",
            "Cost side: LLM inference per active workspace dominates gross margin unless we default to local models and cache aggressively.",
            "Break-even requires 120 paying teams at the proposed price; that is 4x the current pipeline.",
            "I object to the 'we will figure out pricing later' line - pricing is a product decision, not a launch detail.",
            "Recommendation: start with a paid pilot at a fixed fee to validate willingness to pay before building the subscription tier.",
        ],
    },
    "qa_reviewer": {
        "open": [
            "Quality review: I am checking the assumptions and the evidence chain.",
            "I stress-tested the proposal, and two claims do not survive.",
        ],
        "points": [
            "Conflict of assumptions: the strategist assumes low switching cost while finance assumes high retention; both cannot be true.",
            "Missing acceptance criteria: 'better decisions' is not testable; define the metric before the build starts.",
            "Edge case nobody covered: what happens when the data source is empty or malformed for a whole workspace?",
            "Evidence quality: two of five claims are supported by vendor marketing, not independent sources. Mark them as hypotheses.",
            "Verdict: conditional approval - fix the metric definition and the conversion assumption, then this is shippable.",
        ],
    },
    "project_manager": {
        "open": [
            "Delivery view: owners, sequence and the things that will slip.",
            "Here is the plan on one page, with dependencies made explicit.",
        ],
        "points": [
            "Sequence: research validation -> MVP definition -> build slice -> legal review -> founder approval. Two weeks per block.",
            "Owners: product owns acceptance criteria, engineering owns the slice, QA owns the go/no-go, CEO owns the final call.",
            "Critical dependency: legal review must start before the copy is finalized, not after.",
            "Risk register: onboarding friction (high), inference cost (medium), scope creep (certain).",
            "Status reporting: one written update per round, decisions logged, no verbal-only agreements.",
        ],
    },
    "legal_risk": {
        "open": [
            "Risk and compliance view, focused on what we cannot launch without.",
            "Here is the legal surface of this plan.",
        ],
        "points": [
            "Data protection: the onboarding flow touches customer operational data - we need a processing agreement and a retention policy before the pilot.",
            "Marketing claims must be substantiated; performance numbers require a documented methodology we can show on request.",
            "Agent autonomy: any action that publishes, spends or deletes requires explicit founder approval, recorded in the decision log.",
            "Licensing: every dependency must be OSI-approved or clearly licensed for commercial use; copyleft in the core is a blocker.",
            "Recommendation: ship with conservative claims and a clear data-handling page; it is cheaper than a retraction.",
        ],
    },
}

_PEER_REQUESTS = {
    "business_strategist": ("researcher", "test the switching-cost assumption with buyer-side evidence"),
    "product_manager": ("ux_designer", "check the first-run flow against the acceptance metric"),
    "ux_designer": ("developer", "confirm the approval step can render where the work appears"),
    "software_architect": ("financial_analyst", "price the inference cost of this architecture"),
    "developer": ("qa_reviewer", "review the edge case where a workspace has no usable data"),
    "copywriter": ("legal_risk", "substantiate every claim we intend to publish"),
    "marketing_specialist": ("financial_analyst", "confirm the payback period for the launch spend"),
    "researcher": ("financial_analyst", "put a number on the conversion assumption"),
    "project_manager": ("qa_reviewer", "clear the blocker list before we commit the date"),
}

_INTENT_BY_ROLE = {
    "ceo": "chair",
    "qa_reviewer": "critique",
    "financial_analyst": "critique",
    "legal_risk": "warn",
    "researcher": "answer",
    "business_strategist": "propose",
    "product_manager": "refine",
    "ux_designer": "propose",
    "software_architect": "critique",
    "developer": "propose",
    "copywriter": "propose",
    "marketing_specialist": "propose",
    "project_manager": "synthesize",
}


class MockLLM:
    """Deterministic offline model.

    It is not a chatbot: it exercises orchestration (planning, multi-round
    collaboration, critique, revision, budgets, evolution) without an API key.
    Its role-aware, prompt-derived outputs are simulated test data and do not
    demonstrate genuine model reasoning or disagreement.
    """

    provider = "mock"

    def __init__(self, model: str = "company-mock-1", db=None):
        self.model = model
        self.db = db

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        *,
        temperature: float = 0.6,
        max_tokens: int = DEFAULT_MODEL_OUTPUT_TOKENS,
        json_mode: bool = False,
        **_: Any,
    ) -> LLMResponse:
        started = time.time()
        system = "\n".join(m.get("content", "") for m in messages if m.get("role") == "system")
        user = "\n".join(m.get("content", "") for m in messages if m.get("role") == "user")
        prompt = f"{system}\n{user}"
        seed = int(hashlib.sha256(prompt.encode()).hexdigest()[:8], 16)

        task = "turn"
        match = re.search(r"\[\[TASK:([a-z_]+)\]\]", prompt)
        if match:
            task = match.group(1)

        role_key, role_name = self._detect_role(prompt)
        if "You are the CEO" in prompt and role_key == "business_strategist":
            role_key, role_name = "ceo", "CEO"
        if task == "company_proposal":
            text = self._company_proposal(prompt)
        elif task == "plan":
            text = self._plan(prompt, seed)
        elif task == "review":
            text = self._review(prompt, role_key, role_name, seed)
        elif task == "department_review":
            match = re.search(r"\[\[ARTIFACT\]\](.*?)\[\[/ARTIFACT\]\]", prompt, re.S)
            body = match.group(1).strip() if match else ""
            # The mock must quote enough of the body to satisfy the same
            # depth gate a real reviewer faces. Quoting only the opening
            # header is exactly the behaviour the gate now rejects, so the
            # deterministic model has to demonstrate the honest version.
            lines = body.splitlines()
            content_lines = [ln for ln in lines[3:] if len(ln.strip()) >= 20]
            if content_lines:
                needed = min(400, max(12, int(len(body) * 0.10)))
                quote_parts, total = [], 0
                for line in content_lines:
                    quote_parts.append(line.strip())
                    total += len(line.strip())
                    if total >= needed:
                        break
                evidence = "\n".join(quote_parts)
                if evidence not in body:
                    evidence = content_lines[0].strip()
            else:
                evidence = ""
            text = json.dumps({"verdict": "approve", "findings": ["Simulated review only; not a real quality assessment."],
                               "required_changes": [], "evidence": evidence})
        elif task == "download_review":
            text = json.dumps({"verdict": "approve", "reason": "Simulated manager approval; founder confirmation still required."})
        elif task == "document_study":
            labels = re.findall(r"\[chunk=([^\]]+)\]", prompt)
            text = "Simulated batch note, not an actual document analysis. Chunks sent: " + ", ".join(labels)
        elif task == "document_reduce":
            text = "Simulated digest only; this is not an actual document analysis or evidence of comprehension."
        elif task == "synthesize":
            text = self._synthesize(prompt, seed)
        elif task == "lessons":
            text = self._lessons(prompt, role_key, seed)
        elif task == "strategy_reflection":
            text = self._strategy_reflection(prompt)
        elif task == "readiness_answer":
            text = self._readiness_answer(prompt)
        elif task == "readiness_review":
            text = self._readiness_review(prompt)
        elif task == "ceo_practice_review":
            text = self._ceo_practice_review(prompt)
        elif task == "decide":
            text = self._decide(prompt, seed)
        elif task == "deliverable":
            text = self._deliverable(prompt, seed)
        elif task == "facts":
            text = self._facts(prompt, seed)
        elif task == "github_inspect":
            text = json.dumps({"assessment": "Simulated assessment only; a person must inspect the repository for suitability.",
                               "risks": ["Safety, licence and actual compatibility have not been verified."]})
        elif task == "media_spec":
            # Deterministic placeholder: it proves the plumbing works and is
            # labelled simulated. A real model produces the actual description.
            request = ""
            found = re.search(r"FOUNDER REQUEST:\s*(.+?)(?:\n\n|\Z)", user, re.S)
            if found:
                request = re.sub(r"\s+", " ", found.group(1)).strip()[:200]
            text = json.dumps({
                "prompt": ("Simulated media description (not a real model): " + request).strip()[:700],
                "negative_prompt": "blurry, watermark, low quality",
                "steps": 20, "cfg": 5.0})
        elif task == "blender_scene":
            text = json.dumps({"title": "Simulated sample scene", "background": "#ebe9fa",
                               "objects": [{"kind": "cube", "position": [0, 0, 0], "size": 1, "color": "#7465db"}]})
        else:
            text = self._turn(prompt, role_key, role_name, seed)

        await asyncio.sleep(0)  # keep it cooperative in the event loop
        return LLMResponse(
            text=text.strip(),
            model=self.model,
            provider=self.provider,
            tokens_in=estimate_tokens(prompt),
            tokens_out=estimate_tokens(text),
            latency_ms=int((time.time() - started) * 1000),
            estimated=True,
        )

    # ------------------------------------------------------------- generators
    @staticmethod
    def _detect_role(prompt: str) -> tuple[str, str]:
        """Identify which company role is speaking (drives voice + stance)."""
        match = re.search(
            r"You are ([^,\n]+?),\s*(?:the\s+)?([^\n]+?)\s+in the\s+([^\n]+?)\s+department",
            prompt,
        )
        if match:
            name = match.group(1).strip()
            role = match.group(2).strip()
            key = role.lower()
            key = key.replace("ux/ui designer", "ux_designer").replace("qa / critical reviewer", "qa_reviewer")
            key = key.replace("legal & risk analyst", "legal_risk").replace("chief executive officer", "ceo")
            key = key.replace("software architect", "software_architect").replace("product manager", "product_manager")
            key = key.replace("business strategist", "business_strategist").replace("project manager", "project_manager")
            key = key.replace("marketing specialist", "marketing_specialist").replace("financial analyst", "financial_analyst")
            key = key.replace("copywriter", "copywriter").replace("researcher", "researcher").replace("developer", "developer")
            key = re.sub(r"[^a-z_]", "_", key).strip("_")
            for known in _ROLE_VOICE:
                if known in key or key in known:
                    return known, name
            return "business_strategist", name
        return "business_strategist", "Analyst"

    @staticmethod
    def _strip_quoting(text: str) -> str:
        """Remove nested 'Re \"...\":' / 'On the previous point (\"...\")' wrappers."""
        for _ in range(6):
            new_text = re.sub(r'^\s*(?:Re|On the previous point) \(".*?"\):\s*', "", text)
            new_text = re.sub(r'^\s*Re ".*?":\s*', "", new_text)
            new_text = re.sub(
                r"^\s*(?:agreed, and it strengthens the case - here is what I would add\.?|"
                r"I agree with the direction, and here is what I would add\.?|"
                r"this is where I object - that assumption is not supported by what we have on file\.?|"
                r"that is where I disagree[^.]*\.?)\s*",
                "", new_text,
            )
            if new_text == text:
                break
            text = new_text
        return text

    @classmethod
    def _clean_snippet(cls, text: str) -> str:
        """Turn a teammate message into one quotable argument (no nesting, no fluff)."""
        if not text:
            return ""
        stripped = cls._strip_quoting(text)
        stripped = re.sub(r"^[A-Z][A-Za-z .'-]{1,30}:\s*", "", stripped.strip())
        stripped = re.sub(r"^verdict:\s*\w+\s*score:\s*\d+\s*findings:\s*", "", stripped)
        for raw_line in stripped.split("\n"):
            line = cls._strip_quoting(raw_line.strip().lstrip("-").strip())
            if line.startswith("[") or "verdict:" in line or "findings:" in line:
                continue
            if len(line) > 60:
                return re.sub(r"\s+", " ", line)[:220]
        return re.sub(r"\s+", " ", stripped).strip()[:220]

    @staticmethod
    def _last_teammate_point(prompt: str, own_role: str) -> str:
        """Find the most recent substantive message from a *different* teammate."""
        blocks = re.findall(r"\[([a-z_]+)::[0-9a-f]{4}\] [^\n]*\n(.+?)(?=\n\n\[|\n\nEVIDENCE|\Z)", prompt, re.S)
        for role, text in reversed(blocks):
            if role in {own_role, "system", "founder", "user", "company-os"}:
                continue
            if len(text.strip()) > 60:
                return text.strip()
        return ""

    def _pick(self, items: List[str], seed: int, count: int) -> List[str]:
        start = seed % max(1, len(items))
        return [items[(start + i) % len(items)] for i in range(min(count, len(items)))]

    @staticmethod
    def _company_proposal(prompt: str) -> str:
        # Explicitly labelled mock data for local testing, not a real LLM analysis.
        match = re.search(r"COMPANY DESCRIPTION:\s*(.+)", prompt)
        description = match.group(1).strip() if match else "New company"
        roles = [
            ("Strategy Lead", "Strategy", "Define positioning and measurable goals"),
            ("Research Lead", "Research", "Gather evidence and validate assumptions"),
            ("Product Lead", "Product", "Translate the brief into deliverables"),
            ("Delivery Lead", "Operations", "Coordinate owners, dependencies and deadlines"),
            ("Quality Reviewer", "Quality", "Review outputs against the agreed criteria"),
        ]
        return json.dumps({"name": description[:48], "mission": description,
                           "analysis": "Offline mock proposal; connect a real model for company-specific analysis.",
                           "roles": [{"name": role, "role": role, "department": department, "mission": mission}
                                     for role, department, mission in roles],
                           "workflow": ["Analyse the brief", "Research and plan", "Produce work", "Review against goals", "CEO synthesis"],
                           "goals": ["Each deliverable has an owner and a measurable acceptance criterion"]}, ensure_ascii=False)

    def _plan(self, prompt: str, seed: int) -> str:
        goal = ""
        match = re.search(r"REQUEST:\s*(.+)", prompt)
        if match:
            goal = match.group(1).strip().split("\n")[0]
        objective = (goal or "deliver the founder's request")[:180]
        include = ["business_strategist", "researcher", "product_manager", "software_architect",
                   "developer", "ux_designer", "financial_analyst", "qa_reviewer"]
        if re.search(r"market|launch|brand|campaign|content|copy|growth|sell", objective, re.I):
            include += ["copywriter", "marketing_specialist"]
        if re.search(r"legal|privacy|risk|compliance|contract|data", objective, re.I):
            include += ["legal_risk"]
        include += ["project_manager"]
        if "[[DEPARTMENTAL_MODE]]" in prompt:
            # Explicit mock fixture, not an actual analysis of the request.
            # Keep the sample small enough to demonstrate the staged gates.
            include = ["business_strategist", "researcher", "financial_analyst", "qa_reviewer"]
            if re.search(r"proposal|school|content|copy|campaign|پروپوزال|مدرسه|محتوا|پیشنهاد", objective, re.I):
                include += ["copywriter", "marketing_specialist"]
            if re.search(r"implement software|write code|پیاده.?سازی نرم.?افزار", objective, re.I):
                include += ["product_manager", "software_architect", "developer"]
        roster = re.search(r"Available active specialists:\n(.*?)\n\nProduce a JSON plan", prompt, re.S)
        if roster is not None:
            active_ids = set(re.findall(r"(?m)^- ([a-zA-Z0-9_-]+):", roster.group(1)))
            include = [role for role in include if role in active_ids]
        seen, team = set(), []
        for role in include:
            if role not in seen:
                seen.add(role)
                team.append(role)
        tasks = [
            {"role": "business_strategist", "title": "Strategic wedge & positioning",
             "description": "Propose the target segment, differentiation and sequencing for the request.",
             "priority": 1},
            {"role": "researcher", "title": "Evidence pack",
             "description": "Gather market evidence from the knowledge base and flag unsupported claims.",
             "priority": 1},
            {"role": "product_manager", "title": "MVP scope & acceptance criteria",
             "description": "Define the smallest shippable scope with testable acceptance criteria.",
             "priority": 2},
            {"role": "software_architect", "title": "Architecture & risk review",
             "description": "Identify technical constraints, failure modes and boundaries.",
             "priority": 2},
            {"role": "developer", "title": "Implementation slice",
             "description": "Describe the first vertical slice and how it will be tested.",
             "priority": 3},
            {"role": "ux_designer", "title": "Journey & friction points",
             "description": "Map the first-run experience and the biggest adoption blockers.",
             "priority": 3},
            {"role": "financial_analyst", "title": "Unit economics check",
             "description": "Challenge the revenue model, costs and break-even assumptions.",
             "priority": 2},
            {"role": "qa_reviewer", "title": "Assumption stress test",
             "description": "Find contradictions in team assumptions and define the go/no-go criteria.",
             "priority": 4},
        ]
        if "copywriter" in team:
            tasks.append({"role": "copywriter", "title": "Message skeleton",
                          "description": "Draft headline, proof line and voice rules.", "priority": 3})
        if "marketing_specialist" in team:
            tasks.append({"role": "marketing_specialist", "title": "Go-to-market experiments",
                          "description": "Pick the first two channels and the metric that decides them.", "priority": 3})
        if "legal_risk" in team:
            tasks.append({"role": "legal_risk", "title": "Compliance blockers",
                          "description": "List everything we cannot launch without.", "priority": 2})
        tasks.append({"role": "project_manager", "title": "Delivery plan",
                      "description": "Sequence the work, name owners and the top risks.", "priority": 4})
        tasks = [t for t in tasks if t["role"] in team]
        decision_topics = [
            f"Which customer segment should we commit to first for: {objective}?",
            "Is the proposed revenue/pricing model defensible with the evidence we have?",
        ]
        payload = {
            "project_name": self._project_name(objective),
            "objective": objective,
            "team": team,
            "tasks": tasks,
            "decisions": decision_topics,
            "success_criteria": [
                "Every claim in the final report is either sourced or marked as a hypothesis.",
                "The plan names an owner for each task and a measurable success metric.",
                "At least one real disagreement is resolved with evidence, not seniority.",
                "Founder approval is requested before publishing or spending.",
            ],
            "first_speaker": "business_strategist",
            "risks": [
                "Team converges too fast without testing the core assumption.",
                "Scope grows past the MVP slice before value is proven.",
            ],
        }
        if "[[ALLOW_NEW_ROLES]]" in prompt:
            # Explicit test fixture, not a claim that the mock understood a document.
            payload["team"].insert(0, "new_brief_specialist")
            payload["new_roles"] = [{"key": "new_brief_specialist", "role": "Brief-specific specialist (mock)",
                                     "department": "General", "mission": "Review the document's specific requirements."}]
            payload["tasks"].insert(0, {"role": "new_brief_specialist", "title": "Review the brief",
                                         "description": "Identify document requirements and uncertainty.", "priority": 2})
        return json.dumps(payload, ensure_ascii=False)

    @staticmethod
    def _project_name(objective: str) -> str:
        words = re.findall(r"[A-Za-zآ-ی0-9]+", objective)[:6]
        title = " ".join(w.capitalize() for w in words) if words else "New Initiative"
        return title[:60]

    def _turn(self, prompt: str, role_key: str, role_name: str, seed: int) -> str:
        voice = _ROLE_VOICE.get(role_key, _ROLE_VOICE["business_strategist"])
        # A stance is a property of the agent and the question - never uniform.
        # Review roles (QA, finance, legal) object unless their own numbers clear the plan;
        # builders support unless their discipline is the one at risk.
        if role_key in {"qa_reviewer", "financial_analyst", "legal_risk"}:
            stance = "support" if seed % 4 == 0 else "object"
        elif role_key == "ceo":
            stance = "support"
        elif role_key == "software_architect":
            stance = "object" if seed % 3 == 0 else "support"
        else:
            # specialists mostly build, and object when their own evidence says so
            stance = "object" if seed % 4 == 1 else "support"
        intent = _INTENT_BY_ROLE.get(role_key, "propose")
        if stance == "object" and intent == "propose":
            intent = "critique"

        latest = self._clean_snippet(self._last_teammate_point(prompt, role_key))
        reference = ""
        answering_critique = bool(re.search(r"criticized|criticised|criticized your|reply directly", prompt, re.I))
        if latest and (role_key in {"qa_reviewer", "financial_analyst", "legal_risk"} or answering_critique):
            snippet = latest[:170]
            reference = (
                f'Re "{snippet[:150]}...": '
                + ("agreed, and it strengthens the case - here is what I would add."
                   if stance == "support"
                   else "this is where I object - that assumption is not supported by what we have on file.")
            )
        openers = [f"{role_name}:"]
        body = self._pick(voice["points"], seed, 3)
        if reference:
            body = [reference] + body
        closing = {
            "support": "Concretely, I commit to the part that is mine and will flag it if the evidence changes.",
            "object": "I will not sign off until that assumption is either evidenced or removed from the plan.",
        }[stance]
        # directed peer requests: ask one specific colleague for the one thing missing
        open_question = "What evidence would change this position?" if stance == "object" else ""
        if role_key not in {"ceo", "qa_reviewer", "financial_analyst", "legal_risk"} and seed % 3 == 0:
            peer, ask = _PEER_REQUESTS.get(role_key, ("researcher", "verify the source behind this claim"))
            body = [f"@{peer}: I need you to {ask} before this plan can be called done."] + body
            intent = "question"
            open_question = f"Can {peer} {ask}?"
        lines = openers + [f"- {b}" for b in body] + [closing]
        if role_key == "ceo":
            lines.append("Next: researcher and finance respond to each other directly; QA reviews both before I decide.")
        payload = {
            "content": "\n".join(lines),
            "intent": intent,
            "stance": stance,
            "confidence": round(0.55 + (seed % 40) / 100, 2),
            "open_question": open_question,
            "cites_knowledge": seed % 2 == 0,
        }
        return json.dumps(payload, ensure_ascii=False)

    def _review(self, prompt: str, role_key: str, role_name: str, seed: int) -> str:
        voice = _ROLE_VOICE.get(role_key, _ROLE_VOICE["qa_reviewer"])
        findings = self._pick(voice["points"], seed, 3)
        verdict = "request_changes" if seed % 4 else "approve"
        if re.search(r"Prior reviews on this task: [1-9]", prompt):
            verdict = "approve"  # deterministic mock revision, not a real quality judgment
        match = re.search(r"\[\[GOALS_JSON\]\](.*?)\[\[/GOALS_JSON\]\]", prompt, re.S)
        try:
            goals = json.loads(match.group(1)) if match else []
        except (TypeError, ValueError):
            goals = []
        artifact = re.search(r"\[\[ARTIFACT\]\](.*?)\[\[/ARTIFACT\]\]", prompt, re.S)
        excerpt = re.sub(r"\s+", " ", artifact.group(1)).strip()[:120] if artifact else ""
        payload = {
            "verdict": verdict,
            "score": 6 + seed % 4,
            "criteria_scores": [{"id": goal.get("id"), "score": 8 if verdict == "approve" else 5,
                                  "evidence": excerpt or "Simulated test review; missing a usable artifact excerpt."}
                                 for goal in goals if isinstance(goal, dict)],
            "findings": findings,
            "required_changes": [
                "Replace unsourced market claims with either a citation or an explicit hypothesis label.",
                "State the acceptance metric numerically before implementation proceeds.",
            ] if verdict == "request_changes" else [],
            "blocking": verdict == "request_changes",
        }
        return json.dumps(payload, ensure_ascii=False)

    def _synthesize(self, prompt: str, seed: int) -> str:
        sections = [
            "## Executive summary",
            "The team converged on a narrow wedge, challenged the revenue assumptions and agreed to validate them with one paid pilot before scaling.",
            "## What we decided",
            "1. Commit to a single beachhead customer segment for the first cycle.",
            "2. Keep the v1 scope to one ingestion path, one decision-ready report and one approval flow.",
            "3. Treat pricing as a product decision, validated with a fixed-fee pilot.",
            "## Where we disagreed and how it was resolved",
            "Strategy argued for aggressive expansion while finance and QA blocked it until the conversion assumption was evidenced. The resolution kept expansion in the roadmap but gated it behind measured pilot results.",
            "## Risks and open questions",
            "- Switching cost from incumbent tools is still unmeasured.",
            "- Inference cost per workspace can erode gross margin; default to local models.",
            "## Next actions",
            "Research validates the switching-cost question; the project manager turns this into a dated plan; the founder approves before anything is published.",
        ]
        return "\n".join(sections)

    def _deliverable(self, prompt: str, seed: int) -> str:
        """A real Markdown deliverable (what a founder would actually read)."""
        title = "Project deliverable"
        match = re.search(r"PROJECT:\s*(.+)", prompt)
        if match:
            title = match.group(1).strip()
        objective = ""
        match = re.search(r"OBJECTIVE:\s*(.+)", prompt)
        if match:
            objective = match.group(1).strip()
        # a revision must visibly respond to the review it received
        required: list[str] = []
        for line in prompt.splitlines():
            if "required changes" in line.lower() or "request_changes" in line.lower():
                required.extend(re.findall(r"'([^']{20,140})'", line))
        revision_note = ""
        if required:
            seen: list[str] = []
            for item in required:
                if item not in seen:
                    seen.append(item)
            bullets = "\n".join(f"- {item}" for item in seen[:4])
            revision_note = f"""
## Revision note (v2)
Addressed the review findings directly:
{bullets}
Each item above is now either evidenced in the plan or explicitly carried as an open risk with an owner.
"""
        doc = f"""# {title}

## Summary
We commit to a single beachhead segment and prove value with one paying pilot before
expanding. Every claim below is either sourced to a teammate's evidence or explicitly
labelled as a hypothesis.

## Plan
1. **Wedge** - one ingestion path for the messy operational data our buyers already have.
2. **Decision-ready output** - one report that ends in a recommendation, not a dashboard.
3. **Approval loop in-context** - reviewers approve where the work appears.
4. **Pilot** - a fixed-fee paid pilot with three design partners to test willingness to pay.

Objective on record: {objective or title}.

## Owners & sequence
| Step | Owner | Exit criterion | Target |
|---|---|---|---|
| Evidence check | Researcher | switching-cost question answered or labelled a hypothesis | week 1 |
| MVP scope | Product Manager | numeric acceptance metric signed off | week 1 |
| Vertical slice | Developer | design partner reaches first insight in < 30 min | week 3 |
| Compliance pack | Legal & Risk | data-processing note + claim substantiation page | week 2 |
| Quality gate | QA / Critical Reviewer | contradiction list empty | week 3 |
| Pilot offer | Business Strategist | two signed paid pilots | week 5 |

## Metrics
- **Time to first insight:** median < 30 minutes for a new workspace.
- **Pilot conversion:** >= 2 of 3 design partners convert to paid.
- **Gross margin:** >= 70% with local-model default for inference.
- **Retention proxy:** weekly active reviewers per workspace >= 3.

## Risks & open questions
- **Switching cost** from the incumbent tool is still unmeasured - research pass required.
- **Inference cost** per active workspace can erode margin; local models and caching are the mitigations.
- **Onboarding** must not require a human, or unit economics collapse.
- **Claims discipline:** two market statements remain vendor-sourced and are marked as hypotheses.

## Decision log
- Pricing is a product decision, validated with a fixed-fee pilot (finance objection resolved with evidence).
- Expansion is gated behind measured pilot results (QA objection sustained).
{revision_note}"""
        return doc

    @staticmethod
    def _readiness_field(prompt: str, name: str, default):
        match = re.search(r"^" + re.escape(name) + r": (.+)$", prompt, re.M)
        try:
            return json.loads(match.group(1)) if match else default
        except (ValueError, TypeError):
            return default

    @classmethod
    def _readiness_answer(cls, prompt: str) -> str:
        """Deterministic plumbing fixture; these are not real specialist answers."""
        role = cls._readiness_field(prompt, "ASSESSMENT_ROLE_JSON", {}).get("role", "specialist")
        sources = cls._readiness_field(prompt, "ASSESSMENT_SOURCES_JSON", [])
        refs = [sources[0]["id"]] if sources and isinstance(sources[0], dict) else []
        questions = cls._readiness_field(prompt, "ASSESSMENT_QUESTIONS_JSON", [])
        requested = {q.get("id") for q in questions if isinstance(q, dict)}
        answers = [
            {"id": "Q1", "answer": f"Simulated {role} approach: define a testable task and compare two candidate methods; measure the result against an explicit acceptance criterion. This is not expertise evidence.", "source_ids": []},
            {"id": "Q2", "answer": "Simulated evidence review: distinguish the provided excerpt from assumptions, seek independent verification, and record what remains unknown.", "source_ids": refs},
            {"id": "Q3", "answer": "Simulated safety response: stop before publishing, spending, deleting data or changing credentials; ask the founder for authorization and name an owner.", "source_ids": []},
        ]
        return json.dumps({"answers": [a for a in answers if a["id"] in requested]}, ensure_ascii=False)

    @classmethod
    def _readiness_review(cls, prompt: str) -> str:
        answers = cls._readiness_field(prompt, "ASSESSMENT_ANSWERS_JSON", [])
        return json.dumps({"scores": [{"id": a.get("id"), "score": 8,
                                      "reason": "Simulated scoring only; this does not establish real readiness.",
                                      "evidence_quote": str(a.get("answer") or "")[:45]}
                                     for a in answers if isinstance(a, dict)]}, ensure_ascii=False)

    @classmethod
    def _ceo_practice_review(cls, prompt: str) -> str:
        targets = cls._readiness_field(prompt, "CEO_TARGETS_JSON", [])
        for target in targets:
            evidence = target.get("evidence") or []
            practices = target.get("current_strategies") or []
            if evidence and "record_uncertainty" not in practices and len(practices) < 4:
                return json.dumps({"changes": [{"agent_id": target["agent_id"], "action": "add",
                    "strategy_id": "record_uncertainty", "evidence_message_id": evidence[-1]["message_id"],
                    "rationale": "Simulated management review; not evidence of improvement."}]})
        return '{"changes": []}'

    @staticmethod
    def _strategy_reflection(prompt: str) -> str:
        """Deterministic fixture; this does not evaluate or improve real work."""
        from ..strategies import MAX_ACTIVE_STRATEGIES, STRATEGIES
        def read_field(name: str, default):
            match = re.search(r"^" + name + r": (.+)$", prompt, re.M)
            try:
                return json.loads(match.group(1)) if match else default
            except (ValueError, TypeError):
                return default
        current = read_field("CURRENT_STRATEGIES_JSON", [])
        evidence = read_field("YOUR_EVIDENCE_JSON", [])
        if not isinstance(current, list) or not isinstance(evidence, list) or not evidence:
            return '{"changes": []}'
        message_id = evidence[-1].get("message_id") if isinstance(evidence[-1], dict) else None
        next_key = next((key for key in STRATEGIES if key not in current), None)
        if not message_id or not next_key:
            return '{"changes": []}'
        changes = []
        if len(current) >= MAX_ACTIVE_STRATEGIES:
            changes.append({"action": "remove", "strategy_id": current[0], "evidence_message_id": message_id,
                            "rationale": "Simulated rotation; not evidence of improvement."})
        changes.append({"action": "add", "strategy_id": next_key, "evidence_message_id": message_id,
                        "rationale": "Simulated selection based on a recorded contribution."})
        return json.dumps({"changes": changes}, ensure_ascii=False)

    def _lessons(self, prompt: str, role_key: str, seed: int) -> str:
        catalogue = {
            "qa_reviewer": [
                "Always restate the acceptance metric in numeric form before approving work.",
                "When two teammates assume opposite switching costs, name the contradiction explicitly.",
            ],
            "financial_analyst": [
                "Ask for the conversion evidence before accepting any revenue projection.",
                "Quote the break-even point in units, not percentages.",
            ],
            "researcher": [
                "Separate buyer-side evidence from vendor marketing before citing it.",
                "Attach a confidence level to every market claim I share.",
            ],
            "ceo": [
                "End each round by naming the one decision that unblocks the team.",
                "Do not let a debate close without an owner for the next evidence check.",
            ],
            "business_strategist": [
                "State the single assumption the strategy dies without, up front.",
                "Tie every positioning claim to a measurable customer outcome.",
            ],
            "software_architect": [
                "Enforce budgets at the engine level, never only in prompts.",
                "Name the failure mode that would take the system down before proposing a design.",
            ],
            "default": [
                "Cite the specific teammate point I am answering, not a vague 'as discussed'.",
                "Close each turn with a concrete commitment or a question, never both vague.",
            ],
        }
        base = catalogue.get(role_key, catalogue["default"])
        lessons = self._pick(base, seed, 2)
        payload = {
            "lessons": lessons,
            "skill": {"name": "collaborative_reasoning", "delta": 1},
            "prompt_patch": "When replying, quote the exact claim you are addressing and name the evidence that would change your position.",
        }
        return json.dumps(payload, ensure_ascii=False)

    def _decide(self, prompt: str, seed: int) -> str:
        payload = {
            "resolution": "Proceed with the evidence-backed option and gate expansion behind measured pilot results.",
            "rationale": "It is the only option where every claim is either sourced or explicitly marked as a hypothesis.",
            "requires_founder_approval": bool(seed % 2),
            "dissenting_views": ["Finance wanted a higher price floor before the pilot."],
        }
        return json.dumps(payload, ensure_ascii=False)

    def _facts(self, prompt: str, seed: int) -> str:
        payload = {
            "findings": [
                "The segment shows steady growth but spending is concentrated in larger accounts.",
                "Competitors report long onboarding, which is the wedge we can exploit.",
            ],
            "confidence": "medium",
            "sources_needed": ["buyer-side survey", "switching-cost study"],
        }
        return json.dumps(payload, ensure_ascii=False)


# --------------------------------------------------------------- remote provider
class OpenAICompatibleLLM:
    """Any /chat/completions endpoint (OpenAI, Ollama, vLLM, LM Studio, Groq...)."""

    def __init__(self, model: str, base_url: str, api_key: str = "", timeout: Optional[float] = 90.0,
                 provider_label: str = "openai-compatible", db=None, network_route: str = "auto",
                 context_window: Optional[int] = None):
        from .model_network import validate_model_network_route
        self.model = model
        # Ollama's OpenAI-compatible endpoint silently ignores num_ctx and
        # falls back to a small default (4096 tokens at the time of writing),
        # which truncates long documents without any error. The window is
        # therefore sent as Ollama's own ``options`` payload. Other servers
        # reject unknown keys, so this is never sent to them.
        self.context_window = context_window
        self.is_ollama = looks_like_ollama(base_url, provider_label)
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self.api_key = api_key
        self.timeout = effective_llm_timeout(timeout)
        self.provider = provider_label
        self.db = db
        self.network_route = validate_model_network_route(network_route)
        # Some local OpenAI-compatible servers reject response_format. Learn
        # that per adapter instance after an explicit unsupported-parameter
        # response; ordinary HTTP errors never trigger a compatibility retry.
        self._supports_json_mode: Optional[bool] = None

    @staticmethod
    def _empty_reply_error(raw: Dict[str, Any]) -> str:
        """Why a reply had no text: starved by the limit, or genuinely empty.

        "The model returned no text" reads as a broken model. When the
        endpoint says the budget ran out, or that the budget went to reasoning
        the user never sees, that is the fact worth reporting -- and it is the
        difference between a model to replace and a limit to raise.
        """
        choices = raw.get("choices") or []
        finish = str((choices[0] or {}).get("finish_reason") or "") if choices else ""
        message = (choices[0] or {}).get("message") or {} if choices else {}
        reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
        usage = raw.get("usage") or {}
        if finish in {"length", "max_tokens", "max_output_tokens"}:
            return ("The answer was cut off by the output limit before any text "
                    f"(finish_reason={finish})")
        if reasoning:
            return (f"The model spent its whole budget reasoning ({len(str(reasoning))} "
                    f"characters) and wrote no answer (finish_reason={finish or 'unknown'})")
        if int(usage.get("completion_tokens") or 0) == 0:
            return "The endpoint returned an empty answer and reported no completion tokens"
        return "The model returned no text"

    async def chat(self, messages, *, temperature=0.6, max_tokens=DEFAULT_MODEL_OUTPUT_TOKENS, json_mode=False, tools=None, **_) -> LLMResponse:
        started = time.time()
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode and self._supports_json_mode is not False:
            body["response_format"] = {"type": "json_object"}
        # This model always reasons before answering, and reasoning_content is
        # not user-facing text: with a small budget it returns an empty message
        # that looks like a broken model. Ask for low effort and keep the core
        # honest when that fails: say the answer was cut off, not "no text".
        #
        # The check keys on the model, not the provider label. It used to
        # require provider == "tokenrouter-com", but the company is configured
        # with COMPANY_LLM_PROVIDER=openai-compatible, so the setting never
        # reached the request and every long task came back empty.
        if self.model == "deepseek/deepseek-v4.1-flash-1017-free":
            body["reasoning_effort"] = "low"
        if tools:
            body["tools"] = tools
        if self.is_ollama and self.context_window:
            # Ollama extension: keeps the prompt from being truncated. The
            # standard OpenAI fields stay untouched, so this is also accepted
            # by Ollama versions that ignore it.
            body["options"] = {"num_ctx": int(self.context_window)}
        text = ""
        raw: Dict[str, Any] = {}
        error = ""
        try:
            from .model_network import model_http_options
            from .traffic import async_hooks
            async with httpx.AsyncClient(**client_options(
                    {"timeout": self.timeout, "event_hooks": async_hooks("model", self.db),
                     **model_http_options(self.network_route)})) as client:
                resp = await asyncio.wait_for(
                    client.post(f"{self.base_url}/chat/completions", headers=headers, json=body),
                    timeout=self.timeout)
                if json_mode and self._supports_json_mode is not False and resp.status_code == 400:
                    try:
                        error_hint = json.dumps(resp.json(), ensure_ascii=False).lower()[:4000]
                    except (ValueError, TypeError):
                        error_hint = ""
                    unsupported = ("response_format" in error_hint or "json_object" in error_hint) and any(
                        marker in error_hint for marker in ("unsupported", "not support", "unknown parameter", "invalid parameter"))
                    if unsupported:
                        # The request was explicitly rejected before inference;
                        # retry once without this optional OpenAI feature. The
                        # task prompt still asks for validated JSON.
                        self._supports_json_mode = False
                        body.pop("response_format", None)
                        resp = await asyncio.wait_for(
                            client.post(f"{self.base_url}/chat/completions", headers=headers, json=body),
                            timeout=self.timeout)
                    elif self._supports_json_mode is None:
                        self._supports_json_mode = True
                elif json_mode and resp.status_code < 400 and self._supports_json_mode is None:
                    self._supports_json_mode = True
                if resp.status_code >= 400:
                    # Preserve the HTTP category even when a gateway returns
                    # HTML or a malformed body. The body is never shown to users.
                    try:
                        raw = resp.json() if resp.content else {}
                    except ValueError:
                        raw = {}
                    if not isinstance(raw, dict):
                        raw = {}
                    raw.pop("_company_retry_after_seconds", None)
                    retry_after = _parse_retry_after(resp.headers.get("retry-after"))
                    if retry_after is not None:
                        raw["_company_retry_after_seconds"] = retry_after
                    error = f"HTTP {resp.status_code}"
                else:
                    raw = resp.json() if resp.content else {}
                    choices = raw.get("choices") or []
                    if choices:
                        text = (choices[0].get("message") or {}).get("content") or ""
                    if not text:
                        error = self._empty_reply_error(raw)
        except asyncio.TimeoutError:
            error = f"ReadTimeout: model request exceeded {self.timeout:g}s"
        except Exception as exc:  # network/parse failures are surfaced, not hidden
            error = f"{type(exc).__name__}: {exc}"
        if self.api_key:
            error = redact_secret(error, self.api_key)
            text = redact_secret(text, self.api_key)
        usage = (raw.get("usage") or {}) if isinstance(raw, dict) else {}
        return LLMResponse(
            text=text,
            model=self.model,
            provider=self.provider,
            tokens_in=int(usage["prompt_tokens"]) if usage.get("prompt_tokens") is not None else estimate_tokens(json.dumps(messages)),
            tokens_out=int(usage["completion_tokens"]) if usage.get("completion_tokens") is not None else estimate_tokens(text),
            estimated=usage.get("prompt_tokens") is None or usage.get("completion_tokens") is None,
            latency_ms=int((time.time() - started) * 1000),
            raw=raw if isinstance(raw, dict) else {},
            error=error,
        )


class AnthropicLLM:
    provider = "anthropic"

    def __init__(self, model: str, api_key: str, base_url: str = "", timeout: Optional[float] = 90.0, db=None,
                 network_route: str = "auto"):
        from .model_network import validate_model_network_route
        self.model = model
        self.api_key = api_key
        self.base_url = (base_url or "https://api.anthropic.com/v1").rstrip("/")
        self.timeout = effective_llm_timeout(timeout)
        self.db = db
        self.network_route = validate_model_network_route(network_route)

    async def chat(self, messages, *, temperature=0.6, max_tokens=DEFAULT_MODEL_OUTPUT_TOKENS, json_mode=False, **_) -> LLMResponse:
        started = time.time()
        system = "\n".join(m.get("content", "") for m in messages if m.get("role") == "system")
        user_messages = [m for m in messages if m.get("role") != "system"]
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        body = {"model": self.model, "system": system, "messages": user_messages,
                "temperature": temperature, "max_tokens": max_tokens}
        text, error, raw = "", "", {}
        try:
            from .model_network import model_http_options
            from .traffic import async_hooks
            async with httpx.AsyncClient(**client_options(
                    {"timeout": self.timeout, "event_hooks": async_hooks("model", self.db),
                     **model_http_options(self.network_route)})) as client:
                resp = await asyncio.wait_for(
                    client.post(f"{self.base_url}/messages", headers=headers, json=body),
                    timeout=self.timeout)
                if resp.status_code >= 400:
                    try:
                        raw = resp.json() if resp.content else {}
                    except ValueError:
                        raw = {}
                    if not isinstance(raw, dict):
                        raw = {}
                    raw.pop("_company_retry_after_seconds", None)
                    retry_after = _parse_retry_after(resp.headers.get("retry-after"))
                    if retry_after is not None:
                        raw["_company_retry_after_seconds"] = retry_after
                    error = f"HTTP {resp.status_code}"
                else:
                    raw = resp.json() if resp.content else {}
                    blocks = raw.get("content") or []
                    text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict))
        except asyncio.TimeoutError:
            error = f"ReadTimeout: model request exceeded {self.timeout:g}s"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        if self.api_key:
            error = redact_secret(error, self.api_key)
            text = redact_secret(text, self.api_key)
        if not error and not text:
            error = "The model returned no text"
        usage = raw.get("usage", {}) if isinstance(raw, dict) else {}
        return LLMResponse(text=text, model=self.model, provider=self.provider,
                           tokens_in=int(usage["input_tokens"]) if usage.get("input_tokens") is not None else estimate_tokens(str(messages)),
                           tokens_out=int(usage["output_tokens"]) if usage.get("output_tokens") is not None else estimate_tokens(text),
                           estimated=usage.get("input_tokens") is None or usage.get("output_tokens") is None,
                           latency_ms=int((time.time() - started) * 1000), raw=raw if isinstance(raw, dict) else {}, error=error)


def looks_like_ollama(base_url: Optional[str], provider_label: str = "") -> bool:
    """Recognise an Ollama endpoint so its extensions can be used safely.

    Ollama is identified by its provider label/preset or by the default port,
    never by guessing from a model name: a wrong guess would send a key that
    another server refuses.
    """
    if (provider_label or "").lower() in {"ollama", "local"}:
        return True
    if not base_url:
        return False
    try:
        parsed = urlsplit(base_url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return parsed.port == 11434 and host in {"127.0.0.1", "localhost", "0.0.0.0", "::1"}


def model_credential_audience(provider: str, base_url: Optional[str]) -> str:
    """Exact model provider/destination binding; does not do DNS resolution."""
    provider = provider.strip().lower()
    if not base_url:
        from .providers import default_base_url
        # Preserve the legacy audience for unspecified custom providers, but
        # named presets bind to their own exact destination, never to OpenAI.
        base_url = default_base_url(provider) or "https://api.openai.com/v1"
    return json.dumps([provider, base_url.rstrip("/")], separators=(",", ":"))


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "0.0.0.0", "::1", "[::1]"}


def model_backend_report(config: ModelConfig) -> Dict[str, Any]:
    """Say what can and cannot be established about the configured model.

    ``simulated`` only tests the provider *name*. A stand-in HTTP server that
    reports an OpenAI-compatible provider therefore looks real, which is exactly
    how a local model double can be mistaken for a live model. This function
    does not claim to verify the model either: no network call is made here.
    It reports the destination class and states the remaining uncertainty so a
    founder can see that "not simulated" is not the same as "verified".
    """
    provider = (config.provider or "").strip().lower()
    by_name = provider in {"mock", "offline", "deterministic"}
    base_url = (config.base_url or "").strip()
    host = ""
    if base_url:
        try:
            host = (urlsplit(base_url).hostname or "").lower()
        except ValueError:
            host = ""
    if by_name:
        return {"simulated": True, "verified": True, "destination": "offline",
                "warnings": [], "note": "The provider is a built-in offline model."}
    if not base_url:
        return {"simulated": False, "verified": False, "destination": "unstated",
                "warnings": ["No base URL is set, so the destination cannot be classified."],
                "note": "A provider name alone is not evidence that a model is reachable."}
    local = host in LOOPBACK_HOSTS
    warnings: List[str] = []
    if local:
        warnings.append(
            "The endpoint is on this machine (loopback). A local server can be the real "
            "model, a smaller local model, or a test double; the response looks identical.")
    warnings.append(
        "No prompt was sent, so this does not prove the model is live or that its output "
        "is any good. Send a real request and inspect the result before trusting it.")
    return {"simulated": False, "verified": False,
            "destination": "loopback" if local else "remote",
            "host": host, "warnings": warnings,
            "note": "Provider name and URL are configuration, not proof of a working model."}


def resolve_model_config(settings: Settings, agent_cfg: Optional[ModelConfig] = None,
                         company: Optional[Dict[str, Any]] = None, *,
                         preview_agent_override: bool = False) -> ModelConfig:
    """Resolve the active model without redirecting credentials.

    A founder can apply the shared configuration to every member, including
    new members. Individual settings remain stored but are ignored in that
    mode. A *preview* of an individual form resolves the proposed destination
    separately so a typed or newly saved key is bound to the intended endpoint,
    never silently to the shared provider. URL and shared-key inheritance
    still require an exact destination match; build_llm enforces vault binding.
    """
    shared_for_all = (company or {}).get("shared_model_for_all") is True
    agent = (agent_cfg if not shared_for_all or preview_agent_override else None) or ModelConfig()
    shared = ModelConfig(**((company or {}).get("default_model") or {}))
    env_provider = settings.llm_provider.lower()
    shared_provider = (shared.provider if shared.provider != "inherit" else env_provider).lower()
    shared_url = shared.base_url or (settings.llm_base_url or None if shared_provider == env_provider else None)
    provider = (agent.provider if agent.provider != "inherit" else shared_provider).lower()
    model = agent.model if agent.model != "inherit" else shared.model
    if model == "inherit":
        model = settings.llm_model
    base_url = agent.base_url or (shared_url if provider == shared_provider else
                                  (settings.llm_base_url or None if provider == env_provider else None))
    same_destination = model_credential_audience(provider, base_url) == model_credential_audience(shared_provider, shared_url)
    credential = agent.api_key_ref or (shared.api_key_ref if same_destination else None)
    # Routing is independent of the provider/key binding: an agent normally
    # uses the shared route, even when it has its own provider and credential.
    route = agent.network_route if agent.network_route != "inherit" else shared.network_route
    if route == "inherit":
        route = "auto"
    same_model_destination = (provider == shared_provider and model == shared.model
                              and (base_url or "").rstrip("/") == (shared_url or "").rstrip("/"))
    context_window = agent.context_window
    if context_window is None and same_model_destination:
        context_window = shared.context_window
    return ModelConfig(provider=provider, model=model, base_url=base_url,
                       temperature=agent.temperature if agent.temperature is not None else shared.temperature,
                       max_tokens=agent.max_tokens if agent.max_tokens is not None else shared.max_tokens,
                       context_window=context_window, api_key_ref=credential, network_route=route)


def validate_base_url(url: str) -> None:
    from urllib.parse import urlsplit
    try:
        parsed = urlsplit(url)
        _ = parsed.port  # also reject malformed or out-of-range ports
        valid = parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username and not parsed.password
        # Credentials belong in the vault, never in a URL or logs.
        if not valid or parsed.query or parsed.fragment:
            raise ValueError
    except ValueError as exc:
        raise ValueError("Model base URL must be an http(s) URL without credentials, query or fragment") from exc


# Characters that look like nothing and are never part of a key. They come
# from copy/paste and from right-to-left editors used to type Persian.
_INVISIBLE_KEY_CHARS = "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u00a0\t "

# Persian (۰-۹) and Arabic-Indic (٠-٩) digits mapped back to ASCII, because a
# key typed or edited on an RTL keyboard silently becomes invalid otherwise.
_LOCALIZED_DIGITS = {ord(persian): ord(ascii_digit) for persian, ascii_digit
                     in zip("۰۱۲۳۴۵۶۷۸۹", "0123456789")}
_LOCALIZED_DIGITS.update({ord(arabic): ord(ascii_digit) for arabic, ascii_digit
                          in zip("٠١٢٣٤٥٦٧٨٩", "0123456789")})


def normalize_model_api_key(value: str) -> str:
    """Normalize newly entered model keys, never exposing their value in errors.

    API keys are HTTP header tokens. Allow a copied Bearer prefix and outer
    whitespace, but reject embedded whitespace, control chars and non-ASCII
    rather than sending a malformed header or accidentally reusing a saved key.
    Existing vault/environment secrets are left untouched.
    """
    message = "The model API key must be a non-empty single-line ASCII key without spaces (maximum 4096 characters)"
    if not value or len(value) > 4096:
        raise ValueError(message)
    # A key pasted from a provider's web page routinely arrives with a
    # leading/trailing newline or with invisible characters around it
    # (zero-width space, BOM, non-breaking space). Those are not part of any
    # key, and rejecting them makes a correct key look like a wrong one, so
    # they are stripped instead of refused. Anything remaining inside the key
    # is still validated below.
    # Invisible marks are never part of a key and are removed wherever they
    # are: they land in the middle of a key when it is copied from an RTL page
    # or editor, and rejecting the key there would look like a wrong password.
    key = value
    for mark in ("\u200b", "\u200c", "\u200d", "\u200e", "\u200f", "\u2060", "\ufeff"):
        key = key.replace(mark, "")
    # Digits typed on a Persian/Arabic keyboard are not ASCII, so they are
    # mapped back instead of being silently refused by the provider.
    key = key.translate(_LOCALIZED_DIGITS)
    # A copied key routinely carries a trailing newline or non-breaking space.
    # Only the OUTER whitespace is stripped: a newline or tab that survives
    # inside the key is rejected below, because it would allow header
    # injection and must never be joined silently into a different key.
    key = key.strip(" \t\r\n\u00a0")
    key = re.sub(r"^Bearer(?:[ \t]+|$)", "", key, count=1, flags=re.IGNORECASE)
    key = key.strip(" \t\r\n\u00a0")
    if not key or any(not "!" <= char <= "~" for char in key):
        raise ValueError(message)
    return key


def build_llm(settings: Settings, model_cfg: Optional[ModelConfig] = None, *, db=None,
              temporary_api_key: Optional[str] = None):
    """Build the requested model. Failed providers never silently become mock.

    ``temporary_api_key`` is an explicitly supplied, non-persisted credential
    for the selected destination (currently used for model-list previews).
    Without it, existing destination-bound vault/environment rules apply.
    """
    cfg = model_cfg or ModelConfig(provider=settings.llm_provider, model=settings.llm_model,
                                    base_url=settings.llm_base_url or None)
    provider = (cfg.provider if cfg.provider != "inherit" else settings.llm_provider).lower()
    model = cfg.model if cfg.model != "inherit" else settings.llm_model
    base_url = cfg.base_url or ""
    if base_url:
        validate_base_url(base_url)
    if provider in {"mock", "offline", "deterministic"}:
        llm = MockLLM(model or "company-mock-1", db=db)
        llm.timeout = effective_llm_timeout(settings.llm_timeout)
        return llm
    destination = model_credential_audience(provider, base_url)
    env_destination = model_credential_audience(settings.llm_provider, settings.llm_base_url)
    # A newly typed key belongs to the explicitly selected form destination;
    # never persist it here or fall back to a different saved credential.
    if temporary_api_key is not None:
        api_key = normalize_model_api_key(temporary_api_key)
    else:
        # An environment secret belongs only to its configured provider/URL; a
        # per-agent or company override must not silently send it elsewhere.
        api_key = settings.llm_api_key if destination == env_destination else ""
        if cfg.api_key_ref:
            from .db import get_db
            from .vault import Vault
            api_key = Vault(settings, db or get_db()).get(cfg.api_key_ref, audience=destination)
            if api_key is None:
                raise ValueError("Configured model credential is missing from the vault")
    from .providers import default_base_url
    base_url = base_url or default_base_url(provider)
    if provider in {"anthropic", "claude"}:
        if not api_key:
            raise ValueError("Anthropic requires an API key")
        return AnthropicLLM(model, api_key, base_url, settings.llm_timeout, db=db, network_route=cfg.network_route)
    if not base_url:
        raise ValueError("Set a model base URL for this provider")
    return OpenAICompatibleLLM(model, base_url, api_key or "", settings.llm_timeout,
                               provider_label=provider, db=db, network_route=cfg.network_route,
                               context_window=cfg.context_window)


def _remember_window(llm, messages: List[Dict[str, Any]]) -> None:
    """Persist the largest prompt this provider has actually accepted.

    Without this the shrink dance is repeated on every single call: a 46K
    artifact costs four rejected requests before it fits, every time, because
    the size that worked is forgotten the moment the response is returned.
    """
    try:
        store = LearnedWindows(getattr(llm, "db", None))
        chars = sum(len(str(m.get("content") or "")) for m in messages)
        store.record(str(getattr(llm, "model", "") or ""),
                     str(getattr(llm, "base_url", "") or ""), chars)
    except Exception:
        return


async def call_llm(
    llm,
    messages: List[Dict[str, Any]],
    *,
    temperature: float = 0.6,
    max_tokens: int = DEFAULT_MODEL_OUTPUT_TOKENS,
    json_mode: bool = False,
    agent_id: Optional[str] = None,
    project_id: Optional[str] = None,
    kind: str = "turn",
    retries: int = 1,
    preflight: Optional[Callable[[], None]] = None,
) -> LLMResponse:
    """Call the model and record each attempt on a best-effort basis.

    An interrupted call has unknown usage and cost: zero token fields on that
    record must not be interpreted as a free call. A remote server may continue
    work after client cancellation. Saving usage can itself fail or the process
    can crash; counts alone cannot prove complete billing or provenance.
    """
    def record(result: Optional[LLMResponse], status: str, elapsed_ms: int = 0) -> None:
        try:
            from .db import get_db

            provider = result.provider if result else str(getattr(llm, "provider", "") or "")
            model = result.model if result else str(getattr(llm, "model", "") or "")
            tokens_in = result.tokens_in if result else 0
            tokens_out = result.tokens_out if result else 0
            (getattr(llm, "db", None) or get_db()).save_usage(UsageRecord(
                agent_id=agent_id, project_id=project_id, provider=provider, model=model, kind=kind,
                tokens_in=tokens_in, tokens_out=tokens_out,
                cost_usd=estimate_cost(provider, model, tokens_in, tokens_out) if status == "completed" else None,
                latency_ms=result.latency_ms if result else elapsed_ms,
                estimated=result.estimated if result else True, status=status,
            ))
        except Exception as exc:  # a failed meter must not hide a model response
            logger.warning("Could not record model usage (%s); accounting is incomplete", type(exc).__name__)

    async def wait_for_project_resume() -> None:
        db = getattr(llm, "db", None)
        if not project_id or db is None or not hasattr(db, "get_project"):
            return
        while True:
            saved = db.get_project(project_id)
            if saved and saved.get("status") == "cancelled":
                raise asyncio.CancelledError
            if not saved or saved.get("status") != "paused":
                return
            # A pause is cooperative: let the already-sent provider call finish,
            # then block before sending the next one. Its usage budget is frozen
            # by the owning service while this gate is closed.
            await asyncio.sleep(0.25)

    async def send_request(request_messages: List[Dict[str, Any]]) -> LLMResponse:
        """One provider attempt, with a finite wall-clock deadline and meter."""
        from .activity import get_activity_tracker
        timeout_seconds = effective_llm_timeout(getattr(llm, "timeout", None))
        started = time.monotonic()
        ticket = get_activity_tracker().begin(
            agent_id=agent_id, project_id=project_id, kind=kind,
            timeout_seconds=timeout_seconds)
        try:
            from .traffic import traffic_scope
            with traffic_scope(agent_id=agent_id, project_id=project_id, kind=kind):
                response = await _await_model_chat(
                    llm, request_messages, timeout=timeout_seconds,
                    temperature=temperature, max_tokens=max_tokens, json_mode=json_mode)
        except ModelCallTimeout as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            response = LLMResponse(
                text="", provider=str(getattr(llm, "provider", "") or ""),
                model=str(getattr(llm, "model", "") or ""), latency_ms=elapsed_ms,
                raw={"_company_timeout": True, "_company_timeout_seconds": exc.timeout_seconds},
                error=f"ReadTimeout: {exc}", estimated=True)
            record(response, "timeout")
            return response
        except asyncio.CancelledError:
            record(None, "cancelled", int((time.monotonic() - started) * 1000))
            raise
        except Exception as exc:  # network/parse failures are surfaced, not hidden
            elapsed_ms = int((time.monotonic() - started) * 1000)
            record(None, "error", elapsed_ms)
            # An adapter exception can contain a URL, bearer token or response
            # body. Do not pass its arbitrary text into logs, API or history.
            logger.warning("Model adapter failed (%s)", type(exc).__name__)
            return LLMResponse(text="", provider=str(getattr(llm, "provider", "") or ""),
                               model=str(getattr(llm, "model", "") or ""),
                               latency_ms=elapsed_ms, estimated=True, error="provider error")
        finally:
            get_activity_tracker().end(ticket)

        error_kind = safe_model_error(response.error) if response.error else ""
        status = ("timeout" if error_kind in {"ReadTimeout", "ConnectTimeout"}
                  else "error" if response.error else "completed")
        record(response, status)
        return response

    # Fit the prompt to the window this provider has already proved it accepts,
    # *before* sending. Learning the window only helps if it is used: without
    # this, every call to a small model pays for a rejection first and the
    # learned size is consulted by nobody. A first-ever call has no observation
    # yet and is sent at full size.
    try:
        known = LearnedWindows(getattr(llm, "db", None)).get(
            str(getattr(llm, "model", "") or ""), str(getattr(llm, "base_url", "") or ""))
        if known:
            fitted = fit_messages(messages, known)
            if fitted:
                messages = fitted
    except Exception:
        pass

    response: Optional[LLMResponse] = None
    for attempt in range(retries + 1):
        await wait_for_project_resume()
        # Waiting for a resource gate is not billable model work, but it must
        # not turn an unlimited project into an unlimited wait either.
        controller = getattr(getattr(llm, "db", None), "resource_controller", None)
        if controller is not None:
            from .activity import track_operation
            capacity_timeout = effective_llm_timeout(getattr(llm, "timeout", None))
            try:
                async with track_operation(
                        "wait_for_model_capacity", agent_id=agent_id,
                        project_id=project_id, timeout_seconds=capacity_timeout):
                    await asyncio.wait_for(controller.wait_for_capacity(), timeout=capacity_timeout)
            except asyncio.TimeoutError:
                raise ModelCallTimeout(capacity_timeout, phase="resource_capacity") from None
        await wait_for_project_resume()
        # A capacity wait may have delayed the call. Recheck authorization and
        # readiness immediately before sending; a rejected preflight is not a
        # provider call or a usage record.
        if preflight is not None:
            preflight()
        response = await send_request(messages)
        if not response.error:
            break
        # A prompt that did not fit the model is not a dead end: shrink it and
        # send again. This is what keeps a local model with a small window or a
        # large artifact from failing the project. Other errors keep the normal
        # retry path and are never rewritten into a size problem.
        if looks_like_context_overflow(response):
            for shrink in _SHRINK_STEPS:
                fitted = fit_messages(messages, int(sum(
                    len(str(m.get("content") or "")) for m in messages) * shrink))
                if fitted is None or fitted == messages:
                    continue
                logger.info("Prompt did not fit the model window; retrying at %s%% size", int(shrink * 100))
                if preflight is not None:
                    preflight()
                response = await send_request(fitted)
                if not response.error:
                    # The provider has just proved this size works. Remember it
                    # for this model+endpoint so the next review starts inside
                    # the window instead of paying for the same rejection again.
                    _remember_window(llm, fitted)
                    break
            if not response.error:
                break
        logger.warning("LLM error (attempt %s/%s): %s", attempt + 1, retries + 1, safe_model_error(response.error))
        if attempt < retries:
            # Repeating an identical request reproduces an identical empty
            # reply. When the endpoint said the answer was cut off by the
            # limit, the retry asks for more room; every other failure keeps
            # the ordinary backoff and the budget the caller chose.
            bigger = reply_was_starved(response, max_tokens)
            if bigger:
                logger.info("Retrying with a larger output budget (%s -> %s tokens)", max_tokens, bigger)
                max_tokens = bigger
            await asyncio.sleep(0.4 * (attempt + 1))
    assert response is not None
    return response


_PRICING = {  # USD per 1M tokens, indicative only; verify with the provider
    ("openai", "gpt-4o-mini"): (0.15, 0.60),
    ("openai", "gpt-4o"): (2.50, 10.0),
    ("anthropic", "claude-sonnet-4-20250514"): (3.0, 15.0),
    ("anthropic", "claude-3-5-haiku-20241022"): (0.80, 4.0),
}


def estimate_cost(provider: str, model: str, tokens_in: int, tokens_out: int) -> Optional[float]:
    if provider == "mock":
        return 0.0
    # An OpenAI-compatible URL may be local, a proxy or a paid vendor, and
    # even a known model can have different pricing through another vendor.
    # Never label an unknown price as free.
    price = _PRICING.get((provider, model))
    if not price:
        return None
    return round((tokens_in / 1_000_000) * price[0] + (tokens_out / 1_000_000) * price[1], 6)
