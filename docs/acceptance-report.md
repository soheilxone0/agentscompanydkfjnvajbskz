# Acceptance report: real Workspace collaboration

## Result: not yet demonstrated

The requested acceptance is not met by a deterministic mock, a few real API calls, or a `completed` project status. A valid demonstration must show a genuine model selecting at least five specialists, purposeful direct disagreement and critique between peers, a response and actual revision, QA re-review, and a CEO summary visible to the founder in the official OpenAgents Workspace. Inspect the actual transcript and versions; structural reply links alone do not prove relevance or correctness.

## Recorded attempts

### Qwen 1.5B reflection probe — structural updates, not proven improvement

The bounded-reflection path was exercised separately using the same local Qwen 1.5B model with **two hand-authored synthetic messages** attributed to the CEO and researcher. With empty practice lists, the first two calls proposed invalid removals and were rejected. After the prompt was changed to offer only an addition or no change when the list is empty, two follow-up calls both selected the predefined `separate_evidence` practice and cited their respective message IDs. The records were applied, appeared in the system prompts, and were successfully rolled back. The researcher did not select `verify_calculations`, despite the synthetic arithmetic error.

Both stages, parsed responses, message IDs, token counts and the model hash are in [evidence/qwen15-reflection-probe.json](evidence/qwen15-reflection-probe.json). This was a small synthetic structural probe, not an actual collaborative project or a before/after quality evaluation. It does not establish improvement. The one-document staffing and post-project reflection workflow has not passed an end-to-end real-model acceptance test.

### Qwen 1.5B Workspace pilot — staffed and re-reviewed, but failed acceptance

Project `proj_2edbf100de`, channel `company-run-proj-2edbf100de-23d8d1ca`, used Qwen2.5-1.5B-Instruct Q4_K_M through a local OpenAI-compatible llama.cpp server. The founder did not select a team. The CEO proposed nine specialists; the planner capped the team at eight, with no policy-added members or tasks, and all eight spoke. The record shows eight replies linked to a peer. However, the linked replies mostly repeated the same claim rather than actually addressing a colleague's argument, so they are **not** evidence of meaningful peer disagreement or critique-and-response.

The synthetic brief gave a $50 price, $35 variable cost per student and $2,000 fixed monthly cost. The original contribution is $15 and break-even is 134 students (rounding up). Several agents incorrectly claimed that reducing the price to $40 would itself reduce fixed cost to $1,600; no such causal basis was given. If fixed cost stays $2,000, the $5 contribution at $40 implies 400 students to break even. The deliverable repeated the unsupported $1,600 figure and omitted the requested calculation.

The coordinator requested a revision and QA was called twice, but artifact versions 1 and 2 are **exactly identical** (SHA-256 `f4b6dcc9ba31ce525ad8cd615d95486b512a8a0df2eff7a477744397320e9f2b`). Both QA model outputs said `approve` and repeated the same paraphrases as supposed evidence. The deterministic gate rejected both as `request_changes` because the passing evidence was not an actual quote; no meaningful revision or substantive re-review was demonstrated. The CEO's summary largely repeated the draft and ended mid-number after 900 recorded output tokens. The official Workspace browser displayed the real thread, canonical reply citations and the CEO output; the test used a machine token, not proof of founder identity.

The run ended **failed**, `quality gate requires changes`: 22 turns, 3 rounds, 44,520 recorded tokens and 1,660.68 seconds. All 22 recorded calls completed with unknown prices; `acceptance_verified:false`. The pilot's necessary structural checks passed but do not establish the quality or completeness of a run. The synthetic report and actual messages are in [evidence/qwen15-workspace-pilot.json](evidence/qwen15-workspace-pilot.json). The third-party model mirror's integrity was checked, but publisher provenance and licence metadata for these bytes were not independently verified; see [licences](licenses.md).

After this run, the code was changed to expose the effective gate verdict and validation reasons separately from the model's verdict, pass those reasons to the writer, flag exactly unchanged revisions, and detect known output-limit stops. The gate also rejects an artifact that exceeds the 6,000-character QA input limit rather than approving an unreviewed remainder. Gate replies, revision comparison and incomplete review input were exercised with doubles and **mock** runs against the official backend; output-limit cases were tested with doubles. This historical real-model run did not exercise the changes. None makes a model's factual claims trustworthy.

### Real Qwen 0.5B pilot — completed, but substantively failed acceptance

Project `proj_11fd4724f7`, official Workspace channel `company-run-proj-11fd4724f7-cac60bc9`. Qwen2.5-0.5B-Instruct GGUF ran locally through llama.cpp; recorded provider was `openai-compatible`, not the mock. The **founder selected six specialists** rather than the CEO selecting them. Seven agent speakers appeared including the CEO, and some messages replied to another agent, but the responses were generic or copied the kickoff/knowledge. No meaningful peer critique-to-response-to-revision was demonstrated.

The run recorded one artifact version and one QA approval, not a revision and re-review. The QA score quoted the prompt placeholder `specific observation` as evidence and simultaneously listed required changes. That historical `quality gate passed` was therefore not trustworthy. The current evaluator was subsequently tightened to reject placeholder evidence, require a substantive exact artifact quote for passing scores, and reject approval that includes required changes or a blocking flag; a matching quote still does not establish relevance or truth. The CEO's summary was repetitive. The recorded result `acceptance_verified:false` is correct.

Observed project, message, task, artifact, QA, usage and event rows for this synthetic test project are preserved in [evidence/qwen-workspace-pilot.json](evidence/qwen-workspace-pilot.json). The historical real-model calls were recorded with zero cost by an older implementation; that was not a verified provider price. Current code reports an unknown price as `null`.

### Real Phi-3.5-mini pilot — failed during discussion

Project `proj_20852920d0`, channel `company-run-proj-20852920d0-4e933b45`, using locally served Phi-3.5-mini GGUF and real `openai-compatible` calls. The founder did **not** select the team. The model planned four specialist roles, and policy added the financial analyst, yielding five specialists plus the CEO; the policy addition is recorded explicitly. The developer produced one initial message in Workspace. The financial analyst's model call timed out, and the run failed before further discussion, artifacts, QA, revision or summary: 4 recorded turns, 1 round, 6,037 recorded/estimated tokens, 825.57 seconds and `acceptance_verified:false`. The server log showed `ReadTimeout`; the test environment was memory- and CPU-constrained and experienced a pause between conversation turns, so the observed timeout cannot be attributed to model speed alone.

The actual API report and transcript are in [evidence/phi-workspace-pilot.json](evidence/phi-workspace-pilot.json). The model was sourced from a third-party mirror: its SHA-256 matched the mirror's own manifest, but publisher provenance and licence metadata were not independently verified. A separate direct finance probe produced a routed JSON critique but also misinterpreted costs and invented an industry benchmark; it was not a multi-agent run.

### Requantized Phi follow-up — cancelled, failed acceptance

Project `proj_69dd6464d3`, channel `company-run-proj-69dd6464d3-a685eeeb`, used a Q3_K_S model requantized from an already quantized Phi model; this conversion can materially degrade quality. The founder did not choose a team. The **older** planner accepted no valid specialist selection and policy filled all five roles. Current code instead retries and fails an unstaffed plan; this historical run does not validate that change.

Four specialists posted: QA asked about competitor pricing, the strategist proposed a corporate-training segment, finance agreed with QA's pricing concern, and research marked market rates as a hypothesis. The finance message was labelled `critique` and targeted QA, but replied to the kickoff and did not actually disagree with QA. Finance incorrectly suggested that competitor research was needed to calculate the contribution margin from the given assumptions: $50 price less $35 variable cost gives $15 per customer, and $2,000 fixed cost implies 134 customers to break even. No response to finance, deliverable, revision, QA re-review, or CEO summary was recorded.

After an extended, resource-constrained run the founder API cancelled it: 6 attempted turns, 1 round, 8,263 recorded/estimated tokens and 1,012.95 seconds in the last usage snapshot, `acceptance_verified:false`. The old meter recorded only the five completed calls; the cancelled in-flight sixth was not recorded. Current metering attempts to record interruptions with unknown cost, but cannot guarantee records survive crashes or provider-side processing. The actual report and transcript are in [evidence/phi-q3-workspace-pilot.json](evidence/phi-q3-workspace-pilot.json).

### Phi Q4 repeat — CEO selected five; discussion failed before peer response

Project `proj_8b1a837888`, channel `company-run-proj-8b1a837888-6c41d490`, used the original Q4 Phi model with the updated roster-provenance and metering code. The founder did not specify a team: the CEO proposed five specialists (`business_strategist`, `copywriter`, `developer`, `legal_risk`, `marketing_specialist`), and policy added QA and finance. The coordinator posted the plan in Workspace. QA asked finance to include the $35 variable cost in a break-even analysis; legal raised a data-processing concern. Both messages replied to the coordinator's kickoff, not to a peer's work. QA referred to an analysis that had not appeared in the recorded thread, and the legal message attributed a claim to the CEO that the kickoff did not substantiate. No specialist answered another specialist in the recorded conversation.

The financial analyst's model request hit `ReadTimeout` after approximately 600 seconds, and a newly started strategist call was cancelled as the run stopped. The result was **failed**, with 5 attempted turns, 1 round, 6,825 recorded/estimated tokens and 1,319.39 seconds in the last project snapshot; `acceptance_verified:false`. Three calls completed, one was recorded as an error and one as cancelled. All five recorded prices were unknown; token counts for interrupted calls do not establish actual provider consumption. There was no artifact, revision, QA evaluation/re-review or CEO final summary. The real-model service was started before the final exception-handling changes, which were tested separately with offline doubles. The actual synthetic-project report and transcript are in [evidence/phi-q4-workspace-pilot.json](evidence/phi-q4-workspace-pilot.json).

### Mock and transport checks — engineering tests only

A deterministic mock run used the patched official backend, private Workspace thread and official frontend; the browser displayed a server-validated “Replying to” citation and the separate founder-console link. It included simulated QA and is not evidence of real AI collaboration. Separate manually authored SDK peer-message tests verified transport, not autonomous reasoning.

## How to try again

Set up a dedicated, trusted patched Workspace, a real model with enough memory and throughput, and the company service as described in [openagents-integration.md](openagents-integration.md). Run:

```bash
export COMPANY_FOUNDER_TOKEN='your-existing-secret'
python scripts/workspace_real_pilot.py --api http://127.0.0.1:8088 \
  --wait-seconds 2400 --output /secure/private/pilot-report.json
```

The script omits the team so the CEO proposes it and records the actual report/messages. To observe an existing project without creating or cancelling a run, pass its service-returned ID as `--project-id proj_…`. If the observation timeout expires, it writes the latest available partial evidence and returns 2; it does not automatically cancel the server-side project. It returns nonzero for a non-completed run, simulated or unknown provenance, incomplete recorded calls, fewer than five CEO-selected specialists, or fewer than five specialist speakers. Those are necessary structural checks only: `recorded_usage_consistent` means recorded calls are at least attempted turns and have known status/provider, **not** that all calls were recorded. Retries or other calls can mask a missing record, and provider labels do not prove authenticity. The API aggregates all recorded project calls even when the recent records page is truncated. A zero exit code does **not** mean the acceptance scenario passed. The script does not synthesize missing dialogue or automatically judge quality. Check `ceo_proposed_team` versus `team_supplemented_by_policy`, participants and their actual direct replies, substantive disagreement, critique and response, artifact versions, both QA evaluations, CEO summary, UI visibility, model provider, budget, and truth of claims. Do not publish private transcripts or credentials without reviewing them.
