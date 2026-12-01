"""Step 5 – Evaluation on the frozen question set (eval/questions.json).

Retrieval: Hit@K, Recall@K (K = 1, 3, 5, 10) and MRR from one top-10 ranking
per question, for four configurations (dense / hybrid, with / without query
instruction). Only answerable questions count.

Answers: "not found" in both directions (unanswerable questions must give
"not found", answerable ones must not), numbers with units that are not in the
cited excerpts, and the review file eval/review.md for the manual check.

Triage (Step 6): the same questions as incoming messages; the review rows hold
the full triage text (code, priority, handling, summary, procedure), so the
same checks apply. The triage run also writes automatic metrics
(eval/metrics_triage.md) that need no manual review, to compare LLMs: summaries
replaced by the guard's template, and key facts and unsupported numbers twice,
for the whole triage output and for the LLM summary alone (the verbatim
procedure can hide weaknesses of the summary). The run configuration is printed
at the top.

Commands:
    python -m app.rag.evaluate retrieval [--exclude-logs]
    python -m app.rag.evaluate answers [--top-k N] [--compare-top-k M] [--review FILE]
    python -m app.rag.evaluate triage [--review FILE] [--metrics FILE]
    python -m app.rag.evaluate summary [--review FILE] [--results FILE]
"""

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from app.rag.answer import ANSWER_TOP_K, LLM_SEED, NOT_FOUND_TEXT, Answer, answer_question, ollama_llm
from app.rag.config import TESTED_QUERY_INSTRUCTION, Settings, load_settings
from app.rag.index import collection_name, ollama_embedder, open_client
from app.rag.retrieve import RetrievedChunk, Retriever
from app.rag.review import (
    ReviewRow,
    check_numbers,
    merge_rows,
    missing_key_facts,
    read_review,
    summarize,
    write_review,
)
from app.rag.triage import TriageResult, rules_from_retriever, triage

EVAL_DIR = Path("eval")
QUESTIONS_FILE = EVAL_DIR / "questions.json"
REVIEW_FILE = EVAL_DIR / "review.md"
RESULTS_FILE = EVAL_DIR / "results.md"
TRIAGE_REVIEW_FILE = EVAL_DIR / "review_triage.md"
TRIAGE_METRICS_FILE = EVAL_DIR / "metrics_triage.md"

KS = (1, 3, 5, 10)
RANKING_DEPTH = max(KS)


@dataclass(frozen=True)
class Alternative:
    source: str
    section: str
    must_contain: tuple[str, ...] = ()


@dataclass(frozen=True)
class Question:
    id: str
    category: str
    question: str
    expected: str  # "answer" or "not_found"
    required: tuple[tuple[Alternative, ...], ...]  # items; each item = alternatives
    key_facts: tuple[str, ...] = ()


def load_questions(path: Path = QUESTIONS_FILE) -> list[Question]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [
        Question(
            id=q["id"],
            category=q["category"],
            question=q["question"],
            expected=q["expected"],
            required=tuple(
                tuple(Alternative(a["source"], a["section"], tuple(a.get("must_contain", ())))
                      for a in item["any_of"])
                for item in q["required"]
            ),
            key_facts=tuple(q.get("key_facts", ())),
        )
        for q in data["questions"]
    ]


# --- retrieval metrics ---------------------------------------------------------

def matches(text: str, metadata: dict, alternative: Alternative) -> bool:
    """Chunk is from the section and contains every must_contain string."""
    return (
        metadata["source"] == alternative.source
        and metadata["section_number"] == alternative.section
        and all(s.lower() in text.lower() for s in alternative.must_contain)
    )


def item_ranks(question: Question, ranking: list[RetrievedChunk]) -> list[int | None]:
    """1-based rank at which each required item is first found; None if not found."""
    result: list[int | None] = []
    for item in question.required:
        rank = next(
            (position for position, chunk in enumerate(ranking, start=1)
             if any(matches(chunk.text, chunk.metadata, alt) for alt in item)),
            None,
        )
        result.append(rank)
    return result


@dataclass(frozen=True)
class Metrics:
    hit: dict[int, float]
    recall: dict[int, float]
    mrr: float


def compute_metrics(all_ranks: list[list[int | None]], ks: tuple[int, ...] = KS) -> Metrics:
    """Averages over questions. Hit@K: at least one item in the top K.
    Recall@K: share of items in the top K. MRR: 1 / rank of the first found item."""
    n = len(all_ranks)
    hit = {k: sum(any(r is not None and r <= k for r in ranks) for ranks in all_ranks) / n
           for k in ks}
    recall = {k: sum(sum(r is not None and r <= k for r in ranks) / len(ranks)
                     for ranks in all_ranks) / n
              for k in ks}
    mrr = sum(1 / min(found) if (found := [r for r in ranks if r is not None]) else 0.0
              for ranks in all_ranks) / n
    return Metrics(hit, recall, mrr)


CONFIGURATIONS = {
    "dense": (False, False),
    "dense + instruction": (False, True),
    "hybrid": (True, False),
    "hybrid + instruction": (True, True),
}


def open_collection():
    settings = load_settings()
    client = open_client(settings)
    return settings, client.get_collection(collection_name(settings.embedding_model))


def run_retrieval(exclude_logs: bool) -> None:
    settings, collection = open_collection()
    questions = [q for q in load_questions() if q.expected == "answer"]
    embed_batch = ollama_embedder(settings)
    exclude = ["log"] if exclude_logs else []

    print(f"{len(questions)} answerable questions; exclude_types={exclude}\n")
    header = (["configuration"] + [f"Hit@{k}" for k in KS] + [f"Recall@{k}" for k in KS]
              + ["MRR"])
    print("| " + " | ".join(header) + " |")
    print("|" + "---|" * len(header))
    misses: dict[str, list[str]] = {}
    for name, (hybrid, with_instruction) in CONFIGURATIONS.items():
        instruction = (settings.query_instruction or TESTED_QUERY_INSTRUCTION) if with_instruction else ""
        retriever = Retriever(collection, embed_batch, instruction, hybrid=hybrid)
        all_ranks = []
        for question in questions:
            ranking = retriever.retrieve(question.question, RANKING_DEPTH, exclude)
            ranks = item_ranks(question, ranking)
            all_ranks.append(ranks)
            if any(r is None or r > ANSWER_TOP_K for r in ranks):
                misses.setdefault(name, []).append(f"{question.id} {ranks}")
        m = compute_metrics(all_ranks)
        cells = ([name] + [f"{m.hit[k]:.2f}" for k in KS] + [f"{m.recall[k]:.2f}" for k in KS]
                 + [f"{m.mrr:.3f}"])
        print("| " + " | ".join(cells) + " |")

    print(f"\nQuestions with a required item outside the top {ANSWER_TOP_K} "
          "(item ranks, None = not in top 10):")
    for name, items in misses.items():
        print(f"- {name}: " + ", ".join(items))


# --- answers -------------------------------------------------------------------

def variant_id(question_id: str, top_k: int) -> str:
    """Row ID for the comparison setting, e.g. "q23-k9"."""
    return f"{question_id}-k{top_k}"


def run_answers(top_k: int, compare_top_k: int | None, review_file: Path = REVIEW_FILE) -> None:
    """Answers for all questions with top_k; with compare_top_k, a second row for
    every question whose answer text differs."""
    settings, collection = open_collection()
    retriever = Retriever(collection, ollama_embedder(settings), settings.query_instruction)
    llm = ollama_llm(settings)

    rows: list[ReviewRow] = []
    answers: dict[str, Answer] = {}
    for question in load_questions():
        answer = answer_question(question.question, retriever, llm, top_k)
        answers[question.id] = answer
        rows.append(ReviewRow.from_answer(question.id, question.question, question.expected,
                                          list(question.key_facts), answer))
        line = f"{question.id}: found={answer.found} ({answer.reason})"
        if compare_top_k is not None:
            other = answer_question(question.question, retriever, llm, compare_top_k)
            if other.text != answer.text:
                row_id = variant_id(question.id, compare_top_k)
                answers[row_id] = other
                rows.append(ReviewRow.from_answer(
                    row_id, f"{question.question} (top_k {compare_top_k})", question.expected,
                    list(question.key_facts), other))
                line += f"; top_k {compare_top_k}: differs, found={other.found}"
        print(line, flush=True)

    run_info = run_config(settings, top_k)
    if compare_top_k is not None:
        run_info += f"; rows ending in -k{compare_top_k}: top_k={compare_top_k}, only where the answer differs"
    save_review(review_file, rows, answers, "answers", run_info)


def save_review(path: Path, rows: list[ReviewRow], answers: dict[str, Answer],
                command: str, run_info: str) -> None:
    existing = read_review(path) if path.exists() else []
    merged = merge_rows(existing, rows)
    write_review(path, merged, answers, run_info, command)
    print(f"\nWrote {path}")
    print(summarize(merged))


def run_config(settings: Settings, top_k: int = ANSWER_TOP_K) -> str:
    """The settings that decide an evaluation run, for the top of every report."""
    return (f"LLM={settings.llm_model}, embedding={settings.embedding_model}, top_k={top_k}, "
            f"num_ctx={settings.num_ctx}, seed={LLM_SEED}")


def triage_answer(result: TriageResult) -> Answer:
    """The triage as an Answer for the review: the full text, cited = the chunks
    of the documented facts and the excerpts cited by the summary."""
    summary = result.answer
    chunks = [f.chunk for f in result.facts] + (summary.cited if summary else [])
    cited = list({chunk.id: chunk for chunk in chunks}.values())
    found = result.documented_priority != "unknown" or bool(summary and summary.found)
    return Answer(found=found, text=result.text() if found else NOT_FOUND_TEXT,
                  sources=result.sources if found else [], reason=result.reason,
                  excerpts=cited, cited=cited)


@dataclass(frozen=True)
class TriageMetrics:
    """Automatic checks of one triage result: whole output and LLM summary alone."""
    id: str
    expected: str  # "answer" or "not_found"
    key_facts: int
    summary_found: bool
    summary_replaced: bool
    output_missing: list[str]  # key facts missing in the whole triage text
    summary_missing: list[str]  # key facts missing in the LLM summary
    output_unsupported: list[str]  # numbers with units in neither the cited chunks nor the question
    summary_unsupported: list[str]


def triage_metrics(question: Question, result: TriageResult) -> TriageMetrics:
    """The summary is the LLM's text as written, before the guard (the guard is
    counted separately); without a summary every key fact counts as missing.
    Numbers are checked against the same chunks for both: the chunks of the
    computed facts (passed to the LLM as FACTS) and the excerpts the summary cites."""
    answer = triage_answer(result)
    excerpts = [chunk.text for chunk in answer.cited]
    summary = result.answer.text if result.answer and result.answer.found else ""
    key_facts = list(question.key_facts)
    return TriageMetrics(
        id=question.id,
        expected=question.expected,
        key_facts=len(key_facts),
        summary_found=bool(summary),
        summary_replaced=result.summary_replaced,
        output_missing=missing_key_facts(answer.text, key_facts) if answer.found else key_facts,
        summary_missing=missing_key_facts(summary, key_facts),
        output_unsupported=check_numbers(answer.text, excerpts, question.question).unsupported
        if answer.found else [],
        summary_unsupported=check_numbers(summary, excerpts, question.question).unsupported,
    )


def format_triage_metrics(metrics: list[TriageMetrics], config: str) -> str:
    """Markdown report: run configuration, guard fallbacks, key facts and
    unsupported numbers for the whole output and for the summary alone."""
    answerable = [m for m in metrics if m.expected == "answer"]
    total_facts = sum(m.key_facts for m in answerable)
    with_summary = [m for m in metrics if m.summary_found]
    replaced = [m.id for m in metrics if m.summary_replaced]

    output = [m.output_missing for m in answerable]
    summary = [m.summary_missing for m in answerable]

    def present(missing: list[list[str]]) -> str:
        return f"{total_facts - sum(map(len, missing))}/{total_facts}"

    def complete(missing: list[list[str]]) -> str:
        return f"{sum(not m for m in missing)}/{len(answerable)}"

    def unsupported(attribute: str) -> int:
        return sum(len(getattr(m, attribute)) for m in metrics)

    lines = [
        "# Triage metrics (automatic)",
        "",
        f"Run configuration: {config}",
        "",
        f"Generated by `python -m app.rag.evaluate triage`. {len(metrics)} questions, "
        f"{len(answerable)} answerable with {total_facts} key facts. No manual review needed.",
        "",
        f"- Summaries replaced by the template (guard failed): {len(replaced)}/{len(with_summary)}"
        + (f" ({', '.join(replaced)})" if replaced else ""),
        "",
        "| metric | whole output | summary only |",
        "|---|---|---|",
        f"| key facts present (answerable) | {present(output)} | {present(summary)} |",
        f"| answers with all key facts | {complete(output)} | {complete(summary)} |",
        f"| unsupported numbers (all questions) | {unsupported('output_unsupported')} "
        f"| {unsupported('summary_unsupported')} |",
        "",
        "The summary is the LLM text before the guard. Summary-only key-fact coverage is",
        "low by design (the summary answers only the question; the procedure is shown",
        "verbatim): compare it between models, not with the whole output.",
        "",
        "| id | key facts missing (output) | key facts missing (summary) | unsupported (output) "
        "| unsupported (summary) | summary | replaced |",
        "|---|---|---|---|---|---|---|",
    ]
    for m in metrics:
        lines.append(" | ".join([
            f"| {m.id}", ", ".join(m.output_missing) or "–", ", ".join(m.summary_missing) or "–",
            ", ".join(m.output_unsupported) or "–", ", ".join(m.summary_unsupported) or "–",
            "yes" if m.summary_found else "no", "yes" if m.summary_replaced else "–",
        ]) + " |")
    return "\n".join(lines) + "\n"


def run_triage(review_file: Path, metrics_file: Path = TRIAGE_METRICS_FILE) -> None:
    settings, collection = open_collection()
    retriever = Retriever(collection, ollama_embedder(settings), settings.query_instruction)
    rules = rules_from_retriever(retriever)
    llm = ollama_llm(settings)

    rows: list[ReviewRow] = []
    answers: dict[str, Answer] = {}
    metrics: list[TriageMetrics] = []
    for question in load_questions():
        result = triage(question.question, retriever, rules, llm)
        answer = triage_answer(result)
        answers[question.id] = answer
        rows.append(ReviewRow.from_answer(question.id, question.question, question.expected,
                                          list(question.key_facts), answer))
        metrics.append(triage_metrics(question, result))
        print(f"{question.id}: codes={','.join(result.error_codes) or '-'} "
              f"({result.code_source}), priority={result.documented_priority}, "
              f"summary found={result.answer.found if result.answer else False}", flush=True)

    config = run_config(settings)
    save_review(review_file, rows, answers, "triage", config)
    report = format_triage_metrics(metrics, config)
    metrics_file.write_text(report, encoding="utf-8")
    print(f"\nWrote {metrics_file}\n")
    print(report)


def run_summary(review_file: Path = REVIEW_FILE, results_file: Path = RESULTS_FILE) -> None:
    text = summarize(read_review(review_file))
    results_file.write_text(text, encoding="utf-8")
    print(text)
    print(f"Wrote {results_file}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate retrieval and answers.")
    commands = parser.add_subparsers(dest="command", required=True)
    retrieval = commands.add_parser("retrieval")
    retrieval.add_argument("--exclude-logs", action="store_true")
    answers = commands.add_parser("answers")
    answers.add_argument("--top-k", type=int, default=ANSWER_TOP_K)
    answers.add_argument("--compare-top-k", type=int, default=None)
    answers.add_argument("--review", type=Path, default=REVIEW_FILE)
    triage_command = commands.add_parser("triage")
    triage_command.add_argument("--review", type=Path, default=TRIAGE_REVIEW_FILE)
    triage_command.add_argument("--metrics", type=Path, default=TRIAGE_METRICS_FILE)
    summary = commands.add_parser("summary")
    summary.add_argument("--review", type=Path, default=REVIEW_FILE)
    summary.add_argument("--results", type=Path, default=RESULTS_FILE)
    args = parser.parse_args()

    if args.command == "retrieval":
        run_retrieval(args.exclude_logs)
    elif args.command == "answers":
        run_answers(args.top_k, args.compare_top_k, args.review)
    elif args.command == "triage":
        run_triage(args.review, args.metrics)
    else:
        run_summary(args.review, args.results)


if __name__ == "__main__":
    main()
