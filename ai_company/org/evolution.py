"""Agent self-improvement ("I want an initial definition that the agent upgrades over time").

Every agent starts from a seed definition (role, persona, instruction).  After a
project run the evolution engine:

1. Collects evidence about how the agent actually behaved: turns, critiques given
   and received, revisions, stance diversity, knowledge usage, QA verdicts.
2. Asks the agent to reflect on that evidence (a real LLM call, mocked offline in
   tests) and distil 1-3 durable lessons plus an optional prompt patch.
3. Applies a bounded update: appends lessons (capped, deduplicated), bumps skill
   levels, updates a rolling quality score, increments the version and records an
   immutable ``EvolutionRecord`` so every change is auditable and reversible.
4. Optionally writes the agent back to disk as YAML (``agents/<id>.yaml``) so the
   git history of the repository becomes the history of the organisation.

Guardrails: lesson cap, no instruction rewrites for safety rules, no evolution
when the agent contributed nothing, and a full rollback path.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from pydantic import BaseModel, Field

from ..models import (
    AgentProfile, Decision, EvolutionRecord, Project, Skill, Task, now_ts,
)
from ..core.bus import EventBus, IntentTracker, get_tracker
from ..core.config import Settings, get_settings
from ..core.db import Database, get_db
from ..core.llm import build_llm, call_llm, parse_json, resolve_model_config, safe_model_error
from .directory import AgentDirectory

logger = logging.getLogger(__name__)

SAFETY_MARKERS = ("founder approval", "never publish", "never spend", "do not delete")


class Reflection(BaseModel):
    agent_id: str
    lessons: List[str] = Field(default_factory=list)
    skill: Optional[Dict[str, Any]] = None
    prompt_patch: str = ""
    score: float = 0.0


class EvolutionEngine:
    def __init__(
        self,
        *,
        db: Optional[Database] = None,
        directory: Optional[AgentDirectory] = None,
        bus: Optional[EventBus] = None,
        tracker: Optional[IntentTracker] = None,
        settings: Optional[Settings] = None,
        knowledge: Any = None,
        write_yaml: bool = True,
        yaml_dir: Optional[Path] = None,
    ):
        self.settings = settings or get_settings()
        self.db = db or get_db()
        self.directory = directory or AgentDirectory(db=self.db)
        self.bus = bus
        self.tracker = tracker or get_tracker()
        self.knowledge = knowledge
        self.write_yaml = write_yaml
        self.yaml_dir = yaml_dir or self.settings.yaml_agents_dir

    # --------------------------------------------------------------- scoring
    def score_agent(self, agent: AgentProfile, project: Project, decisions: Sequence[Decision]) -> float:
        """A transparent, explainable quality score in 0..10."""
        intents = self.tracker.agent_summary(agent.agent_id)
        turns = max(1, agent.metrics.turns)
        critiques = intents.get("critique", 0) + agent.metrics.critiques_given
        questions = intents.get("question", 0)
        warns = intents.get("warn", 0)
        revisions = agent.metrics.revisions
        knowledge = agent.metrics.knowledge_hits
        messages = max(1, agent.metrics.messages)

        score = 5.0
        score += min(1.5, critiques * 0.4)          # critical thinking
        score += min(1.0, revisions * 0.5)          # willingness to revise
        score += min(1.0, knowledge * 0.15)         # evidence usage
        score += min(0.5, questions * 0.2)
        score += min(0.5, warns * 0.25)
        # participated in contested decisions
        contested = sum(1 for d in decisions if d.conflict and agent.agent_id in d.stances)
        score += min(0.5, contested * 0.25)
        # penalise monologues: long messages with no interaction signal
        if messages and turns / messages >= 1 and critiques == 0 and revisions == 0:
            score -= 0.5
        return round(max(0.0, min(10.0, score)), 2)

    # ------------------------------------------------------------- reflection
    async def reflect(self, agent: AgentProfile, project: Project, room_id: Optional[str],
                      decisions: Sequence[Decision], score: float) -> Reflection:
        intents = self.tracker.agent_summary(agent.agent_id)
        my_messages = []
        if room_id:
            for row in self.db.list_messages(room_id, limit=80):
                if row.get("sender_id") == agent.agent_id:
                    my_messages.append(row.get("text", "")[:300])
        critique_targets = [d.topic for d in decisions if d.conflict]
        prompt = f"""You are {agent.name} ({agent.role}). The project "{project.name}" just finished.
Stop reason: {project.stop_reason or 'completed'}.

YOUR BEHAVIOUR THIS PROJECT
- turns: {agent.metrics.turns}, critiques given: {agent.metrics.critiques_given}, received: {agent.metrics.critiques_received}
- revisions after critique: {agent.metrics.revisions}, knowledge citations used: {agent.metrics.knowledge_hits}
- intent mix: {intents}
- quality score: {score}/10
- contested topics you voted on: {critique_targets or 'none'}

YOUR RECENT CONTRIBUTIONS
{chr(10).join('- ' + m for m in my_messages[-6:]) or '(none)'}

Reflect honestly and return JSON:
{{"lessons": ["1-3 durable, specific lessons that would improve your next project"],
 "skill": {{"name": "capability_to_strengthen", "delta": 1}},
 "prompt_patch": "one sentence to append to your own instructions (optional)",
 "score": {score}}}
[[TASK:lessons]]"""
        config = resolve_model_config(self.settings, agent.model, self.db.get_company())
        llm = build_llm(self.settings, config, db=self.db)
        response = await call_llm(
            llm,
            [{"role": "system", "content": agent.system_prompt}, {"role": "user", "content": prompt}],
            temperature=0.4, max_tokens=500, json_mode=True,
            agent_id=agent.agent_id, project_id=project.project_id, kind="reflection",
        )
        if response.error:
            logger.warning("Reflection model failed for %s: %s", agent.agent_id, safe_model_error(response.error))
            return Reflection(agent_id=agent.agent_id, score=score)
        data = parse_json(response.text, {})
        lessons = [str(l).strip() for l in (data.get("lessons") or []) if str(l).strip()][:3]
        patch = str(data.get("prompt_patch") or "").strip()[:300]
        skill = data.get("skill") if isinstance(data.get("skill"), dict) else None
        return Reflection(agent_id=agent.agent_id, lessons=lessons, skill=skill,
                          prompt_patch=patch, score=score)

    @staticmethod
    def _is_safe_patch(patch: str) -> bool:
        lowered = patch.lower()
        if not patch or len(patch) > 300:
            return False
        return not any(marker in lowered for marker in SAFETY_MARKERS)

    # ---------------------------------------------------------------- apply
    async def evolve_agent(self, agent: AgentProfile, project: Project, room_id: Optional[str],
                           decisions: Sequence[Decision], tasks: Sequence[Task]) -> Optional[EvolutionRecord]:
        if not self.settings.evolution_enabled:
            return None
        agent = self.directory.get(agent.agent_id)
        if agent.status.value != "active":
            return None
        if agent.metrics.messages < self.settings.evolution_min_messages:
            logger.info("Skipping evolution for %s (insufficient contribution)", agent.agent_id)
            return None

        before = {
            "version": agent.version, "metrics": agent.metrics.model_dump(),
            "notes": len(agent.learned_notes),
        }
        score = self.score_agent(agent, project, decisions)
        reflection = await self.reflect(agent, project, room_id, decisions, score)

        # lessons: bounded + deduplicated
        existing = {n.lower().strip() for n in agent.learned_notes}
        added = []
        for lesson in reflection.lessons:
            clean = lesson.strip().lstrip("-").strip()
            if len(clean) < 12 or clean.lower() in existing:
                continue
            added.append(clean)
            existing.add(clean.lower())
        if not added and not reflection.prompt_patch:
            return None
        agent.learned_notes = (agent.learned_notes + added)[-self.settings.max_learned_notes:]

        # skill growth
        skill_changes = []
        if reflection.skill and reflection.skill.get("name"):
            name = str(reflection.skill["name"]).strip().replace(" ", "_")[:48]
            delta = max(1, min(2, int(reflection.skill.get("delta") or 1)))
            for skill in agent.skills:
                if skill.name == name:
                    skill.level = min(10, skill.level + delta)
                    skill.rationale = f"improved after {project.name}"
                    skill.updated_at = now_ts()
                    skill_changes.append({"skill": name, "to": skill.level})
                    break
            else:
                agent.skills.append(Skill(name=name, level=1 + delta,
                                          rationale=f"emerged in {project.name}"))
                skill_changes.append({"skill": name, "to": 1 + delta})

        # prompt patch: appended, never replacing the seed instruction
        patch = reflection.prompt_patch
        if patch and self._is_safe_patch(patch):
            marker = "Learned refinements:"
            if marker in agent.instruction:
                head, tail = agent.instruction.split(marker, 1)
                lines = [l for l in tail.strip().split("\n") if l.strip()]
                if patch not in lines:
                    lines.append(f"- {patch}")
                agent.instruction = f"{head}{marker}\n" + "\n".join(lines[-6:])
            else:
                agent.instruction = f"{agent.instruction.rstrip()}\n\n{marker}\n- {patch}"
        else:
            patch = ""

        agent.metrics.score = score
        agent.version += 1
        agent.updated_at = now_ts()
        self.directory.save(agent)

        record = EvolutionRecord(
            agent_id=agent.agent_id, from_version=before["version"], to_version=agent.version,
            reason=f"post-project reflection on '{project.name}' (score {score})",
            lessons=added, skill_changes=skill_changes, prompt_patch=patch,
            metrics_before=before["metrics"], metrics_after=agent.metrics.model_dump(),
            project_id=project.project_id,
        )
        self.db.save_evolution(record)
        if self.write_yaml:
            self._persist_yaml(agent)
        if self.bus:
            await self.bus.publish(
                "agent.evolved", project_id=project.project_id, agent_id=agent.agent_id,
                message=f"{agent.name} evolved to v{agent.version} (score {score})",
                payload={"evolution_id": record.evolution_id, "lessons": added,
                         "skill_changes": skill_changes, "patch": patch},
            )
        logger.info("Evolved %s -> v%s (%s lessons)", agent.agent_id, agent.version, len(added))
        return record

    async def evolve_team(self, project: Project, room_id: Optional[str],
                          decisions: Sequence[Decision], tasks: Sequence[Task]) -> List[str]:
        evolved: List[str] = []
        for agent_id in project.team:
            if agent_id == "system":
                continue
            agent = self.directory.try_get(agent_id)
            if not agent:
                continue
            try:
                record = await self.evolve_agent(agent, project, room_id, decisions, tasks)
                if record:
                    evolved.append(agent_id)
            except Exception as exc:  # evolution must never break a project run
                logger.warning("Evolution failed for %s (%s)", agent_id, type(exc).__name__)
        return evolved

    def _persist_yaml(self, agent: AgentProfile) -> None:
        try:
            self.yaml_dir.mkdir(parents=True, exist_ok=True)
            (self.yaml_dir / f"{agent.agent_id}.yaml").write_text(
                self.directory.to_yaml(agent), encoding="utf-8"
            )
        except Exception as exc:  # pragma: no cover
            logger.debug("could not persist yaml for %s (%s)", agent.agent_id, type(exc).__name__)

    # -------------------------------------------------------------- rollback
    def rollback(self, evolution_id: str) -> AgentProfile:
        row = next((r for r in self.db.list_evolutions(limit=1000)
                    if r["evolution_id"] == evolution_id), None)
        if not row:
            raise ValueError(f"Unknown evolution {evolution_id}")
        record = EvolutionRecord(**row)
        agent = self.directory.get(record.agent_id)
        for lesson in record.lessons:
            if lesson in agent.learned_notes:
                agent.learned_notes.remove(lesson)
        for change in record.skill_changes:
            for skill in agent.skills:
                if skill.name == change.get("skill"):
                    skill.level = max(1, skill.level - 1)
        if record.prompt_patch:
            agent.instruction = agent.instruction.replace(f"- {record.prompt_patch}", "").strip()
        agent.version += 1
        agent.updated_at = now_ts()
        self.directory.save(agent)
        record.status = "rolled_back"
        self.db.save_evolution(record)
        if self.write_yaml:
            self._persist_yaml(agent)
        return agent

    def history(self, agent_id: Optional[str] = None) -> List[EvolutionRecord]:
        return [EvolutionRecord(**row) for row in self.db.list_evolutions(agent_id=agent_id)]
