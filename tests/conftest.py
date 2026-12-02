"""Shared test fixtures."""

import pytest


@pytest.fixture
def required_env() -> dict[str, str]:
    """A complete set of the required configuration environment variables."""
    return {
        "OPENAI_API_KEY": "sk-test",
        "JIRA_BASE_URL": "https://novatech.atlassian.net",
        "JIRA_EMAIL": "admin@novatech.example",
        "JIRA_API_TOKEN": "token-123",
        "JIRA_PROJECT_KEY": "SD",
    }
