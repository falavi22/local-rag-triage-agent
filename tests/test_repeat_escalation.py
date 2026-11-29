"""Regression tests for the incident override, through the /triage service function."""

from app.triage_agent import triage_message
from tests.test_triage import PAGES, triage


def test_live_report_promotes_and_prepares_the_critical_handoff():
    message = "Error E-102 occurred three times within one day."
    result = triage(message)

    assert result["priority"] == "Critical"
    assert result["routing"] == "urgent_escalation"
    assert result["escalation_required"] is True
    payload = result["forward_payload"]
    assert (payload["recipient"], payload["deadline_minutes"]) == ("shift supervisor", 15)
    assert (payload["message"], payload["status"]) == (message, "prepared_not_sent")
    assert "Notify the shift supervisor within 15 minutes." in result["answer"]
    assert "next maintenance shift" not in result["answer"]
    assert "Handle within 24 hours" not in payload["proposed_solution"]
    assert "replace the sensor cable" in payload["proposed_solution"]
    source = result["sources"].index({"filename": "guide.pdf", "page": 2}) + 1
    assert f"within one day as critical. [{source}]" in result["answer"]


def test_equivalent_counts_and_windows():
    reports = (
        "E-102 was reported 3 times within 24 hours.",
        "E-102 occurred four times in the last twelve hours.",
        "Three occurrences of E-102 today.",
        "E-102 happened 5 times in a single day.",
        "E-102 occurred for the third time today.",
        "Three E-102 errors within one day.",
        "E-102 occurred three times in the past 24h.",
    )
    for report in reports:
        assert triage(report)["priority"] == "Critical", report


def test_threshold_requires_affirmative_count_and_window_for_the_same_fault():
    reports = (
        "E-102",
        "E-102 occurred twice within one day.",
        "E-102 occurred three times.",
        "E-102 occurred three times over two days.",
        "If E-102 occurred three times within one day, what should I do?",
        "Did E-102 occur three times today?",
        "E-102 did not occur three times within one day.",
        "Fewer than three occurrences of E-102 today.",
        "E-102 occurred once today. The technician checked the connector three times today.",
        "E-102. The manual says: If three routine errors of the same type happen within one day, treat them as critical.",
    )
    for report in reports:
        result = triage(report)
        assert result["priority"] == "Routine", report
        assert result["routing"] == "routine_queue", report
        assert result["escalation_required"] is False, report
        assert "forward_payload" not in result, report


def test_rule_applies_to_other_documented_routine_codes():
    pages = PAGES + (("other.pdf", 1, "Error E-101: Voltage fault. Priority: routine."),)
    assert triage("E-101 occurred three times today.", pages)["priority"] == "Critical"
    assert triage("E-101 occurred once today.", pages)["priority"] == "Routine"


def test_threshold_and_duration_come_from_the_manual():
    pages = [(filename, page, text.replace("three routine errors", "four routine errors")
                                 .replace("within one day", "within six hours"))
             for filename, page, text in PAGES]
    assert triage("E-102 occurred three times in six hours.", pages)["priority"] == "Routine"
    assert triage("E-102 occurred four times in seven hours.", pages)["priority"] == "Routine"
    assert triage("E-102 occurred four times in six hours.", pages)["priority"] == "Critical"


def test_removed_or_qualified_rule_cannot_trigger_promotion():
    rule = "If three routine errors of the same type happen within one day, treat them as critical."
    for replacement in ("", rule[:-1] + " only after a supervisor confirms the count."):
        pages = [(name, page, text.replace(rule, replacement)) for name, page, text in PAGES]
        assert triage("E-102 occurred three times today.", pages)["priority"] == "Routine"


def test_unsourced_rule_cannot_override_a_verified_priority():
    result = triage_message(
        "E-102 occurred three times today.",
        rag_query=lambda _: {"answer": "Treat three routine errors of the same type within one day as critical.",
                             "sources": []},
        classification_query=lambda _: {"answer": "E-102 is Routine.",
                                        "sources": [{"filename": "codes.pdf", "page": 1}]},
    )
    assert result["priority"] == "Routine"


def test_unknown_mixed_and_already_critical_codes_keep_their_routes():
    for report in ("E-999 occurred three times today.", "E-102 and E-404 occurred three times today."):
        if "and" in report:
            # Several codes use the generic RAG path. Supply a verified reply
            # so this routing test runs independently of embedding services.
            result = triage_message(report, rag_query=lambda _: {
                "answer": "Treat three routine errors of the same type within one day as critical.",
                "sources": [{"filename": "guide.pdf", "page": 2}],
            })
        else:
            result = triage(report)
        assert (result["priority"], result["routing"]) == ("Unknown", "manual_review")
    assert triage("E-404 occurred once today.")["routing"] == "urgent_escalation"
