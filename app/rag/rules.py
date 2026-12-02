"""Step 6 – Documented rules, read from the indexed chunks.

Every value the triage decides with comes from the documents, together with the
chunk it was read from (so its source is known). Nothing is hard-coded: after a
document changes and the index is rebuilt, the rules change with it.

- Priority per error code: table rows with a "Code" and a "Priority" field
  (Error Code Reference, sections 3 and 5.x); the first in document order is used.
  The name of the code comes from the same kind of row ("Name" field, section 3).
- Required handling per priority: a table with the columns "Priority" and
  "Required handling" (Error Code Reference 2.1).
- Procedure per error code: the section whose title starts with the code
  (Troubleshooting Guide 3.1–5.1). The title decides, not the error_codes
  metadata: 4.1 (E-403) also mentions E-404.
- Symptom table: a table with a "Symptom ..." and a "Code" column
  (Troubleshooting Guide 2, quick reference).
- Sensor limits: table rows with "ID", "Warning threshold" and "Critical limit"
  (Sensor Manual 5.1). "minimum 15 m³/h" is a lower limit.
- Triggering conditions: table rows with "Code" and "Triggering condition"
  (Error Code Reference 5.x), with the duration "for more than N seconds".
"""

import re
from dataclasses import dataclass

from app.rag.answer import Source, to_source
from app.rag.retrieve import RetrievedChunk
from app.rag.units import values_with_units

CODE_PATTERN = re.compile(r"^E-\d{3}$")
TITLE_CODE_PATTERN = re.compile(r"^(E-\d{3})\b")
DURATION_PATTERN = re.compile(r"for more than (\d+(?:\.\d+)?) seconds", re.IGNORECASE)
TABLE_LINE = re.compile(r"^\|.*\|$")


@dataclass(frozen=True)
class Fact:
    """A value read from the documents and the chunk it comes from."""
    value: str
    chunk: RetrievedChunk

    @property
    def source(self) -> Source:
        return to_source(self.chunk)


@dataclass(frozen=True)
class Limit:
    value: float
    unit: str
    lower: bool  # True: "minimum" limit, reached when the value is at or below it


@dataclass(frozen=True)
class Sensor:
    id: str
    quantity: str
    warning: Limit | None
    critical: Limit | None
    chunk: RetrievedChunk


@dataclass(frozen=True)
class Trigger:
    code: str
    condition: str
    priority: str
    sensors: tuple[str, ...]
    duration_seconds: float | None
    chunk: RetrievedChunk


@dataclass(frozen=True)
class Symptom:
    text: str
    code: str
    chunk: RetrievedChunk


@dataclass(frozen=True)
class Rules:
    priorities: dict[str, Fact]  # code -> "Critical" / "Routine"
    all_priorities: dict[str, list[Fact]]  # every priority statement per code (for checks)
    names: dict[str, Fact]  # code -> name, e.g. "Critical temperature exceeded"
    handling: dict[str, Fact]  # priority -> required handling
    procedures: dict[str, Fact]  # code -> procedure text (body of the section)
    symptoms: list[Symptom]
    sensors: dict[str, Sensor]
    triggers: dict[str, Trigger]


# --- parsing helpers -----------------------------------------------------------

def body(text: str) -> str:
    """Chunk text without its context header (first line and blank line)."""
    return text.split("\n\n", 1)[1] if "\n\n" in text else text


def row_fields(text: str) -> dict[str, str]:
    """Fields of a table-row chunk: "Code: E-404 | Priority: Critical" -> {...}."""
    fields = {}
    for cell in body(text).split(" | "):
        name, sep, value = cell.partition(": ")
        if sep:
            fields[name.strip()] = value.strip()
    return fields


def markdown_tables(text: str) -> list[list[dict[str, str]]]:
    """Markdown tables in a section chunk, each as a list of {header: cell} rows."""
    tables, block = [], []
    for line in text.splitlines() + [""]:
        if TABLE_LINE.match(line.strip()):
            block.append([cell.strip() for cell in line.strip()[1:-1].split("|")])
            continue
        if len(block) >= 2:
            header, rows = block[0], [r for r in block[1:] if not set("".join(r)) <= set("-: ")]
            tables.append([dict(zip(header, row)) for row in rows])
        block = []
    return tables


def parse_limit(text: str) -> Limit | None:
    """"150 °C" -> Limit(150, "°C", False); "minimum 15 m³/h" -> lower limit; "none" -> None."""
    values = values_with_units(text)
    if not values:
        return None
    value, unit = values[0]
    return Limit(value, unit, lower=text.strip().lower().startswith("minimum"))


def section_key(chunk: RetrievedChunk) -> tuple:
    """Document order: file, page, section number, chunk index."""
    meta = chunk.metadata
    number = tuple(int(part) for part in str(meta["section_number"]).split(".") if part.isdigit())
    index = int(chunk.id.rsplit(":", 1)[-1]) if chunk.id.rsplit(":", 1)[-1].isdigit() else 0
    return (str(meta["source"]), int(meta["page"]), number, index)


# --- loading -------------------------------------------------------------------

def load_rules(chunks: list[RetrievedChunk]) -> Rules:
    chunks = sorted(chunks, key=section_key)
    all_priorities: dict[str, list[Fact]] = {}
    names: dict[str, Fact] = {}
    handling: dict[str, Fact] = {}
    procedure_parts: dict[str, list[RetrievedChunk]] = {}
    symptoms: list[Symptom] = []
    sensors: dict[str, Sensor] = {}
    triggers: dict[str, Trigger] = {}

    for chunk in chunks:
        chunk_type = chunk.metadata["chunk_type"]
        if chunk_type == "table_row":
            fields = row_fields(chunk.text)
            code = fields.get("Code", "")
            if CODE_PATTERN.match(code) and "Priority" in fields:
                all_priorities.setdefault(code, []).append(Fact(fields["Priority"], chunk))
            if CODE_PATTERN.match(code) and "Name" in fields:
                names.setdefault(code, Fact(fields["Name"], chunk))
            if CODE_PATTERN.match(code) and "Triggering condition" in fields:
                duration = DURATION_PATTERN.search(fields["Triggering condition"])
                triggers[code] = Trigger(
                    code=code,
                    condition=fields["Triggering condition"],
                    priority=fields.get("Priority", ""),
                    sensors=tuple(filter(None, str(chunk.metadata["sensor_ids"]).split(","))),
                    duration_seconds=float(duration.group(1)) if duration else None,
                    chunk=chunk,
                )
            if {"ID", "Warning threshold", "Critical limit"} <= fields.keys():
                sensors[fields["ID"]] = Sensor(
                    id=fields["ID"],
                    quantity=fields.get("Measured quantity", ""),
                    warning=parse_limit(fields["Warning threshold"]),
                    critical=parse_limit(fields["Critical limit"]),
                    chunk=chunk,
                )
        elif chunk_type == "section":
            title_code = TITLE_CODE_PATTERN.match(str(chunk.metadata["section_title"]))
            if title_code:
                procedure_parts.setdefault(title_code.group(1), []).append(chunk)
            for table in markdown_tables(chunk.text):
                for row in table:
                    if "Priority" in row and "Required handling" in row:
                        handling.setdefault(row["Priority"], Fact(row["Required handling"], chunk))
                    symptom = next((v for k, v in row.items() if k.lower().startswith("symptom")), None)
                    if symptom and CODE_PATTERN.match(row.get("Code", "")):
                        symptoms.append(Symptom(symptom, row["Code"], chunk))

    procedures = {
        code: Fact("\n\n".join(body(c.text) for c in parts), parts[0])
        for code, parts in procedure_parts.items()
    }
    return Rules(
        priorities={code: facts[0] for code, facts in all_priorities.items()},
        all_priorities=all_priorities,
        names=names,
        handling=handling,
        procedures=procedures,
        symptoms=symptoms,
        sensors=sensors,
        triggers=triggers,
    )


def chunks_of(ids: list[str], texts: list[str], metadatas: list[dict]) -> list[RetrievedChunk]:
    return [RetrievedChunk(i, t, m, 0.0, None, None) for i, t, m in zip(ids, texts, metadatas)]
