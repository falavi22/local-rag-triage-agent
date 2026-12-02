"""Step 5 – Answer generation: the LLM answers only from retrieved chunks.

- The LLM (OLLAMA_MODEL) gets numbered excerpts and returns JSON:
  {"found": bool, "answer": str, "steps": [str], "sources": [excerpt numbers]}.
  Procedure steps go into "steps" and are rendered as a numbered list below the
  answer text: with the JSON-schema output the model ended "answer" with ":"
  where a list should start (Step 6: q03, q04, q22), so a list needs its own field.
- Citations (document, page, section) are built from the metadata of the cited
  excerpts. The LLM only picks numbers; invalid numbers are dropped. If the LLM
  says found but cites no valid number, all excerpts are cited. An uncited
  excerpt is added when it is the first to contain a number with a unit or an
  error code of the answer that no cited excerpt contains.
- "Not found" without calling the LLM when nothing was retrieved or when the
  query names error codes and none of them occurs in the documents. Otherwise
  the LLM's found=false decides.
- Log chunks (example logs and support messages) are not used as excerpts.
- Thinking mode off, temperature 0, fixed seed, num_ctx from OLLAMA_NUM_CTX.

Run as a script:
    python -m app.rag.answer "Error E-404 at sensor 3: temperature exceeded"
"""

import argparse
import json
import logging
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

from app.rag.chunking import find_error_codes
from app.rag.config import Settings, load_settings
from app.rag.retrieve import RetrievedChunk, Retriever, normalize_codes, open_retriever
from app.rag.units import numbers_with_units

logger = logging.getLogger(__name__)

NOT_FOUND_TEXT = "Not found in the provided documentation."
REQUEST_TIMEOUT_SECONDS = 300
# Fixed sampling seed, so repeated runs are as reproducible as Ollama allows.
LLM_SEED = 42
# Excerpts passed to the LLM. Chosen from the Step 5 evaluation (REASONING.md):
# the task's example question (q01) is answered correctly only from 9 excerpts.
ANSWER_TOP_K = 9
# Example logs and support messages are not procedures; in the Step 5 evaluation
# leaving them out improved every retrieval metric (REASONING.md).
ANSWER_EXCLUDE_TYPES = ("log",)

# Reasons recorded on every answer, so the evaluation can tell the rules apart.
REASON_ANSWERED = "answered"
REASON_NO_CHUNKS = "no chunks retrieved"
REASON_UNKNOWN_CODE = "error code not in the documents"
REASON_LLM_NOT_FOUND = "LLM: not in the excerpts"
REASON_INVALID_REPLY = "LLM reply not valid JSON"

SYSTEM_PROMPT = """You are a technical support assistant for the equipment described in the
documentation.
Answer the question using ONLY the numbered excerpts.

Rules:
- Never add information that is not in the excerpts.
- Give the concrete actions, values, units and deadlines from the excerpts.
- Include every safety precaution and every "do not" step of the procedure
  that applies, before the other steps.
- Be concise. Answer in English.
- Fill "steps" only when the excerpts contain a procedure for the question:
  copy its steps, one step per entry, in order, and put the rest of the answer
  in "answer". Otherwise leave "steps" empty; never write steps of your own.
- In "sources", list the numbers of the excerpts you used.
- If the excerpts do not contain the answer, set "found" to false and leave
  "answer" empty."""

REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "answer": {"type": "string"},
        "steps": {"type": "array", "items": {"type": "string"}},
        "sources": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["found", "answer", "steps", "sources"],
}

# (system prompt, user prompt) -> raw reply text
Llm = Callable[[str, str], str]


@dataclass(frozen=True)
class Source:
    file: str
    document: str
    page: int
    section: str  # number and title, e.g. "4.2 E-404 (critical temperature exceeded, Critical)"


@dataclass(frozen=True)
class Answer:
    found: bool
    text: str  # the answer text, followed by the numbered steps
    sources: list[Source]
    reason: str
    steps: list[str] = field(default_factory=list)
    excerpts: list[RetrievedChunk] = field(default_factory=list)  # passed to the LLM
    cited: list[RetrievedChunk] = field(default_factory=list)  # cited by the answer


def ollama_llm(settings: Settings) -> Llm:
    """Chat call to Ollama with JSON-schema output, thinking off, temperature 0, fixed seed."""
    url = f"{settings.ollama_base_url}/api/chat"

    def chat(system: str, user: str) -> str:
        payload = json.dumps({
            "model": settings.llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": REPLY_SCHEMA,
            "stream": False,
            "think": False,
            "options": {"temperature": 0, "seed": LLM_SEED, "num_ctx": settings.num_ctx},
        }).encode()
        request = urllib.request.Request(
            url, data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return json.load(response)["message"]["content"]

    return chat


def build_prompt(question: str, excerpts: list[RetrievedChunk], facts: str = "") -> str:
    """Numbered excerpts (each starts with its context header), optional facts
    determined by the code, then the question."""
    numbered = "\n\n".join(f"[{number}] {chunk.text}" for number, chunk in enumerate(excerpts, start=1))
    facts_part = f"FACTS (determined from the documentation, correct):\n{facts}\n\n" if facts else ""
    return f"EXCERPTS:\n\n{numbered}\n\n{facts_part}QUESTION:\n{question}"


def parse_reply(raw: str, excerpt_count: int) -> tuple[bool, str, list[str], list[int]] | None:
    """(found, answer, steps, valid excerpt numbers); None if the reply is not usable
    JSON. Steps that are not non-empty strings are dropped."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("found"), bool):
        return None
    answer = data.get("answer") if isinstance(data.get("answer"), str) else ""
    steps = data.get("steps") if isinstance(data.get("steps"), list) else []
    numbers = data.get("sources") if isinstance(data.get("sources"), list) else []
    valid = [n for n in numbers if isinstance(n, int) and not isinstance(n, bool)
             and 1 <= n <= excerpt_count]
    return (data["found"], answer.strip(),
            [s.strip() for s in steps if isinstance(s, str) and s.strip()],
            list(dict.fromkeys(valid)))


def render_answer(answer: str, steps: list[str]) -> str:
    """The answer text, then the steps as a numbered list."""
    numbered = "\n".join(f"{number}. {step}" for number, step in enumerate(steps, start=1))
    return "\n\n".join(part for part in (answer, numbered) if part)


def to_source(chunk: RetrievedChunk) -> Source:
    meta = chunk.metadata
    return Source(
        file=str(meta["source"]),
        document=str(meta["doc_title"]),
        page=int(meta["page"]),
        section=f"{meta['section_number']} {meta['section_title']}",
    )


def citations(chunks: list[RetrievedChunk]) -> list[Source]:
    """One source per (file, page, section), in the order of the chunks."""
    return list(dict.fromkeys(to_source(chunk) for chunk in chunks))


def answer_items(text: str) -> set[str]:
    """Numbers with units and error codes in a text."""
    return set(numbers_with_units(text)) | set(find_error_codes(normalize_codes(text)))


def supporting_excerpts(
    answer: str, excerpts: list[RetrievedChunk], cited: list[RetrievedChunk]
) -> list[RetrievedChunk]:
    """The cited excerpts plus, for each number with a unit or error code of the
    answer that no cited excerpt contains, the first uncited excerpt containing it."""
    result = list(cited)
    covered = set().union(*(answer_items(c.text) for c in cited)) if cited else set()
    for item in sorted(answer_items(answer) - covered):
        extra = next((c for c in excerpts if c not in result and item in answer_items(c.text)), None)
        if extra is not None:
            result.append(extra)
            covered |= answer_items(extra.text)
    return result


def not_found(reason: str, excerpts: list[RetrievedChunk] | None = None) -> Answer:
    return Answer(found=False, text=NOT_FOUND_TEXT, sources=[], reason=reason,
                  excerpts=excerpts or [])


def answer_question(
    question: str,
    retriever: Retriever,
    llm: Llm,
    top_k: int = ANSWER_TOP_K,
    system_prompt: str = SYSTEM_PROMPT,
    facts: str = "",
) -> Answer:
    codes = find_error_codes(normalize_codes(question))
    if codes and not set(codes) & retriever.known_codes:
        return not_found(REASON_UNKNOWN_CODE)

    excerpts = retriever.retrieve(question, top_k=top_k, exclude_types=ANSWER_EXCLUDE_TYPES)
    if not excerpts:
        return not_found(REASON_NO_CHUNKS)

    reply = parse_reply(llm(system_prompt, build_prompt(question, excerpts, facts)), len(excerpts))
    if reply is None:
        logger.warning("LLM reply is not valid JSON; answering 'not found'")
        return not_found(REASON_INVALID_REPLY, excerpts)
    found, answer_text, steps, numbers = reply
    text = render_answer(answer_text, steps)
    if not found or not text:
        return not_found(REASON_LLM_NOT_FOUND, excerpts)

    cited = [excerpts[n - 1] for n in numbers]
    cited = supporting_excerpts(text, excerpts, cited) if cited else excerpts
    return Answer(found=True, text=text, sources=citations(cited), reason=REASON_ANSWERED,
                  steps=steps, excerpts=excerpts, cited=cited)


def main() -> None:
    parser = argparse.ArgumentParser(description="Answer a question from the documents.")
    parser.add_argument("question")
    parser.add_argument("--top-k", type=int, default=ANSWER_TOP_K)
    args = parser.parse_args()

    settings = load_settings()
    answer = answer_question(args.question, open_retriever(), ollama_llm(settings), args.top_k)
    print(answer.text)
    print()
    for source in answer.sources:
        print(f"- {source.document} ({source.file}), page {source.page}, section {source.section}")
    print(f"\n[{answer.reason}; {len(answer.excerpts)} excerpts]")


if __name__ == "__main__":
    main()
