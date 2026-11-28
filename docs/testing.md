# Test evidence

## Company regression suite

Executed in the local Python 3.11 virtualenv after the Workspace, planner, authentication, cancellation, credential-binding, embedding, usage and packaging changes:

```text
$ COMPANY_LLM_PROVIDER=mock .venv/bin/python -m pytest tests -q
........................................................................ [ 33%]
........................................................................ [ 66%]
........................................................................ [ 99%]
.                                                                        [100%]
217 passed in 62.78s
```

These are **offline regressions**, not proof of a real-model acceptance scenario. Most collaboration tests use the deterministic mock; `tests/test_workspace_agents.py` uses an ONM/SDK double. Tests cover company API/lifecycle, local orchestration and budgets, scoped/project knowledge, document limits, founder authentication, encrypted credentials, cross-provider/endpoint key isolation, privileged integration configuration, QA scoring and gate explanations, identical revisions, incomplete review input and provider/local output limits, cancellation/claims, Workspace event signatures/routing, bridge behavior, per-attempt usage and wheel contents. SQLite concurrency tests use independent connections in threads, not separate production processes. Byte compilation, JavaScript syntax checks and `git diff --check` also passed.

A wheel and a source distribution were built without build-dependency downloads; the sdist was rebuilt into a wheel. Both contained the current UI/runtime, 12 seeds, SDK bridge and patches, without local model/database/vault files. The sdist also includes the self-hosting configuration, agent profiles, scripts, tests and guides. The distribution regression installs the wheel into an isolated target using existing dependencies and starts it outside the checkout, verifying 13 generated YAML profiles and 12 seed documents.

Separately, the final core wheel and its dependencies were installed from the package index into a fresh Python 3.11 virtualenv. `pip check` passed; a TestClient smoke verified founder authentication, static assets, 13 profiles and 12 seeds. The resolved versions included FastAPI 0.165.0, Pydantic 2.14.4, HTTPX 0.29.0, cryptography 50.0.2 and Uvicorn 0.55.0. TestClient emitted a Starlette warning about HTTPX deprecation. This was a **core-only** installation, not a fresh optional SDK/Workspace install, a container build or a production deployment.

## Official Workspace

- The unmodified official upstream was inspected and run; the tested commit is `c689995b05e9411ae148839763096807997d0b16`. A local PostgreSQL 16 instance was migrated through 103, and the official backend and frontend served requests. Temporary sandbox PostgreSQL used trust authentication and is **not** a production setup.
- Private channel/message/file, agent join/poll, idempotency and bridge export/import/deduplication were exercised against the actual Workspace backend. Machine-authored identity is untrusted.
- Both portable patches applied together to a clean archive of the pinned upstream tree. The patched backend's `tests/test_message_replies_recall.py` passed **10 tests** in that clean tree (SQLite test fixture). The new same-channel canonical citation and cross-thread rejection are included.
- The optional upstream Company-link Vitest passed **1 test**; an upstream production frontend build succeeded in the local working checkout. Browser checks showed a real private Workspace thread from a **mock-model run**, its canonical “Replying to” citation, and the credential-free external founder-console link. A later browser check opened the **real Qwen 1.5B pilot** thread and saw reply citations and the CEO's actual, repetitive/cut-off output. Both used a Workspace machine token, not verified human identity, and had no uncaught browser errors. The npm lockfile changes in that test checkout are not part of our portable UI patch, so a fresh clean Docker build remains unverified.
- After the Qwen pilot, a separate **mock-only** run `proj_e400a2c598` against the patched official backend exercised two QA gate announcements as canonical replies, two artifact versions, the new revision comparison and unknown stop-reason reporting. A later **mock-only** run `proj_9dd512a2cc` created two 7,141-character artifacts: each ONM review request included the exact first 6,000 characters and a notice that the remainder was omitted; both effective gates rejected the partial review, including a second model `approve`, and the revision request carried the gate feedback. These are transport/regression tests, not evidence of meaningful real-model collaboration. The output-limit cases were tested with doubles, not another real-model run.
- The separate founder console passed browser checks for authenticated login/dashboard, private knowledge upload, Workspace status, mobile navigation and no horizontal overflow or uncaught browser errors. An additional browser check saved, reloaded and reset shared and per-agent temperature and token limits against an isolated **mock** console; no uncaught errors occurred. A delayed/out-of-order model-settings reload exposed a race in which an old response could overwrite an edit; the form now waits for the latest load/save and a browser regression checks it. These tests did not demonstrate meaningful real-model collaboration.

The optional `tests/browser_model_settings.cjs` and `tests/browser_quality_gate.cjs` use `playwright-core` and a locally installed Chromium, which are **not** installed by the Python requirements. Point `COMPANY_UI_URL` and `COMPANY_FOUNDER_TOKEN` at an isolated mock console and set `CHROMIUM_PATH` to run them with Node. The first checks the mock setting before changing shared model settings and restores the previous values; the second injects a simulated browser response and verifies that the model verdict, effective gate and escaped validation reasons are visible. Both passed without uncaught browser errors; never use them with production data.

## Real models

The recorded Qwen and Phi attempts, their limits, and links to actual synthetic-project reports are in [acceptance-report.md](acceptance-report.md). The older Qwen 0.5B run completed but produced generic/copied replies, only one artifact and one flawed QA approval. The first Phi run failed with a timeout after one specialist response. A Q3 follow-up was cancelled after four specialist messages and contained a faulty financial claim. The Q4 repeat recorded a CEO-selected five-person team but timed out after only two specialists spoke, without a peer response or artifact.

The latest Qwen 1.5B run selected eight CEO-proposed specialists and reached peer-linked messages, two QA calls and a CEO summary in the real Workspace, but the agents repeated an unsupported financial claim and the two deliverable versions were exactly identical. Both model QA approvals were rejected by the gate due to ungrounded quotations; the CEO summary was repetitive and ended mid-number. The run failed. None of these attempts demonstrates meaningful critique, actual revision and re-review together. The Phi and Qwen 1.5B GGUFs matched third-party mirror checks, but publisher provenance and exact-byte licence metadata remain unverified.

The more compact Phi model was created by **requantizing an already quantized model** for resource testing; llama.cpp explicitly warns that this may severely reduce quality. Its direct finance probe produced partially correct arithmetic but malformed/truncated JSON. Any pilot must be judged on its actual recorded output, not this probe.

## Not tested

Docker/Compose builds, CI matrix, a fresh production deployment, external WeKnora compatibility, multi-process company scheduling and production-scale security have not been verified here. API clients, network boundaries, model quality, pricing, data handling, model licences and backups must be tested in the target environment.
