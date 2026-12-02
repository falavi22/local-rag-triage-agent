"""Step 6 – Triage of an incoming message.

Safety decisions are made in Python from documented rules (app/rag/rules.py),
never by the LLM:

1. Error code, in this order:
   a) codes in the message (E404, e-404, E 404 are normalised);
   b) threshold check: a value with a unit in the message is compared with the
      sensor table (warning threshold, critical limit) and the duration of the
      matching triggering condition. A comparison word keeps the value a bound
      ("below 15 m³/h" is "< 15", which reaches the minimum 15). Without a
      reported duration the code is conditional: handled as a precaution, not
      confirmed;
   c) quick reference: a symptom row whose content words all occur in the
      message (text in parentheses, e.g. "(---)", is a symptom of its own);
      exactly one code must match.
   No documented code: documented priority "unknown" (manual review).
2. Priority from the Error Code Reference row of each code, required handling
   from the priority table, procedure = the code-named section, verbatim. With
   several codes each keeps its own priority; the highest one is only the
   routing priority (documented_priority).
3. The LLM only answers the message in one or two sentences (it does not retell
   the procedure, which is shown verbatim); the computed facts are passed to it as
   facts it must not contradict. A phrase guard checks the summary against the
   priority: escalating wording ("urgent", "immediate", not negated) for a
   Routine code, or downplaying wording ("not urgent", "can continue") for a
   Critical code, replaces it with a template built only from the computed facts.
4. No code and no threshold result (e.g. a documentation question): the answer
   comes from the /query prompt (app/rag/answer.py), and answer_text() is that
   answer alone; documented priority "unknown", code source "none".

Run as a script:
    python -m app.rag.triage "The conveyor motor vibration has shown 8 mm/s for 20 seconds."
"""

import argparse
import logging
import re
from dataclasses import dataclass, field

from app.rag.answer import (
    ANSWER_TOP_K,
    NOT_FOUND_TEXT,
    SYSTEM_PROMPT,
    Answer,
    Llm,
    Source,
    answer_question,
    ollama_llm,
)
from app.rag.chunking import find_error_codes, find_sensor_ids
from app.rag.config import load_settings
from app.rag.retrieve import RetrievedChunk, Retriever, normalize_codes, open_retriever
from app.rag.rules import Fact, Limit, Rules, Sensor, chunks_of, load_rules
from app.rag.units import SECONDS_PER_UNIT, TIME_UNITS, values_with_relations, values_with_units

logger = logging.getLogger(__name__)

UNKNOWN = "unknown"
PRIORITY_ORDER = {"Critical": 0, "Routine": 1}

CODE_FROM_MESSAGE = "message"
CODE_FROM_THRESHOLD = "threshold"
CODE_FROM_QUICK_REFERENCE = "quick_reference"
CODE_NONE = "none"

REASON_DOCUMENTED = "documented priority of the error code"
REASON_NOT_DOCUMENTED = "not documented – manual review required"

STOPWORDS = {"a", "an", "the", "at", "of", "on", "in", "to", "is", "are", "does", "do",
             "for", "with", "by", "and", "or"}
WORD = re.compile(r"---|[a-z0-9]+")
PARENTHESES = re.compile(r"\(([^)]*)\)")

# Phrase guard for the summary. A negation up to three words before an escalating
# word turns it into downplaying ("not urgent", "no immediate danger"); a negation
# before a downplaying phrase cancels it ("cannot continue" is one word and does
# not match "can continue").
ESCALATING = re.compile(r"\b(urgent(?:ly)?|immediate(?:ly)?|emergency|right away|as soon as possible)\b",
                        re.IGNORECASE)
DOWNPLAYING = re.compile(
    r"\b(no action (?:is )?(?:needed|required)|(?:can|may) (?:keep|continue|wait)|"
    r"can be ignored|safe to continue|no danger|not critical)\b",
    re.IGNORECASE,
)
NEGATION = re.compile(r"\b(?:not|no|never|without|cannot|isn't|is not|aren't|n't)\s+(?:\w+\s+){0,2}$",
                      re.IGNORECASE)
ESCALATING_KIND = "escalating"
DOWNPLAYING_KIND = "downplaying"

SUMMARY_PROMPT = """You are a technical support assistant for an industrial furnace.
Answer the operator's message in one or two sentences.

Rules:
- If the message asks a question, answer only that question. If it only
  reports an error, say in one sentence what the error means.
- Do not repeat or paraphrase the procedure steps, the safety precautions, the
  priority or the required handling: they are shown to the operator separately,
  word for word. Give one of them only if the question asks for exactly that.
- Use ONLY the FACTS and the numbered excerpts.
- The FACTS were determined from the documentation and are correct. Never
  contradict them and never compare numbers yourself.
- Answer in English.
- Leave "steps" empty; the procedure is shown separately.
- In "sources", list the numbers of the excerpts you used.
- If the excerpts do not contain the answer, set "found" to false and leave
  "answer" empty."""


RELATION_TEXT = {"=": "", "<": "< ", ">": "> "}


@dataclass(frozen=True)
class ThresholdFinding:
    code: str | None  # None: the condition is not met yet
    text: str
    chunks: tuple[RetrievedChunk, ...]  # sensor row and triggering condition
    conditional: bool = False  # True: no duration reported; the code is a precaution


@dataclass(frozen=True)
class TriageResult:
    message: str
    error_codes: list[str]
    code_source: str  # message / threshold / quick_reference / none
    documented_priority: str  # Critical / Routine / unknown
    reason: str
    required_handling: str | None
    condition: str | None  # result of the threshold check
    summary: str
    procedures: dict[str, Fact]  # code -> procedure (code-named section), verbatim
    sources: list[Source]
    summary_replaced: bool = False  # True: the LLM summary failed the guard
    facts: list[Fact] = field(default_factory=list)  # priority, handling and procedure chunks
    answer: Answer | None = None  # the LLM summary with its excerpts
    code_conditional: bool = False  # threshold code without a reported duration (precaution)
    code_priorities: dict[str, str] = field(default_factory=dict)  # documented priority per code
    handling_per_priority: dict[str, str] = field(default_factory=dict)

    def text(self) -> str:
        """Key facts, then the LLM summary, then the full procedure with its source."""
        lines = key_fact_lines(self.error_codes, self.code_source, self.code_conditional,
                               self.code_priorities, self.documented_priority,
                               self.handling_per_priority, self.condition)
        lines += ["", f"Summary: {self.summary}"]
        for procedure in self.procedures.values():
            s = procedure.source
            lines += ["", f"Procedure ({s.document}, {s.file}, page {s.page}, section {s.section}):",
                      procedure.value]
        return "\n".join(lines)

    @property
    def found(self) -> bool:
        """A documented priority, or an answer from the documents."""
        return self.documented_priority != UNKNOWN or bool(self.answer and self.answer.found)

    def answer_text(self) -> str:
        """The text /query returns: "not found"; for a message without any code and
        without a threshold result (e.g. a documentation question) the answer alone;
        otherwise the full triage text."""
        if not self.found:
            return NOT_FOUND_TEXT
        if self.code_source == CODE_NONE and not self.condition:
            return self.summary
        return self.text()


def key_fact_lines(codes: list[str], code_source: str, conditional: bool,
                   code_priorities: dict[str, str], routing_priority: str,
                   handling_per_priority: dict[str, str], condition: str | None) -> list[str]:
    """The computed facts as text lines (shown to the operator and passed to the LLM).
    One code: "Priority: X". Several codes: the priority per code, the routing
    priority (the highest) and the required handling per priority."""
    notes = []
    if code_source not in (CODE_FROM_MESSAGE, CODE_NONE):
        notes.append(f"from {code_source.replace('_', ' ')}")
    if conditional:
        notes.append("conditional – not confirmed, handled as a precaution")
    lines = [f"Error code: {', '.join(codes) or 'none'}" + (f" ({', '.join(notes)})" if notes else "")]
    precaution = " (precautionary)" if conditional else ""
    if routing_priority == UNKNOWN:
        lines.append(f"Priority: unknown – {REASON_NOT_DOCUMENTED}")
    elif len(code_priorities) > 1:
        lines.append("Priority per code: " + ", ".join(f"{c} {p}" for c, p in code_priorities.items()))
        lines.append(f"Routing priority: {routing_priority} (highest of the codes)")
    else:
        lines.append(f"Priority: {routing_priority}{precaution}")
    if len(handling_per_priority) > 1:
        lines += [f"Required handling ({p}): {h}" for p, h in handling_per_priority.items()]
    elif handling_per_priority:
        lines.append(f"Required handling: {next(iter(handling_per_priority.values()))}")
    if condition:
        lines.append(f"Threshold check: {condition}")
    return lines


# --- code detection ------------------------------------------------------------

def reached(value: float, limit: Limit | None, relation: str = "=") -> bool:
    """A value equal to the limit counts as reaching it (safe side). A bound
    ("< 15", "> 300") reaches a limit only if every value within it does."""
    if limit is None:
        return False
    if limit.lower:
        return relation in ("=", "<") and value <= limit.value
    return relation in ("=", ">") and value >= limit.value


def message_sensors(message: str, unit: str, sensors: dict[str, Sensor]) -> list[Sensor]:
    """Sensors named in the message with this unit; without a name, the only
    sensor whose limits use the unit."""
    def unit_of(sensor: Sensor) -> str | None:
        return (sensor.critical or sensor.warning).unit if (sensor.critical or sensor.warning) else None

    named = [sensors[s] for s in find_sensor_ids(message) if s in sensors and unit_of(sensors[s]) == unit]
    if named:
        return named
    same_unit = [s for s in sensors.values() if unit_of(s) == unit]
    return same_unit if len(same_unit) == 1 else []


def limit_text(limit: Limit) -> str:
    return f"{'minimum ' if limit.lower else ''}{limit.value:g} {limit.unit}"


def threshold_check(message: str, rules: Rules) -> ThresholdFinding | None:
    """Compare the values of the message with the sensor table; the code is the
    triggering condition for that sensor with the matching priority that names
    the limit (its value, or "critical limit" / "warning threshold")."""
    durations = [v * SECONDS_PER_UNIT[u] for v, u in values_with_units(message) if u in SECONDS_PER_UNIT]
    findings: list[ThresholdFinding] = []
    for relation, value, unit in values_with_relations(message):
        if unit in TIME_UNITS:
            continue
        for sensor in message_sensors(message, unit, rules.sensors):
            for level, limit, priority in (("critical limit", sensor.critical, "Critical"),
                                           ("warning threshold", sensor.warning, "Routine")):
                if not reached(value, limit, relation):
                    continue
                candidates = [
                    t for t in rules.triggers.values()
                    if sensor.id in t.sensors and t.priority == priority
                    and (f"{limit.value:g}" in t.condition or level in t.condition.lower())
                ]
                if len(candidates) != 1:
                    continue
                trigger = candidates[0]
                findings.append(duration_finding(sensor, f"{RELATION_TEXT[relation]}{value:g} {unit}",
                                                 level, limit, trigger, durations))
                break  # the critical limit is checked first
    if not findings:
        return None
    return min(findings, key=lambda f: (f.code is None,
                                        PRIORITY_ORDER.get(rules.priorities[f.code].value, 9)
                                        if f.code in rules.priorities else 9))


def duration_finding(sensor: Sensor, reading: str, level: str, limit: Limit, trigger,
                     durations: list[float]) -> ThresholdFinding:
    """reading: the value as reported, with its relation, e.g. "< 15 m³/h"."""
    head = (f"{sensor.id} {reading} reaches the {level} ({limit_text(limit)}). "
            f"{trigger.code} is raised when: {trigger.condition}")
    chunks = (sensor.chunk, trigger.chunk)
    required = trigger.duration_seconds
    if required is None:
        return ThresholdFinding(trigger.code, head, chunks)
    if not durations:
        return ThresholdFinding(trigger.code, f"{head} No duration given: {trigger.code} is "
                                f"conditional (raised only if the value lasts more than "
                                f"{required:g} s); handled as {trigger.code} as a precaution.",
                                chunks, conditional=True)
    duration = max(durations)
    if duration >= required:
        return ThresholdFinding(trigger.code, f"{head} Reported duration {duration:g} s: "
                                f"{trigger.code} applies.", chunks)
    return ThresholdFinding(None, f"{head} Reported duration {duration:g} s is not more than "
                            f"{required:g} s: {trigger.code} is not raised yet.", chunks)


def words(text: str) -> list[str]:
    return [w for w in WORD.findall(text.lower()) if w not in STOPWORDS]


def symptom_matches(symptom: str, message: str) -> bool:
    """All content words of the symptom occur in the message (a message word may
    extend a symptom word: "respond" - "responding"). Text in parentheses is an
    alternative symptom on its own."""
    message_words = words(message)
    alternatives = [PARENTHESES.sub(" ", symptom)] + PARENTHESES.findall(symptom)
    return any(
        (required := words(alternative))
        and all(any(m.startswith(w) for m in message_words) for w in required)
        for alternative in alternatives
    )


def quick_reference_code(message: str, rules: Rules) -> Fact | None:
    matches = {s.code: s for s in rules.symptoms if symptom_matches(s.text, message)}
    if len(matches) != 1:
        return None
    symptom = next(iter(matches.values()))
    return Fact(symptom.code, symptom.chunk)


# --- summary guard -------------------------------------------------------------

def negated(text: str, start: int) -> bool:
    return NEGATION.search(text[:start]) is not None


def phrase_kinds(text: str) -> set[str]:
    """"escalating" and/or "downplaying" wording in a text, negation-aware."""
    kinds = set()
    for match in ESCALATING.finditer(text):
        kinds.add(DOWNPLAYING_KIND if negated(text, match.start()) else ESCALATING_KIND)
    for match in DOWNPLAYING.finditer(text):
        if not negated(text, match.start()):
            kinds.add(DOWNPLAYING_KIND)
    return kinds


def summary_contradicts(summary: str, priority: str) -> bool:
    kinds = phrase_kinds(summary)
    return ((priority == "Routine" and ESCALATING_KIND in kinds)
            or (priority == "Critical" and DOWNPLAYING_KIND in kinds))


def template_summary(codes: list[str], rules: Rules) -> str:
    """Summary from the computed facts only: code, name, priority, required handling."""
    parts = []
    for code in codes:
        name = rules.names.get(code)
        priority = rules.priorities[code].value
        handling = rules.handling.get(priority)
        parts.append(f"{code}{f' ({name.value})' if name else ''} is a {priority} error."
                     + (f" Required handling: {handling.value}" if handling else ""))
    return " ".join(parts) + " Follow the procedure below."


# --- triage --------------------------------------------------------------------

def triage(message: str, retriever: Retriever, rules: Rules, llm: Llm,
           top_k: int = ANSWER_TOP_K) -> TriageResult:
    message_codes = find_error_codes(normalize_codes(message))
    finding: ThresholdFinding | None = None
    extra_chunks: list[RetrievedChunk] = []
    if message_codes:
        codes, code_source = [c for c in message_codes if c in rules.priorities], CODE_FROM_MESSAGE
    else:
        finding = threshold_check(message, rules)
        symptom = None if finding else quick_reference_code(message, rules)
        if finding is not None:
            codes, code_source = ([finding.code] if finding.code else []), CODE_FROM_THRESHOLD
            extra_chunks += finding.chunks
        elif symptom is not None:
            codes, code_source = [symptom.value], CODE_FROM_QUICK_REFERENCE
            extra_chunks.append(symptom.chunk)
        else:
            codes, code_source = [], CODE_NONE

    priority_facts = {c: rules.priorities[c] for c in codes}
    if priority_facts:
        priority_fact = min(priority_facts.values(), key=lambda f: PRIORITY_ORDER.get(f.value, 9))
        priority, reason = priority_fact.value, REASON_DOCUMENTED
    else:
        priority_fact, priority, reason = None, UNKNOWN, REASON_NOT_DOCUMENTED
    # Required handling for every priority among the codes, highest first.
    handling_facts = {p: rules.handling[p] for p in sorted({f.value for f in priority_facts.values()},
                                                           key=lambda p: PRIORITY_ORDER.get(p, 9))
                      if p in rules.handling}
    handling = handling_facts.get(priority)
    procedures = {c: rules.procedures[c] for c in codes if c in rules.procedures}
    conditional = bool(finding and finding.conditional and codes)
    code_priorities = {c: f.value for c, f in priority_facts.items()}
    handling_per_priority = {p: f.value for p, f in handling_facts.items()}

    facts_text = "\n".join(key_fact_lines(codes, code_source, conditional, code_priorities,
                                          priority, handling_per_priority,
                                          finding.text if finding else None))
    query = message if not codes or message_codes else f"{message} {' '.join(codes)}"
    if codes or finding:
        summary = answer_question(query, retriever, llm, top_k, system_prompt=SUMMARY_PROMPT,
                                  facts=facts_text)
    else:  # no code: answered like a documentation question
        summary = answer_question(query, retriever, llm, top_k, system_prompt=SYSTEM_PROMPT)

    summary_text = summary.text if summary.found else NOT_FOUND_TEXT
    replaced = bool(codes) and summary.found and summary_contradicts(summary.text, priority)
    if replaced:
        logger.warning("Summary contradicts priority %s, replaced by the template: %r",
                       priority, summary.text)
        summary_text = template_summary(codes, rules)

    facts = ([priority_fact] if priority_fact else []) \
        + [f for c, f in priority_facts.items() if f is not priority_fact] \
        + list(handling_facts.values()) + list(procedures.values())
    fact_chunks = [f.chunk for f in facts] + extra_chunks
    sources = list(dict.fromkeys([Fact("", c).source for c in fact_chunks] + summary.sources))
    return TriageResult(
        message=message,
        error_codes=codes if codes else [c for c in message_codes],
        code_source=code_source,
        documented_priority=priority,
        reason=reason,
        required_handling=handling.value if handling else None,
        condition=finding.text if finding else None,
        summary=summary_text,
        procedures=procedures,
        sources=sources,
        summary_replaced=replaced,
        facts=facts + [Fact("", c) for c in extra_chunks],
        answer=summary,
        code_conditional=conditional,
        code_priorities=code_priorities,
        handling_per_priority=handling_per_priority,
    )


def rules_from_retriever(retriever: Retriever) -> Rules:
    return load_rules(chunks_of(retriever.ids, retriever.texts, retriever.metadatas))


def main() -> None:
    parser = argparse.ArgumentParser(description="Triage an incoming message.")
    parser.add_argument("message")
    args = parser.parse_args()

    retriever = open_retriever()
    result = triage(args.message, retriever, rules_from_retriever(retriever),
                    ollama_llm(load_settings()))
    print(result.text())
    print("\nSources:")
    for source in result.sources:
        print(f"- {source.document} ({source.file}), page {source.page}, section {source.section}")


if __name__ == "__main__":
    main()
