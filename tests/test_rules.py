"""Tests for Step 6 – documented rules read from the chunks (app/rag/rules.py)."""

from pathlib import Path

import pytest

from app.rag.chunking import chunk_documents
from app.rag.extract import extract_documents
from app.rag.index import chunk_metadata
from app.rag.rules import Limit, Rules, chunks_of, load_rules, markdown_tables, parse_limit, row_fields

DOCUMENTS_DIR = Path(__file__).resolve().parent.parent / "documents"
CODES = ["E-101", "E-102", "E-301", "E-403", "E-404", "E-405", "E-501", "E-502", "E-601"]


@pytest.fixture(scope="module")
def rules() -> Rules:
    chunks = chunk_documents(extract_documents(DOCUMENTS_DIR))
    return load_rules(chunks_of([c.id for c in chunks], [c.text for c in chunks],
                                [chunk_metadata(c) for c in chunks]))


# --- helpers -------------------------------------------------------------------

def test_row_fields() -> None:
    text = "Header > 3\n\nCode: E-404 | Name: Critical temperature exceeded | Priority: Critical"
    assert row_fields(text) == {"Code": "E-404", "Name": "Critical temperature exceeded",
                                "Priority": "Critical"}


def test_markdown_tables() -> None:
    text = "Intro.\n\n| Priority | Required handling |\n|---|---|\n| Routine | Within 24 hours. |\n\nEnd."
    assert markdown_tables(text) == [[{"Priority": "Routine", "Required handling": "Within 24 hours."}]]


@pytest.mark.parametrize(("text", "expected"), [
    ("150 °C", Limit(150, "°C", False)),
    ("7.1 mm/s", Limit(7.1, "mm/s", False)),
    ("minimum 15 m³/h", Limit(15, "m³/h", True)),  # S4: a lower limit
    ("none", None),
])
def test_parse_limit(text: str, expected: Limit | None) -> None:
    assert parse_limit(text) == expected


# --- rules from the real documents ----------------------------------------------

def test_priority_per_code_from_the_overview_row(rules: Rules) -> None:
    assert sorted(rules.priorities) == CODES
    assert rules.priorities["E-404"].value == "Critical"
    assert rules.priorities["E-601"].value == "Routine"
    assert rules.priorities["E-404"].source.section.startswith("3 ")
    assert rules.priorities["E-404"].source.file == "error_codes.pdf"


def test_all_priority_statements_agree(rules: Rules) -> None:
    # Rows in sections 3 and 5.x, the quick reference and the procedure titles.
    assert len({s.chunk.id for s in rules.symptoms}) == 1
    quick_priorities = {row["Code"]: row["Priority"]
                        for table in markdown_tables(rules.symptoms[0].chunk.text) for row in table}
    for code in CODES:
        statements = {f.value for f in rules.all_priorities[code]} | {quick_priorities[code]}
        title = rules.procedures[code].source.section
        statements |= {p for p in ("Critical", "Routine") if p in title}
        assert statements == {rules.priorities[code].value}, code


def test_code_names(rules: Rules) -> None:
    assert rules.names["E-404"].value == "Critical temperature exceeded"
    assert sorted(rules.names) == CODES


def test_required_handling_from_the_priority_table(rules: Rules) -> None:
    assert rules.handling["Routine"].value == (
        "Record the error in the maintenance log and handle it within 24 hours.")
    assert rules.handling["Critical"].value.startswith("Report to the shift supervisor within 15 minutes.")
    assert rules.handling["Critical"].source.section == "2.1 Priorities"


def test_procedure_is_the_code_named_section(rules: Rules) -> None:
    assert sorted(rules.procedures) == CODES
    e404 = rules.procedures["E-404"]
    assert e404.source.section.startswith("4.2 E-404")
    assert "Apply lockout/tagout before checking relays." in e404.value
    assert "| S3 | Heating zone B | below 300 °C" in e404.value  # restart-limit table included
    assert not e404.value.startswith("Troubleshooting Guide >")  # no context header


def test_procedure_by_title_not_by_error_codes_metadata(rules: Rules) -> None:
    # 4.1 (E-403) also mentions E-404; E-404 must still map to 4.2.
    assert rules.procedures["E-403"].source.section.startswith("4.1")
    assert rules.procedures["E-404"].source.section.startswith("4.2")


def test_symptom_table(rules: Rules) -> None:
    symptoms = {s.text: s.code for s in rules.symptoms}
    assert len(symptoms) == 9
    assert symptoms["Invalid temperature reading (---)"] == "E-405"
    assert symptoms["Calibration date expired"] == "E-601"


def test_sensor_limits(rules: Rules) -> None:
    assert rules.sensors["S3"].critical == Limit(350, "°C", False)
    assert rules.sensors["S4"].warning is None
    assert rules.sensors["S4"].critical == Limit(15, "m³/h", True)
    assert rules.sensors["S5"].warning == Limit(4.5, "mm/s", False)


def test_triggering_conditions(rules: Rules) -> None:
    assert rules.triggers["E-502"].duration_seconds == 10
    assert rules.triggers["E-501"].duration_seconds == 60
    assert rules.triggers["E-502"].sensors == ("S5",)
    assert rules.triggers["E-601"].duration_seconds is None  # "older than 6 months"
    # The E-404 row also mentions E-403 ("replaces an active E-403"); the Code field decides.
    assert rules.triggers["E-404"].priority == "Critical"
    assert rules.triggers["E-403"].priority == "Routine"
