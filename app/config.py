"""Configuration, read from environment variables (or a .env file)."""
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="BF_", extra="ignore")

    data_dir: Path = Path("/data")
    # Bearer token required by POST /api/* (iOS Shortcut, scripts). Empty = API disabled.
    api_token: str = ""

    # Who writes the summary + themes. "none" = transcription only.
    llm_provider: Literal["anthropic", "openai", "none"] = "anthropic"
    # anthropic: reads ANTHROPIC_API_KEY. openai: any OpenAI-compatible server (Ollama, Mistral...).
    llm_model: str = "claude-haiku-5-5"
    openai_base_url: str = "http://localhost:11434/v1"
    openai_api_key: str = "ollama"
    openai_vision: bool = False           # send frames/photos to the OpenAI-compatible model
    summary_language: str = "French"
    frames_per_video: int = 6             # frames sent to the LLM (on-screen text)

    whisper_model: str = "small"          # tiny / base / small / medium / large-v3
    whisper_language: str | None = None   # None = auto-detect
    keep_video: bool = True               # keep the mp4 (TikToks disappear)
    cookies_file: Path | None = None      # Netscape cookies.txt, needed for Instagram

    # Price in $ per million tokens of llm_model, for the cost estimates (default: Haiku 5.5).
    llm_price_in: float = 0.10
    llm_price_out: float = 0.50

    # Semantic search: local embedding model (fastembed) and the cosine similarity under
    # which a result is considered unrelated. The default is a static multilingual model:
    # ~0.5 GB, embeds hundreds of items per second on a small CPU. Heavier and sometimes
    # sharper: sentence-transformers/paraphrase-multilingual-mpnet-base-v2.
    embed_model: str = "minishlab/potion-multilingual-128M"
    semantic_min: float = 0.35
    # Public address of this instance, for links in agent (MCP) answers. Optional.
    public_url: str = ""

    timezone: str = "Europe/Paris"      # for the processing time window
    poll_seconds: float = 5.0
    workers: int = 3                      # videos in flight (Whisper itself runs one at a time)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "betterfav.db"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"


settings = Settings()
