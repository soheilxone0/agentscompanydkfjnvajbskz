"""Access control, sensitive-action gating and secret hygiene.

* Founder identity: every request may carry an ``X-Founder-Token``; sensitive
  actions (publish / spend / delete / legal) require it when
  ``COMPANY_REQUIRE_FOUNDER_TOKEN`` is enabled.
* Agents are blocked from sensitive actions at the API layer *and* in the
  collaboration engine, so prompt-injection cannot escalate.
* ``redact`` keeps API keys out of logs and artifacts.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any, Dict, Iterable, List, Optional

from .config import Settings, get_settings

SENSITIVE_ACTIONS = {"publish", "spend", "delete_data", "legal_commitment", "hire", "fire", "external_post"}

_SECRET_PATTERNS = [
    re.compile(r"(sk-[A-Za-z0-9_\-]{12,})"),
    re.compile(r"(sk-ant-[A-Za-z0-9_\-]{12,})"),
    re.compile(r"(ghp_[A-Za-z0-9]{20,})"),
    re.compile(r"(Bearer\s+[A-Za-z0-9._\-]{10,})"),
]


class AccessDenied(PermissionError):
    """Raised when an action is not allowed."""


def redact(text: str) -> str:
    out = text or ""
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub("[REDACTED]", out)
    return out


def token_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:12]


class FounderAuth:
    """Minimal, self-host friendly founder authentication."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()

    def is_founder(self, provided: Optional[str]) -> bool:
        if not self.settings.require_founder_token:
            return True
        if not provided:
            return False
        return hmac.compare_digest(provided, self.settings.founder_token)

    def require_founder(self, provided: Optional[str]) -> None:
        if not self.is_founder(provided):
            raise AccessDenied("Founder authentication required for this action")


class AgentGuard:
    """Policy checks for what an agent may do on its own."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()

    def check_agent_action(self, action: str, founder_approved: bool = False) -> None:
        if action in SENSITIVE_ACTIONS and not founder_approved:
            raise AccessDenied(
                f"Agent may not perform '{action}' without recorded founder approval"
            )

    def filter_agent_output(self, text: str) -> str:
        return redact(text)


def audit_entry(actor: str, action: str, target: str, allowed: bool, reason: str = "") -> Dict[str, Any]:
    from ..models import now_ts

    return {
        "ts": now_ts(), "actor": actor, "action": action, "target": target,
        "allowed": allowed, "reason": reason,
    }


def ensure_safe_path(base, candidate) -> Any:
    """Resolve ``candidate`` and refuse anything outside ``base`` (path traversal)."""
    from pathlib import Path

    base_path = Path(base).resolve()
    target = (base_path / candidate).resolve()
    if base_path not in target.parents and target != base_path:
        raise AccessDenied("Path escapes the allowed directory")
    return target
