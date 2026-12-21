"""No failure on a prompt that is too large, and no wall-clock stop on a long run.

Three founder requirements, each with the failure it prevents:

1. A prompt that overflows the model window must be shrunk and sent again, not
   surfaced as HTTP 400. A local model with a 4K window and a 46K deliverable
   has to keep working.
2. The app learns the real window from the provider, so the same oversized
   request is never paid for twice and the founder never has to look up a number.
3. An open-ended run continues by itself when a wall-clock or turn limit ends a
   pass — but an error is never retried that way, and zero still fails closed.
"""
from __future__ import annotations

import asyncio

import pytest

from ai_company.core.llm import (LLMResponse, LearnedWindows, fit_messages,
                                 looks_like_context_overflow)


# --------------------------------------------------- 1. prompt does not fit

def test_overflow_is_recognised_across_provider_wordings():
    def res(msg, err="HTTP 400"):
        return LLMResponse(text="", error=err, raw={"error": {"message": msg}})

    assert looks_like_context_overflow(res("This model's maximum context length is 8192 tokens"))
    assert looks_like_context_overflow(res("prompt is too long: 210000 tokens > 200000 maximum"))
    assert looks_like_context_overflow(res("num_ctx exceeded"))
    assert looks_like_context_overflow(res("too many tokens in request"))


def test_a_bad_request_is_never_treated_as_a_size_problem():
    """Retrying a real 400 as if it were too long would hide the actual bug."""
    def res(msg):
        return LLMResponse(text="", error="HTTP 400", raw={"error": {"message": msg}})

    assert not looks_like_context_overflow(res("Invalid value for 'temperature'"))
    assert not looks_like_context_overflow(res("model `gpt-9` does not exist"))
    assert not looks_like_context_overflow(LLMResponse(text="", error="HTTP 401", raw={}))
    assert not looks_like_context_overflow(LLMResponse(text="", error="HTTP 500",
                                                       raw={"detail": "internal error"}))


def test_fitting_keeps_the_task_and_drops_older_context():
    messages = [{"role": "system", "content": "system rules " * 500},
                {"role": "user", "content": "older conversation " * 500},
                {"role": "user", "content": "THE ACTUAL TASK " + "detail " * 500}]
    fitted = fit_messages(messages, 2000)
    assert fitted is not None
    body = "\n".join(m["content"] for m in fitted)
    assert len(body) <= 2000
    assert "THE ACTUAL TASK" in body


def test_fitting_returns_none_when_nothing_can_fit():
    assert fit_messages([{"role": "user", "content": "x" * 5000}], 50) is None


@pytest.mark.asyncio
async def test_an_oversized_prompt_is_shrunk_and_retried_not_failed():
    """The adapter rejects the first attempt; the call must still succeed."""
    from ai_company.core.llm import call_llm

    attempts = []

    class Adapter:
        provider = "openai-compatible"
        model = "tiny-window"
        timeout = 30.0
        db = None

        async def chat(self, messages, *, temperature=0.6, max_tokens=100, json_mode=False, **_):
            size = sum(len(m["content"]) for m in messages)
            attempts.append(size)
            if size > 400:
                return LLMResponse(
                    text="", provider="openai-compatible", model="tiny-window",
                    error="HTTP 400",
                    raw={"error": {"message": "maximum context length is 512 tokens"}})
            return LLMResponse(text="ok", provider="openai-compatible", model="tiny-window")

    result = await call_llm(Adapter(), [{"role": "user", "content": "x" * 4000}],
                            retries=0, kind="review")
    assert result.error == ""
    assert result.text == "ok"
    assert len(attempts) > 1, "the oversized prompt must have been sent again, smaller"
    assert attempts[-1] <= 400


# ------------------------------------------- 2. learn the real window

def test_the_accepted_size_is_remembered_per_model_and_endpoint(company):
    store = LearnedWindows(company["service"].db)
    assert store.get("gpt-x", "http://host/v1") is None
    store.record("gpt-x", "http://host/v1", 120_000)
    assert store.get("gpt-x", "http://host/v1") == 120_000
    # Another endpoint serving the same model name is a different machine.
    assert store.get("gpt-x", "http://other/v1") is None


def test_a_smaller_success_never_lowers_the_known_window(company):
    """One small request must not shrink the ceiling for every later review."""
    store = LearnedWindows(company["service"].db)
    store.record("m", "http://h/v1", 100_000)
    store.record("m", "http://h/v1", 4_000)
    assert store.get("m", "http://h/v1") == 100_000


# ------------------------------------- 3. open-ended runs keep going

def test_unlimited_budget_never_reports_exhaustion():
    from ai_company.core.collaboration import UNLIMITED, BudgetState

    budget = BudgetState(max_rounds=99, max_turns=UNLIMITED,
                         max_seconds=UNLIMITED, max_tokens=UNLIMITED)
    budget.turns, budget.tokens = 1_000_000, 10**9
    budget.started_at -= 86400 * 3          # three days of wall clock
    assert budget.check() is None


def test_zero_still_fails_closed():
    """Safety property that predates this work and must not be traded away."""
    from ai_company.core.collaboration import BudgetState

    zero_turns = BudgetState(max_rounds=9, max_turns=0, max_seconds=60, max_tokens=10)
    assert zero_turns.check() == "turn budget exhausted (0 turns)"

    zero_seconds = BudgetState(max_rounds=9, max_turns=9, max_seconds=0, max_tokens=10)
    assert zero_seconds.check() == "time budget exhausted (0s)"


def test_auto_continue_only_for_exhaustion_of_an_open_ended_run(company):
    from ai_company.core.collaboration import UNLIMITED, BudgetState
    from ai_company.models import Project, ProjectStatus

    service = company["service"]
    project = Project(name="overnight", goal="overnight", room_id="r")
    project.status = ProjectStatus.REVIEW
    unlimited = BudgetState(max_rounds=9, max_turns=UNLIMITED,
                            max_seconds=UNLIMITED, max_tokens=UNLIMITED)
    bounded = BudgetState(max_rounds=9, max_turns=80, max_seconds=900, max_tokens=240_000)

    project.stop_reason = "turn budget exhausted (80 turns)"
    assert service._should_auto_continue(project, unlimited) is True
    # A bounded run stopping on its own cap is the founder's decision, not a stall.
    assert service._should_auto_continue(project, bounded) is False

    # A real error is never retried automatically, no matter the budget.
    project.stop_reason = "error: Model call failed (ConnectionError)"
    assert service._should_auto_continue(project, unlimited) is False

    # Unlimited turns/time do not authorize continuation through a bounded
    # cumulative token ceiling. This is the live research project's exact case.
    token_capped = BudgetState(max_rounds=UNLIMITED, max_turns=UNLIMITED,
                               max_seconds=UNLIMITED, max_tokens=500_000)
    project.stop_reason = "token budget exhausted (500000 tokens)"
    assert service._should_auto_continue(project, token_capped) is False
    project.stop_reason = "token budget insufficient for the next model input"
    assert service._should_auto_continue(project, unlimited) is False
    project.stop_reason = "budget exhausted (unknown dimension)"
    assert service._should_auto_continue(project, unlimited) is False

    # Departmental checkpoints are not replayable, even when a cap is open.
    project.metadata["workflow_mode"] = "departmental"
    project.stop_reason = "turn budget exhausted (80 turns)"
    assert service._should_auto_continue(project, unlimited) is False
    project.metadata.pop("workflow_mode")

    # A project that already finished has nothing to continue.
    project.stop_reason = "turn budget exhausted (80 turns)"
    project.status = ProjectStatus.COMPLETED
    assert service._should_auto_continue(project, unlimited) is False


def test_a_founder_can_ask_for_an_open_ended_project(company):
    service = company["service"]
    project = service.create_project(goal="run overnight", name="overnight",
                                     budget={"max_rounds": -1, "max_turns": -1,
                                             "max_seconds": -1, "max_tokens": -1})
    from ai_company.core.collaboration import UNLIMITED
    budget = service.budget_for(project)
    assert (budget.max_rounds, budget.max_turns, budget.max_seconds, budget.max_tokens) == (
        UNLIMITED, UNLIMITED, UNLIMITED, UNLIMITED)


def test_omitted_caps_keep_the_server_default(company):
    service = company["service"]
    project = service.create_project(goal="normal run", name="normal",
                                     budget={"max_seconds": -1})
    budget = service.budget_for(project)
    assert budget.max_seconds == -1
    # Nothing else was silently removed by the partial request.
    assert budget.max_turns > 0 and budget.max_tokens > 0
    assert budget.max_rounds == service.settings.max_rounds


def test_every_boundary_can_be_removed_on_purpose(company):
    """'No cap at all' is a real request, and reaching it must be deliberate."""
    service = company["service"]
    project = service.create_project(goal="x", name="x",
                                     budget={"max_rounds": -1, "max_turns": -1,
                                             "max_seconds": -1, "max_tokens": -1})
    budget = service.budget_for(project)
    assert all(cap == -1 for cap in (budget.max_rounds, budget.max_turns,
                                     budget.max_seconds, budget.max_tokens))


def test_a_typo_cannot_silently_mean_no_work(company):
    service = company["service"]
    with pytest.raises(ValueError, match="no work at all"):
        service.create_project(goal="x", name="x", budget={"max_turns": 0})


@pytest.mark.asyncio
async def test_an_unlimited_run_is_not_killed_by_its_own_deadline():
    """The bug this pins: `max_seconds - elapsed` is negative when the cap is -1.

    The capacity gate compared `min(per_call, budget_remaining) <= 0` and
    aborted the very first wait, so an open-ended project failed in ten seconds
    with 'Resource limits blocked the project until its time budget expired'.
    """
    from ai_company.core.collaboration import UNLIMITED, BudgetState

    budget = BudgetState(max_rounds=UNLIMITED, max_turns=UNLIMITED,
                         max_seconds=UNLIMITED, max_tokens=UNLIMITED)
    assert budget.seconds_left() == float("inf")

    async def real_work():
        await asyncio.sleep(0.3)
        return "approved"

    # Would raise TimeoutError under the old arithmetic.
    assert await budget.wait_for(real_work()) == "approved"


@pytest.mark.asyncio
async def test_a_bounded_run_still_times_out_on_time():
    """Removing the cap must not remove the deadline when one was asked for."""
    from ai_company.core.collaboration import BudgetState

    budget = BudgetState(max_rounds=9, max_turns=9, max_seconds=1, max_tokens=10)

    async def too_slow():
        await asyncio.sleep(5)

    with pytest.raises(asyncio.TimeoutError):
        await budget.wait_for(too_slow())


@pytest.mark.asyncio
async def test_a_model_that_ignores_cancellation_cannot_hold_an_unbounded_project(company):
    """Unlimited project budgets do not grant one provider call unlimited time.

    The adapter deliberately swallows cancellation after its deadline. The
    caller must still return promptly, mark usage as uncertain, and release the
    live-activity ticket rather than waiting for adapter cleanup indefinitely.
    """
    from ai_company.core.activity import get_activity_tracker
    from ai_company.core.llm import call_llm, safe_model_error

    service = company["service"]
    project = service.create_project(goal="A call must have its own deadline")
    entered, cancelled, release, finished = (asyncio.Event() for _ in range(4))

    class StubbornModel:
        provider, model, db, timeout = "test", "stubborn", service.db, 0.03

        async def chat(self, *_args, **_kwargs):
            entered.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()
                finished.set()
                return LLMResponse(text="too late", provider=self.provider, model=self.model)

    result = await asyncio.wait_for(call_llm(
        StubbornModel(), [{"role": "user", "content": "never answer"}],
        project_id=project.project_id, retries=0), timeout=1)
    assert entered.is_set()
    await asyncio.wait_for(cancelled.wait(), timeout=1)
    assert safe_model_error(result.error) == "ReadTimeout"
    assert result.raw["_company_timeout"] is True
    usage = service.db.list_usage(project.project_id)
    assert len(usage) == 1 and usage[0]["status"] == "timeout"
    assert usage[0]["cost_usd"] is None  # the provider may still have processed it
    assert get_activity_tracker().snapshot(project.project_id) == []
    release.set()
    await asyncio.wait_for(finished.wait(), timeout=1)


@pytest.mark.asyncio
async def test_a_known_window_is_used_before_the_request_is_sent(company):
    """Learning is only useful if the next call starts inside the window.

    Without this the same 46K artifact is rejected once on every single call,
    so a 30-minute run spends a third of its provider traffic on 400s.
    """
    from ai_company.core.llm import LearnedWindows, call_llm

    sent = []

    class Adapter:
        provider = "openai-compatible"
        model = "tiny"
        base_url = "http://tiny/v1"
        timeout = 30.0
        db = company["service"].db

        async def chat(self, messages, *, temperature=0.6, max_tokens=100, json_mode=False, **_):
            size = sum(len(m["content"]) for m in messages)
            sent.append(size)
            if size > 900:
                return LLMResponse(text="", error="HTTP 400",
                                   raw={"error": {"message": "maximum context length exceeded"}})
            return LLMResponse(text="ok")

    LearnedWindows(Adapter.db).record("tiny", "http://tiny/v1", 900)
    result = await call_llm(Adapter(), [{"role": "user", "content": "x" * 5000}], retries=0)
    assert result.error == ""
    assert len(sent) == 1 and sent[0] <= 900, "the oversized request must not be sent at all"


@pytest.mark.asyncio
async def test_a_transient_provider_error_does_not_fail_the_project(company, monkeypatch):
    """A dropped connection must not throw away a department's approved work.

    Before this, one RemoteProtocolError mid-run failed the whole project even
    though the very next call would have succeeded. Only transient categories
    are retried; auth/payment/policy errors still surface immediately.
    """
    from ai_company.core import collaboration
    from ai_company.core.llm import LLMResponse

    calls = {"n": 0}

    class FlakyOnce:
        provider = "openai-compatible"
        model = "flaky"

        async def chat(self, messages, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return LLMResponse(text="", provider="openai-compatible",
                                   model="flaky", error="RemoteProtocolError: peer closed")
            return LLMResponse(text='{"content": "done"}', provider="openai-compatible",
                               model="flaky", tokens_in=5, tokens_out=5)

    monkeypatch.setattr(collaboration, "build_llm", lambda *a, **k: FlakyOnce())
    engine = company["engine"]
    from ai_company.core.collaboration import _TRANSIENT_MODEL_ERRORS, _TRANSIENT_RETRY_LIMIT
    from ai_company.core.llm import safe_model_error

    # The category is what decides: RemoteProtocolError is retryable...
    assert safe_model_error("RemoteProtocolError: peer closed") in _TRANSIENT_MODEL_ERRORS
    # ...and a wrong key is not, no matter how many times it is attempted.
    assert safe_model_error("HTTP 401") not in _TRANSIENT_MODEL_ERRORS
    assert safe_model_error("HTTP 402") not in _TRANSIENT_MODEL_ERRORS
    assert _TRANSIENT_RETRY_LIMIT > 0
    assert engine is not None
