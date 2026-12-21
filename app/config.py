"""Settings read from environment variables (see .env.example). Never commit real keys."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path = Path(__file__).resolve().parent.parent / ".env") -> None:
    """Read KEY=value lines from .env. Variables already set in the environment win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ.setdefault(key.strip(), value)


_load_dotenv()


@dataclass(frozen=True)
class Settings:
    database_path: str = os.getenv("DATABASE_PATH", "data/app.db")
    checkpoint_path: str = os.getenv("CHECKPOINT_PATH", "data/checkpoints.db")
    llm_provider: str = os.getenv("LLM_PROVIDER", "anthropic")
    llm_model: str = os.getenv("LLM_MODEL", "claude-opus-5-5")
    max_model_steps: int = int(os.getenv("MAX_MODEL_STEPS", "8"))
    max_tokens: int = int(os.getenv("MAX_TOKENS", "1024"))
    run_timeout_seconds: int = int(os.getenv("RUN_TIMEOUT_SECONDS", "60"))
    enable_invoice_agent: bool = os.getenv("ENABLE_INVOICE_AGENT", "false").lower() == "true"


settings = Settings()
