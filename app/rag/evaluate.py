"""Step 5 – Evaluation on the frozen question set (eval/questions.json).

Retrieval: Hit@K, Recall@K (K = 1, 3, 5, 10) and MRR from one top-10 ranking
per question, for four configurations (dense / hybrid, with / without query
instruction). Only answerable questions count.

Answers: "not found" in both directions (unanswerable questions must give
"not found", answerable ones must not), numbers with units that are not in the
cited excerpts, and the review file eval/review.md for the manual check.

Commands:
    python -m app.rag.evaluate retrieval [--exclude-logs]
    python -m app.rag.evaluate answers [--top-k N] [--compare-top-k M]
    python -m app.rag.evaluate summary      # eval/review.md -> eval/results.md
"""

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from app.rag.answer import ANSWER_TOP_K, Answer, answer_question, ollama_llm
from app.rag.config import TESTED_QUERY_INSTRUCTION, load_settings
from app.rag.index import collection_name, ollama_embedder, open_client
from app.rag.retrieve import RetrievedChunk, Retriever
from app.rag.review import ReviewRow, merge_rows, read_review, summarize, write_review

EVAL_DIR = Path("eval")
QUESTIONS_FILE = EVAL_DIR / "questions.json"
REVIEW_FILE = EVAL_DIR / "review.md"
RESULTS_FILE = EVAL_DIR / "results.md"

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


def run_answers(top_k: int, compare_top_k: int | None) -> None:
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

    existing = read_review(REVIEW_FILE) if REVIEW_FILE.exists() else []
    merged = merge_rows(existing, rows)
    run_info = f"top_k={top_k}, model={settings.llm_model}, num_ctx={settings.num_ctx}"
    if compare_top_k is not None:
        run_info += f"; rows ending in -k{compare_top_k}: top_k={compare_top_k}, only where the answer differs"
    write_review(REVIEW_FILE, merged, answers, run_info)
    print(f"\nWrote {REVIEW_FILE}")
    print(summarize(merged))


def run_summary() -> None:
    text = summarize(read_review(REVIEW_FILE))
    RESULTS_FILE.write_text(text, encoding="utf-8")
    print(text)
    print(f"Wrote {RESULTS_FILE}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate retrieval and answers.")
    commands = parser.add_subparsers(dest="command", required=True)
    retrieval = commands.add_parser("retrieval")
    retrieval.add_argument("--exclude-logs", action="store_true")
    answers = commands.add_parser("answers")
    answers.add_argument("--top-k", type=int, default=ANSWER_TOP_K)
    answers.add_argument("--compare-top-k", type=int, default=None)
    commands.add_parser("summary")
    args = parser.parse_args()

    if args.command == "retrieval":
        run_retrieval(args.exclude_logs)
    elif args.command == "answers":
        run_answers(args.top_k, args.compare_top_k)
    else:
        run_summary()


if __name__ == "__main__":
    main()
