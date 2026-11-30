"""Tests for Step 2 – chunking (app/rag/chunking.py)."""

import logging
from pathlib import Path

import pytest

from app.rag.chunking import (
    LOG,
    MAX_TOKENS,
    SECTION,
    TABLE_ROW,
    Chunk,
    Paragraph,
    Section,
    TableBlock,
    chunk_document,
    chunk_documents,
    estimate_tokens,
    find_error_codes,
    find_sensor_ids,
    is_entity_table,
    is_heading,
    parse_heading,
    parse_revision,
    section_titles,
    render_blocks,
    split_blocks,
    split_sentences,
    table_to_markdown,
)
from app.rag.extract import Document, Line, Page, Table, extract_documents

DOCUMENTS_DIR = Path(__file__).resolve().parent.parent / "documents"


@pytest.fixture(scope="module")
def documents() -> list[Document]:
    return extract_documents(DOCUMENTS_DIR)


@pytest.fixture(scope="module")
def chunks(documents: list[Document]) -> list[Chunk]:
    return chunk_documents(documents)


def find(chunks: list[Chunk], source: str, section: str, chunk_type: str) -> list[Chunk]:
    return [
        c for c in chunks
        if c.source == source and c.section_number == section and c.chunk_type == chunk_type
    ]


# --- helpers ----------------------------------------------------------------

@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (Line("1 Introduction", 12.0, True, 0), True),
        (Line("5.2 Temperature and cooling errors.", 9.6, True, 0), True),
        (Line("10 Spare parts", 12.0, True, 0), True),
        # wrapped body line that starts with a number: same size, not bold
        (Line("15 m³/h. An airflow below 15 m³/h for more than 10 seconds", 9.6, False, 0), False),
        # numbered procedure step
        (Line("1. Measure the voltage at the sensor terminal block.", 9.4, False, 0), False),
        (Line("Sensor Manual", 15.0, True, 0), False),
    ],
)
def test_is_heading(line: Line, expected: bool) -> None:
    assert is_heading(line, body=9.6) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1 Introduction", ("1", "Introduction", True)),
        ("1.1 Scope. This reference defines all error codes", ("1.1", "Scope", False)),
        ("5.2 Temperature and cooling errors.", ("5.2", "Temperature and cooling errors", True)),
        ("4.2 E-404 (critical temperature exceeded, Critical).",
         ("4.2", "E-404 (critical temperature exceeded, Critical)", True)),
        ("5.3 Sensor 3 (zone B). S3 monitors the hottest part", ("5.3", "Sensor 3 (zone B)", False)),
    ],
)
def test_parse_heading(text: str, expected: tuple[str, str, bool]) -> None:
    assert parse_heading(text) == expected


def test_parse_revision_found() -> None:
    text = ("ThermoLine TL-300 Industrial Conveyor Furnace | Manufacturer: Nordwerk "
            "Industrial Systems (fictional) | Revision 3.2, 2026-10-12")
    assert parse_revision(text) == ("3.2", "2026-10-12")


def test_parse_revision_missing() -> None:
    assert parse_revision("ThermoLine TL-300 | no revision information") == ("", "")
    assert parse_revision("") == ("", "")


def test_document_without_revision_line_has_empty_fields() -> None:
    document = Document(
        source="minimal.pdf",
        pages=[Page(
            number=1,
            lines=[
                Line("Minimal Manual", 15.0, True, 40.0),
                Line("1 Introduction", 12.0, True, 80.0),
                Line("This manual has no revision line.", 9.6, False, 100.0),
            ],
            tables=[],
        )],
    )
    [chunk] = chunk_document(document)
    assert chunk.revision == ""
    assert chunk.revision_date == ""
    assert chunk.doc_title == "Minimal Manual"


def test_find_error_codes() -> None:
    assert find_error_codes("E-404 replaces E-403; E-404 again") == ["E-403", "E-404"]
    assert find_error_codes("no codes here, E-40 or XE-4040") == []


def test_find_sensor_ids_maps_all_forms() -> None:
    assert find_sensor_ids("WARN sensor=3 temp=326C") == ["S3"]
    assert find_sensor_ids("Sensor 3 shows 358 C") == ["S3"]
    assert find_sensor_ids("airflow at S4 and S1") == ["S1", "S4"]
    assert find_sensor_ids("sensor supply voltage 24 V, S10 is not an ID") == []


def test_is_entity_table() -> None:
    codes = Table([["Code", "Priority"], ["E-101", "Routine"], ["E-404", "Critical"]], 0)
    sensors = Table([["Sensor", "Limit"], ["S1", "150 °C"]], 0)
    comparison = Table([["Aspect", "E-403", "E-404"], ["Priority", "Routine", "Critical"]], 0)
    symptoms = Table([["Symptom", "Code"], ["Sensor supply voltage low", "E-101"]], 0)
    header_only = Table([["Code", "Priority"]], 0)
    assert is_entity_table(codes)
    assert is_entity_table(sensors)
    assert not is_entity_table(comparison)
    assert not is_entity_table(symptoms)
    assert not is_entity_table(header_only)


def test_table_to_markdown() -> None:
    table = Table([["A", "B"], ["1", "x | y"]], 0)
    assert table_to_markdown(table) == "| A | B |\n|---|---|\n| 1 | x \\| y |"


HEADER = "Test Manual > 9 Tests > 9.9 Long section"


def part_tokens(part: list) -> int:
    return estimate_tokens(f"{HEADER}\n\n{render_blocks(part)}")


def test_split_blocks_repeats_heading() -> None:
    section = Section("9.9", "Long section", 1, None)
    section.blocks.append(Paragraph("9.9 Long section.", 1, closed=True))
    section.blocks += [Paragraph(f"{i}. " + "word " * 120, 1) for i in range(1, 6)]
    parts = split_blocks(section, HEADER)
    assert len(parts) > 1
    for part in parts:
        assert part_tokens(part) <= MAX_TOKENS
    for part in parts[1:]:
        assert part[0].text == "9.9 Long section"
    # every step appears exactly once
    texts = [b.text for part in parts for b in part]
    for i in range(1, 6):
        assert sum(t.startswith(f"{i}. ") for t in texts) == 1


def test_split_blocks_keeps_small_section_whole() -> None:
    section = Section("1", "Short", 1, None)
    section.blocks.append(Paragraph("1 Short", 1, closed=True))
    section.blocks.append(Paragraph("A short body.", 1))
    assert split_blocks(section, HEADER) == [section.blocks]


def test_split_sentences_respects_decimals_and_abbreviations() -> None:
    text = ("Accepted range 3.6 to 21.0 mA, e.g. the value of S3. Check the wiring! "
            "Is the fan running? 2 sensors are affected.")
    assert split_sentences(text) == [
        "Accepted range 3.6 to 21.0 mA, e.g. the value of S3.",
        "Check the wiring!",
        "Is the fan running?",
        "2 sensors are affected.",
    ]


def long_paragraph_section() -> tuple[Section, list[str]]:
    sentences = [f"Sentence {i} checks the value 3.6 mA, e.g. the signal of sensor S{i % 5 + 1}."
                 for i in range(1, 61)]
    section = Section("9.9", "Long section", 1, None)
    section.blocks.append(Paragraph("9.9 Long section. " + " ".join(sentences), 1))
    return section, sentences


def test_long_paragraph_is_split_at_sentence_boundaries() -> None:
    section, sentences = long_paragraph_section()
    parts = split_blocks(section, HEADER)
    assert len(parts) > 1
    pieces = []
    for index, part in enumerate(parts):
        assert part_tokens(part) <= MAX_TOKENS
        body = part if index == 0 else part[1:]
        if index > 0:
            assert part[0].text == "9.9 Long section"
        pieces += [block.text for block in body]
    # every piece ends at a sentence end, and nothing is lost or repeated
    assert all(piece.endswith(".") for piece in pieces)
    assert " ".join(pieces) == section.blocks[0].text


def long_table_section() -> tuple[Section, list[list[str]]]:
    column_names = ["Code", "Description", "Priority"]
    rows = [[f"E-{100 + i}", f"Description of error {i}, " + "detail " * 12, "Routine"]
            for i in range(40)]
    section = Section("9.9", "Long section", 1, None)
    section.blocks.append(Paragraph("9.9 Long section.", 1, closed=True))
    section.blocks.append(TableBlock(Table([column_names, *rows], 100.0), 1))
    return section, [column_names, *rows]


def test_long_table_is_split_by_rows_with_header_repeated() -> None:
    section, all_rows = long_table_section()
    column_names, *rows = all_rows
    parts = split_blocks(section, HEADER)
    assert len(parts) > 1
    collected = []
    for part in parts:
        assert part_tokens(part) <= MAX_TOKENS
        tables = [block.table for block in part if isinstance(block, TableBlock)]
        assert tables
        for table in tables:
            assert table.rows[0] == column_names
            collected += table.rows[1:]
    assert collected == rows  # no row lost, repeated or reordered


def single_unit_document(lines: list[Line], tables: list[Table]) -> Document:
    return Document("oversized.pdf", [Page(1, [
        Line("Oversized Manual", 15.0, True, 40.0),
        Line("Revision 1.0, 2026-01-01", 9.0, False, 60.0),
        Line("1 Introduction", 12.0, True, 80.0),
        *lines,
    ], tables)])


def test_oversized_sentence_is_kept_whole_and_reported(caplog: pytest.LogCaptureFixture) -> None:
    sentence = "This sentence never ends " + "and goes on " * 200 + "until here."
    document = single_unit_document([Line(sentence, 9.6, False, 100.0)], [])
    with caplog.at_level(logging.WARNING, logger="app.rag.chunking"):
        chunks = chunk_document(document)
    holding = [c for c in chunks if sentence in c.text]
    assert len(holding) == 1  # whole, not cut
    assert estimate_tokens(holding[0].text) > MAX_TOKENS
    assert any("Oversized chunk oversized.pdf:1:section" in r.message for r in caplog.records)


def test_oversized_row_is_kept_whole_and_reported(caplog: pytest.LogCaptureFixture) -> None:
    long_cell = "very long description " * 120
    table = Table([["Code", "Description"], ["E-101", "short"], ["E-102", long_cell.strip()],
                   ["E-103", "short"]], 120.0)
    document = single_unit_document([Line("Body text.", 9.6, False, 100.0)], [table])
    with caplog.at_level(logging.WARNING, logger="app.rag.chunking"):
        chunks = chunk_document(document)
    sections = [c for c in chunks if c.chunk_type == SECTION]
    holding = [c for c in sections if long_cell.strip() in c.text]
    assert len(holding) == 1  # the row is whole in exactly one chunk
    assert "| Code | Description |" in holding[0].text  # with its header row
    assert all("| Code | Description |" in c.text for c in sections if "| E-10" in c.text)
    assert any("Oversized chunk" in r.message for r in caplog.records)


def test_no_warning_for_the_real_documents(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="app.rag.chunking"):
        chunk_documents(extract_documents(DOCUMENTS_DIR))
    assert not caplog.records


# --- acceptance (PLAN.md, Step 2) -------------------------------------------

def test_restart_limit_table_is_in_troubleshooting_4_2(chunks: list[Chunk]) -> None:
    [chunk] = find(chunks, "troubleshooting.pdf", "4.2", SECTION)
    assert "| Sensor | Zone | Restart limit after E-404 |" in chunk.text
    assert "| S3 | Heating zone B | below 300 °C" in chunk.text
    assert "6. Restart the zone only when" in chunk.text


def test_comparison_table_is_complete_in_one_chunk(chunks: list[Chunk]) -> None:
    [chunk] = find(chunks, "error_codes.pdf", "5.3", SECTION)
    assert "| Aspect | E-403 | E-404 | E-405 |" in chunk.text
    for aspect in ("Temperature reading", "Condition at S3", "Priority",
                   "Reaction of the control unit"):
        assert f"| {aspect} |" in chunk.text
    assert find(chunks, "error_codes.pdf", "5.3", TABLE_ROW) == []


def test_e405_row_chunk(chunks: list[Chunk]) -> None:
    rows = [c for c in find(chunks, "error_codes.pdf", "5.2", TABLE_ROW)
            if "Code: E-405 |" in c.text]
    assert len(rows) == 1
    text = rows[0].text
    assert "Priority: Critical" in text
    for column in ("Code:", "Triggering condition:", "Description:", "Possible causes:"):
        assert column in text


def test_every_chunk_has_a_page(chunks: list[Chunk]) -> None:
    assert chunks
    for chunk in chunks:
        assert chunk.page in (1, 2, 3), chunk.id


# --- further checks ---------------------------------------------------------

def test_section_titles_include_parent_headings(documents: list[Document]) -> None:
    titles = dict(section_titles(next(d for d in documents if d.source == "error_codes.pdf")))
    assert titles["5"] == "Error definitions"
    assert titles["5.2"] == "Temperature and cooling errors"
    assert titles["1.1"] == "Scope"


def test_context_header_includes_parent(chunks: list[Chunk]) -> None:
    [chunk] = find(chunks, "error_codes.pdf", "5.3", SECTION)
    assert chunk.text.startswith(
        "Error Code Reference > 5 Error definitions > 5.3 Distinguishing E-403, E-404 and E-405\n\n"
    )
    [top] = find(chunks, "troubleshooting.pdf", "2", SECTION)
    assert top.text.startswith("Troubleshooting Guide > 2 Quick reference\n\n")


def test_heading_only_sections_have_no_chunk(chunks: list[Chunk]) -> None:
    assert find(chunks, "error_codes.pdf", "5", SECTION) == []
    assert find(chunks, "sensor_manual.pdf", "1", SECTION) == []


def test_chunk_ids_are_unique_and_deterministic(documents: list[Document]) -> None:
    first = [c.id for c in chunk_documents(documents)]
    second = [c.id for c in chunk_documents(extract_documents(DOCUMENTS_DIR))]
    assert first == second
    assert len(first) == len(set(first))
    assert "error_codes.pdf:5.2:table_row:4" in first
    for chunk_id in first:
        source, section, chunk_type, index = chunk_id.split(":")
        assert source.endswith(".pdf")
        assert chunk_type in (SECTION, TABLE_ROW, LOG)
        assert index.isdigit()


def test_log_chunks(chunks: list[Chunk]) -> None:
    logs = [c for c in chunks if c.chunk_type == LOG]
    assert len(logs) == 12  # 9 log lines + 3 support messages
    assert all(c.source == "troubleshooting.pdf" and c.section_number == "7" for c in logs)
    assert find(chunks, "troubleshooting.pdf", "7", SECTION) == []
    log_line = next(c for c in logs if "code=E-404" in c.text)
    assert log_line.error_codes == "E-404"
    assert log_line.sensor_ids == "S3"
    message = next(c for c in logs if "Support message SM-1" in c.text)
    assert "shift supervisor informed at 14:41." in message.text
    assert message.sensor_ids == "S3"


def test_only_support_log_section_has_log_chunks(chunks: list[Chunk]) -> None:
    for chunk in chunks:
        if chunk.chunk_type == LOG:
            assert chunk.section_title == "Example support logs"
        else:
            assert chunk.section_title != "Example support logs"


def test_entity_tables_get_row_chunks(chunks: list[Chunk]) -> None:
    assert len(find(chunks, "error_codes.pdf", "3", TABLE_ROW)) == 9
    assert len(find(chunks, "sensor_manual.pdf", "5.1", TABLE_ROW)) == 5
    assert len(find(chunks, "troubleshooting.pdf", "4.2", TABLE_ROW)) == 3
    assert find(chunks, "troubleshooting.pdf", "2", TABLE_ROW) == []  # codes not in column 1


def test_revision_metadata_on_every_chunk(chunks: list[Chunk]) -> None:
    expected = {
        "error_codes.pdf": ("2.4", "2026-10-12"),
        "sensor_manual.pdf": ("3.2", "2026-10-12"),
        "troubleshooting.pdf": ("2.1", "2026-10-19"),
    }
    for chunk in chunks:
        assert (chunk.revision, chunk.revision_date) == expected[chunk.source], chunk.id


def test_front_matter_is_not_chunked(chunks: list[Chunk]) -> None:
    for chunk in chunks:
        assert "Synthetic documentation" not in chunk.text
        assert "Manufacturer: Nordwerk" not in chunk.text


def test_doc_titles(chunks: list[Chunk]) -> None:
    titles = {c.source: c.doc_title for c in chunks}
    assert titles == {
        "error_codes.pdf": "Error Code Reference",
        "sensor_manual.pdf": "Sensor Manual",
        "troubleshooting.pdf": "Troubleshooting Guide",
    }


def test_chunks_stay_below_the_limit(chunks: list[Chunk]) -> None:
    for chunk in chunks:
        assert estimate_tokens(chunk.text) <= MAX_TOKENS, chunk.id


def test_list_metadata_is_comma_separated_string(chunks: list[Chunk]) -> None:
    [chunk] = find(chunks, "error_codes.pdf", "5.3", SECTION)
    assert chunk.error_codes == "E-102,E-403,E-404,E-405"
    assert isinstance(chunk.sensor_ids, str)
