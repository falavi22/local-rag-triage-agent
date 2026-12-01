"""Shared pytest configuration.

Tests that need a running Ollama are marked "integration"; run the fast suite with
    pytest -m "not integration"
"""

import urllib.request
from dataclasses import replace
from pathlib import Path

import pytest

from app.rag.chunking import chunk_documents
from app.rag.config import load_settings
from app.rag.extract import extract_documents
from app.rag.index import build_index, ollama_embedder, open_client

DOCUMENTS_DIR = Path(__file__).resolve().parent.parent / "documents"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "integration: needs a running Ollama at OLLAMA_BASE_URL"
    )


def ollama_available(base_url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url}/api/tags", timeout=2):
            return True
    except (OSError, ValueError):
        return False


needs_ollama = pytest.mark.skipif(
    not ollama_available(load_settings().ollama_base_url),
    reason="Ollama not reachable at OLLAMA_BASE_URL",
)


@pytest.fixture(scope="session")
def real_collection(tmp_path_factory: pytest.TempPathFactory):
    """Index of the real documents with the configured model, built once per
    test session (about 50 s)."""
    settings = load_settings()
    client = open_client(replace(settings, chroma_dir=tmp_path_factory.mktemp("chroma")))
    chunks = chunk_documents(extract_documents(DOCUMENTS_DIR))
    return build_index(chunks, ollama_embedder(settings), client, settings.embedding_model)
