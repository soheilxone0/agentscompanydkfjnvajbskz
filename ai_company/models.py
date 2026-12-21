"""Domain models shared by the API, the collaboration engine and the tests."""

from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def now_ts() -> int:
    return int(time.time())


class AgentStatus(str, Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    RETIRED = "retired"


class ProjectStatus(str, Enum):
    DRAFT = "draft"
    PLANNING = "planning"
    RUNNING = "running"
    PAUSED = "paused"
    REVIEW = "review"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class TaskStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    WAITING_FOR_REVIEW = "waiting_for_review"
    NEEDS_REVISION = "needs_revision"
    APPROVED = "approved"
    COMPLETED = "completed"
    FAILED = "failed"


class DecisionStatus(str, Enum):
    PROPOSED = "proposed"
    DEBATING = "debating"
    DECIDED = "decided"
    AWAITING_FOUNDER = "awaiting_founder"
    APPROVED = "approved"
    REJECTED = "rejected"
    DEADLOCKED = "deadlocked"


class Stance(str, Enum):
    SUPPORT = "support"
    OBJECT = "object"
    ABSTAIN = "abstain"


class Intent(str, Enum):
    PROPOSE = "propose"
    CRITIQUE = "critique"
    SUPPORT = "support"
    ANSWER = "answer"
    QUESTION = "question"
    WARN = "warn"
    REFINE = "refine"
    SYNTHESIZE = "synthesize"
    VOTE = "vote"
    CHAIR = "chair"
    INTERJECT = "interject"


class Skill(BaseModel):
    name: str
    level: int = 1
    rationale: str = ""
    updated_at: int = Field(default_factory=now_ts)


class ModelConfig(BaseModel):
    """Per-agent model settings. ``api_key_ref`` points into the credential vault."""

    # A malformed route might contain proxy credentials pasted by mistake.
    # Do not include Pydantic's input-value repr in errors returned by APIs.
    model_config = ConfigDict(hide_input_in_errors=True)

    provider: str = "inherit"
    model: str = "inherit"
    base_url: Optional[str] = None
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    max_tokens: Optional[int] = Field(default=None, ge=1, le=131072)
    context_window: Optional[int] = Field(default=None, ge=256, le=2_000_000)
    api_key_ref: Optional[str] = None       # credential id, never the secret itself
    network_route: str = "inherit"          # inherit, auto, direct, or a local proxy URL

    @field_validator("network_route")
    @classmethod
    def validate_network_route(cls, value: str) -> str:
        from .core.model_network import validate_model_network_route
        return validate_model_network_route(value)


class AgentMetrics(BaseModel):
    turns: int = 0
    messages: int = 0
    critiques_given: int = 0
    critiques_received: int = 0
    revisions: int = 0
    approvals: int = 0
    knowledge_hits: int = 0
    score: float = 0.0
    goal_score: float = 0.0


class AgentProfile(BaseModel):
    """Definition + living state of one AI employee.

    Founder-controlled instructions and model settings remain separate from
    bounded, evidence-linked working practices (see ``org/evolution.py``).
    """

    agent_id: str
    name: str
    role: str
    department: str
    emoji: str = "🤖"
    color: str = "#6C8CFF"
    persona: str = ""
    mission: str = ""
    instruction: str = ""
    # The ordered steps this employee follows for its own work. A founder can
    # set them when creating roles from a company proposal, or edit them on the
    # agent. They are rendered into the system prompt, so the sequence the
    # founder reviewed is the sequence the agent is actually asked to follow.
    workflow: List[str] = Field(default_factory=list)
    capabilities: List[str] = Field(default_factory=list)
    tools: List[str] = Field(default_factory=list)
    knowledge_scopes: List[str] = Field(default_factory=list)
    reports_to: Optional[str] = None
    status: AgentStatus = AgentStatus.ACTIVE
    model: ModelConfig = Field(default_factory=ModelConfig)
    creativity: float = Field(default=0.5, ge=0.0, le=1.0)
    goals: List[Dict[str, Any]] = Field(default_factory=list)
    version: int = 1
    # Legacy generated notes remain available for inspection, but are no longer
    # promoted to system instructions. Only known strategy IDs are rendered.
    learned_notes: List[str] = Field(default_factory=list)
    learning_strategies: List[str] = Field(default_factory=list)
    skills: List[Skill] = Field(default_factory=list)
    metrics: AgentMetrics = Field(default_factory=AgentMetrics)
    is_ceo: bool = False
    creation_source: str = "founder_or_seed"
    source_project_id: Optional[str] = None
    created_at: int = Field(default_factory=now_ts)
    updated_at: int = Field(default_factory=now_ts)

    @property
    def system_prompt(self) -> str:
        from .strategies import MAX_ACTIVE_STRATEGIES, STRATEGIES

        practices = "\n".join(f"- {STRATEGIES[key]}" for key in self.learning_strategies[:MAX_ACTIVE_STRATEGIES]
                              if key in STRATEGIES)
        # Older versions appended unreviewed model text under this marker. Keep
        # it in the stored profile for review, but do not execute it as a prompt.
        instruction = self.instruction.split("\n\nLearned refinements:", 1)[0].strip()
        return "\n".join(
            part
            for part in [
                f"You are {self.name}, {self.role} in the {self.department} department of an AI company.",
                f"Mission: {self.mission}",
                f"Persona: {self.persona}",
                instruction,
                _creativity_line(self.creativity),
                _goals_line(self.goals),
                _workflow_line(self.workflow),
                ("Optional working practices; the founder's rules above take precedence:\n" + practices) if practices else "",
            ]
            if part
        )


def _workflow_line(workflow: List[str]) -> str:
    """The employee's own ordered steps.

    Named as a workflow rather than a rule so it does not read as permission to
    skip the founder's instruction above it. An empty list adds nothing, which
    keeps every existing profile byte-for-byte unchanged in its prompt.
    """
    steps = [" ".join(str(step).split())[:300] for step in (workflow or []) if str(step).strip()]
    if not steps:
        return ""
    numbered = "\n".join(f"{index}. {step}" for index, step in enumerate(steps, 1))
    return ("Your workflow for your own work, in order. The founder's rules and the "
            "current assignment take precedence; say so if this sequence does not fit:\n" + numbered)


def _creativity_line(creativity: float) -> str:
    c = max(0.0, min(1.0, float(creativity or 0.0)))
    if c < 0.25:
        return ("Working style: conservative. Use established, low-risk options; do not invent "
                "frameworks the team has not agreed on.")
    if c < 0.55:
        return "Working style: balanced. Propose one credible alternative to the obvious answer."
    if c < 0.8:
        return ("Working style: inventive. Offer non-obvious options and say what would have to be "
                "true for them to work.")
    return ("Working style: highly exploratory. Challenge the framing itself, propose at least one "
            "unconventional option, and mark it clearly as a bet.")


def _goals_line(goals: List[Dict[str, Any]]) -> str:
    if not goals:
        return ""
    lines = []
    for goal in goals:
        name = goal.get("name") or goal.get("metric") or "goal"
        target = goal.get("target", "")
        weight = goal.get("weight", 1)
        lines.append(f"- {name}" + (f" (target: {target})" if target != "" else "") + f" [weight {weight}]")
    return ("Your work is graded against these goals - answer so they can be measured:\n"
            + "\n".join(lines))


class CompanyProfile(BaseModel):
    name: str = "Ravinqa"
    founder: str = "Founder"
    mission: str = "Turn founder requests into shipped, reviewed work."
    default_model: ModelConfig = Field(default_factory=ModelConfig)
    # None preserves legacy installations until the founder saves model scope.
    # True applies the shared destination/key/settings without erasing any
    # previously configured per-member overrides.
    shared_model_for_all: Optional[bool] = None
    policies: Dict[str, Any] = Field(
        default_factory=lambda: {
            "founder_approval_required_for": ["publish", "spend", "delete_data", "hire", "fire"],
            "max_parallel_projects": 3,
            "allow_public_publishing": False,
        }
    )
    created_at: int = Field(default_factory=now_ts)


class Project(BaseModel):
    project_id: str = Field(default_factory=lambda: new_id("proj"))
    name: str
    goal: str
    brief: str = ""
    constraints: List[str] = Field(default_factory=list)
    status: ProjectStatus = ProjectStatus.DRAFT
    created_by: str = "founder"
    ceo_id: str = "ceo"
    team: List[str] = Field(default_factory=list)
    room_id: Optional[str] = None
    budget: Dict[str, Any] = Field(
        default_factory=lambda: {"max_rounds": 6, "max_turns": 80, "max_seconds": 900, "max_tokens": 240000}
    )
    usage: Dict[str, Any] = Field(default_factory=lambda: {"turns": 0, "tokens": 0, "rounds": 0, "seconds": 0.0})
    summary: str = ""
    final_report: str = ""
    stop_reason: str = ""
    evolved_agents: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    workflow: List[Dict[str, Any]] = Field(default_factory=list)   # CEO-built, ordered steps
    goals: List[Dict[str, Any]] = Field(default_factory=list)      # success criteria
    created_at: int = Field(default_factory=now_ts)
    updated_at: int = Field(default_factory=now_ts)


class Task(BaseModel):
    task_id: str = Field(default_factory=lambda: new_id("task"))
    project_id: str
    title: str
    description: str = ""
    assignee: str = ""
    status: TaskStatus = TaskStatus.PENDING
    priority: int = 2
    created_by: str = "ceo"
    depends_on: List[str] = Field(default_factory=list)
    result: str = ""
    review_notes: List[Dict[str, Any]] = Field(default_factory=list)
    round_created: int = 0
    updated_at: int = Field(default_factory=now_ts)


class Decision(BaseModel):
    decision_id: str = Field(default_factory=lambda: new_id("dec"))
    project_id: str
    topic: str
    options: List[str] = Field(default_factory=list)
    status: DecisionStatus = DecisionStatus.PROPOSED
    stances: Dict[str, Dict[str, Any]] = Field(default_factory=dict)  # agent -> {stance, rationale, confidence}
    resolution: str = ""
    decided_by: str = ""
    requires_founder_approval: bool = False
    founder_decision: str = ""
    conflict: bool = False
    created_at: int = Field(default_factory=now_ts)
    updated_at: int = Field(default_factory=now_ts)


class Room(BaseModel):
    room_id: str = Field(default_factory=lambda: new_id("room"))
    name: str
    kind: str = "channel"  # channel | dm | lab
    project_id: Optional[str] = None
    topic: str = ""
    members: List[str] = Field(default_factory=list)
    created_at: int = Field(default_factory=now_ts)


class Message(BaseModel):
    message_id: str = Field(default_factory=lambda: new_id("msg"))
    room_id: str
    sender_id: str
    sender_kind: str = "agent"  # agent | human | system
    text: str = ""
    intent: str = "propose"
    mentions: List[str] = Field(default_factory=list)
    reply_to: Optional[str] = None
    task_id: Optional[str] = None
    artifact_ids: List[str] = Field(default_factory=list)
    round: int = 0
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: int = Field(default_factory=now_ts)


class Artifact(BaseModel):
    artifact_id: str = Field(default_factory=lambda: new_id("art"))
    project_id: str
    key: str
    title: str
    kind: str = "doc"
    content: str = ""
    author: str = ""
    version: int = 1
    citations: List[Dict[str, Any]] = Field(default_factory=list)
    created_at: int = Field(default_factory=now_ts)
    updated_at: int = Field(default_factory=now_ts)


class EvolutionRecord(BaseModel):
    evolution_id: str = Field(default_factory=lambda: new_id("evo"))
    agent_id: str
    from_version: int
    to_version: int
    reason: str = ""
    lessons: List[str] = Field(default_factory=list)
    skill_changes: List[Dict[str, Any]] = Field(default_factory=list)
    prompt_patch: str = ""
    metrics_before: Dict[str, Any] = Field(default_factory=dict)
    metrics_after: Dict[str, Any] = Field(default_factory=dict)
    # New records snapshot exactly the fields this engine can change. Legacy
    # records lack these snapshots and cannot safely use the new rollback.
    before_state: Dict[str, Any] = Field(default_factory=dict)
    after_state: Dict[str, Any] = Field(default_factory=dict)
    strategy_changes: List[Dict[str, Any]] = Field(default_factory=list)
    evidence_message_ids: List[str] = Field(default_factory=list)
    actor_id: str = ""  # empty on historical records
    mechanism: str = "self_reflection"  # self_reflection | ceo_review
    provider: str = ""
    model: str = ""
    simulated: bool = False
    status: str = "applied"  # applied | rolled_back
    project_id: Optional[str] = None
    created_at: int = Field(default_factory=now_ts)
    rolled_back_at: Optional[int] = None
    rollback_version: Optional[int] = None


class EvolutionAttempt(BaseModel):
    project_id: str
    agent_id: str
    status: str = "running"  # running | applied | no_change | invalid | error | cancelled | conflict
    evidence_message_ids: List[str] = Field(default_factory=list)
    reason: str = ""
    provider: str = ""
    model: str = ""
    simulated: bool = False
    evolution_id: Optional[str] = None
    created_at: int = Field(default_factory=now_ts)
    updated_at: int = Field(default_factory=now_ts)


class EventRecord(BaseModel):
    event_id: str = Field(default_factory=lambda: new_id("evt"))
    type: str
    project_id: Optional[str] = None
    agent_id: Optional[str] = None
    room_id: Optional[str] = None
    message: str = ""
    payload: Dict[str, Any] = Field(default_factory=dict)
    created_at: int = Field(default_factory=now_ts)


class UsageRecord(BaseModel):
    usage_id: str = Field(default_factory=lambda: new_id("use"))
    agent_id: Optional[str] = None
    project_id: Optional[str] = None
    provider: str = ""
    model: str = ""
    kind: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: Optional[float] = None  # null means unknown, not free
    latency_ms: int = 0
    estimated: bool = False
    # An interrupted/failed call may have unknown billable usage even when its
    # recorded token fields are zero; old rows without this field are unknown.
    status: str = "completed"  # completed | error | timeout | cancelled
    created_at: int = Field(default_factory=now_ts)


class ApprovalRequest(BaseModel):
    """Founder gate for sensitive actions (publish / spend / delete / legal)."""

    approval_id: str = Field(default_factory=lambda: new_id("appr"))
    project_id: str
    action: str
    summary: str = ""
    requested_by: str = "ceo"
    payload: Dict[str, Any] = Field(default_factory=dict)
    status: str = "pending"  # pending | approved | rejected
    decided_by: str = ""
    note: str = ""
    created_at: int = Field(default_factory=now_ts)
    decided_at: Optional[int] = None


class FounderRequest(BaseModel):
    goal: str
    name: Optional[str] = None
    constraints: List[str] = Field(default_factory=list)
    team: List[str] = Field(default_factory=list)
    run: bool = True


class Evaluation(BaseModel):
    """A model review of an artifact against explicit, weighted criteria."""

    evaluation_id: str = Field(default_factory=lambda: new_id("eval"))
    project_id: str
    agent_id: str
    artifact_id: str
    reviewer: str
    scores: List[Dict[str, Any]] = Field(default_factory=list)
    overall: Optional[float] = None
    verdict: str = "request_changes"  # effective system gate, not necessarily the model's raw verdict
    model_verdict: str = ""  # normalized QA model decision; empty on historical records
    gate_reasons: List[str] = Field(default_factory=list)  # validation, not an independent review
    feedback: str = ""
    provider: str = ""
    simulated: bool = False
    created_at: int = Field(default_factory=now_ts)


class AppConnection(BaseModel):
    """A founder-configured, read-only HTTP data source for selected agents."""

    app_id: str = Field(default_factory=lambda: new_id("app"))
    name: str
    url: str
    description: str = ""
    allowed_agents: List[str] = Field(default_factory=list)
    enabled: bool = True
    credential_ref: Optional[str] = None
    created_at: int = Field(default_factory=now_ts)
