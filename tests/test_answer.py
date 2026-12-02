"""Tests for Step 5 – answer generation (app/rag/answer.py)."""

import io
import json

import pytest

from app.rag.answer import (
    ANSWER_EXCLUDE_TYPES,
    ANSWER_TOP_K,
    NOT_FOUND_TEXT,
    REASON_ANSWERED,
    REASON_INVALID_REPLY,
    REASON_LLM_NOT_FOUND,
    REASON_NO_CHUNKS,
    REASON_UNKNOWN_CODE,
    REPLY_SCHEMA,
    SYSTEM_PROMPT,
    Source,
    answer_question,
    build_prompt,
    citations,
    ollama_llm,
    parse_reply,
    render_answer,
    supporting_excerpts,
)
from app.rag.config import DEFAULT_LLM_MODEL, DEFAULT_NUM_CTX, load_settings
from app.rag.evaluate import load_questions
from app.rag.index import ollama_embedder
from app.rag.retrieve import RetrievedChunk, Retriever
from app.rag.review import missing_key_facts
from tests.conftest import needs_ollama


def chunk(chunk_id: str, section: str = "4.2", title: str = "E-404 (critical)", page: int = 2,
          source: str = "troubleshooting.pdf", chunk_type: str = "section") -> RetrievedChunk:
    return RetrievedChunk(
        id=chunk_id,
        text=f"Troubleshooting Guide > {section} {title}\n\nText of {chunk_id}",
        metadata={"source": source, "doc_title": "Troubleshooting Guide", "page": page,
                  "section_number": section, "section_title": title, "chunk_type": chunk_type},
        score=0.03, dense_rank=1, bm25_rank=1,
    )


class FakeRetriever:
    def __init__(self, chunks: list[RetrievedChunk], known_codes: set[str] = frozenset({"E-404"})):
        self.chunks = chunks
        self.known_codes = set(known_codes)
        self.calls: list[tuple[str, int, tuple]] = []

    def retrieve(self, query: str, top_k: int = 5, exclude_types=()) -> list[RetrievedChunk]:
        self.calls.append((query, top_k, tuple(exclude_types)))
        return self.chunks[:top_k]


def fake_llm(reply: dict | str):
    prompts: list[tuple[str, str]] = []

    def llm(system: str, user: str) -> str:
        prompts.append((system, user))
        return reply if isinstance(reply, str) else json.dumps(reply)

    llm.prompts = prompts  # type: ignore[attr-defined]
    return llm


EXCERPTS = [
    chunk("tg:4.2:section:1"),
    chunk("tg:4.2:table_row:3"),  # same section as the first
    chunk("ec:3:table_row:5", section="3", title="Overview of error codes", page=1,
          source="error_codes.pdf"),
]


# --- parsing and prompt --------------------------------------------------------

def test_parse_reply_valid() -> None:
    raw = json.dumps({"found": True, "answer": " Reduce power. ", "sources": [2, 1, 2]})
    assert parse_reply(raw, 3) == (True, "Reduce power.", [], [2, 1])


def test_parse_reply_steps() -> None:
    raw = json.dumps({"found": True, "answer": "Do this:", "steps": [" Check the cable. ", "", 3, "Restart."],
                      "sources": [1]})
    assert parse_reply(raw, 3) == (True, "Do this:", ["Check the cable.", "Restart."], [1])


@pytest.mark.parametrize("numbers", [[0, 4, -1], ["1", 1.5, True], []])
def test_parse_reply_drops_invalid_numbers(numbers: list) -> None:
    raw = json.dumps({"found": True, "answer": "x", "sources": numbers})
    assert parse_reply(raw, 3) == (True, "x", [], [])


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", '{"answer": "x"}', '{"found": "yes"}'])
def test_parse_reply_rejects_unusable_replies(raw: str) -> None:
    assert parse_reply(raw, 3) is None


def test_build_prompt_numbers_the_excerpts() -> None:
    prompt = build_prompt("What now?", EXCERPTS[:2])
    assert "[1] Troubleshooting Guide > 4.2" in prompt
    assert "[2] Troubleshooting Guide > 4.2" in prompt
    assert prompt.endswith("QUESTION:\nWhat now?")


def test_citations_come_from_metadata_without_duplicates() -> None:
    assert citations(EXCERPTS) == [
        Source("troubleshooting.pdf", "Troubleshooting Guide", 2, "4.2 E-404 (critical)"),
        Source("error_codes.pdf", "Troubleshooting Guide", 1, "3 Overview of error codes"),
    ]


def text_chunk(chunk_id: str, text: str) -> RetrievedChunk:
    return RetrievedChunk(chunk_id, text, {}, 0.0, 1, 1)


def test_supporting_excerpts_add_the_first_uncited_source_of_a_number() -> None:
    cited = text_chunk("a", "Reduce the power to 30 %.")
    other = text_chunk("b", "Do not open the door below 60 °C.")
    later = text_chunk("c", "Below 60 °C again.")
    unrelated = text_chunk("d", "Nothing here.")
    excerpts = [cited, unrelated, other, later]
    result = supporting_excerpts("Reduce to 30 % and wait for 60 °C.", excerpts, [cited])
    assert result == [cited, other]


def test_supporting_excerpts_for_error_codes() -> None:
    cited = text_chunk("a", "E-405 is raised when the reading is invalid.")
    other = text_chunk("b", "E-101 can lead to E-405.")
    assert supporting_excerpts("E-101 can cause E-405.", [cited, other], [cited]) == [cited, other]
    assert supporting_excerpts("E-405 is critical.", [cited, other], [cited]) == [cited]


def test_answer_adds_supporting_excerpts() -> None:
    excerpts = [chunk("tg:4.2:section:1"), text_chunk("x", "Report within 15 minutes.")]
    excerpts[1] = RetrievedChunk("x", "Report within 15 minutes.", EXCERPTS[2].metadata, 0.0, 1, 1)
    llm = fake_llm({"found": True, "answer": "Report within 15 minutes.", "sources": [1]})
    answer = answer_question("E-404", FakeRetriever(excerpts), llm, top_k=2)
    assert answer.cited == excerpts


# --- answer_question -----------------------------------------------------------

def test_render_answer() -> None:
    assert render_answer("Do this:", ["Check.", "Restart."]) == "Do this:\n\n1. Check.\n2. Restart."
    assert render_answer("Only text.", []) == "Only text."
    assert render_answer("", ["Check."]) == "1. Check."


def test_steps_are_rendered_below_the_answer() -> None:
    # Step 6: q03, q04, q22 ended with ":" and the steps were missing.
    llm = fake_llm({"found": True, "answer": "Follow these steps to resolve E-404:",
                    "steps": ["Reduce power to 30 %.", "Report within 15 minutes."], "sources": [1]})
    answer = answer_question("E-404 at S3", FakeRetriever(EXCERPTS), llm, top_k=3)
    assert answer.text == ("Follow these steps to resolve E-404:\n\n"
                           "1. Reduce power to 30 %.\n2. Report within 15 minutes.")
    assert answer.steps == ["Reduce power to 30 %.", "Report within 15 minutes."]


def test_steps_only_answer_is_found() -> None:
    llm = fake_llm({"found": True, "answer": "", "steps": ["Reduce power to 30 %."], "sources": [1]})
    answer = answer_question("E-404 at S3", FakeRetriever(EXCERPTS), llm, top_k=3)
    assert answer.found and answer.text == "1. Reduce power to 30 %."


def test_schema_and_prompt_ask_for_steps() -> None:
    assert "steps" in REPLY_SCHEMA["required"]
    assert REPLY_SCHEMA["properties"]["steps"] == {"type": "array", "items": {"type": "string"}}
    assert 'Fill "steps" only when the excerpts contain a procedure' in SYSTEM_PROMPT
    assert 'Otherwise leave "steps" empty; never write steps of your own.' in SYSTEM_PROMPT


def test_prompts_name_no_domain() -> None:
    # The documents decide the domain; the prompts stay neutral.
    from app.rag.triage import SUMMARY_PROMPT
    for prompt in (SYSTEM_PROMPT, SUMMARY_PROMPT):
        assert "furnace" not in prompt and "the equipment described in the\ndocumentation" in prompt


def test_answer_cites_only_the_selected_excerpts() -> None:
    llm = fake_llm({"found": True, "answer": "Reduce power to 30 %.", "sources": [3, 9]})
    answer = answer_question("E-404 at S3", FakeRetriever(EXCERPTS), llm, top_k=3)
    assert answer.found and answer.reason == REASON_ANSWERED
    assert answer.text == "Reduce power to 30 %."
    assert [s.file for s in answer.sources] == ["error_codes.pdf"]  # 9 is dropped
    assert answer.cited == [EXCERPTS[2]]


def test_answer_without_valid_numbers_cites_all_excerpts() -> None:
    llm = fake_llm({"found": True, "answer": "Reduce power.", "sources": [7]})
    answer = answer_question("E-404", FakeRetriever(EXCERPTS), llm, top_k=3)
    assert answer.cited == EXCERPTS
    assert len(answer.sources) == 2


def test_log_chunks_are_excluded() -> None:
    retriever = FakeRetriever(EXCERPTS)
    answer_question("E-404", retriever, fake_llm({"found": False, "answer": "", "sources": []}), 6)
    assert retriever.calls == [("E-404", 6, ANSWER_EXCLUDE_TYPES)]
    assert ANSWER_EXCLUDE_TYPES == ("log",)


def test_default_top_k_is_9() -> None:
    retriever = FakeRetriever(EXCERPTS)
    answer_question("E-404", retriever, fake_llm({"found": False, "answer": "", "sources": []}))
    assert ANSWER_TOP_K == 9
    assert retriever.calls[0][1] == 9


@pytest.mark.parametrize("question", ["Error E-999 at sensor 3", "e999 on S3", "E 999"])
def test_unknown_code_is_not_found_without_retrieval_or_llm(question: str) -> None:
    retriever = FakeRetriever(EXCERPTS)
    llm = fake_llm({"found": True, "answer": "x", "sources": [1]})
    answer = answer_question(question, retriever, llm)
    assert (answer.found, answer.text, answer.reason) == (False, NOT_FOUND_TEXT, REASON_UNKNOWN_CODE)
    assert answer.sources == []
    assert retriever.calls == [] and llm.prompts == []


def test_known_and_unknown_code_together_still_answers() -> None:
    llm = fake_llm({"found": True, "answer": "x", "sources": [1]})
    assert answer_question("E-404 or E-999?", FakeRetriever(EXCERPTS), llm).found


def test_no_chunks_is_not_found() -> None:
    llm = fake_llm({"found": True, "answer": "x", "sources": [1]})
    answer = answer_question("How do I bake bread?", FakeRetriever([]), llm)
    assert (answer.found, answer.reason) == (False, REASON_NO_CHUNKS)
    assert llm.prompts == []


@pytest.mark.parametrize("reply", [
    {"found": False, "answer": "", "sources": []},
    {"found": False, "answer": "Something", "sources": [1]},
    {"found": True, "answer": "  ", "sources": [1]},  # found without an answer
])
def test_llm_not_found(reply: dict) -> None:
    answer = answer_question("firmware?", FakeRetriever(EXCERPTS), fake_llm(reply))
    assert (answer.found, answer.text, answer.sources) == (False, NOT_FOUND_TEXT, [])
    assert answer.reason == REASON_LLM_NOT_FOUND


def test_invalid_reply_is_not_found(caplog: pytest.LogCaptureFixture) -> None:
    answer = answer_question("E-404", FakeRetriever(EXCERPTS), fake_llm("no json"))
    assert (answer.found, answer.reason) == (False, REASON_INVALID_REPLY)
    assert "not valid JSON" in caplog.text


# --- settings and Ollama call ---------------------------------------------------

def test_llm_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("OLLAMA_NUM_CTX", raising=False)
    settings = load_settings()
    assert (settings.llm_model, settings.num_ctx) == (DEFAULT_LLM_MODEL, DEFAULT_NUM_CTX) == ("qwen3:1.7b", 8192)
    monkeypatch.setenv("OLLAMA_MODEL", "other:1b")
    monkeypatch.setenv("OLLAMA_NUM_CTX", "4096")
    assert (load_settings().llm_model, load_settings().num_ctx) == ("other:1b", 4096)


def test_ollama_llm_request(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = {}

    def fake_urlopen(request, timeout):
        sent["url"] = request.full_url
        sent["body"] = json.loads(request.data)
        return io.BytesIO(json.dumps({"message": {"content": '{"found": false}'}}).encode())

    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.test:11434")
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert ollama_llm(load_settings())("system", "user") == '{"found": false}'
    body = sent["body"]
    assert sent["url"] == "http://ollama.test:11434/api/chat"
    assert body["think"] is False and body["stream"] is False
    assert body["options"] == {"temperature": 0, "seed": 42, "num_ctx": 8192}
    assert body["format"]["required"] == ["found", "answer", "steps", "sources"]
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


# --- integration with a running Ollama (skipped when unreachable) -----------

QUESTIONS = {q.id: q for q in load_questions()}


@pytest.fixture(scope="module")
def real_retriever(real_collection) -> Retriever:
    settings = load_settings()
    return Retriever(real_collection, ollama_embedder(settings), settings.query_instruction)


@pytest.mark.integration
@needs_ollama
# q01 ("Critical") is checked through the triage (tests/test_rag_triage.py): /query
# answers may omit the priority (known limitation, REASONING.md).
@pytest.mark.parametrize(("question_id", "section"), [
    ("q08", "4.2"), ("q13", "6.2"), ("q15", "4.4"),
])
def test_answer_has_key_facts_and_cites_the_section(real_retriever, question_id, section) -> None:
    question = QUESTIONS[question_id]
    answer = answer_question(question.question, real_retriever, ollama_llm(load_settings()), ANSWER_TOP_K)
    assert answer.found, answer.reason
    assert missing_key_facts(answer.text, list(question.key_facts)) == [], answer.text
    assert section in [s.section.split()[0] for s in answer.sources], answer.sources


@pytest.mark.integration
@needs_ollama
@pytest.mark.parametrize("question_id", ["q16", "q18"])
def test_unanswerable_question_is_not_found(real_retriever, question_id) -> None:
    answer = answer_question(QUESTIONS[question_id].question, real_retriever,
                             ollama_llm(load_settings()), ANSWER_TOP_K)
    assert not answer.found, answer.text
