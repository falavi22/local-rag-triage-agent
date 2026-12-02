"""Tests for Step 7 – the FastAPI service (app/api.py).

The pipeline is replaced by the real document chunks, a fake retriever and a
fake LLM, so the tests need neither Ollama nor an index. Priorities are checked
on the field routing_priority, never in the answer text.
"""

import urllib.error

import pytest
from fastapi.testclient import TestClient

from app.api import Pipeline, app, get_pipeline
from app.rag.answer import NOT_FOUND_TEXT
from app.rag.rules import load_rules
from tests.conftest import needs_ollama
from tests.test_rag_triage import QUESTIONS, FakeRetriever, all_chunks, fake_llm  # noqa: F401


@pytest.fixture
def client_with(all_chunks):  # noqa: F811
    """A TestClient whose pipeline answers with the given fake LLM."""
    rules = load_rules(all_chunks)

    def make(llm) -> TestClient:
        app.dependency_overrides[get_pipeline] = lambda: Pipeline(FakeRetriever(all_chunks), rules, llm)
        return TestClient(app)

    yield make
    app.dependency_overrides.clear()


def post(client: TestClient, question: str, **extra) -> dict:
    response = client.post("/query", json={"question": question, **extra})
    assert response.status_code == 200, response.text
    return response.json()


def test_health() -> None:
    assert TestClient(app).get("/health").json() == {"status": "ok"}


def test_critical_message_returns_the_triage_fields(client_with) -> None:
    body = post(client_with(fake_llm("E-404 means the critical limit was exceeded.")),
                QUESTIONS["q01"].question)  # Error E-404 at sensor 3: temperature exceeded
    assert body["error_codes"] == ["E-404"] and body["code_source"] == "message"
    assert body["routing_priority"] == "Critical" and body["priority_per_code"] == {"E-404": "Critical"}
    assert body["required_handling"].startswith("Report to the shift supervisor within 15 minutes.")
    assert body["found"] and not body["code_conditional"] and not body["summary_replaced"]
    assert body["summary"] == "E-404 means the critical limit was exceeded."
    [procedure] = body["procedures"]
    assert procedure["code"] == "E-404" and "lockout/tagout" in procedure["text"]
    assert procedure["source"]["section"].startswith("4.2 E-404")
    assert body["answer"].startswith("Error code: E-404\nPriority: Critical")
    assert procedure["text"] in body["answer"]


def test_sources_carry_document_page_and_section(client_with) -> None:
    body = post(client_with(fake_llm()), QUESTIONS["q01"].question)
    first = body["sources"][0]
    assert set(first) == {"filename", "document", "page", "section"}
    assert first == {"filename": "error_codes.pdf", "document": "Error Code Reference", "page": 1,
                     "section": first["section"]} and first["section"].startswith("3 ")


def test_routine_message(client_with) -> None:
    body = post(client_with(fake_llm("E-601 is Routine.")), QUESTIONS["q22"].question)
    assert (body["error_codes"], body["code_source"]) == (["E-601"], "quick_reference")
    assert body["routing_priority"] == "Routine"
    assert "within 24 hours" in body["required_handling"]


def test_several_codes_priority_per_code(client_with) -> None:
    body = post(client_with(fake_llm()), QUESTIONS["q09"].question)  # E-403 and E-405
    assert body["priority_per_code"] == {"E-403": "Routine", "E-405": "Critical"}
    assert body["routing_priority"] == "Critical"  # routing priority
    assert [p["code"] for p in body["procedures"]] == ["E-403", "E-405"]


def test_conditional_threshold_code(client_with) -> None:
    body = post(client_with(fake_llm()), QUESTIONS["q06"].question)  # below 15 m³/h, no duration
    assert body["error_codes"] == ["E-301"] and body["code_conditional"]
    assert body["threshold_check"].startswith("S4 < 15 m³/h reaches the critical limit")


def test_documentation_question(client_with) -> None:
    body = post(client_with(fake_llm("The nominal airflow is 35 to 45 m³/h.")), QUESTIONS["q07"].question)
    assert body["answer"] == "The nominal airflow is 35 to 45 m³/h."  # the answer alone
    assert body["found"] and body["sources"]
    assert (body["routing_priority"], body["code_source"], body["error_codes"]) == ("unknown", "none", [])
    assert body["required_handling"] is None and body["procedures"] == []


def test_value_check_field(client_with) -> None:
    client = client_with(fake_llm("200 °C is above the critical limit of 350 °C."))
    body = post(client, "E-404 at sensor 3, temperature 200 °C")
    assert body["routing_priority"] == "Critical" and body["summary_replaced"]
    assert body["value_check"].startswith("the reported value does not meet the documented condition of E-404")
    assert "350 °C." not in body["summary"]
    routine = post(client, "E-403 at S3, 360 °C for 40 s")
    assert routine["error_codes"] == ["E-403", "E-404"] and routine["routing_priority"] == "Critical"
    assert routine["priority_per_code"] == {"E-403": "Routine", "E-404": "Critical"}
    assert "E-404 (Critical)" in routine["value_check"]
    assert routine["routing_reason"] == "value meets the condition of E-404"
    contradicted = post(client, "E-403 at S3, 200 °C for 40 s")
    assert contradicted["routing_priority"] == "unknown"
    assert contradicted["routing_reason"] == "value contradicts E-403"
    assert contradicted["priority_per_code"] == {"E-403": "Routine"}  # documented, unchanged
    assert post(client, QUESTIONS["q01"].question)["value_check"] is None


def test_unknown_code_is_not_found_and_unknown(client_with) -> None:
    llm = fake_llm()
    body = post(client_with(llm), QUESTIONS["q16"].question)  # Error E-999 at sensor 3
    assert body["answer"] == NOT_FOUND_TEXT and not body["found"] and body["sources"] == []
    assert body["error_codes"] == ["E-999"] and body["routing_priority"] == "unknown"
    assert body["routing_reason"] == "code not in the documents"
    assert llm.calls == []


def test_top_k_is_passed_on(client_with) -> None:
    llm = fake_llm()
    post(client_with(llm), QUESTIONS["q07"].question, top_k=2)
    prompt = llm.calls[0][1]
    assert "\n[2] " in prompt and "\n[3] " not in prompt  # two excerpts


@pytest.mark.parametrize("payload", [{}, {"question": ""}, {"question": "x", "top_k": 0},
                                     {"question": "x", "top_k": 21}, {"question": "x" * 10001}])
def test_invalid_input_is_422(client_with, payload: dict) -> None:
    assert client_with(fake_llm()).post("/query", json=payload).status_code == 422


def test_ollama_not_reachable_is_503(client_with) -> None:
    def down(system: str, user: str) -> str:
        raise urllib.error.URLError("connection refused")

    response = client_with(down).post("/query", json={"question": QUESTIONS["q01"].question})
    assert response.status_code == 503
    assert response.json() == {"detail": "Local LLM (Ollama) not reachable."}


def test_other_errors_are_500(client_with) -> None:
    def broken(system: str, user: str) -> str:
        raise RuntimeError("boom")

    response = client_with(broken).post("/query", json={"question": QUESTIONS["q01"].question})
    assert response.status_code == 500 and response.json() == {"detail": "Query processing failed."}


def test_triage_endpoint_is_removed() -> None:
    assert TestClient(app).post("/triage", json={"message": "E-404"}).status_code == 404


# --- integration with a running Ollama (skipped when unreachable) -----------

@pytest.mark.integration
@needs_ollama
@pytest.mark.parametrize(("question_id", "codes", "priority"), [
    ("q01", ["E-404"], "Critical"),
    ("q22", ["E-601"], "Routine"),
    ("q16", ["E-999"], "unknown"),
    ("q07", [], "unknown"),
])
def test_query_real(question_id: str, codes: list[str], priority: str) -> None:
    get_pipeline.cache_clear()
    body = post(TestClient(app), QUESTIONS[question_id].question)
    assert (body["error_codes"], body["routing_priority"]) == (codes, priority)
