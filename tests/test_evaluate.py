"""Tests for the evaluation (app/rag/evaluate.py) and the frozen question set."""

from dataclasses import asdict
from pathlib import Path

import pytest

from app.rag.chunking import chunk_documents
from app.rag.evaluate import (
    Alternative,
    Question,
    compute_metrics,
    item_ranks,
    load_questions,
    matches,
    variant_id,
)
from app.rag.extract import extract_documents
from app.rag.retrieve import RetrievedChunk
from app.rag.review import is_variant, missing_key_facts

DOCUMENTS_DIR = Path(__file__).resolve().parent.parent / "documents"


@pytest.fixture(scope="module")
def questions() -> list[Question]:
    return load_questions()


@pytest.fixture(scope="module")
def chunks() -> list[dict]:
    return [asdict(chunk) for chunk in chunk_documents(extract_documents(DOCUMENTS_DIR))]


# --- the frozen set --------------------------------------------------------------

def test_set_size_and_ids(questions: list[Question]) -> None:
    assert len(questions) == 23
    assert len({q.id for q in questions}) == 23
    assert sum(q.expected == "answer" for q in questions) == 19
    assert sum(q.expected == "not_found" for q in questions) == 4


def test_answerable_questions_have_items_and_key_facts(questions: list[Question]) -> None:
    for q in questions:
        if q.expected == "answer":
            assert q.required and 1 <= len(q.key_facts) <= 3, q.id
        else:
            assert not q.required and not q.key_facts, q.id


def test_every_alternative_matches_a_real_chunk(questions: list[Question], chunks: list[dict]) -> None:
    for q in questions:
        for item in q.required:
            for alternative in item:
                assert any(matches(c["text"], c, alternative) for c in chunks), (q.id, alternative)


def test_key_facts_occur_in_the_required_sections(questions: list[Question], chunks: list[dict]) -> None:
    for q in questions:
        source_text = "\n".join(
            c["text"] for c in chunks
            if any(matches(c["text"], c, alt) for item in q.required for alt in item)
        )
        assert missing_key_facts(source_text, list(q.key_facts)) == [], q.id


# --- matching and metrics -------------------------------------------------------

def retrieved(source: str, section: str, text: str = "text") -> RetrievedChunk:
    return RetrievedChunk(f"{source}:{section}", text,
                          {"source": source, "section_number": section}, 0.0, 1, None)


def test_matches_section_and_must_contain_ignoring_case() -> None:
    alt = Alternative("error_codes.pdf", "3", ("E-404",))
    assert matches("Code: e-404 | Critical", {"source": "error_codes.pdf", "section_number": "3"}, alt)
    assert not matches("Code: E-403", {"source": "error_codes.pdf", "section_number": "3"}, alt)
    assert not matches("Code: E-404", {"source": "error_codes.pdf", "section_number": "5.2"}, alt)


def test_item_ranks_with_any_of() -> None:
    question = Question("q", "fact", "?", "answer", (
        (Alternative("tg", "4.2"),),
        (Alternative("ec", "3", ("E-404",)), Alternative("ec", "5.2", ("E-404",))),
        (Alternative("sm", "8"),),
    ))
    ranking = [retrieved("ec", "3", "E-403"), retrieved("ec", "5.2", "E-404 row"), retrieved("tg", "4.2")]
    assert item_ranks(question, ranking) == [3, 2, None]


def test_compute_metrics() -> None:
    # q1: one item at rank 1; q2: two items at ranks 2 and None; q3: one item not found.
    m = compute_metrics([[1], [2, None], [None]], ks=(1, 3))
    assert m.hit == {1: pytest.approx(1 / 3), 3: pytest.approx(2 / 3)}
    assert m.recall == {1: pytest.approx(1 / 3), 3: pytest.approx((1 + 0.5 + 0) / 3)}
    assert m.mrr == pytest.approx((1 + 0.5 + 0) / 3)


def test_variant_ids() -> None:
    assert variant_id("q23", 9) == "q23-k9"
    assert is_variant("q23-k9") and not is_variant("q23")
