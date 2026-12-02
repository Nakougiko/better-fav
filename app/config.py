"""Configuration. Environment variables (or a .env file) give the starting values; most
settings can then be changed from the settings page (stored in the database, see
runtime.py), which takes precedence."""
import os
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _server_timezone() -> str:
    """The server's own time zone ($TZ, as Docker images usually set it), else UTC."""
    tz = os.environ.get("TZ", "").lstrip(":")
    try:
        ZoneInfo(tz)
        return tz
    except Exception:
        return "UTC"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="BF_", extra="ignore")

    data_dir: Path = Path("/data")
    # Token for the API, the MCP server and remote workers. Empty = all three disabled.
    api_token: str = ""
    # Password of the web pages. Empty = set it from the onboarding / settings page.
    password: str = ""

    # Who writes the summary + themes. "none" = transcription only.
    llm_provider: Literal["anthropic", "openai", "none"] = "anthropic"
    anthropic_api_key: str = Field(
        "", validation_alias=AliasChoices("BF_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"))
    llm_model: str = "claude-haiku-5-5"
    # Any OpenAI-compatible server (Ollama, LM Studio, Mistral, OpenRouter...).
    openai_base_url: str = "http://localhost:11434/v1"
    openai_api_key: str = ""
    openai_vision: bool = False           # send frames/photos to the OpenAI-compatible model
    # Interface language (fr / en), detected from the browser on first visit.
    language: str = ""
    # Language of the summaries. Empty = the interface language.
    summary_language: str = ""
    frames_per_video: int = 6             # frames sent to the LLM (on-screen text)

    whisper_model: str = "small"          # tiny / base / small / medium / large-v3
    whisper_language: str | None = None   # None = auto-detect
    keep_video: bool = True               # starting value of the video storage mode
    cookies_file: Path | None = None      # Netscape cookies.txt, for posts behind a login

    # Price in $ per million tokens of llm_model, for the cost estimates (default: Haiku 5.5).
    llm_price_in: float = 0.10
    llm_price_out: float = 0.50

    # Semantic search: local embedding model (fastembed) and the cosine similarity under
    # which a result is considered unrelated. The default is a static multilingual model:
    # ~0.5 GB, embeds hundreds of items per second on a small CPU. Heavier and sometimes
    # sharper: sentence-transformers/paraphrase-multilingual-mpnet-base-v2.
    embed_model: str = "minishlab/potion-multilingual-128M"
    semantic_min: float = 0.35
    # Item-to-item similarity (same model). Measured on a real library (250 items): from
    # ~0.70 the same topic, below ~0.65 loose ("similar items" use 0.70); >= 0.85 often the
    # same content ("possible duplicates", always suggested, never merged without
    # confirmation: a series' "part 1 / part 2" also lands there).
    similar_min: float = 0.70
    duplicate_min: float = 0.85
    # Public address of this instance, for links in agent (MCP) answers. Optional.
    public_url: str = ""

    timezone: str = Field(default_factory=_server_timezone)  # for the processing time window
    poll_seconds: float = 5.0
    workers: int = 2                      # videos in flight (Whisper itself runs one at a time)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "betterfav.db"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def summary_language_name(self) -> str:
        """What the LLM is told to write in."""
        if self.summary_language:
            return self.summary_language
        return {"fr": "French", "en": "English"}.get(self.language, "English")


settings = Settings()
