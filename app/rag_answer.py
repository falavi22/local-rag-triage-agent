
import argparse
import os
import json
import re
import urllib.request
from functools import partial
from pathlib import Path

from app.triage_agent import find_error_code, triage_message
from app.triage_evidence import cited_answer, documented_answer, manual_sections


MODEL = os.getenv("OLLAMA_MODEL", "qwen3:1.7b")
OLLAMA_URL = "http://ollama:11434/api/chat"

HEADING_RE = re.compile(
    r"(?m)^[ \t]*(?:"
    r"#{1,6}[ \t]+[^\n]+|"
    r"\d+(?:\.\d+)*\.[ \t]+[^\n]+|"
    r"(?:Error|Fault|Issue)[ \t]+[\w-]+:[^\n]*"
    r")$",
    re.IGNORECASE,
)

ACTION_RE = re.compile(
    r"\b(check|reduce|stop|restart|replace|"
    r"clean|inform|report|notify|inspect|"
    r"monitor|must|should|never|avoid|"
    r"required|recommend|ensure)\b",
    re.IGNORECASE,
)

STOP_WORDS = {
    "what", "which", "when", "where", "why",
    "how", "does", "do", "is", "are", "the",
    "and", "or", "to", "for", "of", "in",
    "a", "an", "on", "it", "with", "about",
    "this", "that", "should", "can", "my",
}


# 1. Text utilities
def tokenize(text):
    return re.findall(
        r"\b\w+(?:[-./]\w+)*\b",
        text.casefold()
    )


def keywords(text):
    return set(tokenize(text)) - STOP_WORDS


def normalize(text):
    return " ".join(text.split()).casefold()


def numbers(text):
    return set(
        re.findall(r"\d+(?:\.\d+)?", text)
    )


def identifiers(text):
    return {
        word
        for word in tokenize(text)
        if len(word) >= 3
        and any(c.isalpha() for c in word)
        and any(c.isdigit() for c in word)
    }


# 2. Split PDF pages into sections
def split_sections(text):
    matches = list(HEADING_RE.finditer(text))

    if not matches:
        from app.chunking import split_text
        return split_text(text)

    sections = []

    prefix = text[:matches[0].start()].strip()

    if prefix:
        sections.append(prefix)

    for i, match in enumerate(matches):
        end = (
            matches[i + 1].start()
            if i + 1 < len(matches)
            else len(text)
        )

        section = text[match.start():end].strip()

        if section:
            sections.append(section)

    return sections


# 3. Retrieve relevant context
def retrieve_context(question, top_k=8, max_sections=5):
    import pymupdf
    from rank_bm25 import BM25Okapi
    from app.chunking import split_text
    from app.hybrid_search import hybrid_search
    from app.index_documents import DOCUMENTS_DIR

    hits = hybrid_search(question, top_k=top_k)

    if not hits:
        return []

    requested_code = find_error_code(question)
    if requested_code and not any(
        requested_code.casefold() in identifiers(hit["text"]) for hit in hits
    ):
        return []

    requested_ids = identifiers(question)

    pages = list(dict.fromkeys(
        (item["source"], int(item["page"]))
        for item in hits
    ))

    candidates = []

    for filename, page_number in pages:
        if (
            Path(filename).name != filename
            or not filename.lower().endswith(".pdf")
        ):
            continue

        pdf_path = DOCUMENTS_DIR / filename

        if not pdf_path.is_file():
            continue

        with pymupdf.open(pdf_path) as pdf:
            if not 1 <= page_number <= len(pdf):
                continue

            page_text = pdf[page_number - 1].get_text()
            previous = pdf[page_number - 2].get_text().strip() if page_number > 1 else ""
            starts_mid_sentence = bool(
                previous and previous[-1] not in ".!?"
                and not HEADING_RE.fullmatch(previous.splitlines()[-1])
            )
            ends_mid_sentence = page_number < len(pdf) and not page_text.rstrip().endswith((".", "!", "?"))

        for section in split_sections(page_text):
            title = section.splitlines()[0]

            heading_ids = identifiers(title)
            section_ids = identifiers(section)

            if (
                requested_ids
                and heading_ids
                and not (requested_ids & heading_ids)
                and not (requested_ids & section_ids)
            ):
                continue

            parts = (
                split_text(section)
                if len(section) > 2200
                else [section]
            )

            for part in parts:
                if part.strip():
                    candidates.append({
                        "source": filename,
                        "page": page_number,
                        "title": title,
                        "text": part.strip(),
                        "page_text": page_text,
                        "starts_mid_sentence": starts_mid_sentence,
                        "ends_mid_sentence": ends_mid_sentence
                    })

    if not candidates:
        return []

    # Rerank sections using BM25
    tokenized = [
        tokenize(item["text"])
        for item in candidates
    ]

    if any(tokenized):
        bm25 = BM25Okapi(tokenized)
        scores = bm25.get_scores(
            tokenize(question)
        )
    else:
        scores = [0.0] * len(candidates)

    max_score = max(
        max(scores), 0.000001
    )

    question_words = keywords(question)

    for passage, bm25_score in zip(candidates, scores):
        passage_words = keywords(passage["text"])

        overlap = len(
            passage_words & question_words
        ) / max(1, len(question_words))

        passage_ids = identifiers(passage["text"])
        heading_ids = identifiers(passage["title"])

        id_bonus = 0.0

        if requested_ids & heading_ids:
            id_bonus = 0.5
        elif requested_ids & passage_ids:
            id_bonus = 0.12

        passage["score"] = (
            max(0.0, float(bm25_score)) / max_score
            + 0.5 * overlap
            + id_bonus
        )

    ranked = sorted(
        candidates,
        key=lambda item: item["score"],
        reverse=True
    )

    selected = ranked[:max_sections]

    # Include relevant safety or escalation rules
    procedural = bool(re.search(
        r"\b(how|steps|procedure|troubleshoot|"
        r"fix|repair|handle|should|action|"
        r"safety|warning|critical)\b",
        question.casefold()
    ))

    context_text = " ".join(
        item["text"] for item in selected
    ).casefold()

    safety_related = bool(re.search(
        r"\b(critical|safety|warning|"
        r"escalation|hazard|danger|risk)\b",
        context_text
    ))

    if procedural and safety_related:
        policies = [
            passage
            for passage in ranked
            if passage not in selected
            and re.search(
                r"\b(safety|escalation|precautions|"
                r"warnings|reporting|rules)\b",
                passage["title"].casefold()
            )
            and (
                not requested_ids
                or requested_ids
                & identifiers(passage["text"])
            )
        ]

        if policies:
            selected = (
                selected[:max_sections - 1]
                + [policies[0]]
            )

    if requested_code and not any(
        requested_code.casefold() in identifiers(passage["text"]) for passage in selected
    ):
        return []
    return selected


# 4. Call local LLM
def call_llm(system_prompt, user_prompt, debug=False):
    payload = json.dumps({
        "model": MODEL,
        "messages": [
            {
                "role": "system",
                "content": system_prompt
            },
            {
                "role": "user",
                "content": user_prompt
            }
        ],
        "format": "json",
        "stream": False,
        "think": False,
        "options": {
            "temperature": 0,
            "num_predict": 1800
        }
    }).encode("utf-8")

    request = urllib.request.Request(
        OLLAMA_URL,
        data=payload,
        headers={
            "Content-Type": "application/json"
        }
    )

    with urllib.request.urlopen(
        request,
        timeout=300
    ) as response:
        result = json.load(response)

    raw = result["message"]["content"]

    if debug:
        print("\n=== RAW LLM OUTPUT ===")
        print(raw)

    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None

    return data if isinstance(data, dict) else None


# 5. Clean quotations
def clean_quote(quote):
    if not isinstance(quote, str):
        return ""

    quote = quote.strip()

    quote = re.sub(
        r"^\s*(?:\[\d+\]\s*)?"
        r"(?:PDF|Source)\s*:\s*.*?"
        r"\bPage\s*:\s*\d+\s*:\s*",
        "",
        quote,
        flags=re.IGNORECASE | re.DOTALL
    )

    quote = quote.strip().strip(
        "'\"`“”‘’"
    )

    return quote.strip()


# 6. Verify quotations
def verify_quote(quote, passages, suggested=None):
    cleaned = clean_quote(quote)
    normalized_quote = normalize(cleaned)

    if len(normalized_quote) < 15:
        return None

    matches = []

    for i, passage in enumerate(passages, start=1):
        if normalized_quote in normalize(passage["text"]):
            matches.append(i)

    if not matches:
        return None
    contexts = {
        normalize(passages[index - 1].get("page_text", passages[index - 1]["text"]))
        for index in matches
    }
    if len(contexts) > 1:
        # A clipped phrase can occur with opposite instructions on two pages.
        return None

    if (
        isinstance(suggested, str)
        and suggested.isdigit()
    ):
        suggested = int(suggested)

    if type(suggested) is int and suggested in matches:
        return suggested

    return matches[0]


# 7. Validate claims
def validate_claims(raw_claims, passages, debug=False):
    accepted = []

    if not isinstance(raw_claims, list):
        return accepted

    for claim in raw_claims:
        if not isinstance(claim, dict):
            continue

        text = claim.get("text")
        quote = claim.get("quote")
        suggested_source = claim.get("source")

        if not isinstance(text, str) or not text.strip():
            continue

        actual_source = verify_quote(
            quote,
            passages,
            suggested_source
        )

        if actual_source is None:
            if debug:
                print("Rejected evidence:", text)
            continue

        # Render the complete source sentence containing the quote. A model
        # can reverse a prohibition even when its quotation is genuine.
        passage = passages[actual_source - 1]
        page = " ".join(passage.get("page_text", passage["text"]).split())
        quote_text = " ".join(clean_quote(quote).split())
        occurrences = list(re.finditer(re.escape(quote_text), page, re.I))
        supported = set()
        boundaries = [0, *(m.end() for m in re.finditer(r"(?<=[.!?])\s+", page)), len(page)]
        for match in occurrences:
            start = max(i for i in boundaries if i <= match.start())
            end = min(i for i in boundaries if i >= match.end())
            if start == 0 and passage.get("starts_mid_sentence"):
                continue
            if end == len(page) and passage.get("ends_mid_sentence"):
                continue
            supported.add(page[start:end].strip())
        if len(supported) != 1:
            continue
        sentence = supported.pop()
        item = {"text": sentence, "source": actual_source}
        if item not in accepted:
            accepted.append(item)

    return accepted


# 8. Prepare context for LLM
def make_context(passages):
    return "\n\n".join(
        f"[{i}] PDF: {p['source']}, "
        f"Page: {p['page']}\n{p['text']}"
        for i, p in enumerate(passages, start=1)
    )


# 9. Generate answer
def generate_answer(question, passages, debug=False):
    context = make_context(passages)

    if debug:
        print("\n=== SELECTED CONTEXT ===")
        print(context)

    system_prompt = """
You answer questions using ONLY the provided documents.

Rules:
- Never invent information.
- Answer every relevant part of the question.
- Include important actions, values and deadlines.
- Include relevant warnings and requirements.
- Avoid unrelated information.
- Choose the fewest complete source sentences that answer the question.
- Keep prohibitions, conditions, units and deadlines together.
- Every claim needs an EXACT supporting quotation.
- Copy quotations directly from the excerpt.
- Do not put PDF names or page numbers inside quotes.
- Cite the numbered excerpt containing the quote.

Return ONLY JSON:

{
  "found": true,
  "claims": [
    {
      "text": "One supported fact or action",
      "source": 1,
      "quote": "Exact words copied from the document"
    }
  ]
}

If the documents do not contain an answer:

{
  "found": false,
  "claims": []
}
"""

    data = call_llm(
        system_prompt,
        (
            f"EXCERPTS:\n{context}\n\n"
            f"QUESTION:\n{question}"
        ),
        debug
    )

    if data is None:
        return [], None

    if data.get("found") is False:
        return [], False

    if data.get("found") is not True:
        return [], None

    claims = validate_claims(
        data.get("claims", []),
        passages,
        debug
    )

    return claims, True


# 10. Repair incomplete answers
def repair_answer(question, passages, initial, debug=False):
    context = make_context(passages)

    existing = "\n".join(
        claim["text"] for claim in initial
    )

    if not initial:
        task = (
            "The previous answer could not be validated. "
            "Create a complete answer using the excerpts."
        )
    else:
        task = (
            "Review the existing answer and add only "
            "important missing facts or actions."
        )

    system_prompt = """
You are a document-grounded answer reviewer.

Rules:
- Use ONLY the provided excerpts.
- Do not invent information.
- Add only a missing requested fact, corrective action, safety condition, limit or deadline.
- Do not repeat existing claims.
- Every claim must have an EXACT supporting quote.
- Copy quotes directly from the document text.
- Do not include PDF names or page numbers in quotes.
- Use the correct numbered source.

Return ONLY JSON:

{
  "claims": [
    {
      "text": "A supported fact or action",
      "source": 1,
      "quote": "Exact words from the excerpt"
    }
  ]
}

If no additional supported information exists:
{"claims": []}
"""

    data = call_llm(
        system_prompt,
        (
            f"TASK:\n{task}\n\n"
            f"QUESTION:\n{question}\n\n"
            f"EXISTING ANSWER:\n{existing}\n\n"
            f"EXCERPTS:\n{context}"
        ),
        debug
    )

    if data is None:
        return []

    candidates = validate_claims(
        data.get("claims", []),
        passages,
        debug
    )

    seen = {normalize(claim["text"]) for claim in initial}
    return [claim for claim in candidates if normalize(claim["text"]) not in seen]


# 11. Check for potentially missing numerical requirements
def coverage_check(question, passages, claims):
    if not claims:
        return []

    question_lower = question.casefold()

    procedural = bool(re.search(
        r"\b(troubleshoot|steps|procedure|"
        r"fix|repair|handle|actions?)\b",
        question_lower
    )) or "what should i do" in question_lower

    # Do not flag simple factual questions as procedures.
    if not procedural:
        return []

    answer_text = " ".join(
        claim["text"] for claim in claims
    )

    answer_numbers = numbers(answer_text)
    answer_words = keywords(answer_text)

    requested_ids = identifiers(question)
    missing = []
    seen = set()

    for i, passage in enumerate(passages, start=1):
        passage_ids = identifiers(passage["text"])

        if requested_ids and not (
            requested_ids & passage_ids
        ):
            continue

        text = " ".join(passage["text"].split())

        sentences = re.split(
            r"(?<=[.!?])\s+",
            text
        )

        for sentence in sentences:
            if not ACTION_RE.search(sentence):
                continue

            sentence_ids = identifiers(sentence)

            if (
                requested_ids
                and sentence_ids
                and not (requested_ids & sentence_ids)
            ):
                continue

            # Report only missing numerical requirements.
            # This is more conservative than comparing
            # every action sentence with the answer.
            missing_numbers = (
                numbers(sentence) - answer_numbers
            )

            if not missing_numbers:
                continue

            shared_words = (
                keywords(sentence) & answer_words
            )

            if len(shared_words) < 2:
                continue

            key = normalize(sentence)

            if key in seen:
                continue

            seen.add(key)

            missing.append({
                "source": i,
                "text": sentence
            })

    return missing


def pdf_pages():
    import pymupdf
    from app.extract_pdf import DOCUMENTS_DIR

    for path in sorted(DOCUMENTS_DIR.iterdir()):
        if path.is_file() and path.suffix.lower() == ".pdf":
            with pymupdf.open(path) as pdf:
                for number, page in enumerate(pdf, start=1):
                    yield path.name, number, page.get_text("text")


def run_rag(question, top_k=8, *, purpose="question", sections=None):
    code = find_error_code(question)
    if purpose in {"solution", "priority"} and code:
        if sections is None:
            sections = manual_sections(pdf_pages())
        answer = documented_answer(code, sections, purpose, question)
        if answer is not None:
            return answer

    passages = retrieve_context(question, top_k=top_k)
    if not passages:
        return cited_answer([])
    claims, found = generate_answer(question, passages)
    if found is not False:
        if purpose == "solution" or not claims or coverage_check(question, passages, claims):
            claims += repair_answer(question, passages, claims)
    lines = []
    for claim in claims:
        passage = passages[claim["source"] - 1]
        lines.append(("", claim["text"], [(passage["source"], passage["page"])]))
    return cited_answer(lines)


def run_triage(message):
    # Use the same document revision for the operator instructions and routing.
    sections = tuple(manual_sections(pdf_pages())) if find_error_code(message) else ()
    return triage_message(
        message,
        rag_query=partial(run_rag, purpose="solution", sections=sections),
        classification_query=partial(run_rag, purpose="priority", sections=sections),
    )


# 12. Display user-friendly answer
def display_answer(claims, passages):
    print("\n=== ANSWER ===")

    if not claims:
        print(
            "Not found or no verified answer generated."
        )
        return

    for claim in claims:
        passage = passages[claim["source"] - 1]

        print(f"\n- {claim['text']}")
        print(
            f"  Source: {passage['source']}, "
            f"page {passage['page']}"
        )


# 13. Main pipeline
def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("question")

    parser.add_argument(
        "--top-k",
        type=int,
        default=8
    )

    parser.add_argument(
        "--debug",
        action="store_true"
    )

    parser.add_argument(
        "--no-repair",
        action="store_true"
    )

    args = parser.parse_args()

    if not args.question.strip():
        parser.error("Question cannot be empty")

    if args.top_k < 1:
        parser.error("--top-k must be at least 1")

    passages = retrieve_context(
        args.question,
        top_k=args.top_k
    )

    if not passages:
        print("\n=== ANSWER ===")
        print("No relevant document text found.")
        return

    initial, found = generate_answer(
        args.question,
        passages,
        args.debug
    )

    repaired = []

    if not args.no_repair and found is not False:
        repaired = repair_answer(
            args.question,
            passages,
            initial,
            args.debug
        )

    claims = initial + repaired

    # Display filenames and page numbers directly.
    display_answer(claims, passages)

    # Diagnostics are hidden in normal mode.
    if args.debug:
        print("\n=== COVERAGE CHECK ===")
        print(f"Initial claims: {len(initial)}")
        print(f"Repaired claims: {len(repaired)}")

        if not claims:
            print(
                "Coverage not assessed: "
                "no verified answer."
            )
            return

        missing = coverage_check(
            args.question,
            passages,
            claims
        )

        if not missing:
            print(
                "No missing numerical requirements detected."
            )
        else:
            print(
                f"Potential missing numerical "
                f"requirements: {len(missing)}"
            )

            for item in missing[:5]:
                passage = passages[
                    item["source"] - 1
                ]

                print(
                    f"\nSource: {passage['source']}, "
                    f"page {passage['page']}"
                )
                print(item["text"])

            print(
                "\nThis is a heuristic check, "
                "not a guarantee of completeness."
            )


if __name__ == "__main__":
    main()

