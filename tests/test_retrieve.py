"""Tests for Step 4 – retrieval (app/rag/retrieve.py)."""

import urllib.request
from dataclasses import replace
from pathlib import Path

import chromadb
import chromadb.config
import pytest

from app.rag.chunking import Chunk, chunk_documents, find_error_codes
from app.rag.config import DEFAULT_QUERY_INSTRUCTION, load_settings
from app.rag.extract import extract_documents
from app.rag.index import build_index, ollama_embedder, open_client
from app.rag.retrieve import (
    RRF_K,
    Retriever,
    format_query,
    normalize_codes,
    ranks,
    rrf_score,
    tokenize,
)

DOCUMENTS_DIR = Path(__file__).resolve().parent.parent / "documents"

# --- tokenizer and query handling --------------------------------------------

def test_tokenize_keeps_error_codes_and_document_ids() -> None:
    assert tokenize("Error E-404 in TL300-TG, see page 3.6.") == [
        "error", "e-404", "in", "tl300-tg", "see", "page", "3.6"
    ]


def test_tokenize_log_line_splits_at_equals_sign() -> None:
    tokens = tokenize("2026-11-18 14:32:07 ERROR sensor=3 temp=358C code=E-404")
    assert "e-404" in tokens
    assert "code" in tokens
    assert "358c" in tokens
    assert "s3" in tokens  # from sensor=3


@pytest.mark.parametrize("text", ["S3", "Sensor 3", "sensor=3", "sensor 3"])
def test_tokenize_sensor_forms_give_the_same_token(text: str) -> None:
    assert "s3" in tokenize(text)


@pytest.mark.parametrize("query", ["E404", "e-404", "E 404", "e404", "E-404"])
def test_normalize_codes(query: str) -> None:
    assert normalize_codes(f"Error {query} on S3") == "Error E-404 on S3"


def test_normalize_codes_leaves_other_numbers() -> None:
    text = "page 404, Revision 3.2, temp=358C"
    assert normalize_codes(text) == text


def test_normalised_code_gives_the_document_token() -> None:
    assert tokenize(normalize_codes("e404")) == tokenize("E-404") == ["e-404"]


def test_format_query_with_and_without_instruction() -> None:
    assert format_query("E-404?", "Find passages") == "Instruct: Find passages\nQuery:E-404?"
    assert format_query("E-404?", "") == "E-404?"


# --- settings -----------------------------------------------------------------

def test_query_instruction_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EMBEDDING_QUERY_INSTRUCTION", raising=False)
    assert load_settings().query_instruction == DEFAULT_QUERY_INSTRUCTION


def test_query_instruction_can_be_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEDDING_QUERY_INSTRUCTION", "")
    assert load_settings().query_instruction == ""


# --- ranking ------------------------------------------------------------------

def test_ranks_highest_score_first_ties_by_id() -> None:
    assert ranks([0.5, 0.9, 0.5], ["b", "a", "a2"]) == [3, 1, 2]


def test_rrf_score() -> None:
    assert rrf_score([1, 3]) == pytest.approx(1 / (RRF_K + 1) + 1 / (RRF_K + 3))
    assert rrf_score([2, None]) == pytest.approx(1 / (RRF_K + 2))


# --- retriever with a fake embedder -------------------------------------------

VOCABULARY = ["temperature", "airflow", "voltage", "timeout"]


def keyword_embedder(received: list[str] | None = None):
    """One dimension per vocabulary word; records the texts it receives."""

    def embed_batch(texts: list[str]) -> list[list[float]]:
        if received is not None:
            received.extend(texts)
        return [[text.lower().count(word) + 0.01 for word in VOCABULARY] for text in texts]

    return embed_batch


def make_chunk(name: str, text: str, chunk_type: str = "section") -> Chunk:
    return Chunk(
        id=f"t.pdf:{name}:{chunk_type}:1",
        text=text,
        source="t.pdf",
        doc_title="Test",
        section_number=name,
        section_title=name,
        page=1,
        chunk_type=chunk_type,
        error_codes=",".join(find_error_codes(text)),
        sensor_ids="S3" if "S3" in text else "",
        revision="",
        revision_date="",
    )


CHUNKS = [
    make_chunk("temp", "temperature temperature temperature limit"),
    make_chunk("tempS3", "temperature limit of S3"),
    make_chunk("anysensor", "E-101 temperature reading of any sensor out of range"),
    make_chunk("codeA", "E-404 E-404 shut down"),
    make_chunk("codeB", "E-404 restart"),
    make_chunk("volt", "voltage voltage supply"),
    make_chunk("air", "airflow airflow fan"),
    make_chunk("log", "2026-11-18 ERROR sensor=3 timeout code=E-404", chunk_type="log"),
]


@pytest.fixture
def collection(tmp_path: Path):
    client = chromadb.PersistentClient(
        path=str(tmp_path / "chroma"),
        settings=chromadb.config.Settings(anonymized_telemetry=False),
    )
    return build_index(CHUNKS, keyword_embedder(), client, "test-model")


def ids(results) -> list[str]:
    return [result.id.split(":")[1] for result in results]


def test_query_instruction_is_sent_to_the_embedder(collection) -> None:
    received: list[str] = []
    retriever = Retriever(collection, keyword_embedder(received), "Find passages")
    retriever.retrieve("temperature")
    assert received == ["Instruct: Find passages\nQuery:temperature"]


def test_query_codes_are_normalised_before_embedding(collection) -> None:
    received: list[str] = []
    Retriever(collection, keyword_embedder(received)).retrieve("e404")
    assert received == ["E-404"]


def test_code_chunks_are_always_candidates(collection) -> None:
    # Pool of 1: only the dense top 1 and the BM25 top 1 would be candidates.
    retriever = Retriever(collection, keyword_embedder(), pool_size=1)
    found = ids(retriever.retrieve("temperature E-404", top_k=len(CHUNKS)))
    assert {"codeA", "codeB", "log"} <= set(found)
    assert "volt" not in found and "air" not in found


def test_lowercase_code_without_hyphen_matches_in_bm25(collection) -> None:
    results = Retriever(collection, keyword_embedder()).retrieve("e404", top_k=len(CHUNKS))
    by_name = {result.id.split(":")[1]: result for result in results}
    assert by_name["codeA"].bm25_rank is not None
    assert by_name["codeB"].bm25_rank is not None
    assert by_name["volt"].bm25_rank is None


def test_sensor_is_not_a_filter(collection) -> None:
    # "anysensor" (like E-101/E-102) has no sensor ID but must still be found.
    found = ids(Retriever(collection, keyword_embedder()).retrieve("temperature at sensor 3"))
    assert "anysensor" in found
    assert "tempS3" in found


def test_exclude_types(collection) -> None:
    retriever = Retriever(collection, keyword_embedder())
    assert "log" in ids(retriever.retrieve("timeout E-404", top_k=len(CHUNKS)))
    found = ids(retriever.retrieve("timeout E-404", top_k=len(CHUNKS), exclude_types=["log"]))
    assert "log" not in found
    assert "codeA" in found


def test_dense_only_ranks_by_cosine(collection) -> None:
    results = Retriever(collection, keyword_embedder(), hybrid=False).retrieve("airflow", top_k=3)
    assert ids(results)[0] == "air"
    assert [result.dense_rank for result in results] == [1, 2, 3]
    assert results[0].score == pytest.approx(1.0, abs=0.01)  # same direction as the query


def test_results_are_deterministic(collection) -> None:
    retriever = Retriever(collection, keyword_embedder())
    first = retriever.retrieve("temperature E-404 S3", top_k=len(CHUNKS))
    second = retriever.retrieve("temperature E-404 S3", top_k=len(CHUNKS))
    assert [r.id for r in first] == [r.id for r in second]
    scores = [r.score for r in first]
    assert scores == sorted(scores, reverse=True)


def test_empty_collection_is_rejected(tmp_path: Path) -> None:
    client = chromadb.PersistentClient(
        path=str(tmp_path / "chroma"),
        settings=chromadb.config.Settings(anonymized_telemetry=False),
    )
    empty = client.create_collection("empty", embedding_function=None)
    with pytest.raises(ValueError):
        Retriever(empty, keyword_embedder())


# --- integration with a running Ollama (skipped when unreachable) -----------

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


@pytest.fixture(scope="module")
def real_retriever(tmp_path_factory: pytest.TempPathFactory) -> Retriever:
    """Index of the real documents with the configured model (about 50 s)."""
    settings = load_settings()
    client = open_client(replace(settings, chroma_dir=tmp_path_factory.mktemp("chroma")))
    chunks = chunk_documents(extract_documents(DOCUMENTS_DIR))
    embed_batch = ollama_embedder(settings)
    collection = build_index(chunks, embed_batch, client, settings.embedding_model)
    return Retriever(collection, embed_batch, settings.query_instruction)


@pytest.mark.integration
@needs_ollama
@pytest.mark.parametrize(
    ("query", "expected"),
    [
        # Troubleshooting 4.2 and the E-404 row of the overview table.
        ("Error E-404 at sensor 3: temperature exceeded", "troubleshooting.pdf:4.2:"),
        ("Error E-404 at sensor 3: temperature exceeded", "error_codes.pdf:3:table_row:5"),
        ("restart limit for S3 after E-404", "troubleshooting.pdf:4.2:"),
        ("difference between E-403 and E-405", "error_codes.pdf:5.3:section:1"),
        ("nominal airflow of the cooling fan", "sensor_manual.pdf:5.4:"),
        # Bare code: the E-102 overview row.
        ("E-102", "error_codes.pdf:3:table_row:2"),
        ("Sensor not responding, E-102 timeout. What should I do?",
         "troubleshooting.pdf:3.2:section:1"),
        # E-102 applies to any sensor: no sensor ID, still found for sensor 3.
        ("E-102 timeout on sensor 3", "error_codes.pdf:3:table_row:2"),
        # Lowercase code without hyphen.
        ("e404 on sensor 3", "error_codes.pdf:3:table_row:5"),
    ],
)
def test_expected_chunk_in_top_5(real_retriever: Retriever, query: str, expected: str) -> None:
    found = [result.id for result in real_retriever.retrieve(query, top_k=5)]
    assert any(chunk_id.startswith(expected) for chunk_id in found), found
