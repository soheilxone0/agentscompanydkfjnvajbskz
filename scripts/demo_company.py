#!/usr/bin/env python3
"""Run the local collaboration engine and print its recorded output.

    python scripts/demo_company.py                 # default demo request
    python scripts/demo_company.py "Build a SaaS for dentists"

The default model is a deterministic simulation. This local-mode demo is not a
real-model/OpenAgents Workspace acceptance test. See workspace_real_pilot.py and
docs/acceptance-report.md for the separate experimental Workspace runtime and
its honestly reported results.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai_company.core.collaboration import BudgetState  # noqa: E402
from ai_company.core.knowledge import get_knowledge  # noqa: E402
from ai_company.org.directory import get_directory  # noqa: E402
from ai_company.runtime.company_service import get_service  # noqa: E402

BOLD, DIM, RESET = "\033[1m", "\033[2m", "\033[0m"
COLORS = ["\033[96m", "\033[93m", "\033[92m", "\033[95m", "\033[94m", "\033[91m", "\033[97m"]


def line(char: str = "─", width: int = 96) -> str:
    return char * width


async def main(request: str) -> None:
    directory = get_directory()
    directory.seed_if_empty()
    kb = get_knowledge()
    if not kb.list_docs():
        kb.seed_from_repo()
    service = get_service()

    print(f"{BOLD}AI Company OS — live demo{RESET}")
    print(f"{DIM}companies: {len(directory.list())} agents · knowledge: {kb.stats()['documents']} docs"
          f" · provider: {service.settings.llm_provider}/{service.settings.llm_model}{RESET}")
    print(f"{BOLD}\nFOUNDER → {request}{RESET}\n")

    project = service.create_project(goal=request)
    budget = service.budget_for(project)
    finished = await service.run_project_async(project, request, plan=None)

    colors = {}
    messages = service.engine.room_transcript(finished.room_id)
    for message in messages:
        if message.sender_id not in colors:
            colors[message.sender_id] = COLORS[len(colors) % len(COLORS)]
        colour = colors[message.sender_id]
        who = "FOUNDER" if message.sender_kind == "human" else message.sender_id
        agent = directory.try_get(message.sender_id)
        label = f"{agent.name} ({agent.role})" if agent else who
        reply = f" ↳{message.reply_to[-4:]}" if message.reply_to else ""
        print(f"{colour}{BOLD}{label}{RESET} {DIM}[{message.intent} · round {message.round}]{reply}{RESET}")
        for text_line in message.text.strip().splitlines():
            print(f"  {text_line}")
        citations = (message.metadata or {}).get("citations") or []
        if citations:
            print(f"  {DIM}refs: {', '.join(c['title'] for c in citations[:3])}{RESET}")
        print()

    decisions = service.engine.db.list_decisions(finished.project_id)
    if decisions:
        print(line("═"))
        print(f"{BOLD}DECISIONS{RESET}")
        for decision in decisions:
            print(f"\n{BOLD}{decision['topic']}{RESET}  [{decision['status']}]"
                  f"{'  ⚠ conflict' if decision['conflict'] else ''}")
            for agent_id, stance in decision["stances"].items():
                print(f"  - {agent_id:22s} {stance['stance']:8s} {stance['rationale'][:110]}")
            if decision["resolution"]:
                print(f"  → CEO: {decision['resolution'][:220]}")

    tasks = service.engine.db.list_tasks(finished.project_id)
    print(f"\n{line('═')}\n{BOLD}TASKS & QUALITY GATE{RESET}")
    for task in tasks:
        print(f"  [{task['status']:16s}] {task['title']} ({task['assignee']})")
        for note in task["review_notes"]:
            print(f"      QA: {note['verdict']} {('; '.join(note['required_changes'] or []))[:120]}")

    artifacts = service.engine.db.list_artifacts(finished.project_id)
    if artifacts:
        print(f"\n{line('═')}\n{BOLD}DELIVERABLE (v{artifacts[0]['version']}, by {artifacts[0]['author']}){RESET}")
        print("\n".join(artifacts[0]["content"].splitlines()[:28]))

    print(f"\n{line('═')}\n{BOLD}CEO SUMMARY{RESET}\n{finished.summary}")
    print(f"\n{BOLD}EVOLVED AGENTS{RESET}: {', '.join(finished.evolved_agents) or 'none'}")
    for agent_id in finished.evolved_agents[:4]:
        agent = directory.get(agent_id)
        print(f"  {agent.name} → v{agent.version} (score {agent.metrics.score}/10)")
        for note in agent.learned_notes[-2:]:
            print(f"    · {note}")
    print(f"\n{BOLD}USAGE{RESET}: {finished.usage}")
    print(f"{BOLD}STATUS{RESET}: {finished.status} · stop reason: {finished.stop_reason}")


if __name__ == "__main__":
    request_text = " ".join(sys.argv[1:]).strip() or "یک کسب‌وکار آنلاین جدید طراحی کن — design a new online business"
    asyncio.run(main(request_text))
