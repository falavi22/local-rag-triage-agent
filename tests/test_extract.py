"""Tests for Step 1 – extraction (app/rag/extract.py)."""

from pathlib import Path

import pytest

from app.rag.extract import (
    Document,
    clean_cell,
    extract_document,
    extract_documents,
    inside_any,
    is_footer,
)

DOCUMENTS_DIR = Path(__file__).resolve().parent.parent / "documents"

# Counted by hand from the rendered pages (and confirmed by the user).
EXPECTED_TABLES_PER_PAGE = {
    "sensor_manual.pdf": [1, 2, 4],
    "error_codes.pdf": [3, 3, 3],
    "troubleshooting.pdf": [1, 1, 1],
}


@pytest.fixture(scope="module")
def documents() -> dict[str, Document]:
    return {doc.source: doc for doc in extract_documents(DOCUMENTS_DIR)}


# --- helpers --------------------------------------------------------------

@pytest.mark.parametrize(
    "text", ["Page 1 of 3", "Page 3 of 3", "Page 1 of 1", "Page 12 of 40", " page 2 of 3 "]
)
def test_is_footer_matches_any_page_numbers(text: str) -> None:
    assert is_footer(text)


@pytest.mark.parametrize(
    "text", ["See page 2 of the manual", "Page 2", "Page two of three", "1 Introduction"]
)
def test_is_footer_rejects_other_text(text: str) -> None:
    assert not is_footer(text)


def test_clean_cell_joins_lines_and_handles_none() -> None:
    assert clean_cell("above 320 °C for more than 30\ns, not above 350 °C") == (
        "above 320 °C for more than 30 s, not above 350 °C"
    )
    assert clean_cell(None) == ""


def test_inside_any_uses_the_centre() -> None:
    area = (0.0, 0.0, 100.0, 100.0)
    assert inside_any((10.0, 10.0, 20.0, 20.0), [area])
    assert not inside_any((90.0, 90.0, 130.0, 130.0), [area])
    assert not inside_any((10.0, 10.0, 20.0, 20.0), [])


# --- acceptance (PLAN.md, Step 1) -----------------------------------------

def test_all_documents_are_extracted(documents: dict[str, Document]) -> None:
    assert set(documents) == set(EXPECTED_TABLES_PER_PAGE)


def test_every_document_has_pages_1_to_3(documents: dict[str, Document]) -> None:
    for doc in documents.values():
        assert [page.number for page in doc.pages] == [1, 2, 3], doc.source


def test_no_footer_lines(documents: dict[str, Document]) -> None:
    for doc in documents.values():
        for page in doc.pages:
            for line in page.lines:
                assert not is_footer(line.text), (doc.source, page.number, line.text)
                assert "Page 1 of 3" not in line.text


def test_introduction_heading_is_size_12_and_bold(documents: dict[str, Document]) -> None:
    lines = documents["sensor_manual.pdf"].pages[0].lines
    heading = next(line for line in lines if line.text == "1 Introduction")
    assert heading.size == 12.0
    assert heading.bold


def test_table_counts_per_page(documents: dict[str, Document]) -> None:
    for source, expected in EXPECTED_TABLES_PER_PAGE.items():
        counts = [len(page.tables) for page in documents[source].pages]
        assert counts == expected, source


def test_error_codes_page_2_tables(documents: dict[str, Document]) -> None:
    tables = documents["error_codes.pdf"].pages[1].tables
    first_columns = [[row[0] for row in table.rows[1:]] for table in tables]
    assert first_columns[0] == ["E-101", "E-102"]
    assert first_columns[1] == ["E-301", "E-403", "E-404", "E-405"]
    assert tables[2].rows[0] == ["Aspect", "E-403", "E-404", "E-405"]


# --- further checks -------------------------------------------------------

def test_no_line_breaks_in_cells(documents: dict[str, Document]) -> None:
    for doc in documents.values():
        for page in doc.pages:
            for table in page.tables:
                for row in table.rows:
                    assert all("\n" not in cell for cell in row), (doc.source, row)


def test_table_text_is_not_repeated_as_lines(documents: dict[str, Document]) -> None:
    lines = [line.text for line in documents["error_codes.pdf"].pages[0].lines]
    # Cells of the overview table (section 3) must not appear as lines.
    assert "Sensor communication timeout" not in lines
    assert "E-101" not in lines
    assert "Code" not in lines


def test_lines_and_tables_are_in_reading_order(documents: dict[str, Document]) -> None:
    for doc in documents.values():
        for page in doc.pages:
            ys = [line.y0 for line in page.lines]
            assert ys == sorted(ys), (doc.source, page.number)
            table_ys = [table.y0 for table in page.tables]
            assert table_ys == sorted(table_ys), (doc.source, page.number)


def test_numbered_step_size_comes_from_text_not_marker(
    documents: dict[str, Document],
) -> None:
    lines = documents["troubleshooting.pdf"].pages[0].lines
    step = next(line for line in lines if line.text.startswith("1. Measure the voltage"))
    body = next(line for line in lines if line.text.startswith("2. If the voltage"))
    assert step.size == body.size
    assert step.size < 10.0  # marker "1." is set in 10.0, the text in 9.4


def test_subsection_heading_starts_bold(documents: dict[str, Document]) -> None:
    lines = documents["error_codes.pdf"].pages[0].lines
    scope = next(line for line in lines if line.text.startswith("1.1 Scope."))
    assert scope.bold


def test_extract_document_uses_file_name_as_source() -> None:
    doc = extract_document(DOCUMENTS_DIR / "error_codes.pdf")
    assert doc.source == "error_codes.pdf"
