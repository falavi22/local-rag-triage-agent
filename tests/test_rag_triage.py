"""Tests for Step 6 – triage (app/rag/triage.py)."""

import json
from pathlib import Path

import pytest

from app.rag.answer import NOT_FOUND_TEXT, SYSTEM_PROMPT, ollama_llm
from app.rag.chunking import chunk_documents
from app.rag.config import load_settings
from app.rag.evaluate import load_questions
from app.rag.extract import extract_documents
from app.rag.index import chunk_metadata, ollama_embedder
from app.rag.retrieve import RetrievedChunk, Retriever
from app.rag.rules import Limit, Rules, chunks_of, load_rules
from app.rag.triage import (
    CODE_FROM_MESSAGE,
    CODE_FROM_QUICK_REFERENCE,
    CODE_FROM_THRESHOLD,
    CODE_NONE,
    REASON_NOT_DOCUMENTED,
    REASON_VALUE_MISMATCH,
    SUMMARY_PROMPT,
    UNKNOWN,
    quick_reference_code,
    reached,
    rules_from_retriever,
    phrase_kinds,
    summary_contradicts,
    symptom_matches,
    template_summary,
    threshold_check,
    triage,
    trigger_limits,
)
from app.rag.units import values_with_relations
from tests.conftest import needs_ollama

DOCUMENTS_DIR = Path(__file__).resolve().parent.parent / "documents"
QUESTIONS = {q.id: q for q in load_questions()}


@pytest.fixture(scope="module")
def all_chunks() -> list[RetrievedChunk]:
    chunks = chunk_documents(extract_documents(DOCUMENTS_DIR))
    return chunks_of([c.id for c in chunks], [c.text for c in chunks], [chunk_metadata(c) for c in chunks])


@pytest.fixture(scope="module")
def rules(all_chunks) -> Rules:
    return load_rules(all_chunks)


# --- threshold check -----------------------------------------------------------

def test_reached_with_upper_and_lower_limits() -> None:
    assert reached(7.1, Limit(7.1, "mm/s", False))  # equal counts (safe side)
    assert not reached(7.0, Limit(7.1, "mm/s", False))
    assert reached(15, Limit(15, "m³/h", True)) and reached(12, Limit(15, "m³/h", True))
    assert not reached(20, Limit(15, "m³/h", True))
    assert not reached(5, None)


@pytest.mark.parametrize(("value", "relation", "limit", "expected"), [
    (15, "<", Limit(15, "m³/h", True), True),  # "below 15" is below the minimum 15
    (20, "<", Limit(15, "m³/h", True), False),  # "below 20" may be 18: unknown
    (10, ">", Limit(15, "m³/h", True), False),  # "above 10": unknown
    (360, ">", Limit(360, "°C", False), True),  # "above 360" reaches 360
    (400, "<", Limit(360, "°C", False), False),  # "below 400": unknown
])
def test_reached_with_a_bound(value, relation, limit, expected) -> None:
    assert reached(value, limit, relation) is expected


@pytest.mark.parametrize(("text", "expected"), [
    ("the cooling airflow is below 15 m³/h", [("<", 15.0, "m³/h")]),  # q06
    ("airflow<15 m³/h for 30 s", [("<", 15.0, "m³/h"), ("=", 30.0, "s")]),
    ("S3 above 360 °C", [(">", 360.0, "°C")]),
    ("more than 8 mm/s", [(">", 8.0, "mm/s")]),
    ("8 mm/s for about 20 seconds", [("=", 8.0, "mm/s"), ("=", 20.0, "s")]),  # q21
    ("overheating 360 °C", [("=", 360.0, "°C")]),  # "over" only as a whole word
])
def test_values_with_relations(text: str, expected) -> None:
    assert values_with_relations(text) == expected


def test_q21_vibration_with_duration_is_e502(rules: Rules) -> None:
    finding = threshold_check(QUESTIONS["q21"].question, rules)  # 8 mm/s for about 20 seconds
    assert finding.code == "E-502" and not finding.conditional
    assert "reaches the critical limit (7.1 mm/s)" in finding.text
    assert "Reported duration 20 s: E-502 applies." in finding.text


def test_without_duration_the_code_is_conditional(rules: Rules) -> None:
    finding = threshold_check("The conveyor motor vibration shows 8 mm/s.", rules)
    assert finding.code == "E-502" and finding.conditional
    assert "E-502 is conditional (raised only if the value lasts more than 10 s)" in finding.text
    assert "as a precaution" in finding.text


def test_too_short_duration_gives_no_code(rules: Rules) -> None:
    finding = threshold_check("Vibration 8 mm/s for 5 s.", rules)
    assert finding.code is None
    assert "E-502 is not raised yet" in finding.text


def test_warning_threshold_gives_the_routine_code(rules: Rules) -> None:
    assert threshold_check("Vibration 5 mm/s for 2 minutes", rules).code == "E-501"
    assert threshold_check("S3 shows 330 °C for 40 s", rules).code == "E-403"


def test_temperature_needs_the_sensor(rules: Rules) -> None:
    # Three sensors use °C: without a sensor ID there is no check.
    assert threshold_check("Temperature 360 °C for 20 s", rules) is None
    assert threshold_check("sensor=3 360 °C for 20 s", rules).code == "E-404"
    # S2 has its own limit (280 °C); E-404 names "critical limit", not the value.
    assert threshold_check("S2 at 290 °C for 15 seconds", rules).code == "E-404"


def test_lower_limit_of_the_airflow(rules: Rules) -> None:
    finding = threshold_check(QUESTIONS["q06"].question, rules)  # below 15 m³/h, no duration
    assert finding.code == "E-301" and finding.conditional
    assert finding.text.startswith("S4 < 15 m³/h reaches the critical limit (minimum 15 m³/h).")
    assert threshold_check("Airflow 20 m³/h", rules) is None
    assert threshold_check("Airflow below 20 m³/h", rules) is None  # may be above 15


def test_values_without_a_sensor_unit_are_ignored(rules: Rules) -> None:
    assert threshold_check("Reduce the power to 30 % within 15 minutes", rules) is None
    assert threshold_check("signal 2.9 mA", rules) is None


# --- value check (code in the message vs. a reported value) --------------------

WRONG_CLAIM = "200 °C is above the critical limit of 350 °C."  # the LLM error seen in Step 7


def test_measurable_codes_come_from_the_documents(rules: Rules) -> None:
    # A code is measurable when its triggering condition names a sensor-table limit.
    # E-405 (signal current, step change), E-101 (voltage, no sensor row), E-102 and
    # E-601 (no measured value) cannot be checked.
    measurable = {code for code, trigger in rules.triggers.items() if trigger_limits(trigger, rules)}
    assert measurable == {"E-301", "E-403", "E-404", "E-501", "E-502"}


@pytest.mark.parametrize(("message", "code", "expected"), [
    ("E-404 at sensor 3, temperature 200 °C", "E-404", "the reported value (200 °C) reaches no documented limit"),
    ("E-404 at sensor 3, 330 °C for 40 s", "E-404", "it meets the condition of E-403 (Routine)"),
    ("E-404 at sensor 3, 330 °C for 20 s", "E-404", "E-403 is not raised yet"),  # duration too short
    ("E-301, cooling airflow 20 m³/h", "E-301", "the reported value (20 m³/h) reaches no documented limit"),
    ("E-502, vibration 5 mm/s for 20 s", "E-502", "E-501 is not raised yet"),
])
def test_critical_code_with_a_contradicting_value(all_chunks, rules, message, code, expected) -> None:
    result = triage(message, FakeRetriever(all_chunks), rules, fake_llm(WRONG_CLAIM))
    assert result.error_codes == [code] and result.routing_priority == "Critical"  # kept
    [check] = result.value_checks
    assert check.startswith(f"the reported value does not meet the documented condition of {code} (")
    assert expected in check
    text = result.answer_text()
    assert f"Value check: {check}" in text and "Routing priority: Critical" in text
    assert result.summary_replaced and result.summary.startswith(template_summary([code], rules))
    assert WRONG_CLAIM not in text


@pytest.mark.parametrize(("message", "reported", "from_value", "conditional"), [
    ("E-403 at S3, 360 °C for 40 s", "E-403", "E-404", False),  # EC 6: E-403 replaced by E-404
    ("E-501, vibration 8 mm/s for 2 minutes", "E-501", "E-502", False),
    ("E-403 at S3, 360 °C", "E-403", "E-404", True),  # no duration: precautionary
])
def test_routine_code_with_a_critical_value_routes_critical(
        all_chunks, rules, message, reported, from_value, conditional) -> None:
    result = triage(message, FakeRetriever(all_chunks), rules, fake_llm(WRONG_CLAIM))
    assert result.error_codes == [reported, from_value]  # both codes are shown
    assert result.code_priorities == {reported: "Routine", from_value: "Critical"}
    assert result.routing_priority == "Critical"
    assert result.routing_reason == f"value meets the condition of {from_value}"
    assert result.required_handling.startswith("Report to the shift supervisor within 15 minutes.")
    assert list(result.procedures) == [reported, from_value]
    [check] = result.value_checks
    assert f"it meets the condition of {from_value} (Critical)" in check
    assert ("as a precaution" in check) is conditional
    text = result.answer_text()
    assert f"Priority per code: {reported} Routine, {from_value} Critical" in text
    assert "Routing priority: Critical" in text and WRONG_CLAIM not in text
    assert result.summary_replaced


@pytest.mark.parametrize(("message", "code", "expected"), [
    ("E-403 at S3, 200 °C for 40 s", "E-403", "reaches no documented limit"),
    ("E-501, vibration 3 mm/s for 2 minutes", "E-501", "reaches no documented limit"),
    ("E-403 at S3, 360 °C for 5 s", "E-403", "E-404 is not raised yet"),  # too short for E-404
])
def test_routine_code_with_another_mismatch_goes_to_manual_review(
        all_chunks, rules, message, code, expected) -> None:
    result = triage(message, FakeRetriever(all_chunks), rules, fake_llm())
    assert result.error_codes == [code] and result.code_priorities == {code: "Routine"}
    assert result.routing_priority == UNKNOWN and result.routing_reason == f"value contradicts {code}"
    assert result.required_handling is None and result.found
    [check] = result.value_checks
    assert expected in check
    text = result.answer_text()
    assert f"Routing priority: unknown – {REASON_VALUE_MISMATCH}" in text
    assert "Required handling (Routine):" in text and result.procedures[code].value in text


@pytest.mark.parametrize("message", [
    "E-404 at sensor 3, 360 °C for 20 s",
    "E-502, vibration 8 mm/s for 20 seconds",
    "E-301, cooling airflow below 15 m³/h",  # a bound that meets the condition
])
def test_value_that_meets_the_code_is_not_flagged(all_chunks, rules, message) -> None:
    llm = fake_llm("Act now.")
    result = triage(message, FakeRetriever(all_chunks), rules, llm)
    assert result.value_checks == [] and result.summary == "Act now."
    assert result.routing_priority == "Critical"


@pytest.mark.parametrize("message", [
    QUESTIONS["q01"].question,  # no value
    "E-404, temperature 200 °C",  # °C without a sensor ID: three sensors (known limitation)
    "E-404 at sensor 3, airflow 20 m³/h",  # not a sensor of E-404
    "E-405 at sensor 3, 200 °C",  # E-405 has no measurable condition
    "E-404 at sensor 3, below 400 °C",  # a bound cannot contradict for sure
])
def test_no_value_check(all_chunks, rules, message) -> None:
    result = triage(message, FakeRetriever(all_chunks), rules, fake_llm())
    assert result.value_checks == [] and "Value check" not in result.answer_text()


def test_threshold_codes_are_not_value_checked(all_chunks, rules) -> None:
    # The code comes from the value itself (q21): nothing to contradict.
    result = triage(QUESTIONS["q21"].question, FakeRetriever(all_chunks), rules, fake_llm())
    assert result.code_source == CODE_FROM_THRESHOLD and result.value_checks == []


@pytest.mark.parametrize(("message", "priority", "reason"), [
    (QUESTIONS["q01"].question, "Critical", "documented priority of E-404"),
    (QUESTIONS["q09"].question, "Critical", "documented priority of E-405"),  # E-403 and E-405
    (QUESTIONS["q22"].question, "Routine", "symptom in the quick reference matches E-601"),
    (QUESTIONS["q21"].question, "Critical", "value meets the condition of E-502"),  # threshold
    ("E-403 at S3, 360 °C for 40 s", "Critical", "value meets the condition of E-404"),
    ("E-403 at S3, 200 °C for 40 s", UNKNOWN, "value contradicts E-403"),
    ("E-404 at sensor 3, temperature 200 °C", "Critical", "documented priority of E-404"),
    (QUESTIONS["q16"].question, UNKNOWN, "code not in the documents"),  # E-999
    (QUESTIONS["q07"].question, UNKNOWN, "no code found"),
    ("Vibration 8 mm/s for 5 s", UNKNOWN, "no code found"),  # too short for a code
])
def test_routing_reason(all_chunks, rules, message: str, priority: str, reason: str) -> None:
    result = triage(message, FakeRetriever(all_chunks), rules, fake_llm())
    assert (result.routing_priority, result.routing_reason) == (priority, reason)


def test_priority_per_code_is_never_changed_by_the_value_check(all_chunks, rules) -> None:
    for message in ("E-403 at S3, 200 °C for 40 s", "E-403 at S3, 360 °C for 40 s",
                    "E-404 at sensor 3, temperature 200 °C"):
        result = triage(message, FakeRetriever(all_chunks), rules, fake_llm())
        assert result.value_checks
        assert result.code_priorities == {c: rules.priorities[c].value for c in result.error_codes}


# --- quick reference -----------------------------------------------------------

@pytest.mark.parametrize(("message", "code"), [
    (QUESTIONS["q22"].question, "E-601"),  # calibration date has expired
    (QUESTIONS["q05"].question, "E-405"),  # "---" (text in parentheses)
    (QUESTIONS["q20"].question, "E-405"),
    ("Sensor 2 not responding since 10:00", "E-102"),  # "respond" - "responding"
])
def test_quick_reference_match(rules: Rules, message: str, code: str) -> None:
    assert quick_reference_code(message, rules).value == code


@pytest.mark.parametrize("message", [
    QUESTIONS["q07"].question,  # "nominal airflow of the cooling fan": not "too low"
    QUESTIONS["q10"].question,
    "Conveyor motor vibration is high",  # warning and critical rows both need more words
    "Calibration date expired and cooling airflow too low",  # two codes: no choice
])
def test_no_quick_reference_match(rules: Rules, message: str) -> None:
    assert quick_reference_code(message, rules) is None


def test_symptom_words() -> None:
    assert symptom_matches("Sensor does not respond", "sensor not responding")  # stopword "does"
    assert not symptom_matches("Sensor does not respond", "sensor responds")
    assert symptom_matches("Invalid temperature reading (---)", "invalid temperature reading on S2")


@pytest.mark.parametrize(("symptom", "message", "expected"), [
    ("Invalid temperature reading (---)", "The display of S2 shows ---", True),
    ("Invalid temperature reading (---)", "S2 shows ------ on the panel", True),  # longer dashes
    ("Display error (###)", "the panel shows ### at S1", True),  # any punctuation run, not only dashes
    ("Invalid temperature reading (---)", "S2 shows ... on the panel", False),
    ("Invalid temperature reading (---)", "S2 shows -- on the panel", False),
    ("Invalid temperature reading (---)", "Reading: S2 - 25 °C, ok!", False),
    ("Display error (###)", "the panel shows *** at S1", False),
    ("Temperature warning", "Temperature: warning!", True),  # sentence punctuation is ignored
    ("Temperature warning.", "temperature warning", True),
])
def test_symptom_punctuation(symptom: str, message: str, expected: bool) -> None:
    assert symptom_matches(symptom, message) is expected


def test_dashes_symptom_still_gives_its_code(rules: Rules) -> None:
    fact = quick_reference_code("The display of S2 shows ---", rules)
    assert fact is not None and fact.value == "E-405"


# --- triage with a fake LLM ------------------------------------------------------

class FakeRetriever:
    def __init__(self, chunks: list[RetrievedChunk]):
        self.chunks = chunks
        self.known_codes = {c for ch in chunks for c in ch.metadata["error_codes"].split(",") if c}
        self.queries: list[str] = []

    def retrieve(self, query, top_k=5, exclude_types=()):
        self.queries.append(query)
        return [c for c in self.chunks if c.metadata["chunk_type"] not in exclude_types][:top_k]


def fake_llm(answer: str = "Stop the conveyor.", found: bool = True):
    calls = []

    def llm(system: str, user: str) -> str:
        calls.append((system, user))
        return json.dumps({"found": found, "answer": answer if found else "", "sources": [1]})

    llm.calls = calls  # type: ignore[attr-defined]
    return llm


def test_triage_code_from_message(all_chunks, rules) -> None:
    llm = fake_llm("Reduce power and report.")
    result = triage("Error E-404 at sensor 3: temperature exceeded", FakeRetriever(all_chunks), rules, llm)
    assert result.error_codes == ["E-404"] and result.code_source == CODE_FROM_MESSAGE
    assert result.routing_priority == "Critical"
    assert result.required_handling.startswith("Report to the shift supervisor within 15 minutes.")
    assert "lockout/tagout" in result.procedures["E-404"].value
    assert result.summary == "Reduce power and report."
    system, user = llm.calls[0]
    assert system == SUMMARY_PROMPT
    assert "Priority: Critical" in user and "FACTS" in user
    sections = [s.section.split()[0] for s in result.sources]
    assert sections[:3] == ["3", "2.1", "4.2"]  # priority, handling, procedure


def test_triage_text_order(all_chunks, rules) -> None:
    text = triage(QUESTIONS["q21"].question, FakeRetriever(all_chunks), rules, fake_llm()).text()
    order = [text.index(part) for part in
             ("Error code: E-502 (from threshold)", "Priority: Critical", "Required handling:",
              "Threshold check:", "Summary: Stop the conveyor.", "Procedure (Troubleshooting Guide")]
    assert order == sorted(order)
    assert "1. Stop the conveyor with a controlled stop." in text


def test_triage_conditional_threshold_code(all_chunks, rules) -> None:
    llm = fake_llm()
    result = triage(QUESTIONS["q06"].question, FakeRetriever(all_chunks), rules, llm)
    assert result.error_codes == ["E-301"] and result.code_conditional
    assert result.routing_priority == "Critical"
    text = result.text()
    assert "Error code: E-301 (from threshold, conditional – not confirmed, handled as a precaution)" in text
    assert "Priority: Critical (precautionary)" in text
    assert "conditional" in llm.calls[0][1]  # the LLM gets the same facts


def test_triage_confirmed_codes_are_not_conditional(all_chunks, rules) -> None:
    for question_id in ("q01", "q21", "q22"):  # message, threshold with duration, quick reference
        result = triage(QUESTIONS[question_id].question, FakeRetriever(all_chunks), rules, fake_llm())
        key_facts = result.text().split("\nSummary:")[0]  # procedures may say "precautions"
        assert not result.code_conditional and "precaution" not in key_facts


def test_triage_threshold_code_is_added_to_the_query(all_chunks, rules) -> None:
    retriever = FakeRetriever(all_chunks)
    result = triage(QUESTIONS["q21"].question, retriever, rules, fake_llm())
    assert result.code_source == CODE_FROM_THRESHOLD
    assert retriever.queries[0].endswith(" E-502")  # so the code-named sections rank first


def test_triage_quick_reference(all_chunks, rules) -> None:
    result = triage(QUESTIONS["q22"].question, FakeRetriever(all_chunks), rules, fake_llm())
    assert (result.error_codes, result.code_source) == (["E-601"], CODE_FROM_QUICK_REFERENCE)
    assert result.routing_priority == "Routine"
    assert "within 24 hours" in result.required_handling


def test_triage_unknown_without_code(all_chunks, rules) -> None:
    result = triage("The furnace makes a strange smell.", FakeRetriever(all_chunks), rules,
                    fake_llm(found=False))
    assert result.routing_priority == UNKNOWN and result.routing_reason == "no code found"
    assert result.code_source == CODE_NONE and result.error_codes == []
    assert result.required_handling is None and result.procedures == {}
    assert result.summary == NOT_FOUND_TEXT
    assert "Priority: unknown – not documented – manual review required" in result.text()
    assert not result.found and result.answer_text() == NOT_FOUND_TEXT


def test_documentation_question_uses_the_query_prompt(all_chunks, rules) -> None:
    llm = fake_llm("The nominal airflow is 35 to 45 m³/h.")
    result = triage(QUESTIONS["q07"].question, FakeRetriever(all_chunks), rules, llm)
    system, user = llm.calls[0]
    assert system == SYSTEM_PROMPT and "FACTS" not in user  # no triage facts for a question
    assert (result.routing_priority, result.code_source, result.error_codes) == (UNKNOWN, CODE_NONE, [])
    assert result.found and result.answer_text() == "The nominal airflow is 35 to 45 m³/h."


def test_incident_texts_keep_the_key_facts(all_chunks, rules) -> None:
    # A code, or a threshold result without a code, gives the full triage text.
    coded = triage(QUESTIONS["q01"].question, FakeRetriever(all_chunks), rules, fake_llm())
    assert coded.answer_text() == coded.text()
    short = triage("Vibration 8 mm/s for 5 s", FakeRetriever(all_chunks), rules, fake_llm())
    assert short.routing_priority == UNKNOWN and short.answer_text() == short.text()
    assert "not raised yet" in short.answer_text()


def test_unknown_code_is_not_found(all_chunks, rules) -> None:
    result = triage("Error E-999 at sensor 3", FakeRetriever(all_chunks), rules, fake_llm())
    assert not result.found and result.answer_text() == NOT_FOUND_TEXT


def test_triage_unknown_code(all_chunks, rules) -> None:
    llm = fake_llm()
    result = triage("Error E-999 at sensor 3", FakeRetriever(all_chunks), rules, llm)
    assert result.routing_priority == UNKNOWN and result.error_codes == ["E-999"]
    assert llm.calls == []  # unknown code: "not found" without the LLM


def test_triage_too_short_duration_is_unknown(all_chunks, rules) -> None:
    result = triage("Vibration 8 mm/s for 5 s", FakeRetriever(all_chunks), rules, fake_llm())
    assert result.routing_priority == UNKNOWN
    assert "not raised yet" in result.condition


def test_triage_several_codes_highest_priority(all_chunks, rules) -> None:
    result = triage("E-403 and E-405 on S3", FakeRetriever(all_chunks), rules, fake_llm())
    assert result.error_codes == ["E-403", "E-405"]
    assert result.routing_priority == "Critical"  # routing priority
    assert {c: p.source.section.split()[0] for c, p in result.procedures.items()} == {"E-403": "4.1", "E-405": "4.3"}


def test_triage_several_codes_priority_per_code(all_chunks, rules) -> None:
    llm = fake_llm()
    result = triage(QUESTIONS["q09"].question, FakeRetriever(all_chunks), rules, llm)  # E-403, E-405
    assert result.code_priorities == {"E-403": "Routine", "E-405": "Critical"}
    assert list(result.handling_per_priority) == ["Critical", "Routine"]
    assert result.required_handling == result.handling_per_priority["Critical"]
    text = result.text()
    assert "Priority per code: E-403 Routine, E-405 Critical" in text
    assert "Routing priority: Critical (highest of the codes)" in text
    assert "Required handling (Routine): Record the error in the maintenance log" in text
    assert "\nPriority: Critical" not in text  # not presented as the priority of both codes
    assert "E-403 Routine" in llm.calls[0][1]
    assert {s.section.split()[0] for s in result.sources} >= {"3", "2.1", "4.1", "4.3"}


def test_triage_same_priority_codes_show_one_priority(all_chunks, rules) -> None:
    result = triage("E-404 and E-405 on S3", FakeRetriever(all_chunks), rules, fake_llm())
    text = result.text()
    assert "Priority per code: E-404 Critical, E-405 Critical" in text
    assert text.count("Required handling") == 1


def test_triage_as_review_answer(all_chunks, rules) -> None:
    from app.rag.evaluate import triage_answer
    result = triage(QUESTIONS["q22"].question, FakeRetriever(all_chunks), rules, fake_llm())
    answer = triage_answer(result)
    assert answer.found and answer.text == result.text()
    ids = [c.id for c in answer.cited]
    assert len(ids) == len(set(ids)) and "error_codes.pdf:2.1:section:1" in ids
    unknown = triage("A strange smell.", FakeRetriever(all_chunks), rules, fake_llm(found=False))
    assert not triage_answer(unknown).found and triage_answer(unknown).text == NOT_FOUND_TEXT


def test_triage_metrics_whole_output_and_summary(all_chunks, rules) -> None:
    from app.rag.evaluate import triage_metrics
    question = QUESTIONS["q21"]  # key facts: "controlled stop", "7.1 mm/s"
    result = triage(question.question, FakeRetriever(all_chunks), rules,
                    fake_llm("No, stop the belt; vibration above 7.1 mm/s, wait 99 s."))
    m = triage_metrics(question, result)
    assert m.output_missing == []  # the verbatim procedure has "controlled stop"
    assert m.summary_missing == ["controlled stop"]  # the summary alone does not
    assert m.summary_unsupported == ["99 s"] and "99 s" in m.output_unsupported
    assert m.summary_found and not m.summary_replaced


def test_triage_metrics_use_the_summary_before_the_guard(all_chunks, rules) -> None:
    from app.rag.evaluate import triage_metrics
    question = QUESTIONS["q22"]  # key facts: "Routine", "24 hours"
    result = triage(question.question, FakeRetriever(all_chunks), rules,
                    fake_llm("Yes, this is urgent."))
    m = triage_metrics(question, result)
    assert m.summary_replaced and m.summary_missing == ["Routine", "24 hours"]
    assert m.output_missing == []  # key facts and template are in the output


def test_triage_metrics_without_summary(all_chunks, rules) -> None:
    from app.rag.evaluate import triage_metrics
    result = triage(QUESTIONS["q07"].question, FakeRetriever(all_chunks), rules, fake_llm(found=False))
    m = triage_metrics(QUESTIONS["q07"], result)
    assert not m.summary_found and m.summary_missing == list(QUESTIONS["q07"].key_facts)
    assert m.output_missing == list(QUESTIONS["q07"].key_facts) and m.summary_unsupported == []


def test_format_triage_metrics() -> None:
    from app.rag.evaluate import TriageMetrics, format_triage_metrics
    metrics = [
        TriageMetrics("q01", "answer", 3, True, False, [], ["30 %", "zone B"], [], []),
        TriageMetrics("q02", "answer", 2, True, True, ["safe state"], ["safe state", "21.0 mA"], [], ["9 V"]),
        TriageMetrics("q16", "not_found", 0, False, False, [], [], [], []),
    ]
    report = format_triage_metrics(metrics, "LLM=m, embedding=e, top_k=9, num_ctx=8192, seed=42")
    assert report.index("Run configuration: LLM=m, embedding=e, top_k=9, num_ctx=8192, seed=42") \
        < report.index("| metric |")
    assert "Summaries replaced by the template (guard failed): 1/2 (q02)" in report
    assert "| key facts present (answerable) | 4/5 | 1/5 |" in report
    assert "| answers with all key facts | 1/2 | 0/2 |" in report
    assert "| unsupported numbers (all questions) | 0 | 1 |" in report


def test_run_config_names_every_setting() -> None:
    from app.rag.config import Settings
    from app.rag.evaluate import run_config
    settings = Settings("emb", "http://x", Path("d"), Path("c"), "", "llm", 4096)
    assert run_config(settings, 9) == "LLM=llm, embedding=emb, top_k=9, num_ctx=4096, seed=42"


def test_procedure_title_appears_once(all_chunks, rules) -> None:
    result = triage(QUESTIONS["q01"].question, FakeRetriever(all_chunks), rules, fake_llm())
    text = result.answer_text()
    title = result.procedures["E-404"].source.section  # "4.2 E-404 (critical temperature ...)"
    assert text.count(title) == 1
    assert "Procedure (Troubleshooting Guide, troubleshooting.pdf, page 2):\n" + title in text


# --- summary guard -------------------------------------------------------------

@pytest.mark.parametrize(("text", "kinds"), [
    ("Yes, this is urgent.", {"escalating"}),
    ("Report immediately.", {"escalating"}),
    ("This is an emergency.", {"escalating"}),
    ("This is not urgent.", {"downplaying"}),
    ("There is no immediate danger.", {"downplaying"}),
    ("It isn't urgent.", {"downplaying"}),
    ("You can continue operating the belt.", {"downplaying"}),
    ("No action is needed.", {"downplaying"}),
    ("No, you cannot keep running the belt.", set()),
    ("You should not continue running.", set()),
    ("No, you can not continue.", set()),
    ("Do not wait; act immediately.", {"escalating"}),
    ("Record the error and handle it within 24 hours.", set()),
])
def test_phrase_kinds(text: str, kinds: set[str]) -> None:
    assert phrase_kinds(text) == kinds


@pytest.mark.parametrize(("text", "priority", "contradicts"), [
    ("Yes, this is urgent.", "Routine", True),
    ("This is not urgent.", "Routine", False),
    ("This is not urgent.", "Critical", True),
    ("Report immediately.", "Critical", False),
    ("You can keep running the belt.", "Critical", True),
    ("No, you cannot keep running the belt.", "Critical", False),
    ("Handle it within 24 hours.", "Routine", False),
])
def test_summary_contradicts(text: str, priority: str, contradicts: bool) -> None:
    assert summary_contradicts(text, priority) is contradicts


def test_template_summary(rules) -> None:
    assert template_summary(["E-601"], rules) == (
        "E-601 (Sensor calibration overdue) is a Routine error. Required handling: Record the "
        "error in the maintenance log and handle it within 24 hours. Follow the procedure below.")


def test_contradicting_summary_is_replaced(all_chunks, rules, caplog) -> None:
    result = triage(QUESTIONS["q22"].question, FakeRetriever(all_chunks), rules,
                    fake_llm("Yes, this is urgent. Calibrate now."))
    assert result.summary_replaced
    assert result.summary == template_summary(["E-601"], rules)
    assert "replaced by the template" in caplog.text


def test_consistent_summary_is_kept(all_chunks, rules) -> None:
    result = triage(QUESTIONS["q22"].question, FakeRetriever(all_chunks), rules,
                    fake_llm("Not urgent: calibrate within 24 hours."))
    assert not result.summary_replaced and result.summary == "Not urgent: calibrate within 24 hours."


def test_safety_instruction_in_the_answer_prompt() -> None:
    assert 'every "do not" step' in SYSTEM_PROMPT


def test_summary_prompt_is_narrow() -> None:
    assert "one or two sentences" in SUMMARY_PROMPT
    assert "answer only that question" in SUMMARY_PROMPT
    assert "Do not repeat or paraphrase the procedure steps" in SUMMARY_PROMPT


# --- integration with a running Ollama (skipped when unreachable) -----------

@pytest.fixture(scope="module")
def real_retriever(real_collection) -> Retriever:
    settings = load_settings()
    return Retriever(real_collection, ollama_embedder(settings), settings.query_instruction)


@pytest.mark.integration
@needs_ollama
def test_rules_from_the_index_match_the_chunks(real_retriever, rules) -> None:
    from_index = rules_from_retriever(real_retriever)
    assert {c: f.value for c, f in from_index.priorities.items()} == {c: f.value for c, f in rules.priorities.items()}
    assert from_index.procedures["E-404"].value == rules.procedures["E-404"].value


@pytest.mark.integration
@needs_ollama
@pytest.mark.parametrize(("question_id", "code", "priority", "in_text"), [
    ("q01", "E-404", "Critical", "lockout/tagout"),
    ("q21", "E-502", "Critical", "controlled stop"),
    ("q22", "E-601", "Routine", "within 24 hours"),
    ("q05", "E-405", "Critical", "Do not override the safe state"),
])
def test_triage_real(real_retriever, question_id, code, priority, in_text) -> None:
    result = triage(QUESTIONS[question_id].question, real_retriever,
                    rules_from_retriever(real_retriever), ollama_llm(load_settings()))
    assert result.error_codes == [code] and result.routing_priority == priority
    assert in_text in result.text()
