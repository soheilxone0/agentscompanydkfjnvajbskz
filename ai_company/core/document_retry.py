"""Bounded retry/accounting helpers for founder-authorized document work.

A timeout or transport failure does not establish whether the provider worked
or billed. Reserve the requested input/output against the local budget before
another attempt; this is a conservative allowance, not measured usage or a
billing guarantee. Never retry authentication, payment, policy or unknown errors.
"""
from __future__ import annotations

from .llm import safe_model_error

MAX_AUTOMATIC_RETRIES = 2  # per uncommitted batch/reduction, not per project
RETRY_BACKOFF_SECONDS = 1.0
_RETRYABLE = {"ReadTimeout", "ConnectTimeout", "ConnectError", "RemoteProtocolError",
              "HTTP 429", "HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504"}


def retryable_error(error: str) -> bool:
    return safe_model_error(error) in _RETRYABLE


def account_response(budget, response, *, reservation: int, uncertain: bool) -> None:
    reported = max(0, response.tokens_in) + max(0, response.tokens_out)
    # Failed responses often carry guessed token counts, or none at all. Do
    # not let those guesses authorize extra paid calls outside the budget.
    charged = max(reported, reservation) if uncertain else reported
    budget.tokens += charged
    budget.uncertain_reserved_tokens += max(0, charged - reported)


def account_timeout(budget, reservation: int) -> None:
    budget.tokens += reservation
    budget.uncertain_reserved_tokens += reservation
