"""Settings loaded from .env (project root)."""

from functools import cached_property
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM. "groq" uses GROQ_API_KEY; "openrouter" uses OPENROUTER_API_KEY
    # (for example MODEL=deepseek/deepseek-chat-v3.1).
    llm_provider: Literal["groq", "openrouter"] = "groq"
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    model: str = "llama-3.3-70b-versatile"
    max_tokens: int = 4096

    # All dates and times are interpreted in this time zone.
    timezone: str = "Asia/Kolkata"

    # Google OAuth files, relative to the project root.
    google_credentials_file: str = "credentials.json"
    google_token_file: str = "token.json"

    # FastAPI address used by the Streamlit app.
    api_url: str = "http://localhost:8000"

    @cached_property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def credentials_path(self) -> Path:
        return ROOT / self.google_credentials_file.strip()

    @property
    def token_path(self) -> Path:
        return ROOT / self.google_token_file.strip()


settings = Settings()
