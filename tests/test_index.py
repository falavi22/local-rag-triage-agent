"""Tests for Step 3 – indexing (app/rag/index.py, app/rag/config.py)."""

import json
import math
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path

import chromadb
import chromadb.config
import pytest

from app.rag.chunking import Chunk, chunk_documents
from app.rag.config import (
    DEFAULT_CHROMA_DIR,
    DEFAULT_DOCUMENTS_DIR,
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_OLLAMA_BASE_URL,
    load_settings,
)
from app.rag.extract import extract_documents
from app.rag.index import (
    build_index,
    chunk_metadata,
    collection_name,
    embed,
    normalize,
    ollama_embedder,
    open_client,
)

DOCUMENTS_DIR = Path(__file__).resolve().parent.parent / "documents"


def make_chunk(index: int, source: str = "a.pdf") -> Chunk:
    return Chunk(
        id=f"{source}:1:section:{index}",
        text=f"Doc > 1 Intro\n\nText number {index}",
        source=source,
        doc_title="Doc",
        section_number="1",
        section_title="Intro",
        page=1,
        chunk_type="section",
        error_codes="E-404" if index % 2 else "",
        sensor_ids="S3",
        revision="1.0",
        revision_date="2026-01-01",
    )


def fake_embedder(dimension: int = 4):
    """Deterministic, unnormalised vectors; records the batch sizes."""
    calls: list[int] = []

    def embed_batch(texts: list[str]) -> list[list[float]]:
        calls.append(len(texts))
        return [[float(len(text) + i) for i in range(dimension)] for text in texts]

    embed_batch.calls = calls  # type: ignore[attr-defined]
    return embed_batch


@pytest.fixture
def client(tmp_path: Path) -> chromadb.ClientAPI:
    return chromadb.PersistentClient(
        path=str(tmp_path / "chroma"),
        settings=chromadb.config.Settings(anonymized_telemetry=False),
    )


# --- settings ---------------------------------------------------------------

def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("EMBEDDING_MODEL", "OLLAMA_BASE_URL", "DOCUMENTS_DIR", "CHROMA_DIR"):
        monkeypatch.delenv(name, raising=False)
    settings = load_settings()
    assert settings.embedding_model == DEFAULT_EMBEDDING_MODEL == "qwen3-embedding:0.6b"
    assert settings.ollama_base_url == DEFAULT_OLLAMA_BASE_URL
    assert settings.documents_dir == Path(DEFAULT_DOCUMENTS_DIR)
    assert settings.chroma_dir == Path(DEFAULT_CHROMA_DIR)


def test_settings_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEDDING_MODEL", "other-model:1b")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/")
    monkeypatch.setenv("DOCUMENTS_DIR", "/data/docs")
    monkeypatch.setenv("CHROMA_DIR", ".chroma_local")
    settings = load_settings()
    assert settings.embedding_model == "other-model:1b"
    assert settings.ollama_base_url == "http://127.0.0.1:11434"  # trailing slash removed
    assert settings.documents_dir == Path("/data/docs")
    assert settings.chroma_dir == Path(".chroma_local")


# --- helpers ----------------------------------------------------------------

@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("qwen3-embedding:0.6b", "chunks_qwen3-embedding_0.6b"),
        ("nomic-embed-text", "chunks_nomic-embed-text"),
        ("library/model:latest", "chunks_library_model_latest"),
    ],
)
def test_collection_name(model: str, expected: str) -> None:
    assert collection_name(model) == expected


def test_normalize() -> None:
    vector = normalize([3.0, 4.0])
    assert vector == pytest.approx([0.6, 0.8])
    assert math.isclose(sum(v * v for v in vector), 1.0)
    with pytest.raises(ValueError):
        normalize([0.0, 0.0])


def test_embed_batches_and_normalises() -> None:
    embedder = fake_embedder()
    vectors = embed([f"text {i}" for i in range(37)], embedder, batch_size=16)
    assert embedder.calls == [16, 16, 5]
    assert len(vectors) == 37
    for vector in vectors:
        assert math.isclose(math.sqrt(sum(v * v for v in vector)), 1.0)


def test_embed_rejects_count_mismatch() -> None:
    with pytest.raises(RuntimeError, match="expected 2 embeddings"):
        embed(["a", "b"], lambda texts: [[1.0, 0.0]])


def test_embed_rejects_mixed_dimensions() -> None:
    def uneven(texts: list[str]) -> list[list[float]]:
        return [[1.0] * (2 + i) for i, _ in enumerate(texts)]

    with pytest.raises(RuntimeError, match="different dimensions"):
        embed(["a", "b"], uneven)


def test_chunk_metadata_is_scalar_and_complete() -> None:
    metadata = chunk_metadata(make_chunk(1))
    assert "id" not in metadata and "text" not in metadata
    assert set(metadata) == {
        "source", "doc_title", "section_number", "section_title", "page", "chunk_type",
        "error_codes", "sensor_ids", "revision", "revision_date",
    }
    assert all(isinstance(value, (str, int)) for value in metadata.values())


def test_ollama_embedder_request(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self) -> bytes:
            return json.dumps({"embeddings": [[1.0, 2.0]]}).encode()

    def fake_urlopen(request: urllib.request.Request, timeout: float):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data)
        return FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("EMBEDDING_MODEL", "test-model")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://example.invalid:11434")
    assert ollama_embedder(load_settings())(["hello"]) == [[1.0, 2.0]]
    assert captured["url"] == "http://example.invalid:11434/api/embed"
    assert captured["body"] == {"model": "test-model", "input": ["hello"]}


# --- index ------------------------------------------------------------------

def test_build_index_stores_ids_documents_and_metadata(client: chromadb.ClientAPI) -> None:
    chunks = [make_chunk(i) for i in range(5)]
    collection = build_index(chunks, fake_embedder(), client, "test-model:1b")
    assert collection.name == "chunks_test-model_1b"
    assert collection.count() == 5
    stored = collection.get(ids=[chunks[1].id], include=["documents", "metadatas", "embeddings"])
    assert stored["documents"] == [chunks[1].text]
    assert stored["metadatas"][0] == chunk_metadata(chunks[1])
    assert math.isclose(sum(v * v for v in stored["embeddings"][0]), 1.0, rel_tol=1e-5)


def test_build_index_uses_cosine_and_records_the_model(client: chromadb.ClientAPI) -> None:
    collection = build_index([make_chunk(1)], fake_embedder(dimension=8), client, "test-model")
    assert collection.configuration["hnsw"]["space"] == "cosine"
    assert collection.metadata["embedding_model"] == "test-model"
    assert collection.metadata["dimension"] == 8
    assert collection.metadata["chunk_count"] == 1


def test_rebuild_replaces_the_collection(client: chromadb.ClientAPI) -> None:
    build_index([make_chunk(i) for i in range(5)], fake_embedder(), client, "test-model")
    collection = build_index([make_chunk(i, "b.pdf") for i in range(2)], fake_embedder(),
                             client, "test-model")
    assert collection.count() == 2
    assert all(m["source"] == "b.pdf" for m in collection.get()["metadatas"])


def test_failed_embedding_keeps_the_old_index(client: chromadb.ClientAPI) -> None:
    build_index([make_chunk(i) for i in range(3)], fake_embedder(), client, "test-model")

    def broken(texts: list[str]) -> list[list[float]]:
        raise urllib.error.URLError("Ollama unreachable")

    with pytest.raises(urllib.error.URLError):
        build_index([make_chunk(9)], broken, client, "test-model")
    assert client.get_collection("chunks_test-model").count() == 3


def test_models_get_separate_collections(client: chromadb.ClientAPI) -> None:
    build_index([make_chunk(1)], fake_embedder(), client, "model-a")
    build_index([make_chunk(1), make_chunk(2)], fake_embedder(), client, "model-b")
    assert client.get_collection("chunks_model-a").count() == 1
    assert client.get_collection("chunks_model-b").count() == 2


def test_build_index_rejects_empty_input(client: chromadb.ClientAPI) -> None:
    with pytest.raises(ValueError):
        build_index([], fake_embedder(), client, "test-model")


def test_real_chunks_can_be_indexed(client: chromadb.ClientAPI) -> None:
    chunks = chunk_documents(extract_documents(DOCUMENTS_DIR))
    collection = build_index(chunks, fake_embedder(), client, "test-model")
    assert collection.count() == len(chunks) == 102


# --- integration with a running Ollama (skipped when unreachable) -----------

def ollama_available(base_url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url}/api/tags", timeout=2):
            return True
    except (OSError, ValueError):
        return False


@pytest.mark.integration
@pytest.mark.skipif(not ollama_available(load_settings().ollama_base_url),
                    reason="Ollama not reachable at OLLAMA_BASE_URL")
def test_index_with_ollama(tmp_path: Path) -> None:
    settings = load_settings()
    client = open_client(replace(settings, chroma_dir=tmp_path / "chroma"))
    chunks = chunk_documents(extract_documents(DOCUMENTS_DIR))
    collection = build_index(chunks, ollama_embedder(settings), client, settings.embedding_model)
    assert collection.count() == 102
    dimension = collection.metadata["dimension"]
    assert dimension > 0
    stored = collection.get(ids=[chunks[0].id], include=["embeddings"])
    assert len(stored["embeddings"][0]) == dimension
    assert math.isclose(sum(v * v for v in stored["embeddings"][0]), 1.0, rel_tol=1e-5)
