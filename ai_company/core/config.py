"""Runtime configuration for AI Company OS.

Everything is environment-driven so the same code runs locally, in Docker and
in CI.  No paid service is required: the default provider is a deterministic
offline model that exercises the full orchestration pipeline.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
# A configurable output ceiling, not a promise that a provider supports it.
DEFAULT_MODEL_OUTPUT_TOKENS = 8192


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    """All knobs of the company, with safe defaults."""

    company_name: str = field(default_factory=lambda: _env_str("COMPANY_NAME", "Ravinqa"))
    founder_name: str = field(default_factory=lambda: _env_str("COMPANY_FOUNDER", "Founder"))
    data_dir: Path = field(default_factory=lambda: Path(_env_str("COMPANY_DATA_DIR", str(REPO_ROOT / "data"))))
    seed_knowledge_dir: Path = field(
        default_factory=lambda: Path(_env_str("COMPANY_SEED_KNOWLEDGE", str(REPO_ROOT / "knowledge" / "seed")))
    )
    yaml_agents_dir: Path = field(
        default_factory=lambda: Path(_env_str("COMPANY_AGENTS_DIR", str(REPO_ROOT / "agents")))
    )
    llm_provider: str = field(default_factory=lambda: _env_str("COMPANY_LLM_PROVIDER", "mock"))
    llm_model: str = field(default_factory=lambda: _env_str("COMPANY_LLM_MODEL", "company-mock-1"))
    llm_base_url: str = field(default_factory=lambda: _env_str("COMPANY_LLM_BASE_URL", ""))
    llm_api_key: str = field(default_factory=lambda: _env_str("COMPANY_LLM_API_KEY", ""))
    llm_max_tokens: int = field(default_factory=lambda: max(1, min(131072, _env_int("COMPANY_LLM_MAX_TOKENS", DEFAULT_MODEL_OUTPUT_TOKENS))))
    llm_timeout: float = field(default_factory=lambda: _env_float("COMPANY_LLM_TIMEOUT", 90.0))
    # Every unit asks the model what it does not know, then really searches for
    # it before writing. Bounded per round inside core/research_loop.py.
    agent_research: bool = field(default_factory=lambda: _env_bool("COMPANY_AGENT_RESEARCH", True))
    embedding_provider: str = field(default_factory=lambda: _env_str("COMPANY_EMBEDDING_PROVIDER", "hashing"))
    embedding_model: str = field(
        default_factory=lambda: _env_str("COMPANY_EMBEDDING_MODEL", "text-embedding-3-small")
    )
    embedding_base_url: str = field(default_factory=lambda: _env_str("COMPANY_EMBEDDING_BASE_URL", ""))
    embedding_api_key: str = field(default_factory=lambda: _env_str("COMPANY_EMBEDDING_API_KEY", ""))
    embedding_dim: int = field(default_factory=lambda: _env_int("COMPANY_EMBEDDING_DIM", 512))
    max_rounds: int = field(default_factory=lambda: _env_int("COMPANY_MAX_ROUNDS", 6))
    # Cold role assessments cost up to two model calls per participant within
    # this same cap; leave room for actual collaboration as well.
    max_turns: int = field(default_factory=lambda: _env_int("COMPANY_MAX_TURNS", 80))
    max_seconds: int = field(default_factory=lambda: _env_int("COMPANY_MAX_SECONDS", 900))
    max_tokens_budget: int = field(default_factory=lambda: _env_int("COMPANY_MAX_TOKENS", 240_000))
    # When a founder sets a project to run without limits, a wall-clock or turn
    # stop is not a failure: the run continues by itself. A real error is never
    # retried this way.
    auto_continue: bool = field(default_factory=lambda: _env_int("COMPANY_AUTO_CONTINUE", 1) != 0)
    max_upload_bytes: int = field(default_factory=lambda: max(1024, min(50 * 1024 * 1024, _env_int("COMPANY_MAX_UPLOAD_BYTES", 20 * 1024 * 1024))))
    # Extraction can expand a compact document dramatically. This is a
    # resource/safety limit, not a PDF page-count limit; operators may raise it.
    max_document_chars: int = field(default_factory=lambda: max(10_000, _env_int("COMPANY_MAX_DOCUMENT_CHARS", 20_000_000)))
    evolution_enabled: bool = field(default_factory=lambda: _env_bool("COMPANY_EVOLUTION", True))
    # Reflection is project-scoped and only runs when that project has budget.
    evolution_min_messages: int = field(default_factory=lambda: max(1, min(20, _env_int("COMPANY_EVOLUTION_MIN_MESSAGES", 1))))
    evolution_max_attempts: int = field(default_factory=lambda: max(0, _env_int("COMPANY_EVOLUTION_MAX_ATTEMPTS", 12)))
    evolution_timeout: int = field(default_factory=lambda: max(1, min(120, _env_int("COMPANY_EVOLUTION_TIMEOUT", 30))))
    max_learned_notes: int = field(default_factory=lambda: _env_int("COMPANY_MAX_NOTES", 24))  # legacy profiles
    # Fail closed unless a founder explicitly opts out for an isolated demo.
    # There is no default password: operators must provision their own secret.
    founder_token: str = field(default_factory=lambda: _env_str("COMPANY_FOUNDER_TOKEN", ""))
    # Scoped bearer for memory MCP clients: read/search and project proposals
    # only. It cannot approve, promote or manage other company resources.
    memory_connector_token: str = field(default_factory=lambda: _env_str("COMPANY_MEMORY_CONNECTOR_TOKEN", ""), repr=False)
    require_founder_token: bool = field(
        default_factory=lambda: _env_bool("COMPANY_REQUIRE_FOUNDER_TOKEN", True)
    )
    cors_origins: str = field(default_factory=lambda: _env_str("COMPANY_CORS_ORIGINS", ""))
    # Opt-in only: native programs run with the service account's OS rights.
    native_apps_enabled: bool = field(default_factory=lambda: _env_bool("COMPANY_NATIVE_APPS_ENABLED", False))
    # ---- OCR (scanned pages and images) ---------------------------------
    # "auto" uses a local tesseract binary if present, else a configured
    # vision model. Never downloads or installs an engine by itself.
    ocr_provider: str = field(default_factory=lambda: _env_str("COMPANY_OCR_PROVIDER", "auto"))
    ocr_languages: str = field(default_factory=lambda: _env_str("COMPANY_OCR_LANGUAGES", "eng"))
    ocr_timeout: int = field(default_factory=lambda: max(5, min(600, _env_int("COMPANY_OCR_TIMEOUT", 120))))
    tesseract_path: str = field(default_factory=lambda: _env_str("COMPANY_TESSERACT_PATH", ""))
    ocr_model: str = field(default_factory=lambda: _env_str("COMPANY_OCR_MODEL", ""))
    ocr_base_url: str = field(default_factory=lambda: _env_str("COMPANY_OCR_BASE_URL", ""))
    ocr_api_key: str = field(default_factory=lambda: _env_str("COMPANY_OCR_API_KEY", ""), repr=False)
    # ---- Speech-to-text (audio and a video's audio track) ----------------
    # "auto" uses a local whisper binary when one is on PATH, else the
    # configured OpenAI-compatible endpoint (Ollama, faster-whisper-server,
    # OpenAI, Groq...). Nothing is downloaded or installed automatically.
    transcribe_provider: str = field(default_factory=lambda: _env_str("COMPANY_TRANSCRIBE_PROVIDER", "auto"))
    transcribe_model: str = field(default_factory=lambda: _env_str("COMPANY_TRANSCRIBE_MODEL", "whisper-1"))
    transcribe_base_url: str = field(default_factory=lambda: _env_str("COMPANY_TRANSCRIBE_BASE_URL", ""))
    transcribe_api_key: str = field(default_factory=lambda: _env_str("COMPANY_TRANSCRIBE_API_KEY", ""), repr=False)
    transcribe_timeout: int = field(default_factory=lambda: max(10, min(3600, _env_int("COMPANY_TRANSCRIBE_TIMEOUT", 600))))
    transcribe_language: str = field(default_factory=lambda: _env_str("COMPANY_TRANSCRIBE_LANGUAGE", ""))
    whisper_path: str = field(default_factory=lambda: _env_str("COMPANY_WHISPER_PATH", ""))
    # ---- Media generation (ComfyUI) -------------------------------------
    comfyui_base_url: str = field(default_factory=lambda: _env_str("COMPANY_COMFYUI_BASE_URL", ""))
    comfyui_timeout: int = field(default_factory=lambda: max(30, min(7200, _env_int("COMPANY_COMFYUI_TIMEOUT", 1800))))
    comfyui_image_model: str = field(default_factory=lambda: _env_str("COMPANY_COMFYUI_IMAGE_MODEL", "sd_xl_base_1.0.safetensors"))
    comfyui_video_model: str = field(default_factory=lambda: _env_str("COMPANY_COMFYUI_VIDEO_MODEL", "wan2.2_ti2v_5B_fp16.safetensors"))
    media_enabled: bool = field(default_factory=lambda: _env_bool("COMPANY_MEDIA_ENABLED", False))
    openagents_base_url: str = field(
        default_factory=lambda: _env_str("OPENAGENTS_BASE_URL", "http://localhost:8700")
    )
    openagents_enabled: bool = field(default_factory=lambda: _env_bool("OPENAGENTS_ENABLED", True))
    openagents_mirror_messages: bool = field(default_factory=lambda: _env_bool("OPENAGENTS_MIRROR_MESSAGES", False))
    # Shared separately with the network-side bridge; never include it in exported YAML.
    openagents_bridge_token: str = field(default_factory=lambda: _env_str("OPENAGENTS_BRIDGE_TOKEN", ""))
    # Restricted inbound event sink; SDK agents must never receive founder or control-plane tokens.
    openagents_agent_token: str = field(default_factory=lambda: _env_str("OPENAGENTS_AGENT_TOKEN", ""))
    # The current PostgreSQL-backed Workspace has a different API from the SDK network.
    workspace_enabled: bool = field(default_factory=lambda: _env_bool("OPENAGENTS_WORKSPACE_ENABLED", False))
    # Separate opt-in for experimental per-project SDK agents. The mirror
    # alone never starts autonomous Workspace agents.
    workspace_agents_enabled: bool = field(default_factory=lambda: _env_bool("OPENAGENTS_WORKSPACE_AGENTS_ENABLED", False))
    workspace_url: str = field(default_factory=lambda: _env_str("OPENAGENTS_WORKSPACE_URL", ""))
    workspace_id: str = field(default_factory=lambda: _env_str("OPENAGENTS_WORKSPACE_ID", ""))
    workspace_token: str = field(default_factory=lambda: _env_str("OPENAGENTS_WORKSPACE_TOKEN", ""))
    workspace_owner_email: str = field(default_factory=lambda: _env_str("OPENAGENTS_WORKSPACE_OWNER_EMAIL", ""))
    workspace_poll_seconds: int = field(default_factory=lambda: max(2, min(120, _env_int("OPENAGENTS_WORKSPACE_POLL_SECONDS", 10))))
    api_base_url: str = field(default_factory=lambda: _env_str("COMPANY_API_URL", "http://localhost:8088"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "company.db"

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def memory_vault_dir(self) -> Path:
        """Local Obsidian-compatible mirror for original files and memory notes."""
        return Path(_env_str("COMPANY_MEMORY_VAULT_DIR", str(self.data_dir / "vault"))).expanduser()

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.artifacts_dir, self.uploads_dir, self.memory_vault_dir):
            path.mkdir(parents=True, exist_ok=True)


_settings: Settings | None = None


def get_settings(refresh: bool = False) -> Settings:
    """Process-wide settings singleton (tests may reset it)."""
    global _settings
    if _settings is None or refresh:
        _settings = Settings()
        _settings.ensure_dirs()
    return _settings
