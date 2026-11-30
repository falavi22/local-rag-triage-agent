"""Shared pytest configuration.

Tests that need a running Ollama are marked "integration"; run the fast suite with
    pytest -m "not integration"
"""

import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "integration: needs a running Ollama at OLLAMA_BASE_URL"
    )
