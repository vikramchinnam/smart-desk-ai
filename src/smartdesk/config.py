"""Typed configuration for SmartDesk AI.

All secrets are read from the environment (or a local ``.env``); nothing is hard-coded.
``get_settings`` fails fast with a clear, aggregated message listing any missing keys.
"""

from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


class Settings(BaseSettings):
    """Runtime configuration, populated from environment variables / ``.env``."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # OpenAI
    openai_api_key: str
    openai_model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"

    # Jira
    jira_base_url: str
    jira_email: str
    jira_api_token: str
    jira_project_key: str

    # Storage
    chroma_path: str = "./.chroma"
    ticket_map_path: str = "./tickets.db"


def get_settings(env_file: str | None = ".env") -> Settings:
    """Load and validate configuration.

    Raises:
        ConfigError: with a message naming every missing/invalid key, so the caller can
            tell the user exactly what to set rather than failing deep in a later call.
    """
    try:
        return Settings(_env_file=env_file)
    except ValidationError as exc:
        missing = [
            str(err["loc"][0]).upper()
            for err in exc.errors()
            if err["type"] == "missing" and err["loc"]
        ]
        other = [
            f"{str(err['loc'][0]).upper()} ({err['msg']})"
            for err in exc.errors()
            if err["type"] != "missing" and err["loc"]
        ]
        problems = missing + other
        detail = ", ".join(problems) if problems else str(exc)
        raise ConfigError(
            f"Invalid configuration: {detail}. "
            "Set these in your environment or .env (see .env.example)."
        ) from exc
