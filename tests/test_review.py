"""Tests for the answer review (app/rag/review.py)."""

from dataclasses import replace
from pathlib import Path

import pytest

from app.rag.answer import NOT_FOUND_TEXT, Answer, Source
from app.rag.retrieve import RetrievedChunk
from app.rag.review import (
    STATUS_CHANGED,
    STATUS_REMOVED,
    ReviewRow,
    answer_hash,
    merge_rows,
    missing_key_facts,
    needs_direction_check,
    numbers_with_units,
    check_numbers,
    read_review,
    summarize,
    write_review,
)

# --- number check --------------------------------------------------------------

@pytest.mark.parametrize(("text", "expected"), [
    ("Reduce power to 30%.", ["30 %"]),
    ("Reduce power to 30 %.", ["30 %"]),
    ("below 22.0 V DC", ["22 V"]),
    ("within 15 minutes", ["15 min"]),
    ("for more than 10 s", ["10 s"]),
    ("for 5 seconds", ["5 s"]),
    ("airflow 11.2m3/h", ["11.2 m³/h"]),
    ("at least 15 m³/h", ["15 m³/h"]),
    ("7.1 mm/s or more", ["7.1 mm/s"]),  # not "7.1 mm"
    ("signal 2.9mA", ["2.9 mA"]),
    ("above 350 °C", ["350 °C"]),
    ("within 24 hours", ["24 h"]),
    ("every 6 months, kept for 3 years", ["6 month", "3 year"]),
    ("cable length 30 m", ["30 m"]),
])
def test_numbers_with_units(text: str, expected: list[str]) -> None:
    assert numbers_with_units(text) == expected


@pytest.mark.parametrize("text", [
    "E-404 at S3", "2026-11-18 14:32:07", "192.168.10.20 port 502", "TL-PS-24", "section 4.2",
])
def test_numbers_without_unit_are_ignored(text: str) -> None:
    assert numbers_with_units(text) == []


def test_check_numbers_three_classes() -> None:
    excerpts = ["Reduce the furnace power to 30 %.", "Report within 15 minutes."]
    question = "ERROR sensor=3 signal=2.9mA duration=3s code=E-405"
    result = check_numbers("Signal 2.9 mA: reduce to 30% within 15 min, wait 2 hours. Again 30 %.",
                           excerpts, question)
    assert result.supported == ["30 %", "15 min"]  # each number listed once
    assert result.from_question == ["2.9 mA"]
    assert result.unsupported == ["2 h"]


def test_excerpt_takes_precedence_over_question() -> None:
    result = check_numbers("at least 15 m³/h", ["at least 15 m³/h"], "airflow below 15 m³/h")
    assert (result.supported, result.from_question, result.unsupported) == (["15 m³/h"], [], [])


def test_comparison_direction_is_ignored_by_the_number_check() -> None:
    # "at least" vs "below": same number, so the check passes; the direction flag catches it.
    assert check_numbers("below 15 m³/h", ["at least 15 m³/h"]).unsupported == []
    assert needs_direction_check("below 15 m³/h")


@pytest.mark.parametrize("text", [
    "≥ 15 m³/h", "≤ 60 °C", "< 60 °C", "> 350 °C", "at least 25 m³/h", "At most 30 m",
    "below 150 °C", "above the limit", "minimum airflow", "maximum setpoint",
])
def test_direction_check(text: str) -> None:
    assert needs_direction_check(text)


def test_no_direction_check() -> None:
    assert not needs_direction_check("Reduce the furnace power to 30 % and check the fan.")


# --- key facts -----------------------------------------------------------------

def test_missing_key_facts() -> None:
    answer = "Routine error: handle it within 24 hours. Reduce power to 30%. Range 35 to 45 m³/h."
    assert missing_key_facts(answer, ["30 %", "24 hours", "routine", "35", "45 m³/h"]) == []
    assert missing_key_facts("Range 350 to 450 °C", ["35"]) == ["35"]  # whole numbers only
    assert missing_key_facts("signal between 3.6 and 21 mA", ["21.0 mA"]) == []
    assert missing_key_facts("Check the cable.", ["Modbus", "connector"]) == ["Modbus", "connector"]


# --- review rows ---------------------------------------------------------------

def excerpt(text: str) -> RetrievedChunk:
    return RetrievedChunk("tg:4.2:section:1", text, {}, 0.03, 1, 1)


def make_answer(text: str, found: bool = True) -> Answer:
    cited = [excerpt("Troubleshooting Guide > 4.2\n\nReduce the power to 30 %. Report | log.")]
    return Answer(found=found, text=text if found else NOT_FOUND_TEXT,
                  sources=[Source("troubleshooting.pdf", "Troubleshooting Guide", 2, "4.2 E-404")]
                  if found else [],
                  reason="answered" if found else "LLM: not in the excerpts",
                  excerpts=cited, cited=cited if found else [])


def test_row_from_answer() -> None:
    row = ReviewRow.from_answer("q01", "E-404 for 12s?", "answer", ["30 %", "15 minutes"],
                                make_answer("Reduce power to at least 30% for 2 hours after 12 s."))
    assert row.found == "yes"
    assert row.sources == "troubleshooting.pdf p.2 4.2"
    assert (row.supported_numbers, row.question_numbers, row.unsupported_numbers) == ("30 %", "12 s", "2 h")
    assert row.missing_key_facts == "15 minutes"
    assert row.check_direction == "x"
    assert row.answer_hash == answer_hash("Reduce power to at least 30% for 2 hours after 12 s.")
    assert (row.correct, row.complete, row.faithful, row.status) == ("", "", "", "")


def test_row_for_not_found_answer() -> None:
    row = ReviewRow.from_answer("q19", "Zone C?", "not_found", [], make_answer("", found=False))
    assert (row.expected, row.found, row.sources) == ("not found", "no", "")
    assert row.check_direction == "" and row.unsupported_numbers == ""


def row(row_id: str, text: str = "Answer", **manual: str) -> ReviewRow:
    return replace(ReviewRow(id=row_id, question="Question?", expected="answer", found="yes",
                             answer=text, sources="", supported_numbers="", question_numbers="",
                             unsupported_numbers="", missing_key_facts="", check_direction="",
                             answer_hash=answer_hash(text)), **manual)


def test_merge_keeps_entries_when_the_answer_is_unchanged() -> None:
    old = [row("q01", correct="yes", complete="partial", faithful="yes", status="note")]
    merged = merge_rows(old, [row("q01")])
    assert (merged[0].correct, merged[0].complete, merged[0].faithful) == ("yes", "partial", "yes")
    assert merged[0].status == "note"


def test_merge_marks_changed_answers_and_keeps_entries() -> None:
    old = [row("q01", "Old answer", correct="yes", complete="yes", faithful="no")]
    merged = merge_rows(old, [row("q01", "New answer")])
    assert merged[0].answer == "New answer"
    assert (merged[0].correct, merged[0].complete, merged[0].faithful) == ("yes", "yes", "no")
    assert merged[0].status == STATUS_CHANGED


def test_merge_does_not_mark_unreviewed_changed_answers() -> None:
    merged = merge_rows([row("q01", "Old answer")], [row("q01", "New answer")])
    assert merged[0].status == ""


def test_merge_keeps_reviewed_rows_that_are_no_longer_generated() -> None:
    merged = merge_rows([row("q01"), row("q98-k9"), row("q99", correct="yes")], [row("q01")])
    assert [r.id for r in merged] == ["q01", "q99"]  # q98-k9 had no entries
    assert merged[1].status == STATUS_REMOVED and merged[1].correct == "yes"


def test_read_review_by_column_name(tmp_path: Path) -> None:
    # A file from before the number columns existed keeps its manual entries.
    path = tmp_path / "review.md"
    path.write_text("| id | question | answer | answer hash | correct | complete | faithful | status |\n"
                    "|---|---|---|---|---|---|---|---|\n"
                    "| q01 | Q? | A | abc | yes | partial | no |  |\n")
    [old] = read_review(path)
    assert (old.id, old.answer, old.answer_hash) == ("q01", "A", "abc")
    assert (old.correct, old.complete, old.faithful) == ("yes", "partial", "no")
    assert old.supported_numbers == "" and old.unsupported_numbers == ""


def test_write_and_read_round_trip(tmp_path: Path) -> None:
    rows = [
        row("q01", "Line one\nline two | with pipe", correct="yes"),
        ReviewRow.from_answer("q02", "E-404?", "answer", ["30 %"], make_answer("Reduce to 30 %.")),
    ]
    path = tmp_path / "review.md"
    write_review(path, rows, {"q02": make_answer("Reduce to 30 %.")}, "test run")
    assert read_review(path) == rows
    text = path.read_text()
    assert "line two \\| with pipe" in text and "<br>" in text
    assert "## Cited excerpts" in text and "`tg:4.2:section:1`" in text


def fill_in(text: str, row_id: str, correct: str, complete: str, faithful: str) -> str:
    """Edit the review columns of one row, as a user would in an editor."""
    lines = []
    for line in text.splitlines():
        if line.startswith(f"| {row_id} |"):
            cells = line.split(" | ")
            # ... | answer hash | correct | complete | faithful | status |
            cells[-4:-1] = [correct, complete, faithful]
            line = " | ".join(cells)
        lines.append(line)
    return "\n".join(lines) + "\n"


def test_manual_entries_survive_a_rerun(tmp_path: Path) -> None:
    path = tmp_path / "review.md"
    write_review(path, [row("q01", "Same"), row("q02", "Before")], {}, "run 1")
    text = fill_in(path.read_text(), "q01", "yes", "no", "partial")
    path.write_text(fill_in(text, "q02", "yes", "yes", "yes"))

    merged = merge_rows(read_review(path), [row("q01", "Same"), row("q02", "After")])
    write_review(path, merged, {}, "run 2")
    rows = {r.id: r for r in read_review(path)}
    assert (rows["q01"].correct, rows["q01"].complete, rows["q01"].faithful) == ("yes", "no", "partial")
    assert rows["q01"].status == ""
    assert rows["q02"].correct == "yes" and rows["q02"].status == STATUS_CHANGED
    assert rows["q02"].answer == "After"


# --- summary -------------------------------------------------------------------

def test_summarize_counts_and_lists() -> None:
    rows = [
        row("q01", correct="yes", complete="yes", faithful="yes"),
        row("q02", correct="Yes ", complete="partial", faithful="no"),
        row("q03", correct="no", complete="", faithful="maybe"),
        row("q04", correct="yes", complete="yes", faithful="yes", status=STATUS_CHANGED),
        row("q04-k9", correct="no", complete="no", faithful="no"),  # comparison row
        row("q05", status=STATUS_REMOVED),
    ]
    text = summarize(rows)
    assert "4 questions, 1 comparison rows." in text
    assert "| correct | 3 (75%) | 1 (25%) | 0 (0%) | 4/4 |" in text
    assert "| complete | 2 (67%) | 0 (0%) | 1 (33%) | 3/4 |" in text
    assert "| faithful | 2 (67%) | 1 (33%) | 0 (0%) | 3/4 |" in text
    assert "Not reviewed yet: q03" in text
    assert "Answer changed, review again: q04" in text
    assert "Invalid entries: q03 faithful: 'maybe'" in text
    assert "| q04 | yes | yes | yes |" in text and "| q04-k9 | no | no | no |" in text


def test_summarize_automated_checks() -> None:
    rows = [
        replace(row("q01"), supported_numbers="30 %, 15 min, 9 s", question_numbers="2.9 mA",
                unsupported_numbers="40 %, 2 h", missing_key_facts="30 %", check_direction="x"),
        replace(row("q02"), found="no"),
        replace(row("q16"), expected="not found", found="no"),
        replace(row("q17"), expected="not found", found="yes"),
    ]
    text = summarize(rows)
    assert 'Unanswerable questions answered "not found": 1/2 (answered anyway: q17)' in text
    assert 'Answerable questions answered: 1/2 ("not found": q02)' in text
    assert "Answers with missing key facts: 1/2" in text and "q01: 30 %" in text
    assert ("Numbers with units in answers: 3 supported by the cited excerpts, "
            "1 taken from the question, 2 unsupported") in text
    assert "from the question: q01: 2.9 mA" in text and "unsupported: q01: 40 %, 2 h" in text
    assert "Check direction: q01" in text
