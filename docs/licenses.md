# Licences and provenance

This repository's project code is Apache-2.0 (`LICENSE`). The official [OpenAgents repository](https://github.com/openagents-org/openagents) and the installed `openagents` SDK report Apache-2.0. The two patches in `integrations/openagents/patches/` modify that upstream source; the upstream project and notices remain applicable. Upstream Workspace has its own Python and npm dependency trees; this note is a **partial technical inventory, not a complete transitive licence audit or legal opinion**. Review the exact resolved dependencies, notices, containers, fonts and model licences before redistribution or commercial deployment.

## Direct company dependencies (installed metadata checked)

| Package | Installed version checked | Reported licence |
|---|---:|---|
| FastAPI | 0.165.0 | MIT |
| Uvicorn | 0.54.0 | BSD-3-Clause |
| Pydantic | 2.14.4 | MIT |
| HTTPX | 0.29.0 | BSD-3-Clause |
| PyYAML | 6.0.4 | MIT |
| pypdf | 7.2.0 | BSD-3-Clause |
| python-docx | 1.2.0 | MIT |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| python-multipart | 0.0.34 | Apache-2.0 |
| OpenAgents SDK (optional) | 0.9.3.post20 | Apache-2.0 |
| MCP (optional SDK dependency) | 1.30.0 | MIT |
| pytest / pytest-asyncio (development) | 9.2.0 / 1.5.0 | MIT / Apache-2.0 |
| setuptools (build / development) | 84.2.1 | MIT |

The company requirements mostly specify version ranges, not a complete lock; your resolver may install different versions and transitive dependencies. The official Workspace frontend has a substantial npm dependency tree and is not this repository's hand-written founder console. Its packages and upstream images require separate review. The founder console includes Vazirmatn font files under SIL OFL 1.1; the full font licence is in `ai_company/ui/fonts/LICENSE-Vazirmatn.txt`. The decorative `ai_company/ui/company-illustration.jpg` was generated specifically for this project using Arena's image-generation tool, without using an external image as input. Review applicable generation-service terms and copyright rules before redistribution.

## Optional native applications

Blender is a separate GPL-licensed application; its official portable archive is not bundled in this source distribution and is only downloaded after an explicit founder action. Review [Blender's licence and third-party notices](https://www.blender.org/about/license/) for the actual release before use or redistribution. Unity Editor is a separate proprietary product with its own licence and activation requirements; this project neither bundles nor activates it. GitHub search results, downloaded models and other user-selected tools have their own terms. This is not a complete licence audit.

## Models

No model weights or model server are included in this repository. The default mock is simulated. Local inference servers and weights must be installed separately; they have their own licences and distribution terms. The optional third-party hosted API connectors do not require use of those proprietary services.

Testing used a Qwen2.5-0.5B-Instruct GGUF whose upstream model card identifies Apache-2.0. A third-party GitHub mirror provided Phi-3.5-mini GGUF and claimed MIT; its reconstructed SHA-256 matched that mirror's manifest, but the publisher origin and licence metadata were **not independently verified** against Microsoft.

For another experimental run, Qwen2.5-1.5B-Instruct Q4_K_M was reconstructed from regular Git blobs in the third-party [`silviosalviati/generative-ia`](https://github.com/silviosalviati/generative-ia/tree/b0de0a955dc179e1889ae8241aa2325d7d623a83) tree. Each blob's Git hash and size was checked. The assembled SHA-256 `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e` also matched several third-party Git LFS pointers; the mirror claims the file was originally fetched from Qwen, but publisher provenance and licence metadata for these particular bytes were **not independently verified**. These checks provide integrity and consistency with mirrors, not proof of authenticity. The downloaded weights are ignored local test data, not bundled. Obtain and verify production weights and terms from a trustworthy publisher before use.

## Knowledge

The shipped seed text is part of this project. The generic JSON importer has **not** been verified against a live WeKnora installation. [WeKnora](https://github.com/Tencent/WeKnora) states an MIT licence with third-party exceptions in its `LICENSE`; its GitHub metadata reports `NOASSERTION`. If deploying it, independently audit its components and terms. Documents and data that users upload retain their own licences and privacy obligations.
