"""Domain models shared by the API, the collaboration engine and the tests."""

from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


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
    provider: str = "inherit"
    model: str = "inherit"
    base_url: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None


class AgentMetrics(BaseModel):
    turns: int = 0
    messages: int = 0
    critiques_given: int = 0
    critiques_received: int = 0
    revisions: int = 0
    approvals: int = 0
    knowledge_hits: int = 0
    score: float = 0.0


class AgentProfile(BaseModel):
    """Definition + living state of one AI employee.

    ``instruction`` is the *seed* definition; ``learned_notes`` and ``skills``
    are what the agent grows into over time (see ``org/evolution.py``).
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
    capabilities: List[str] = Field(default_factory=list)
    tools: List[str] = Field(default_factory=list)
    knowledge_scopes: List[str] = Field(default_factory=list)
    reports_to: Optional[str] = None
    status: AgentStatus = AgentStatus.ACTIVE
    model: ModelConfig = Field(default_factory=ModelConfig)
    version: int = 1
    learned_notes: List[str] = Field(default_factory=list)
    skills: List[Skill] = Field(default_factory=list)
    metrics: AgentMetrics = Field(default_factory=AgentMetrics)
    is_ceo: bool = False
    created_at: int = Field(default_factory=now_ts)
    updated_at: int = Field(default_factory=now_ts)

    @property
    def system_prompt(self) -> str:
        notes = "\n".join(f"- {n}" for n in self.learned_notes[-12:])
        return "\n".join(
            part
            for part in [
                f"You are {self.name}, {self.role} in the {self.department} department of an AI company.",
                f"Mission: {self.mission}",
                f"Persona: {self.persona}",
                self.instruction.strip(),
                ("Lessons you learned while working in this company:\n" + notes) if notes else "",
            ]
            if part
        )


class CompanyProfile(BaseModel):
    name: str = "AI Company OS"
    founder: str = "Founder"
    mission: str = "Turn founder requests into shipped, reviewed work."
    default_model: ModelConfig = Field(default_factory=ModelConfig)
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
        default_factory=lambda: {"max_rounds": 6, "max_turns": 48, "max_seconds": 900, "max_tokens": 240000}
    )
    usage: Dict[str, Any] = Field(default_factory=lambda: {"turns": 0, "tokens": 0, "rounds": 0, "seconds": 0.0})
    summary: str = ""
    final_report: str = ""
    stop_reason: str = ""
    evolved_agents: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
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
    status: str = "applied"  # applied | rolled_back
    project_id: Optional[str] = None
    created_at: int = Field(default_factory=now_ts)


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
    cost_usd: float = 0.0
    latency_ms: int = 0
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
