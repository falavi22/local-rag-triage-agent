"""Step 2 – Chunking by document structure.

One numbered section per chunk. Headings are found by their numbering
("5", "5.2") and confirmed by typography relative to the body text of the same
document (larger or bold). Tables are rendered as Markdown inside their section;
entity tables (one row per error code or sensor) additionally get one chunk per
row. Every log line and support message of the support-log section is a chunk.

Run as a script to inspect the result:
    python -m app.rag.chunking [documents_dir]
"""

import argparse
import logging
import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from app.rag.extract import Document, Line, Table, extract_documents

logger = logging.getLogger(__name__)

HEADING_PATTERN = re.compile(r"^(\d+(?:\.\d+)*)\s+(.+)$")
LIST_MARKER_PATTERN = re.compile(r"^(•|\d+\.)\s")
LOG_LINE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\s")
REVISION_PATTERN = re.compile(r"\bRevision\s+(\d+(?:\.\d+)*),?\s+(\d{4}-\d{2}-\d{2})")
ERROR_CODE_PATTERN = re.compile(r"\bE-\d{3}\b")
SENSOR_ID_PATTERN = re.compile(r"\bS(\d)\b")
SENSOR_NUMBER_PATTERN = re.compile(r"\bsensor\s*=?\s*(\d)\b", re.IGNORECASE)
ENTITY_ID_PATTERN = re.compile(r"\bE-\d{3}\b|\bS\d\b")
SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")

# Section whose paragraphs are split into one chunk per log line / message.
LOG_SECTION_TITLE = "example support logs"

# Safety limit for one chunk; tokens are estimated as characters / 4.
MAX_TOKENS = 400
CHARS_PER_TOKEN = 4

SECTION = "section"
TABLE_ROW = "table_row"
LOG = "log"


@dataclass(frozen=True)
class Chunk:
    id: str  # "<source>:<section number>:<chunk type>:<index>"
    text: str  # context header, blank line, body (this text is embedded)
    source: str
    doc_title: str
    section_number: str
    section_title: str
    page: int
    chunk_type: str  # section / table_row / log
    error_codes: str  # comma-separated, e.g. "E-403,E-404"
    sensor_ids: str  # comma-separated, e.g. "S3,S4"
    revision: str  # document revision, "" if not found (system use only)
    revision_date: str  # document revision date, "" if not found


@dataclass
class Paragraph:
    text: str
    page: int
    closed: bool = False  # True: the next line starts a new paragraph


@dataclass(frozen=True)
class TableBlock:
    table: Table
    page: int


Block = Paragraph | TableBlock


@dataclass
class Section:
    number: str
    title: str
    page: int
    parent: "Section | None"
    blocks: list[Block] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.number} {self.title}"


# --- small helpers ----------------------------------------------------------

def estimate_tokens(text: str) -> int:
    return len(text) // CHARS_PER_TOKEN


def body_size(document: Document) -> float:
    """Font size of the body text: the size that covers the most characters."""
    sizes: Counter[float] = Counter()
    for page in document.pages:
        for line in page.lines:
            sizes[line.size] += len(line.text)
    return sizes.most_common(1)[0][0]


def is_heading(line: Line, body: float) -> bool:
    """Numbered line that is larger than the body text or starts in bold.

    Numbered steps ("1. Check ...") do not match because the number is
    followed by a dot, not by whitespace.
    """
    return bool(HEADING_PATTERN.match(line.text)) and (line.size > body or line.bold)


def parse_heading(text: str) -> tuple[str, str, bool]:
    """Return (number, title, heading_only) for a heading line.

    The title ends at the first ". "; "1.1 Scope. This reference ..." gives
    ("1.1", "Scope", False). heading_only is True when the line contains
    nothing but the heading.
    """
    match = HEADING_PATTERN.match(text)
    if match is None:
        raise ValueError(f"not a heading: {text!r}")
    number, rest = match.groups()
    title, _, after = rest.partition(". ")
    return number, title.rstrip(".").strip(), not after.strip()


def parse_revision(front_matter: str) -> tuple[str, str]:
    """Return (revision, date) from text such as "Revision 3.2, 2026-10-12"."""
    match = REVISION_PATTERN.search(front_matter)
    return (match.group(1), match.group(2)) if match else ("", "")


def find_error_codes(text: str) -> list[str]:
    return sorted(set(ERROR_CODE_PATTERN.findall(text)))


def find_sensor_ids(text: str) -> list[str]:
    """Sensor IDs written as "S3", "sensor=3" or "Sensor 3" (all give "S3")."""
    numbers = set(SENSOR_ID_PATTERN.findall(text)) | set(SENSOR_NUMBER_PATTERN.findall(text))
    return [f"S{n}" for n in sorted(numbers)]


def is_entity_table(table: Table) -> bool:
    """Every data row starts with an ID such as E-404 or S3."""
    data = table.rows[1:]
    return bool(data) and all(ENTITY_ID_PATTERN.search(row[0]) for row in data)


def table_to_markdown(table: Table) -> str:
    def row_text(row: list[str]) -> str:
        return "| " + " | ".join(cell.replace("|", "\\|") for cell in row) + " |"

    header, *data = table.rows
    lines = [row_text(header), "|" + "---|" * len(header)]
    lines += [row_text(row) for row in data]
    return "\n".join(lines)


def row_to_text(header: list[str], row: list[str]) -> str:
    """'Code: E-405 | Triggering condition: ... | Priority: Critical'."""
    return " | ".join(f"{name}: {value}" for name, value in zip(header, row))


def starts_paragraph(line: Line) -> bool:
    return bool(
        line.bold
        or LIST_MARKER_PATTERN.match(line.text)
        or LOG_LINE_PATTERN.match(line.text)
    )


# --- structure --------------------------------------------------------------

def parse_structure(document: Document, body: float) -> tuple[list[Line], list[Section]]:
    """Split a document into front matter lines and numbered sections."""
    front_matter: list[Line] = []
    sections: list[Section] = []
    by_number: dict[str, Section] = {}

    for page in document.pages:
        items: list[tuple[float, Line | Table]] = [(line.y0, line) for line in page.lines]
        items += [(table.y0, table) for table in page.tables]
        items.sort(key=lambda item: item[0])

        for _, item in items:
            current = sections[-1] if sections else None

            if isinstance(item, Table):
                if current is not None:
                    current.blocks.append(TableBlock(item, page.number))
                continue

            if is_heading(item, body):
                number, title, heading_only = parse_heading(item.text)
                parent = by_number.get(number.rpartition(".")[0])
                section = Section(number, title, page.number, parent)
                section.blocks.append(Paragraph(item.text, page.number, closed=heading_only))
                sections.append(section)
                by_number[number] = section
                continue

            if current is None:
                front_matter.append(item)
                continue

            last = current.blocks[-1] if current.blocks else None
            if isinstance(last, Paragraph) and not last.closed and not starts_paragraph(item):
                last.text = f"{last.text} {item.text}"
            else:
                current.blocks.append(Paragraph(item.text, page.number))

    return front_matter, sections


def context_header(doc_title: str, section: Section) -> str:
    parts = [doc_title]
    if section.parent is not None:
        parts.append(section.parent.label)
    parts.append(section.label)
    return " > ".join(parts)


def render_blocks(blocks: list[Block]) -> str:
    rendered = [
        block.text if isinstance(block, Paragraph) else table_to_markdown(block.table)
        for block in blocks
    ]
    return "\n\n".join(rendered)


def chunk_text(header: str, blocks: list[Block]) -> str:
    """The embedded text of a chunk: context header, blank line, body."""
    return f"{header}\n\n{render_blocks(blocks)}"


def fits(header: str, blocks: list[Block]) -> bool:
    return estimate_tokens(chunk_text(header, blocks)) <= MAX_TOKENS


def split_sentences(text: str) -> list[str]:
    """Split at ".", "!" or "?" followed by whitespace and an uppercase letter
    or digit; "3.6 mA" and "e.g. the" are not split."""
    return [s for s in SENTENCE_BOUNDARY.split(text) if s]


def split_paragraph(paragraph: Paragraph, header: str, heading: Paragraph) -> list[Paragraph]:
    """Group the sentences of a long paragraph into pieces that fit."""
    pieces: list[str] = []
    current = ""
    for sentence in split_sentences(paragraph.text):
        candidate = f"{current} {sentence}" if current else sentence
        if current and not fits(header, [heading, Paragraph(candidate, paragraph.page)]):
            pieces.append(current)
            current = sentence
        else:
            current = candidate
    pieces.append(current)
    return [Paragraph(piece, paragraph.page, closed=True) for piece in pieces]


def split_table(block: TableBlock, header: str, heading: Paragraph) -> list[TableBlock]:
    """Group the rows of a long table into tables that fit; every part
    repeats the header row."""
    column_names, *rows = block.table.rows
    groups: list[list[list[str]]] = []
    current: list[list[str]] = []
    for row in rows:
        candidate = TableBlock(Table([column_names, *current, row], block.table.y0), block.page)
        if current and not fits(header, [heading, candidate]):
            groups.append(current)
            current = [row]
        else:
            current.append(row)
    groups.append(current)
    return [TableBlock(Table([column_names, *group], block.table.y0), block.page) for group in groups]


def expand_block(block: Block, header: str, heading: Paragraph) -> list[Block]:
    """Split a paragraph or table that does not fit into a chunk on its own.

    A single sentence or row that is still too large stays whole; the chunk
    that contains it is reported as oversized (see chunk_document).
    """
    if fits(header, [heading, block]):
        return [block]
    if isinstance(block, Paragraph):
        return list(split_paragraph(block, header, heading))
    return list(split_table(block, header, heading))


def split_blocks(section: Section, header: str) -> list[list[Block]]:
    """Group blocks into parts that fit MAX_TOKENS, context header included.

    Splits happen only between paragraphs, sentences or table rows. Every part
    after the first starts with the section heading again.
    """
    if fits(header, section.blocks):
        return [section.blocks]

    heading = Paragraph(section.label, section.page, closed=True)
    units = [unit for block in section.blocks for unit in expand_block(block, header, heading)]
    parts: list[list[Block]] = [[]]
    for unit in units:
        candidate = parts[-1] + [unit]
        if parts[-1] and not fits(header, candidate):
            parts.append([heading, unit])
        else:
            parts[-1] = candidate
    return parts


def has_own_content(section: Section) -> bool:
    """False for a heading that only introduces its subsections."""
    first = section.blocks[0]
    return len(section.blocks) > 1 or (isinstance(first, Paragraph) and not first.closed)


# --- chunks -----------------------------------------------------------------

def chunk_document(document: Document) -> list[Chunk]:
    body = body_size(document)
    front_matter, sections = parse_structure(document, body)

    first_page = document.pages[0].lines
    doc_title = max(first_page, key=lambda line: line.size).text if first_page else ""
    revision, revision_date = parse_revision(" ".join(line.text for line in front_matter))

    chunks: list[Chunk] = []
    counters: Counter[tuple[str, str]] = Counter()

    def add(section: Section, chunk_type: str, page: int, body_text: str) -> None:
        key = (section.number, chunk_type)
        counters[key] += 1
        chunk_id = f"{document.source}:{section.number}:{chunk_type}:{counters[key]}"
        text = f"{context_header(doc_title, section)}\n\n{body_text}"
        if estimate_tokens(text) > MAX_TOKENS:
            # Only a single sentence or table row can exceed the limit.
            logger.warning("Oversized chunk %s: %d estimated tokens (limit %d)",
                           chunk_id, estimate_tokens(text), MAX_TOKENS)
        chunks.append(Chunk(
            id=chunk_id,
            text=text,
            source=document.source,
            doc_title=doc_title,
            section_number=section.number,
            section_title=section.title,
            page=page,
            chunk_type=chunk_type,
            error_codes=",".join(find_error_codes(body_text)),
            sensor_ids=",".join(find_sensor_ids(body_text)),
            revision=revision,
            revision_date=revision_date,
        ))

    for section in sections:
        if section.title.casefold() == LOG_SECTION_TITLE:
            for block in section.blocks[1:]:
                if isinstance(block, Paragraph):
                    add(section, LOG, block.page, block.text)
            continue

        if has_own_content(section):
            for part in split_blocks(section, context_header(doc_title, section)):
                add(section, SECTION, part[0].page, render_blocks(part))

        for block in section.blocks:
            if isinstance(block, TableBlock) and is_entity_table(block.table):
                header, *rows = block.table.rows
                for row in rows:
                    add(section, TABLE_ROW, block.page, row_to_text(header, row))

    return chunks


def chunk_documents(documents: list[Document]) -> list[Chunk]:
    return [chunk for document in documents for chunk in chunk_document(document)]


# --- script -----------------------------------------------------------------

def section_titles(document: Document) -> list[tuple[str, str]]:
    """All detected sections as (number, title), including parent headings."""
    _, sections = parse_structure(document, body_size(document))
    return [(section.number, section.title) for section in sections]


def print_chunks(documents: list[Document]) -> None:
    chunks = chunk_documents(documents)
    for chunk in chunks:
        print(f"===== {chunk.id}  page={chunk.page}  codes=[{chunk.error_codes}]"
              f"  sensors=[{chunk.sensor_ids}]  revision={chunk.revision} {chunk.revision_date}")
        print(chunk.text)
        print()

    print("===== Section titles per document")
    for document in documents:
        for number, title in section_titles(document):
            print(f"  {document.source:22} {number:5} {title}")

    print("===== Chunk sizes (estimated tokens = characters / 4)")
    for chunk_type in (SECTION, TABLE_ROW, LOG):
        sizes = [estimate_tokens(c.text) for c in chunks if c.chunk_type == chunk_type]
        if sizes:
            print(f"  {chunk_type:10} count={len(sizes):3} median={statistics.median(sizes):5.0f}"
                  f" max={max(sizes):4}")

    oversized = [c for c in chunks if estimate_tokens(c.text) > MAX_TOKENS]
    print(f"===== Chunks over the limit of {MAX_TOKENS} tokens: {len(oversized) or 'none'}")
    for chunk in oversized:
        print(f"  {chunk.id}: {estimate_tokens(chunk.text)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Print chunks and chunk statistics.")
    parser.add_argument("documents_dir", nargs="?", default="documents", type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    print_chunks(extract_documents(args.documents_dir))


if __name__ == "__main__":
    main()
