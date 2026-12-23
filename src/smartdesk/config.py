"""Typed configuration for SmartDesk AI.

All secrets are read from the environment (or a local ``.env``); nothing is hard-coded.
``get_settings`` fails fast with a clear, aggregated message listing any missing keys.
"""

from typing import Any, Literal

from pydantic import Field, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Placeholder stamped into the Jira fields when the fake ticketing backend is selected, so
# the required-field validation passes without live credentials (see the before-validator).
# The Jira adapter is never constructed in that mode, so the value is never used.
_FAKE_JIRA_PLACEHOLDER = "unused-fake-backend"


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


class SessionSettings(BaseSettings):
    """The backend's session limits: loadable on their own, with no secrets required.

    The API builds its session registry at import time, before (and without) the keys the
    rest of :class:`Settings` requires, so these live in a base class it can load alone.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Sessions (``smartdesk serve``): an idle session expires after this many seconds (0 never
    # expires), and at most this many live at once (the least recently used makes room).
    session_ttl_seconds: int = Field(default=3600, ge=0)
    session_max_count: int = Field(default=500, ge=1)


class Settings(SessionSettings):
    """Runtime configuration, populated from environment variables / ``.env``."""

    # OpenAI
    openai_api_key: str
    openai_model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"
    # Seconds one OpenAI request may take before it counts as a (retryable) timeout; the SDK
    # default is 600. See resilience.openai_client.
    openai_timeout_seconds: float = Field(default=15.0, gt=0, le=600)

    # Ticketing backend: the production Jira adapter, or an in-memory fake so the app runs
    # end to end without Jira credentials (demos, offline trials; spec §10). The fake is
    # process-local, so tickets created in one process aren't visible to another — exercise
    # it through a single long-lived process (``smartdesk chat`` or ``smartdesk serve``).
    ticketing_backend: Literal["jira", "fake"] = "jira"

    # Knowledge-base retriever for the live app: the hybrid (dense + BM25, the measured
    # production tier) or dense alone, to compare what BM25 adds. BM25-only is eval-only
    # (``smartdesk eval retrieval --retriever sparse``): its scores aren't on the 0-1 scale
    # the answer/refuse cut-off needs.
    retriever: Literal["hybrid", "dense"] = "hybrid"

    # Answer cache: reuse a knowledge-base answer when the same question comes back (one
    # cache shared by every session of the backend). 0 seconds turns it off.
    answer_cache_ttl_seconds: int = Field(default=3600, ge=0)
    answer_cache_max_entries: int = Field(default=256, ge=1)

    # Jira (required only when ticketing_backend == "jira")
    jira_base_url: str
    jira_email: str
    jira_api_token: str
    jira_project_key: str

    # Storage
    chroma_path: str = "./.chroma"
    ticket_map_path: str = "./tickets.db"

    @model_validator(mode="before")
    @classmethod
    def _allow_fake_backend_without_jira(cls, data: Any) -> Any:
        """When the fake backend is selected, fill placeholder Jira fields.

        This keeps the Jira fields *required* on the default (production) path — so
        ``get_settings`` still fails fast naming every missing key — while letting the fake
        backend run with no Jira credentials. The project key defaults to ``SD`` so fake
        ticket ids read naturally (``SD-1``); any explicitly-set value is respected.
        """
        if not isinstance(data, dict):
            return data
        backend = next(
            (data[k] for k in data if k.lower() == "ticketing_backend"),
            "jira",
        )
        if str(backend).lower() != "fake":
            return data
        present = {k.lower() for k in data}
        defaults = {
            "jira_base_url": _FAKE_JIRA_PLACEHOLDER,
            "jira_email": _FAKE_JIRA_PLACEHOLDER,
            "jira_api_token": _FAKE_JIRA_PLACEHOLDER,
            "jira_project_key": "SD",
        }
        for field, value in defaults.items():
            if field not in present:
                data[field] = value
        return data


def get_session_settings(env_file: str | None = ".env") -> SessionSettings:
    """Load the session limits alone (no secrets needed).

    Raises:
        ConfigError: naming any invalid key.
    """
    try:
        return SessionSettings(_env_file=env_file)
    except ValidationError as exc:
        raise ConfigError(_describe(exc)) from exc


def get_settings(env_file: str | None = ".env") -> Settings:
    """Load and validate configuration.

    Raises:
        ConfigError: with a message naming every missing/invalid key, so the caller can
            tell the user exactly what to set rather than failing deep in a later call.
    """
    try:
        return Settings(_env_file=env_file)
    except ValidationError as exc:
        raise ConfigError(_describe(exc)) from exc


def _describe(exc: ValidationError) -> str:
    """One message naming every missing or invalid key."""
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
    return (
        f"Invalid configuration: {detail}. "
        "Set these in your environment or .env (see .env.example)."
    )
