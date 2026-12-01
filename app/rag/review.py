"""Answer review: automated number check and the manual review file.

- Key facts: the exact values listed per question in eval/questions.json must
  occur in the answer (same number normalisation).
- Number check: every number with a unit in an answer ("30 %", "15 minutes")
  is supported by the excerpts the answer cites, taken from the question (e.g.
  the value of a log line), or unsupported. Spaces between number and unit
  and trailing zeros are ignored ("30%" = "30 %", "22 V" = "22.0 V"); comparison
  words and symbols are ignored, so the direction is flagged for a manual check.
- eval/review.md: one row per question with empty columns correct, complete and
  faithful (yes, no or partial), filled in by hand. Re-running keeps the manual
  entries per question ID; if the answer changed since the review, the entries
  stay and the row is marked for a new review.
- summarize(): counts per review column, rows not reviewed yet, rows to review
  again, invalid entries and the automated checks (written to eval/results.md).
"""

import hashlib
import re
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.rag.answer import Answer

REVIEW_VALUES = ("yes", "no", "partial")
REVIEW_COLUMNS = ("correct", "complete", "faithful")
STATUS_CHANGED = "answer changed, review again"
STATUS_REMOVED = "question removed"

# Longer units first, so "mm/s" is not read as "mm".
UNITS = {
    "m³/h": "m³/h", "m3/h": "m³/h", "mm/s": "mm/s", "m/min": "m/min",
    "ma": "mA", "°c": "°C", "kw": "kW", "hz": "Hz", "kg": "kg", "mm": "mm",
    "seconds": "s", "second": "s", "sec": "s", "s": "s",
    "minutes": "min", "minute": "min", "min": "min",
    "hours": "h", "hour": "h", "h": "h",
    "days": "day", "day": "day", "months": "month", "month": "month",
    "years": "year", "year": "year", "v": "V", "%": "%", "m": "m",
}
NUMBER_WITH_UNIT = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*("
    + "|".join(re.escape(unit) for unit in UNITS)
    + r")(?![\w/³])",
    re.IGNORECASE,
)
DIRECTION = re.compile(r"[≥≤<>]|\b(?:at least|at most|below|above|minimum|maximum)\b", re.IGNORECASE)


def numbers_with_units(text: str) -> list[str]:
    """Normalised "value unit" strings, e.g. "30 %" -> "30 %", "22.0 V" -> "22 V"."""
    return [
        f"{float(value):g} {UNITS[unit.lower()]}"
        for value, unit in NUMBER_WITH_UNIT.findall(text)
    ]


@dataclass(frozen=True)
class NumberCheck:
    supported: list[str]  # in the cited excerpts
    from_question: list[str]  # not in the excerpts, but in the question
    unsupported: list[str]  # in neither


def check_numbers(answer: str, excerpts: list[str], question: str = "") -> NumberCheck:
    """Classify each number with a unit in the answer (each listed once)."""
    in_excerpts = {number for text in excerpts for number in numbers_with_units(text)}
    in_question = set(numbers_with_units(question))
    numbers = list(dict.fromkeys(numbers_with_units(answer)))
    return NumberCheck(
        supported=[n for n in numbers if n in in_excerpts],
        from_question=[n for n in numbers if n not in in_excerpts and n in in_question],
        unsupported=[n for n in numbers if n not in in_excerpts and n not in in_question],
    )


def missing_key_facts(answer: str, key_facts: list[str]) -> list[str]:
    """Key facts not in the answer. Facts with a unit are compared like the number
    check ("30%" = "30 %"); other facts as whole words, ignoring case."""
    answer_numbers = set(numbers_with_units(answer))
    missing = []
    for fact in key_facts:
        fact_numbers = numbers_with_units(fact)
        if fact_numbers:
            present = all(number in answer_numbers for number in fact_numbers)
        else:
            present = re.search(rf"(?<!\w){re.escape(fact)}(?!\w)", answer, re.IGNORECASE) is not None
        if not present:
            missing.append(fact)
    return missing


def needs_direction_check(answer: str) -> bool:
    return bool(DIRECTION.search(answer))


def answer_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


# --- review rows ---------------------------------------------------------------

@dataclass(frozen=True)
class ReviewRow:
    id: str
    question: str
    expected: str  # "answer" or "not found"
    found: str  # "yes" or "no"
    answer: str
    sources: str
    supported_numbers: str
    question_numbers: str
    unsupported_numbers: str
    missing_key_facts: str
    check_direction: str  # "x" or ""
    answer_hash: str
    correct: str = ""
    complete: str = ""
    faithful: str = ""
    status: str = ""

    @classmethod
    def from_answer(
        cls, question_id: str, question: str, expected: str, key_facts: list[str], answer: "Answer"
    ) -> "ReviewRow":
        numbers = (check_numbers(answer.text, [c.text for c in answer.cited], question)
                   if answer.found else NumberCheck([], [], []))
        missing = missing_key_facts(answer.text, key_facts) if answer.found else list(key_facts)
        return cls(
            id=question_id,
            question=question,
            expected="not found" if expected == "not_found" else "answer",
            found="yes" if answer.found else "no",
            answer=answer.text,
            sources="; ".join(f"{s.file} p.{s.page} {s.section.split()[0]}" for s in answer.sources),
            supported_numbers=", ".join(numbers.supported),
            question_numbers=", ".join(numbers.from_question),
            unsupported_numbers=", ".join(numbers.unsupported),
            missing_key_facts=", ".join(missing),
            check_direction="x" if answer.found and needs_direction_check(answer.text) else "",
            answer_hash=answer_hash(answer.text),
        )


HEADERS = [f.name.replace("_", " ") for f in fields(ReviewRow)]


def escape(cell: str) -> str:
    return cell.replace("|", "\\|").replace("\r", "").replace("\n", "<br>")


def unescape(cell: str) -> str:
    return cell.replace("<br>", "\n").replace("\\|", "|")


def merge_rows(existing: list[ReviewRow], new: list[ReviewRow]) -> list[ReviewRow]:
    """New rows with the manual entries of the old rows (matched by ID)."""
    old_by_id = {row.id: row for row in existing}
    merged = []
    for row in new:
        old = old_by_id.get(row.id)
        if old is None:
            merged.append(row)
            continue
        reviewed = any(getattr(old, column) for column in REVIEW_COLUMNS)
        if old.answer_hash == row.answer_hash:
            status = old.status
        else:
            status = STATUS_CHANGED if reviewed else ""
        merged.append(replace(row, correct=old.correct, complete=old.complete,
                              faithful=old.faithful, status=status))
    # Rows that are no longer generated are kept only if they hold manual entries.
    new_ids = {row.id for row in new}
    merged += [replace(row, status=STATUS_REMOVED) for row in existing
               if row.id not in new_ids and any(getattr(row, c) for c in REVIEW_COLUMNS)]
    return merged


def split_cells(line: str) -> list[str]:
    return [unescape(cell.strip()) for cell in re.split(r"(?<!\\)\|", line.strip())[1:-1]]


def read_review(path: Path) -> list[ReviewRow]:
    """Rows of the review table (the table whose header starts with "| id |").

    Cells are read by column name, so a file written before a column was added
    or removed still keeps its manual entries; missing columns stay empty.
    """
    rows: list[ReviewRow] = []
    names: list[str] | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("| id |"):
            names = [name.replace(" ", "_") for name in split_cells(line)]
            continue
        if names is None:
            continue
        if not line.startswith("|"):
            break
        if line.startswith("|---"):
            continue
        cells = split_cells(line)
        if len(cells) != len(names):
            raise ValueError(f"review row has {len(cells)} cells, expected {len(names)}: {line[:60]}")
        values = dict(zip(names, cells))
        rows.append(ReviewRow(**{f.name: values.get(f.name, "") for f in fields(ReviewRow)}))
    return rows


def write_review(path: Path, rows: list[ReviewRow], answers: dict[str, "Answer"], run_info: str) -> None:
    lines = [
        "# Answer review",
        "",
        f"Generated by `python -m app.rag.evaluate answers` ({run_info}).",
        "",
        "Fill in **correct**, **complete** and **faithful** with `yes`, `no` or `partial`.",
        "Re-running keeps these entries per question ID. A row marked",
        f'"{STATUS_CHANGED}" has a new answer: check it and delete the status text.',
        '"check direction" = the answer contains a comparison (≥, below, at least, …):',
        "check that the direction matches the excerpt. Cited excerpts are listed below the table.",
        "Summary: `python -m app.rag.evaluate summary` writes eval/results.md.",
        "",
        "| " + " | ".join(HEADERS) + " |",
        "|" + "---|" * len(HEADERS),
    ]
    lines += ["| " + " | ".join(escape(value) for value in asdict(row).values()) + " |" for row in rows]
    lines += ["", "## Cited excerpts", ""]
    for row in rows:
        answer = answers.get(row.id)
        if answer is None:
            continue
        lines += [f"### {row.id}: {row.question}", "", f"**Answer:** {row.answer}", ""]
        for number, chunk in enumerate(answer.excerpts, start=1):
            if chunk in answer.cited:
                lines += [f"[{number}] `{chunk.id}`", "", "> " + chunk.text.replace("\n", "\n> "), ""]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --- summary -------------------------------------------------------------------

VARIANT_SUFFIX = re.compile(r"-k\d+$")


def is_variant(row_id: str) -> bool:
    """Rows such as "q23-k9" hold the answer of a comparison setting."""
    return VARIANT_SUFFIX.search(row_id) is not None


def review_value(row: ReviewRow, column: str) -> str:
    return getattr(row, column).strip().lower()


def summarize(rows: list[ReviewRow]) -> str:
    """Manual review counts and automated checks over the main rows (one per
    question); comparison rows ("-k9") are listed next to their main row."""
    active = [row for row in rows if row.status != STATUS_REMOVED]
    main = [row for row in active if not is_variant(row.id)]
    variants = [row for row in active if is_variant(row.id)]

    lines = ["# Evaluation results", "", f"{len(main)} questions"
             + (f", {len(variants)} comparison rows." if variants else "."), "",
             "## Manual review", ""]
    lines += ["| column | yes | no | partial | reviewed |", "|---|---|---|---|---|"]
    for column in REVIEW_COLUMNS:
        valid = [v for row in main if (v := review_value(row, column)) in REVIEW_VALUES]
        cells = [f"{valid.count(v)} ({valid.count(v) / len(valid):.0%})" if valid else "0"
                 for v in REVIEW_VALUES]
        lines.append(f"| {column} | " + " | ".join(cells) + f" | {len(valid)}/{len(main)} |")
    lines += ["", "Percentages are of the valid entries in each column.", ""]

    invalid = [f"{row.id} {column}: {getattr(row, column)!r}" for row in active
               for column in REVIEW_COLUMNS
               if review_value(row, column) and review_value(row, column) not in REVIEW_VALUES]
    not_reviewed = [row.id for row in active
                    if not all(review_value(row, c) in REVIEW_VALUES for c in REVIEW_COLUMNS)]
    changed = [row.id for row in active if row.status == STATUS_CHANGED]
    lines += [f"Not reviewed yet: {', '.join(not_reviewed) or 'none'}",
              "", f"Answer changed, review again: {', '.join(changed) or 'none'}",
              "", f"Invalid entries: {'; '.join(invalid) or 'none'}", ""]

    if variants:
        by_id = {row.id: row for row in main}
        lines += ["## Comparison rows", "",
                  "| question | " + " | ".join(REVIEW_COLUMNS) + " | found | missing key facts |",
                  "|---|" + "---|" * (len(REVIEW_COLUMNS) + 2)]
        for variant in variants:
            base = by_id.get(VARIANT_SUFFIX.sub("", variant.id))
            for row in ([base] if base else []) + [variant]:
                cells = [getattr(row, c) or "–" for c in REVIEW_COLUMNS]
                lines.append(f"| {row.id} | " + " | ".join(cells)
                             + f" | {row.found} | {row.missing_key_facts or '–'} |")
        lines.append("")

    lines += ["## Automated checks (main rows)", ""]
    unanswerable = [row for row in main if row.expected == "not found"]
    answerable = [row for row in main if row.expected == "answer"]
    wrong_found = [row.id for row in unanswerable if row.found == "yes"]
    wrong_missing = [row.id for row in answerable if row.found == "no"]
    lines += [
        f"- Unanswerable questions answered \"not found\": "
        f"{len(unanswerable) - len(wrong_found)}/{len(unanswerable)}"
        + (f" (answered anyway: {', '.join(wrong_found)})" if wrong_found else ""),
        f"- Answerable questions answered: {len(answerable) - len(wrong_missing)}/{len(answerable)}"
        + (f" (\"not found\": {', '.join(wrong_missing)})" if wrong_missing else ""),
    ]
    missing = [(row.id, row.missing_key_facts) for row in answerable if row.missing_key_facts]
    lines.append(f"- Answers with missing key facts: {len(missing)}/{len(answerable)}"
                 + "".join(f"\n  - {qid}: {facts}" for qid, facts in missing))
    def count(column: str) -> int:
        return sum(len(value.split(", ")) for row in main if (value := getattr(row, column)))

    lines.append(f"- Numbers with units in answers: {count('supported_numbers')} supported by "
                 f"the cited excerpts, {count('question_numbers')} taken from the question, "
                 f"{count('unsupported_numbers')} unsupported")
    for column, label in (("question_numbers", "from the question"), ("unsupported_numbers", "unsupported")):
        lines += [f"  - {label}: {row.id}: {getattr(row, column)}" for row in main if getattr(row, column)]
    direction = [row.id for row in main if row.check_direction]
    lines.append(f"- Check direction: {', '.join(direction) or 'none'}")
    return "\n".join(lines) + "\n"
