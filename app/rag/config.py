"""Settings of the RAG pipeline, read from environment variables.

The defaults below are the only place where model names, URLs and paths are
written down; they match .env.example and the Docker Compose setup.
"""

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_EMBEDDING_MODEL = "qwen3-embedding:0.6b"
DEFAULT_OLLAMA_BASE_URL = "http://ollama:11434"
DEFAULT_DOCUMENTS_DIR = "documents"
DEFAULT_CHROMA_DIR = "chroma_db"


@dataclass(frozen=True)
class Settings:
    embedding_model: str
    ollama_base_url: str
    documents_dir: Path
    chroma_dir: Path


def load_settings() -> Settings:
    """Read the settings from the environment at call time."""
    return Settings(
        embedding_model=os.getenv("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL),
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", DEFAULT_OLLAMA_BASE_URL).rstrip("/"),
        documents_dir=Path(os.getenv("DOCUMENTS_DIR", DEFAULT_DOCUMENTS_DIR)),
        chroma_dir=Path(os.getenv("CHROMA_DIR", DEFAULT_CHROMA_DIR)),
    )
