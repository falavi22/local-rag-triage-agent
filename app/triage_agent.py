
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from functools import partial
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from typing import Callable

if __package__:
    from .recurrence import recurrence_applies
else:  # python app/triage_agent.py
    from recurrence import recurrence_applies


API_URL = os.getenv(
    "RAG_API_URL",
    "http://127.0.0.1:8000/query"
)

CODE_PATTERN = re.compile(
    r"\bE-\d{3,4}\b",
    re.IGNORECASE
)


# Use HTTP when running the agent separately.
def ask_rag(question: str, *, purpose: str = "question") -> dict:
    payload = json.dumps({
        "question": question
    }).encode("utf-8")

    url = urlsplit(API_URL)
    params = dict(parse_qsl(url.query, keep_blank_values=True), purpose=purpose)
    request = urllib.request.Request(
        urlunsplit(url._replace(query=urlencode(params))),
        data=payload,
        headers={
            "Content-Type": "application/json"
        },
        method="POST"
    )

    with urllib.request.urlopen(
        request,
        timeout=300
    ) as response:
        result = json.load(response)

    if (
        not isinstance(result, dict)
        or not isinstance(result.get("answer"), str)
        or not isinstance(result.get("sources"), list)
    ):
        raise ValueError("Invalid RAG API response")

    return result


def find_error_code(message: str) -> str | None:
    codes = {
        code.upper()
        for code in CODE_PATTERN.findall(message)
    }

    return next(iter(codes)) if len(codes) == 1 else None


# Extract only the priority associated with the target error.
def priority_evidence(
    answer: str,
    error_code: str | None
) -> set[str]:
    if not error_code or not isinstance(answer, str):
        return set()

    if (
        "not found" in answer.casefold()
        or "no verified answer" in answer.casefold()
    ):
        return set()

    text = answer.replace("\\n", "\n")
    evidence = set()

    # Example: Routine errors (E-101, E-102)
    for match in re.finditer(
        r"\b(Routine|Critical)\s+errors?\s*(?:\(|:)\s*"
        r"(E-\d{3,4}(?:\s*,\s*E-\d{3,4})*)\b",
        text,
        re.IGNORECASE
    ):
        codes = {
            code.upper()
            for code in CODE_PATTERN.findall(match.group(2))
        }

        if error_code in codes:
            evidence.add(match.group(1).capitalize())

    # Examples:
    # E-102 is Routine.
    # E-404 is classified as Critical.
    # code=E-102. Priority: Routine.
    code_matches = list(CODE_PATTERN.finditer(text))

    for index, match in enumerate(code_matches):
        if match.group().upper() != error_code:
            continue

        next_code_start = (
            code_matches[index + 1].start()
            if index + 1 < len(code_matches)
            else len(text)
        )

        excerpt = text[
            match.end():min(
                match.end() + 220,
                next_code_start
            )
        ]

        direct = re.search(
            r"^.{0,110}?\b(?:"
            r"is\s+(?:classified\s+as\s+|"
            r"considered\s+)?"
            r"|classified\s+as\s+"
            r"|as\s+"
            r"|priority\s*(?::|=|is)\s*"
            r")(?:an?\s+)?(Routine|Critical)\b",
            excerpt,
            re.IGNORECASE | re.DOTALL
        )

        if direct:
            evidence.add(direct.group(1).capitalize())

        bracketed = re.match(
            r"\s*\(\s*(Routine|Critical)\s*\)",
            excerpt,
            re.IGNORECASE
        )

        if bracketed:
            evidence.add(bracketed.group(1).capitalize())

        label = re.search(
            r"\bpriority\s*[:=]\s*"
            r"(Routine|Critical)\b",
            excerpt[:180],
            re.IGNORECASE
        )

        if label:
            evidence.add(label.group(1).capitalize())

    return evidence


def priority_from_answer(answer: str, error_code: str | None) -> str:
    evidence = priority_evidence(answer, error_code)
    return next(iter(evidence)) if len(evidence) == 1 else "Unknown"


def merge_sources(*groups: list) -> list[dict]:
    merged = []
    seen = set()

    for sources in groups:
        for source in sources:
            if not isinstance(source, dict):
                continue

            filename = source.get("filename")
            page = source.get("page")

            if not isinstance(filename, str):
                continue

            if type(page) is not int or page < 1:
                continue

            key = (filename, page)

            if key not in seen:
                seen.add(key)
                merged.append({
                    "filename": filename,
                    "page": page
                })

    return merged


def escalation_details(text: str) -> tuple[str | None, int | None]:
    deadlines = set()
    recipient = None
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text.replace("\\n", "\n")):
        context = sentence.casefold()
        if not re.search(r"\b(?:notify|notified|inform(?:ed)?|report(?:ed)?|escalat(?:e|ed|ion)|contact|deadline)\b", context):
            continue
        if re.search(r"\b(?:not|never|unless)\b", context):
            continue
        supervisor = "shift supervisor" in context
        if supervisor:
            recipient = "shift supervisor"
        if supervisor or "critical" in context:
            match = re.search(r"\bwithin (\d+)\s*(minutes?|mins?|hours?|hrs?)\b", context)
            if match:
                amount = int(match[1])
                deadlines.add(amount * 60 if match[2].startswith(("hour", "hr")) else amount)
    deadline = next(iter(deadlines)) if len(deadlines) == 1 else None
    return recipient, deadline


def critical_deadline_minutes(text: str) -> int | None:
    return escalation_details(text)[1]


def forwarding_solution(answer: str, recipient: str | None, deadline: int | None) -> str:
    if not recipient or deadline is None:
        return answer
    # Elide only the precise instruction already encoded by the payload fields.
    # Legacy free-form replies and qualified instructions pass through intact.
    instruction = f"Notify the {recipient} within {deadline} minutes."
    pattern = re.compile(r"(?:^|(?<=[.!?]) )" + re.escape(instruction) + r"(?= |$)")
    lines = []
    for line in answer.splitlines():
        label, _, body = line.partition(": ")
        if label in {"Action", "Procedure", "Safety", "Handling", "Escalation"} and pattern.search(body):
            body = pattern.sub("", body).strip()
            if re.fullmatch(r"(?:\[\d+\]\s*)*", body):
                continue
            line = f"{label}: {body}"
        lines.append(line)
    return "\n".join(lines) or answer


# The RAG function can be supplied by FastAPI.
# If not supplied, the agent uses HTTP as before.
def triage_message(
    message: str,
    debug: bool = False,
    rag_query: Callable[[str], dict] | None = None,
    *,
    classification_query: Callable[[str], dict] | None = None
) -> dict:
    message = message.strip()

    if not message:
        raise ValueError("Message cannot be empty")

    query = rag_query or partial(ask_rag, purpose="solution")
    classify = classification_query or rag_query or partial(ask_rag, purpose="priority")

    error_code = find_error_code(message)

    solution_question = (
        "Technical support message: "
        + message
        + "\n"
        "What does this issue mean and what are "
        "the documented corrective actions and "
        "safety precautions? Focus only on this "
        "reported issue."
    )

    solution = query(solution_question)

    if error_code is None:
        classification = {
            "answer": "",
            "sources": []
        }
    else:
        classification_question = (
            "According to the error code documentation, "
            f"is {error_code} classified as Routine or "
            "Critical? Give the priority of THIS error "
            "code and cite its source."
        )

        classification = classify(classification_question)

    classification_evidence = priority_evidence(
        classification["answer"], error_code
    ) if classification["sources"] else set()
    solution_evidence = priority_evidence(
        solution["answer"], error_code
    ) if solution["sources"] else set()
    evidence = classification_evidence | solution_evidence
    priority = next(iter(evidence)) if len(evidence) == 1 else "Unknown"

    sourced_answers = [
        reply["answer"] for reply in (classification, solution) if merge_sources(reply["sources"])
    ]
    answer = solution["answer"]
    if priority == "Routine" and recurrence_applies(message, error_code, sourced_answers):
        priority = "Critical"
        # Use the critical handoff instructions. A maintenance-shift deadline
        # applies only to incidents that remain Routine.
        answer = "\n".join(line for line in answer.splitlines() if not line.startswith("Routine handling: "))
        answer = answer.replace("Escalation: If treated as critical, notify ", "Escalation: Notify ")
        answer = answer.replace("Escalation: If treated as critical: ", "Escalation: ")

    if debug:
        print(
            "\n=== CLASSIFICATION RAG ANSWER ===",
            file=sys.stderr
        )
        print(classification["answer"], file=sys.stderr)

        print(
            "\n=== SOLUTION RAG ANSWER ===",
            file=sys.stderr
        )
        print(solution["answer"], file=sys.stderr)

        print(
            "\n=== PARSED PRIORITIES ===",
            file=sys.stderr
        )
        print(
            f"Classification: {sorted(classification_evidence)}",
            file=sys.stderr
        )
        print(
            f"Solution fallback: {sorted(solution_evidence)}",
            file=sys.stderr
        )
        print(f"Final: {priority}", file=sys.stderr)

    sources = merge_sources(
        solution["sources"],
        classification["sources"]
    )

    result = {
        "incoming_message": message,
        "error_code": error_code,
        "priority": priority,
        "answer": answer,
        "sources": sources,
        "escalation_required": priority == "Critical"
    }

    if priority == "Critical":
        priority_context = "\n".join(sourced_answers)

        recipient, deadline = escalation_details(priority_context)
        result["routing"] = "urgent_escalation"
        result["forward_payload"] = {
            "type": "technical_support_escalation",
            "priority": "high",
            "recipient": recipient,
            "deadline_minutes": deadline,
            "message": message,
            "proposed_solution": forwarding_solution(answer, recipient, deadline),
            "sources": sources,
            "status": "prepared_not_sent"
        }

    elif priority == "Routine":
        result["routing"] = "routine_queue"

    else:
        result["routing"] = "manual_review"

    return result


def main():
    parser = argparse.ArgumentParser(
        description="Local RAG Triage Agent"
    )

    parser.add_argument("message")
    parser.add_argument("--debug", action="store_true")

    args = parser.parse_args()

    try:
        result = triage_message(
            args.message,
            debug=args.debug
        )

        print(json.dumps(
            result,
            indent=2,
            ensure_ascii=False
        ))

    except (
        urllib.error.URLError,
        TimeoutError,
        ValueError
    ) as error:
        parser.exit(
            status=1,
            message=f"Triage failed: {error}\n"
        )


if __name__ == "__main__":
    main()

