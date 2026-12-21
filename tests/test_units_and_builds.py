"""A unit is several agents, and a software request produces software.

Two founder corrections are pinned here:

* "a unit is not an agent -- a unit is made of several agents". A unit must be
  chaired, written and reviewed by three different agents, and a unit reviewer
  must not be the same agent who then performs global quality control.
* "every request must be carried out exactly and completely". A request for a
  game must leave real files on disk and a run result, not a document claiming
  a game exists.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from ai_company.core.build_lab import (BuildError, _needs_repair, describe_faults,
                                       detect_runtime, inspect_static, probe_game,
                                       project_manifest, run_build, write_files)
from ai_company.core.software_acceptance import (GAME_SPRITE_IDS, _browser_executable,
                                                 probe_browser, validate_game_art)
from ai_company.org.roster import DEPARTMENTS, build_roster
from ai_company.org.units import (StaffingShortfall, audit_squads, describe_squad,
                                  staff_squad)

GAME_HTML = """<!doctype html><html><head><title>Street</title></head><body>
<canvas id=c width=800 height=600></canvas><script src="game.js"></script></body></html>"""

GAME_JS = """const cv = document.getElementById('c'), x = cv.getContext('2d');
let car = {x: 380, y: 520}, keys = {}, score = 0;
addEventListener('keydown', e => keys[e.key] = 1);
function tick() {
  x.fillStyle = '#101018'; x.fillRect(0, 0, 800, 600);
  if (keys.ArrowLeft) car.x -= 5;
  x.fillStyle = '#ff8a00'; x.fillRect(car.x, car.y, 40, 60);
  x.fillStyle = '#fff'; x.fillText('Score ' + score, 20, 30); score++;
  requestAnimationFrame(tick);
}
tick();"""


# --------------------------------------------------------------------- builds

@pytest.mark.asyncio
async def test_builder_model_wait_is_bounded_by_the_remaining_project_budget(monkeypatch):
    import asyncio
    import ai_company.core.build_lab as build_lab
    import ai_company.core.llm as llm_module
    from ai_company.core.collaboration import BudgetState

    entered = asyncio.Event()

    async def never_finishes(*_args, **_kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(llm_module, "call_llm", never_finishes)
    budget = BudgetState(max_rounds=1, max_turns=10, max_seconds=1, max_tokens=1000)
    budget.started_at -= 0.8
    with pytest.raises(asyncio.TimeoutError):
        await build_lab._call_build_model(
            object(), [], budget=budget, agent_id="builder", project_id="budget-test",
            kind="build_files", temperature=0.2, max_tokens=100)
    assert entered.is_set()
    assert budget.turns == 1
    from ai_company.core.activity import get_activity_tracker
    assert get_activity_tracker().snapshot("budget-test") == []


def test_a_driving_game_is_written_and_probed_not_just_described(tmp_path):
    """The whole point: real files, and the loop really paints."""
    written = write_files(tmp_path, {"index.html": GAME_HTML, "game.js": GAME_JS})
    assert written["count"] == 2
    runtime = detect_runtime([f["path"] for f in written["files"]])
    assert runtime["kind"] == "static"
    inspection = inspect_static(tmp_path, runtime)
    assert inspection["has_canvas"] and inspection["has_script"]
    assert inspection["title"] == "Street"
    probe = probe_game(tmp_path)
    if not probe.get("probed"):
        pytest.skip(f"node is unavailable here: {probe.get('reason')}")
    assert probe["ran"] is True, probe
    assert probe["draws"] > 2, "a game that paints nothing is not a game"
    assert probe["verdict"] == "the game loop runs and paints"


def test_a_broken_script_is_reported_rather_than_called_a_game(tmp_path):
    write_files(tmp_path, {"index.html": GAME_HTML,
                           "game.js": "throw new Error('boom');"})
    probe = probe_game(tmp_path)
    if not probe.get("probed"):
        pytest.skip(f"node is unavailable here: {probe.get('reason')}")
    assert probe["ran"] is False
    assert "boom" in probe["verdict"]


def _browser_fixture_files():
    symbols = "\\n".join(
        f'<symbol id="{name}" viewBox="0 0 10 10"><rect width="10" height="10" fill="#e0a030"/></symbol>'
        for name in GAME_SPRITE_IDS)
    sheet = f'<svg xmlns="http://www.w3.org/2000/svg">{symbols}</svg>'
    uses = "".join(
        f'<use href="assets/sprites.svg#{name}" x="{index * 12}" y="0" width="10" height="10"/>'
        for index, name in enumerate(GAME_SPRITE_IDS))
    page = f'''<!doctype html><html><head><meta charset="utf-8"><title>Browser game test</title></head>
      <body><header>MARIO SCORE WORLD 1-1 TIME</header>
      <svg xmlns="http://www.w3.org/2000/svg" width="120" height="20">{uses}</svg>
      <script src="game.js"></script></body></html>'''
    script = """let x = 10;
      document.addEventListener('keydown', (event) => { if (event.key === 'ArrowRight') x += 5; });
      window.__GAME_TEST__ = {ready: true, getState: () => ({ready: true, playerX: x})};"""
    return {"index.html": page, "game.js": script, "assets/sprites.svg": sheet}


def test_game_art_must_exist_be_drawable_and_be_referenced(tmp_path):
    write_files(tmp_path, _browser_fixture_files())
    result = validate_game_art(tmp_path, "Build a Mario browser game")
    assert result["required"] and result["passed"], result
    assert set(result["symbols"]) == set(GAME_SPRITE_IDS)

    sprite_sheet = tmp_path / "assets" / "sprites.svg"
    sprite_sheet.write_text(sprite_sheet.read_text().replace(
        '<symbol id="coin" viewBox="0 0 10 10"><rect width="10" height="10" fill="#e0a030"/></symbol>',
        ""), encoding="utf-8")
    result = validate_game_art(tmp_path, "Build a Mario browser game")
    assert result["passed"] is False
    assert "coin" in result["missing"]


def test_departmental_completion_gate_rejects_missing_game_art_and_browser_proof():
    from types import SimpleNamespace
    from ai_company.runtime.departmental import DepartmentalRun

    stage = {"key": "engineering", "kind": "other:engineering"}
    runner = object.__new__(DepartmentalRun)
    runner.project = SimpleNamespace(goal="Build a playable Mario game in a browser")
    runner.state = {"stages": [stage]}
    runner.checkpoint = lambda: None
    evidence = {"build_ok": True, "built": {
        "built": True, "files": [{"path": "index.html"}], "count": 1,
        "build": {"ran": False}, "inspection": {"inspected": True},
    }}
    result = runner._record_build_result(stage, evidence)
    assert result["ok"] is False
    assert "Browser acceptance failed" in result["run_text"]
    assert "Browser acceptance failed" in runner._build_gate_issue(stage)


def test_builder_allows_the_requested_35000_token_output_limit():
    from ai_company.core.build_lab import _BUILD_MAX_OUTPUT_TOKENS

    assert _BUILD_MAX_OUTPUT_TOKENS == 35000


def test_departmental_build_output_limit_uses_agent_and_company_settings():
    from types import SimpleNamespace
    from ai_company.runtime.departmental import DepartmentalRun

    runner = object.__new__(DepartmentalRun)
    runner.service = SimpleNamespace(settings=SimpleNamespace(llm_max_tokens=35000))
    assert runner._build_output_token_limit(SimpleNamespace(max_tokens=None)) == 35000
    assert runner._build_output_token_limit(SimpleNamespace(max_tokens=8000)) == 8000
    assert runner._build_output_token_limit(SimpleNamespace(max_tokens=32768)) == 32768
    assert runner._build_output_token_limit(SimpleNamespace(max_tokens=40000)) == 35000


@pytest.mark.asyncio
async def test_research_gather_passes_output_limit_into_builder(tmp_path, monkeypatch):
    from ai_company.core import build_lab, research_loop

    seen = {}
    monkeypatch.setattr(build_lab, "workspace_root", lambda _db, _project_id: tmp_path)

    async def fake_generate_project(_llm, _request, **kwargs):
        seen["max_output_tokens"] = kwargs.get("max_output_tokens")
        return {"built": False, "reason": "test only"}

    monkeypatch.setattr(build_lab, "generate_project", fake_generate_project)
    await research_loop.gather(
        {"build": True}, db=object(), llm=object(), request="Build a small app",
        max_output_tokens=35000)
    assert seen["max_output_tokens"] == 35000


def test_art_and_real_browser_failures_are_actionable_build_faults():
    request = "Build a playable Mario game in a browser"
    bad_art = {"built": True, "art_validation": {"required": True, "passed": False,
                "missing": ["goomba"], "reason": "sprite artwork is missing"}}
    assert _needs_repair(bad_art, request)
    assert "goomba" in describe_faults(bad_art)

    bad_browser = {"built": True, "browser_probe": {"required": True, "probed": True,
                    "passed": False, "reason": "ArrowRight did not move the player"}}
    assert _needs_repair(bad_browser, request)
    assert "ArrowRight" in describe_faults(bad_browser)

    unavailable_browser = {"built": True,
                           "art_validation": {"required": True, "passed": True},
                           "browser_probe": {"required": True, "probed": False,
                                             "passed": False, "environment": True,
                                             "reason": "Chrome is unavailable"}}
    assert not _needs_repair(unavailable_browser, request)
    assert "not tested" not in describe_faults(unavailable_browser)
    assert "Chrome is unavailable" in describe_faults(unavailable_browser)

    missing_page = {"built": True,
                    "art_validation": {"required": True, "passed": True},
                    "browser_probe": {"required": True, "probed": False, "passed": False,
                                      "environment": False, "reason": "index.html is missing"}}
    assert _needs_repair(missing_page, request)


@pytest.mark.asyncio
async def test_real_browser_acceptance_loads_art_and_exercises_input(tmp_path):
    if not _browser_executable():
        pytest.skip("no system Chromium/Chrome is installed for a real-browser test")
    write_files(tmp_path, _browser_fixture_files())
    result = await probe_browser(tmp_path, "Build a Mario browser game", timeout=10)
    assert result["probed"] is True, result
    assert result["passed"] is True, result
    assert result["player_x_after"] > result["player_x_before"]
    assert set(result["visible_sprites"]) == set(GAME_SPRITE_IDS)
    assert Path(result["screenshot"]).is_file()


def test_project_manifest_keeps_earlier_assets_but_excludes_probe_screenshots(tmp_path):
    write_files(tmp_path, {"index.html": GAME_HTML, "assets/sprites.svg": "<svg/>",
                           "game.js": GAME_JS})
    (tmp_path / "browser-preview.png").write_bytes(b"probe screenshot")
    manifest = project_manifest(tmp_path)
    paths = {row["path"] for row in manifest["files"]}
    assert paths == {"index.html", "assets/sprites.svg", "game.js"}
    assert manifest["count"] == 3


@pytest.mark.asyncio
async def test_builder_retries_transient_429_and_charges_each_call(tmp_path, monkeypatch):
    import ai_company.core.build_lab as build_lab
    import ai_company.core.llm as llm_module
    from ai_company.core.collaboration import BudgetState
    from ai_company.core.llm import LLMResponse

    monkeypatch.setattr(build_lab, "BUILD_PROVIDER_RETRY_BACKOFF_SECONDS", (0, 0, 0))
    attempts = {"n": 0}
    html = "<!doctype html><html><head><title>Built</title></head><body>ready</body></html>"

    async def limited_then_ready(_llm, _messages, **_kwargs):
        attempts["n"] += 1
        if attempts["n"] <= 3:
            return LLMResponse(text="", provider="openai-compatible", model="free-test",
                               error="HTTP 429: cache_only_cold", tokens_in=0, tokens_out=0)
        return LLMResponse(text=json.dumps({"files": {"index.html": html}}),
                           provider="openai-compatible", model="free-test",
                           tokens_in=10, tokens_out=20)

    monkeypatch.setattr(llm_module, "call_llm", limited_then_ready)
    budget = BudgetState(max_rounds=1, max_turns=10, max_seconds=60, max_tokens=100_000)
    result = await build_lab.generate_project(
        object(), "Build a small app", workdir=tmp_path, budget=budget)

    assert result["built"] is True, result
    assert attempts["n"] == 4
    assert budget.turns == 4
    assert budget.tokens == 30


@pytest.mark.asyncio
async def test_builder_retries_read_timeout_and_recovers(tmp_path, monkeypatch):
    import ai_company.core.build_lab as build_lab
    import ai_company.core.llm as llm_module
    from ai_company.core.collaboration import BudgetState
    from ai_company.core.llm import LLMResponse

    monkeypatch.setattr(build_lab, "BUILD_PROVIDER_RETRY_BACKOFF_SECONDS", (0, 0, 0))
    attempts = {"n": 0}
    html = "<!doctype html><html><head><title>Built</title></head><body>ready</body></html>"

    async def timeout_then_ready(_llm, _messages, **_kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return LLMResponse(text="", provider="openai-compatible", model="free-test",
                               error="ReadTimeout: provider response exceeded the request timeout")
        return LLMResponse(text=json.dumps({"files": {"index.html": html}}),
                           provider="openai-compatible", model="free-test",
                           tokens_in=10, tokens_out=20)

    monkeypatch.setattr(llm_module, "call_llm", timeout_then_ready)
    budget = BudgetState(max_rounds=1, max_turns=10, max_seconds=60, max_tokens=100_000)
    result = await build_lab.generate_project(
        object(), "Build a small app", workdir=tmp_path, budget=budget)

    assert result["built"] is True, result
    assert attempts["n"] == 2
    assert budget.turns == 2
    assert budget.tokens == 30


@pytest.mark.asyncio
async def test_builder_stops_after_bounded_read_timeout_retries(tmp_path, monkeypatch):
    import ai_company.core.build_lab as build_lab
    import ai_company.core.llm as llm_module
    from ai_company.core.collaboration import BudgetState
    from ai_company.core.llm import LLMResponse

    monkeypatch.setattr(build_lab, "BUILD_PROVIDER_RETRY_BACKOFF_SECONDS", (0, 0, 0))
    attempts = {"n": 0}

    async def always_timeout(_llm, _messages, **_kwargs):
        attempts["n"] += 1
        return LLMResponse(text="", provider="openai-compatible", model="free-test",
                           error="ReadTimeout: provider response exceeded the request timeout")

    monkeypatch.setattr(llm_module, "call_llm", always_timeout)
    budget = BudgetState(max_rounds=1, max_turns=10, max_seconds=60, max_tokens=100_000)
    result = await build_lab.generate_project(
        object(), "Build a small app", workdir=tmp_path, budget=budget)

    assert result["built"] is False
    assert result["provider_error"] == "ReadTimeout"
    assert result["reason"].endswith("(ReadTimeout)")
    assert attempts["n"] == 4
    assert budget.turns == 4
    assert "ReadTimeout" in build_lab.BUILD_TRANSIENT_PROVIDER_ERRORS


@pytest.mark.asyncio
async def test_builder_exposes_exhausted_provider_limit_instead_of_hiding_it(tmp_path, monkeypatch):
    import ai_company.core.build_lab as build_lab
    import ai_company.core.llm as llm_module
    from ai_company.core.collaboration import BudgetState
    from ai_company.core.llm import LLMResponse

    monkeypatch.setattr(build_lab, "BUILD_PROVIDER_RETRY_BACKOFF_SECONDS", (0, 0, 0))
    attempts = {"n": 0}

    async def always_limited(_llm, _messages, **_kwargs):
        attempts["n"] += 1
        return LLMResponse(text="", provider="openai-compatible", model="free-test",
                           error="HTTP 429: cache_only_cold", tokens_in=0, tokens_out=0)

    monkeypatch.setattr(llm_module, "call_llm", always_limited)
    budget = BudgetState(max_rounds=1, max_turns=10, max_seconds=60, max_tokens=100_000)
    result = await build_lab.generate_project(
        object(), "Build a small app", workdir=tmp_path, budget=budget)

    assert result["built"] is False
    assert result["provider_error"] == "HTTP 429"
    assert "HTTP 429" in result["reason"]
    assert attempts["n"] == 4
    assert budget.turns == 4


@pytest.mark.asyncio
async def test_builder_grows_output_budget_after_a_truncated_reply(tmp_path, monkeypatch):
    import ai_company.core.llm as llm_module
    from ai_company.core import build_lab
    from ai_company.core.collaboration import BudgetState
    from ai_company.core.llm import LLMResponse

    attempted_budgets = []
    html = "<!doctype html><html><head><title>Built</title></head><body>ready</body></html>"

    async def truncated_then_ready(_llm, _messages, **kwargs):
        attempted_budgets.append(kwargs["max_tokens"])
        if len(attempted_budgets) == 1:
            return LLMResponse(text="", provider="openai-compatible", model="free-test",
                               error="The answer was cut off by the output limit before any text (finish_reason=length)",
                               raw={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]},
                               tokens_in=5, tokens_out=7900)
        return LLMResponse(text=json.dumps({"files": {"index.html": html}}),
                           provider="openai-compatible", model="free-test",
                           tokens_in=10, tokens_out=20)

    monkeypatch.setattr(llm_module, "call_llm", truncated_then_ready)
    budget = BudgetState(max_rounds=1, max_turns=10, max_seconds=60, max_tokens=100_000)
    result = await build_lab.generate_project(
        object(), "Build a small app", workdir=tmp_path, budget=budget,
        max_output_tokens=8000)

    assert result["built"] is True, result
    assert attempted_budgets == [8000, 16000]
    assert budget.turns == 2
    assert budget.tokens == 7935


@pytest.mark.asyncio
async def test_builder_stops_after_bounded_output_limit_retries(tmp_path, monkeypatch):
    import ai_company.core.llm as llm_module
    from ai_company.core import build_lab
    from ai_company.core.collaboration import BudgetState
    from ai_company.core.llm import LLMResponse

    attempted_budgets = []

    async def always_truncated(_llm, _messages, **kwargs):
        output_limit = kwargs["max_tokens"]
        attempted_budgets.append(output_limit)
        return LLMResponse(text="", provider="openai-compatible", model="free-test",
                           error="The answer was cut off by the output limit before any text (finish_reason=length)",
                           raw={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]},
                           tokens_in=1, tokens_out=output_limit)

    monkeypatch.setattr(llm_module, "call_llm", always_truncated)
    budget = BudgetState(max_rounds=1, max_turns=10, max_seconds=60, max_tokens=100_000)
    result = await build_lab.generate_project(
        object(), "Build a small app", workdir=tmp_path, budget=budget,
        max_output_tokens=8000)

    assert result["built"] is False
    assert result["provider_error"].startswith("The answer was cut off by the output limit")
    assert attempted_budgets == [8000, 16000, 32000]
    assert budget.turns == 3
    assert budget.tokens == 56003


def test_a_page_is_not_sent_to_node_just_because_it_has_a_script(tmp_path):
    """Regression: any .js was routed to node, where document does not exist."""
    files = write_files(tmp_path, {"index.html": GAME_HTML, "game.js": GAME_JS})
    runtime = detect_runtime([f["path"] for f in files["files"]])
    assert runtime["kind"] == "static", "a browser game must be inspected, not run under node"
    assert run_build(tmp_path, runtime).get("ran") is not True


def test_a_node_project_runs_its_own_test_script(tmp_path):
    write_files(tmp_path, {
        "package.json": json.dumps({"name": "g", "version": "1.0.0",
                                    "scripts": {"test": "node check.js"}}),
        "check.js": "console.log('movement ok');",
    })
    runtime = detect_runtime(["package.json", "check.js"])
    assert runtime["kind"] == "node"
    result = run_build(tmp_path, runtime)
    assert result["ran"] and result["exit_code"] == 0
    assert "movement ok" in result["stdout"]


def test_a_failing_build_is_a_result_not_an_exception(tmp_path):
    write_files(tmp_path, {
        "package.json": json.dumps({"name": "g", "version": "1.0.0",
                                    "scripts": {"test": "node check.js"}}),
        "check.js": "process.exit(3);",
    })
    result = run_build(tmp_path, detect_runtime(["package.json", "check.js"]))
    assert result["ran"] is True and result["ok"] is False and result["exit_code"] == 3


def test_files_cannot_escape_the_project_folder(tmp_path):
    for bad in ("../outside.txt", "/etc/passwd", "a/../../b.txt"):
        with pytest.raises(BuildError):
            write_files(tmp_path, {bad: "x"})
    assert not (tmp_path.parent / "outside.txt").exists()


def test_an_unknown_command_is_never_invented(tmp_path):
    write_files(tmp_path, {"package.json": json.dumps({"name": "g", "version": "1.0.0"})})
    result = run_build(tmp_path, {"kind": "node", "reason": "package.json"})
    assert result["ran"] is False
    assert "no build, test, start or main entry" in result["reason"]


# ---------------------------------------------------------------------- units

def test_every_unit_has_three_different_agents():
    profiles = {a.agent_id: a for a in build_roster()}
    leads = ["product_manager", "project_manager"]
    squads = [staff_squad(department=name, members=[m for m in members if m != "ceo"],
                          profiles=profiles, ceo_id="ceo", peer_leads=leads,
                          peers=[a.agent_id for a in profiles.values()],
                          bench=["qa_reviewer"])
              for name, members in DEPARTMENTS.items() if any(m != "ceo" for m in members)]
    assert len(squads) == 10
    audit = audit_squads(squads)
    assert audit["all_multi_agent"] is True, audit
    for squad in squads:
        roles = {squad["manager"], squad["producer"], squad["reviewer"]}
        assert len(roles) == 3, describe_squad(squad)


def test_a_unit_reviewer_is_never_the_agent_who_then_does_quality_control():
    """The bug this pins: qa_reviewer signed as "unit review" and "quality control"."""
    profiles = {a.agent_id: a for a in build_roster()}
    squad = staff_squad(department="Strategy", members=["business_strategist"],
                        profiles=profiles, ceo_id="ceo",
                        peer_leads=["product_manager"],
                        peers=["researcher", "ux_designer"],
                        bench=["qa_reviewer"])
    assert squad["reviewer"] != "qa_reviewer"
    assert squad["reviewer_source"] == "peer lead"
    assert describe_squad(squad).startswith("Strategy unit")


def test_a_unit_that_cannot_be_staffed_says_which_chair_is_empty():
    only = "solo_agent"
    profiles = {only: type("P", (), {"role": "Developer", "department": "Eng"})()}
    with pytest.raises(StaffingShortfall) as error:
        staff_squad(department="Eng", members=[only], profiles=profiles, ceo_id="")
    # With nobody senior to chair it, the manager chair is the first empty one.
    assert "no separate manager" in str(error.value)
    # Asking for an explicit understaffed unit reports the gap instead of hiding it.
    squad = staff_squad(department="Eng", members=[only], profiles=profiles, ceo_id="",
                        allow_understaffed=True)
    assert squad["staffed"] is False and squad["shortfall"] == "manager"
    assert audit_squads([squad])["all_multi_agent"] is False


def test_the_author_never_chairs_or_reviews_its_own_unit():
    profiles = {a.agent_id: a for a in build_roster()}
    squad = staff_squad(department="Engineering", members=["software_architect", "developer"],
                        profiles=profiles, ceo_id="ceo", producer="developer")
    assert squad["producer"] == "developer"
    assert squad["manager"] != "developer"
    assert squad["reviewer"] != "developer"


# ------------------------------------------------------------------- end / end

@pytest.mark.asyncio
async def test_a_build_request_produces_files_and_reaches_the_reviewer(tmp_path):
    """The build block is what the reviewer reads, so it must be in the prompt."""
    import ai_company.core.collaboration as collaboration
    from ai_company.core import research_loop
    from ai_company.core.llm import LLMResponse

    written = write_files(tmp_path, {"index.html": GAME_HTML, "game.js": GAME_JS})
    runtime = detect_runtime([f["path"] for f in written["files"]])
    built = {"built": True, "files": written["files"], "count": written["count"],
             "runtime": runtime, "build": run_build(tmp_path, runtime),
             "inspection": inspect_static(tmp_path, runtime), "how_to_run": "open index.html"}
    if shutil.which("node"):
        built["inspection"]["probe"] = probe_game(tmp_path)

    evidence = {"sources": [], "evidence": [], "software": [], "versions": {},
                "installed": [], "built": built, "errors": [], "searched": 0, "read": 0,
                "software_found": 0, "installed_count": 0, "build_ok": True}
    block = research_loop.render(evidence)
    assert "[B] REAL BUILD: 2 files written (index.html, game.js)" in block
    if shutil.which("node"):
        assert "Script probe:" in block
        assert "the game loop runs and paints" in block


def test_a_failed_build_tells_the_reviewer_not_to_claim_delivery():
    from ai_company.core import research_loop
    evidence = {"sources": [], "evidence": [], "software": [], "versions": {},
                "installed": [], "errors": [], "searched": 0, "read": 0,
                "software_found": 0, "installed_count": 0, "build_ok": False,
                "built": {"built": False, "reason": "the model did not return a file set"}}
    block = research_loop.render(evidence)
    assert "SOFTWARE BUILD FAILED" in block
    assert "Do not describe software as delivered" in block


def test_a_short_api_key_does_not_corrupt_model_output():
    """A test key of "x" turned index.html into inde[REDACTED].html."""
    from ai_company.core.llm import redact_secret
    assert redact_secret("index.html", "x") == "index.html"
    assert redact_secret("a secret sk-abcdef1234567890 here", "sk-abcdef1234567890") == \
        "a secret [REDACTED] here"


@pytest.mark.asyncio
async def test_the_departmental_pipeline_assigns_a_real_unit_reviewer(company):
    """End to end: every stage is chaired, written and reviewed by three agents.

    The unit reviewer used to be the QA bench, which also ran quality control on
    the same artifact -- one agent signing twice.
    """
    service = company["service"]
    service.settings.max_turns = 100
    service.settings.max_rounds = 3
    service.settings.evolution_enabled = False
    for agent_id, role, department in [("research_manager_test", "Research Manager", "Research"),
                                       ("content_manager_test", "Content Manager", "Content")]:
        service.directory.create(agent_id=agent_id, name=role, role=role, department=department)
    project = service.create_project(goal="Prepare a school management proposal",
                                     name="School", workflow_mode="departmental")
    plan = {"team": ["business_strategist", "researcher", "research_manager_test", "copywriter",
                     "content_manager_test", "qa_reviewer"], "tasks": [], "success_criteria": [],
            "_provider": "mock", "_model": "scripted"}
    result = await service.run_project_async(project, plan=plan)
    assert result.status.value == "completed"
    stages = result.metadata["departmental"]["stages"]
    assert stages
    for stage in stages:
        squad = stage["squad"]
        roles = {squad["manager"], squad["producer"], squad["reviewer"]}
        assert len(roles) == 3, describe_squad(squad)
        assert squad["producer"] == stage["producer"]
        # The unit's own reviewer must run in the unit's room, before QA.
        lanes = [r["lane"] for r in stage["reviews"]]
        assert "unit review" in lanes, lanes
        unit_review = next(r for r in stage["reviews"] if r["lane"] == "unit review")
        assert unit_review["reviewer"] == squad["reviewer"]
        assert unit_review["reviewer"] != "qa_reviewer", "unit review and QA must not be one agent"
        assert lanes.index("unit review") < lanes.index("quality control")
        assert all(r["reviewer"] != stage["artifact_id"] for r in stage["reviews"])


@pytest.mark.asyncio
async def test_a_software_request_builds_files_instead_of_writing_a_document(company, monkeypatch):
    """A request for a game must leave files on disk and a run verdict."""
    import ai_company.core.build_lab as build_lab
    import ai_company.core.collaboration as collaboration
    from ai_company.core.llm import LLMResponse

    service = company["service"]
    service.settings.max_turns = 60
    service.settings.evolution_enabled = False
    project = service.create_project(goal="Build a small playable driving game",
                                     name="Game", workflow_mode="departmental")
    built_dirs = []

    async def fake_generate(llm, request, *, workdir, **kwargs):
        workdir = Path(workdir)
        written = write_files(workdir, {"index.html": GAME_HTML, "game.js": GAME_JS})
        runtime = detect_runtime([f["path"] for f in written["files"]])
        built_dirs.append(workdir)
        return {"built": True, "files": written["files"], "count": written["count"],
                "runtime": runtime, "build": run_build(workdir, runtime),
                "inspection": inspect_static(workdir, runtime), "how_to_run": "open index.html"}

    monkeypatch.setattr(build_lab, "generate_project", fake_generate)
    original = collaboration.call_llm

    async def wants_a_build(llm, messages, **kwargs):
        if kwargs.get("kind") == "research_plan":
            return LLMResponse(text=json.dumps({"queries": [], "pages": [], "software": [],
                                                "install": [], "build": True}),
                               provider="mock", model="scripted", tokens_in=1, tokens_out=1)
        return await original(llm, messages, **kwargs)

    # research_loop imports call_llm directly, so patch that module too.
    import ai_company.core.research_loop as research_loop
    monkeypatch.setattr(collaboration, "call_llm", wants_a_build)
    monkeypatch.setattr(research_loop, "call_llm", wants_a_build)
    result = await service.run_project_async(project, plan={
        "team": ["developer", "software_architect", "qa_reviewer"], "tasks": [],
        "success_criteria": [], "_provider": "mock", "_model": "scripted"})
    assert built_dirs, "a software request must reach the build step"
    on_disk = sorted(p.name for p in built_dirs[0].iterdir() if p.suffix in {".html", ".js"})
    assert on_disk == ["game.js", "index.html"], on_disk
    events = service.db.list_events(project.project_id, limit=400)
    assert any(e["type"] in {"build.completed", "build.failed"} for e in events), \
        "the build result must be visible in the room, not only in logs"
    assert result.status.value in {"completed", "review"}


RICH_GAME = """const cv = document.getElementById('c'), x = cv.getContext('2d');
const car = {x: 400, y: 520};
function world() {
  x.fillStyle = '#2b3a2b'; x.fillRect(0, 0, 800, 600);
  x.fillStyle = '#3a3a46'; x.fillRect(0, 190, 800, 88);
  for (let i = 0; i < 800; i += 60) x.fillRect(i, 234, 32, 4);
  x.fillStyle = '#6b6b78'; x.fillRect(260, 190, 280, 220);
  for (const [dx, dy] of [[16,16],[146,16],[16,116],[146,116]]) {
    x.fillStyle = '#8d5a4a'; x.fillRect(260 + dx, 190 + dy, 110, 80);
    for (let wy = 0; wy < 50; wy += 26) for (let wx = 8; wx < 90; wx += 26)
      x.fillRect(260 + dx + wx, 190 + dy + 22 + wy, 14, 12);
  }
  x.fillStyle = '#b23a48'; x.fillRect(300, 120, 32, 52);
  x.fillStyle = '#38d66b'; x.fillRect(150, 60, 20, 20);
}
function tick() {
  world();
  x.fillStyle = '#ff8a00'; x.fillRect(car.x, car.y, 34, 58);
  x.fillStyle = '#fff'; x.fillText('SCORE', 20, 30);
  requestAnimationFrame(tick);
}
tick();"""


def test_a_single_box_on_an_empty_field_is_called_nearly_empty(tmp_path):
    """The shipped game ran and painted -- one box on nothing. That failed the
    founder's brief while passing a check that only counted draw calls."""
    write_files(tmp_path, {"index.html": GAME_HTML,
                           "game.js": "const c=document.getElementById('c'),x=c.getContext('2d');"
                                      "function t(){x.fillStyle='#2a2a3a';x.fillRect(0,0,800,600);"
                                      "x.fillStyle='#f80';x.fillRect(400,300,40,60);"
                                      "requestAnimationFrame(t);}t();"})
    probe = probe_game(tmp_path)
    if not probe.get("probed"):
        pytest.skip("node is unavailable here")
    assert probe["ran"] is True
    assert "nearly empty" in probe["scene"], probe
    assert probe["rects_per_frame"] < 8


def test_a_real_game_world_is_called_populated(tmp_path):
    write_files(tmp_path, {"index.html": GAME_HTML, "game.js": RICH_GAME})
    probe = probe_game(tmp_path)
    if not probe.get("probed"):
        pytest.skip("node is unavailable here")
    assert probe["ran"] is True, probe
    assert "populated" in probe["scene"], probe
    assert probe["rects_per_frame"] > 30, probe


def test_the_probe_works_with_a_relative_working_directory(tmp_path, monkeypatch):
    """Regression: a relative workdir gave node a relative require() path,
    which printed nothing and was reported as 'no output'."""
    write_files(tmp_path, {"index.html": GAME_HTML, "game.js": RICH_GAME})
    monkeypatch.chdir(tmp_path.parent)
    probe = probe_game(Path(tmp_path.name))
    if not probe.get("probed"):
        pytest.skip("node is unavailable here")
    assert probe["ran"] is True, probe
    assert probe["frames"] >= 1


def test_a_silent_script_yields_a_verdict_not_a_crash(tmp_path):
    write_files(tmp_path, {"index.html": GAME_HTML, "game.js": "process.exit(0);"})
    probe = probe_game(tmp_path)   # must not raise IndexError
    if not probe.get("probed"):
        pytest.skip("node is unavailable here")
    assert probe["ran"] is False
    assert probe["verdict"]


def test_the_reviewer_is_told_when_the_world_is_empty():
    from ai_company.core import research_loop
    evidence = {"sources": [], "evidence": [], "software": [], "versions": {},
                "installed": [], "errors": [], "searched": 0, "read": 0,
                "software_found": 0, "installed_count": 0, "build_ok": True,
                "built": {"built": True, "files": [{"path": "game.js", "bytes": 900}],
                          "count": 1, "runtime": {"kind": "static"},
                          "build": {"ran": False, "reason": "page"},
                          "inspection": {"verdict": "a page with a canvas", "probe": {
                              "probed": True, "ran": True, "frames": 6, "draws": 21,
                              "rects": 21, "texts": ["Score 0"],
                              "verdict": "the game loop runs and paints",
                              "scene": "nearly empty: 3.5 shapes per frame -- "
                                       "a single object on a blank background, no world around it"}}}}
    block = research_loop.render(evidence)
    assert "Scene check: nearly empty" in block
    assert "no world around it" in block


# -------------------------------------------- relevance and visual matching

def test_a_deliverable_about_something_else_is_rejected_in_code():
    """The real failure: a literary-fiction strategy document, approved by
    every reviewer, for a request to build a driving game."""
    from ai_company.core.evaluation import relevance_gap
    request = ("Build a small playable driving game. A car moved with arrow keys "
               "around a city block, with a score. It must actually run in a browser.")
    off_topic = ("Segment: Iranian readers aged 25-45 who buy literary fiction as gifts, "
                 "plus secondary-school teachers building classroom libraries.")
    on_topic = ("A top-down driving game: move the car with arrow keys around a city "
                "block, avoid traffic, score points. Open index.html in a browser.")
    bad, good = relevance_gap(request, off_topic), relevance_gap(request, on_topic)
    assert bad["passes"] is False and bad["coverage"] < 0.2
    assert good["passes"] is True and good["coverage"] > 0.5
    assert "does not address the request" in bad["reason"]
    assert "game" in bad["missing"] or "driving" in bad["missing"]


def test_relevance_names_the_words_that_are_missing():
    from ai_company.core.evaluation import relevance_gap
    gap = relevance_gap("Build a realistic open-world crime game at night",
                        "We will write a marketing plan.")
    assert gap["passes"] is False
    assert "realistic" in gap["missing"] and "crime" in gap["missing"]


def test_a_reference_image_becomes_a_measured_target(tmp_path):
    from PIL import Image
    from ai_company.core.visual_target import art_direction, compare, profile_image

    night = Image.new("RGB", (200, 200))
    for y in range(200):
        for x in range(200):
            night.putpixel((x, y), (20 + x // 8, 8, 40 + y // 6))
    night_path = tmp_path / "night.png"
    night.save(night_path)

    ref = profile_image(night_path)
    assert ref["size"] == (200, 200)
    assert len(ref["palette"]) == 8
    assert len(ref["hue_distribution"]) == 18
    # The same image scores near-perfect against itself.
    own = compare(ref, profile_image(night_path))
    assert own["score"] > 95, own
    assert "no large gap" in own["gaps"][0]

    flat = Image.new("RGB", (200, 200), (240, 240, 240))
    flat_path = tmp_path / "flat.png"
    flat.save(flat_path)
    against = compare(ref, profile_image(flat_path))
    assert against["score"] < own["score"]
    assert against["verdict"] in {"different visual world", "nothing in common"}
    assert art_direction(ref).startswith("Match this measured look")


def test_a_flat_fill_is_not_a_matched_look(tmp_path):
    """A bright flat rectangle must not be scored as close to a night street."""
    from PIL import Image
    from ai_company.core.visual_target import compare, profile_image
    night = Image.new("RGB", (160, 160), (14, 8, 34))
    for i in range(0, 160, 12):
        for j in range(0, 160, 7):
            night.putpixel((i, j), (240, 90, 200))
    flat = Image.new("RGB", (160, 160), (120, 120, 120))
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    night.save(a); flat.save(b)
    result = compare(profile_image(a), profile_image(b))
    assert result["score"] < 75
    assert any("surface detail" in g or "colour world" in g or "light level" in g
               for g in result["gaps"])


def test_the_reviewer_reads_the_visual_score():
    from ai_company.core import research_loop
    evidence = {"sources": [], "evidence": [], "software": [], "versions": {},
                "installed": [], "errors": [], "searched": 0, "read": 0,
                "software_found": 0, "installed_count": 0, "build_ok": True,
                "built": {"built": True, "files": [{"path": "game.js", "bytes": 900}],
                          "count": 1, "runtime": {"kind": "static"},
                          "build": {"ran": False, "reason": "page"},
                          "inspection": {"verdict": "a page with a canvas"},
                          "visual_match": {"score": 41.2, "verdict": "different visual world",
                                           "components": {"hue": 30.0, "detail": 20.0},
                                           "gaps": ["surface detail: reference carries 42% "
                                                    "edge density, render 7% -- surfaces are flat"]}}}
    block = research_loop.render(evidence)
    assert "[V] VISUAL MATCH: 41.2/100" in block
    assert "Do not claim the look matches" in block
    assert "surfaces are flat" in block


def test_the_relevance_gate_accepts_work_that_uses_other_words():
    """The gate must not fail good work for not repeating the founder's exact
    words: a strategy about "players who want a dense modern city to drive
    through" is about the game, even though it never says "game"."""
    from ai_company.core.evaluation import relevance_gap
    request = ("Build a game that copies GTA VI. A third-person open city at night: "
               "wet reflective streets, neon signs, palm trees, dense moving traffic, "
               "a drivable car seen from behind, a wanted level and a HUD. It must "
               "actually run in a browser.")
    paraphrase = ("Target: players who want a dense, modern city to drive through. "
                  "Wedge: a browser slice that runs with no install, showing the look "
                  "and the driving feel first, content later.")
    result = relevance_gap(request, paraphrase)
    assert result["passes"] is True, result
    assert result["coverage"] >= 0.2


def test_the_gate_still_rejects_a_completely_different_subject():
    from ai_company.core.evaluation import relevance_gap
    request = ("Build a game that copies GTA VI. A third-person open city at night: "
               "wet reflective streets, neon signs, palm trees, traffic, a drivable car.")
    book = ("Segment: Iranian readers aged 25-45 who buy literary fiction as gifts, "
            "plus secondary-school teachers building classroom libraries.")
    assert relevance_gap(request, book)["passes"] is False


def test_the_preview_uses_the_canvas_the_game_declares(tmp_path):
    """A 768x576 game must not be photographed inside a 1280x720 frame.

    The white filler around a smaller canvas was measured as part of the
    picture: a bright Mario level with a blue sky scored 53.6/100 and was
    reported as a dark screen, when the game itself matched at 95.2.
    """
    from ai_company.core.build_lab import _declared_canvas_size

    page = tmp_path / "index.html"
    page.write_text(
        '<!doctype html><canvas id=c width=768 height=576></canvas>', encoding="utf-8")
    assert _declared_canvas_size(tmp_path) == (768, 576)

    page.write_text('<canvas width="1024" height="768"></canvas>', encoding="utf-8")
    assert _declared_canvas_size(tmp_path) == (1024, 768)

    # No canvas declared: the old default, so the renderer keeps working.
    page.write_text("<html><body>hello</body></html>", encoding="utf-8")
    assert _declared_canvas_size(tmp_path) == (1280, 720)
