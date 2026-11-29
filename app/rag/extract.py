"""Step 1 – Extraction of text lines and tables from the PDF documents.

Each page yields:
- text lines outside tables, with font size, bold flag and vertical position
- tables as lists of rows (first row = column names), with vertical position

Page footers ("Page X of Y") are removed. Text inside a table appears only in the
table, never as a line.

Run as a script to inspect the result:
    python -m app.rag.extract [documents_dir]
"""

import argparse
import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf

FOOTER_PATTERN = re.compile(r"^\s*Page\s+\d+\s+of\s+\d+\s*$", re.IGNORECASE)

# PyMuPDF span flag for bold text.
BOLD_FLAG = 16

BBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class Line:
    text: str
    size: float  # font size of the dominant span (most characters)
    bold: bool  # first span is bold
    y0: float  # top of the line on the page


@dataclass(frozen=True)
class Table:
    rows: list[list[str]]  # first row = column names
    y0: float  # top of the table on the page


@dataclass(frozen=True)
class Page:
    number: int  # 1-based
    lines: list[Line]
    tables: list[Table]


@dataclass(frozen=True)
class Document:
    source: str  # file name, e.g. "error_codes.pdf"
    pages: list[Page]


def is_footer(text: str) -> bool:
    """True for page footers such as "Page 2 of 3"."""
    return bool(FOOTER_PATTERN.match(text))


def clean_cell(cell: str | None) -> str:
    """Join a multi-line table cell into one line; empty cells become ""."""
    if cell is None:
        return ""
    return " ".join(cell.split())


def inside_any(bbox: BBox, areas: list[BBox]) -> bool:
    """True if the centre of bbox lies inside one of the areas."""
    x = (bbox[0] + bbox[2]) / 2
    y = (bbox[1] + bbox[3]) / 2
    return any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in areas)


def make_line(spans: list[dict], y0: float) -> Line | None:
    """Build a Line from PyMuPDF spans; None for empty lines.

    The size comes from the span with the most characters, because list
    markers ("•", "1.") are set in a different size than the text after them.
    """
    text = " ".join("".join(span["text"] for span in spans).split())
    if not text:
        return None
    dominant = max(spans, key=lambda span: len(span["text"].strip()))
    return Line(
        text=text,
        size=round(dominant["size"], 1),
        bold=bool(spans[0]["flags"] & BOLD_FLAG),
        y0=round(y0, 1),
    )


def extract_page(page: pymupdf.Page) -> Page:
    found = page.find_tables().tables
    tables = [
        Table(
            rows=[[clean_cell(cell) for cell in row] for row in table.extract()],
            y0=round(table.bbox[1], 1),
        )
        for table in found
    ]
    table_areas = [tuple(table.bbox) for table in found]

    lines: list[tuple[float, float, Line]] = []
    for block in page.get_text("dict")["blocks"]:
        for raw in block.get("lines", []):
            if inside_any(raw["bbox"], table_areas):
                continue
            line = make_line(raw["spans"], raw["bbox"][1])
            if line is None or is_footer(line.text):
                continue
            lines.append((raw["bbox"][1], raw["bbox"][0], line))

    # The PDF stream order is not the reading order (the footer comes first).
    lines.sort(key=lambda item: (item[0], item[1]))
    tables.sort(key=lambda table: table.y0)

    return Page(
        number=page.number + 1,
        lines=[line for _, _, line in lines],
        tables=tables,
    )


def extract_document(path: Path) -> Document:
    with pymupdf.open(path) as pdf:
        pages = [extract_page(page) for page in pdf]
    return Document(source=path.name, pages=pages)


def extract_documents(directory: Path) -> list[Document]:
    paths = sorted(p for p in directory.iterdir() if p.suffix.lower() == ".pdf")
    return [extract_document(path) for path in paths]


def print_document(document: Document) -> None:
    print(f"===== {document.source}")
    for page in document.pages:
        print(f"--- page {page.number}: {len(page.lines)} lines, {len(page.tables)} tables")
        for line in page.lines:
            marker = "B" if line.bold else " "
            print(f"  {line.y0:6.1f} {line.size:4.1f} {marker} {line.text}")
        for index, table in enumerate(page.tables, start=1):
            print(f"  table {index} at y0={table.y0}: {len(table.rows)} rows")
            for row in table.rows:
                print(f"    {row}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Print extracted lines and tables.")
    parser.add_argument("documents_dir", nargs="?", default="documents", type=Path)
    args = parser.parse_args()
    for document in extract_documents(args.documents_dir):
        print_document(document)


if __name__ == "__main__":
    main()
