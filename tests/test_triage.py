import re
import unittest
from importlib.util import find_spec
from unittest.mock import patch

from app import rag_answer
from app.triage_agent import triage_message

# Small manual excerpts in the same heading/page layout as the shipped PDFs.
PAGES = (
    ("codes.pdf", 1, """1. How errors are classified
A critical error can damage the machine or hurt people and must be escalated to the shift supervisor within 15 minutes. A routine error is handled by the maintenance team during the next maintenance shift, at the latest within 24 hours.
2. Error codes
Error E-404: Sensor temperature exceeded (critical limit). Cause: the temperature at a sensor is above its critical limit for more than 10 seconds. For sensor 3 the critical limit is 350 degrees C. Priority: critical. Action: reduce the furnace power immediately, check the cooling fan, and inform the shift supervisor within 15 minutes.
Error E-102: Communication timeout. Cause: the control unit does not receive data from a sensor for more than 30 seconds. Priority: routine. Action: check the sensor cable and the Modbus connection."""),
    ("manual.pdf", 1, "5. Safety notes"),
    ("manual.pdf", 2, """Never open the furnace door while the temperature at sensor 3 is above 60 degrees C.
Only trained staff may reset the control unit after a critical error."""),
    ("guide.pdf", 1, """1. Troubleshooting E-404: sensor temperature exceeded
Step 1. Reduce the furnace power of the affected zone to 30 percent. Step 2. Check that the cooling fan is running and that sensor 4 shows at least 15 cubic metres per hour. Step 3. Check the heater relay of the affected zone. Step 4. Compare the setpoint of the zone with the value in the recipe. Step 5. Inform the shift supervisor within 15 minutes. Step 6. Do not restart the furnace before
the temperature at sensor 3 is below 300 degrees C and a trained person has reset the control unit.
2. Troubleshooting E-102: communication timeout
Check the sensor cable for damage and check that the connector is tight. Restart the Modbus connection from the display menu. If the error comes back, replace the sensor cable. E-102 is routine."""),
    ("guide.pdf", 2, """7. Escalation rules
Critical errors (E-301, E-404, E-502) must be reported to the shift supervisor within 15 minutes. The supervisor decides if the furnace must be switched off. Routine errors (E-101, E-102) are written into the maintenance log and handled within 24 hours. If three routine errors of the same type happen within one day, treat them as critical."""),
)


def triage(message, pages=PAGES):
    with patch.object(rag_answer, "pdf_pages", side_effect=lambda: iter(pages)):
        return rag_answer.run_triage(message)


class TriageTests(unittest.TestCase):
    def test_e404_critical_handoff_and_citations(self):
        result = triage("E-404 at sensor 3")
        self.assertEqual((result["priority"], result["routing"]), ("Critical", "urgent_escalation"))
        self.assertTrue(result["escalation_required"])
        payload = result["forward_payload"]
        self.assertEqual((payload["recipient"], payload["deadline_minutes"]), ("shift supervisor", 15))
        self.assertEqual(payload["message"], result["incoming_message"])
        self.assertEqual(payload["status"], "prepared_not_sent")
        self.assertEqual(payload["sources"], result["sources"])
        self.assertLess(len(payload["proposed_solution"]), len(result["answer"]))
        for text in (result["answer"], payload["proposed_solution"]):
            for fact in ("more than 10 seconds", "350 °C", "immediately", "30%", "at least 15 m³/h",
                         "heater relay", "setpoints", "Do not restart", "below 300 °C",
                         "trained person has reset", "Never open", "above 60 °C", "supervisor decides"):
                self.assertIn(fact, text)
        self.assertEqual(result["answer"].count("within 15 minutes"), 1)
        self.assertNotIn("within 15 minutes", payload["proposed_solution"])
        for line in result["answer"].splitlines():
            refs = re.findall(r"\[(\d+)\]", line)
            self.assertTrue(refs, line)
            for ref in refs:
                source = result["sources"][int(ref) - 1]
                if line.startswith("Safety:"):
                    self.assertEqual(source, {"filename": "manual.pdf", "page": 2})
                if "Do not restart" in line:
                    self.assertEqual(source, {"filename": "guide.pdf", "page": 1})

    def test_e102_routine(self):
        result = triage("e-102")
        self.assertEqual((result["priority"], result["routing"]), ("Routine", "routine_queue"))
        self.assertFalse(result["escalation_required"])
        self.assertNotIn("forward_payload", result)
        answer = result["answer"]
        for fact in ("more than 30 seconds", "cable for damage", "connector tightness",
                     "Restart the Modbus connection from the display menu", "If the error recurs",
                     "replace the sensor cable", "Log the error", "24 hours", "next maintenance shift",
                     "three routine errors of the same type within one day",
                     "If treated as critical, notify the shift supervisor within 15 minutes"):
            self.assertIn(fact, answer)
        self.assertEqual(answer.count("24 hours"), 1)
        self.assertNotIn("furnace", answer)
        self.assertNotIn("E-404", answer)

    def test_e999_has_no_borrowed_instruction_or_source(self):
        result = triage("What should I do for E-999?")
        self.assertEqual(result["error_code"], "E-999")
        self.assertEqual((result["priority"], result["routing"]), ("Unknown", "manual_review"))
        self.assertEqual(result["answer"], "Not found in the provided documentation.")
        self.assertEqual(result["sources"], [])
        self.assertNotIn("forward_payload", result)

    def test_missing_action_and_deadline_are_not_invented(self):
        result = triage("E-404", [("codes.pdf", 1, "Error E-404: Overtemperature. Priority: critical.")])
        self.assertEqual(result["priority"], "Critical")
        self.assertIn("No corrective action verified.", result["answer"])
        self.assertIsNone(result["forward_payload"]["recipient"])
        self.assertIsNone(result["forward_payload"]["deadline_minutes"])

    def test_conflicting_documented_priorities_require_review(self):
        pages = PAGES + (("revised.pdf", 3, "Error E-404: Overtemperature. Priority: routine."),)
        self.assertEqual(triage("E-404", pages)["routing"], "manual_review")

    def test_new_limits_and_cross_page_negation_keep_both_citations(self):
        pages = (
            ("codes.pdf", 1, "Error E-404: Overtemperature. Priority: critical."),
            ("guide.pdf", 4, "1. Troubleshooting E-404: restart\nDo not"),
            ("guide.pdf", 5, "restart before the display reads below 287 degrees C."),
        )
        result = triage("E-404", pages)
        self.assertIn("Do not restart before the display reads below 287 degrees C. [2] [3]", result["answer"])
        self.assertNotIn("300", result["answer"])
        self.assertEqual(result["sources"][1:], [{"filename": "guide.pdf", "page": n} for n in (4, 5)])

    def test_free_form_answer_keeps_full_source_negation_and_limits(self):
        sentence = "Do not restart the furnace until sensor 3 is below 300 degrees C and the control unit has been reset."
        passages = [{"text": sentence, "source": "guide.pdf", "page": 2}]
        model_claim = {"text": "Restart immediately, above 300 degrees C.", "quote": "restart the furnace", "source": 9}
        with patch.object(rag_answer, "retrieve_context", return_value=passages), \
             patch.object(rag_answer, "call_llm", return_value={"found": True, "claims": [model_claim] * 2}) as llm:
            result = rag_answer.run_rag("When can I restart?")
        self.assertEqual(result, {"answer": sentence + " [1]", "sources": [{"filename": "guide.pdf", "page": 2}]})
        self.assertEqual(llm.call_count, 1)

    def test_preserve_required_recheck_in_order(self):
        pages = (("codes.pdf", 1, "Error E-102: Timeout. Priority: routine."),
                 ("guide.pdf", 1, "1. Troubleshooting E-102: timeout\n"
                  "Check the connection. Restart the interface. Check the connection."))
        self.assertIn("Check the connection. Restart the interface. Check the connection.",
                      triage("E-102", pages)["answer"])

    def test_unsupported_quote_and_incomplete_page_boundary_abstain(self):
        passage = {"text": "restart the furnace.", "starts_mid_sentence": True}
        for quote in ("restart the furnace", "Restart after five minutes."):
            claim = {"text": "Restart the furnace.", "quote": quote, "source": 1}
            self.assertEqual(rag_answer.validate_claims([claim], [passage]), [])

    def test_ambiguous_restart_fragment_is_rejected(self):
        passages = [{"text": "Restart the conveyor after inspection."},
                    {"text": "Do not restart the conveyor after inspection."}]
        claim = {"text": "Restart now.", "quote": "restart the conveyor", "source": 1}
        self.assertFalse(rag_answer.validate_claims([claim], passages))

    def test_sensor_specific_limit_and_routine_safety(self):
        extra = ("more.pdf", 1, "2. Sensor list\nSensor 2 - Heating zone A temperature. Critical limit: 280 degrees C.\n"
                 "3. Warnings\nFor E-102, do not disconnect the cable under load.")
        self.assertIn("Sensor 2 — Critical limit: 280 degrees C.", triage("E-404 at sensor=2", PAGES + (extra,))["answer"])
        self.assertIn("do not disconnect the cable under load", triage("E-102", PAGES + (extra,))["answer"])

    def test_conflicting_or_negated_deadlines_are_not_forwarded(self):
        for rule in ("Do not notify the shift supervisor within 15 minutes.",
                     "Notify the shift supervisor within 15 minutes. Notify the shift supervisor within 30 minutes."):
            pages = [("codes.pdf", 1, "Error E-404: Overtemperature. Priority: critical. Action: " + rule)]
            payload = triage("E-404", pages)["forward_payload"]
            self.assertIsNone(payload["deadline_minutes"])
            self.assertIn(rule, payload["proposed_solution"])
            if rule.startswith("Do not"):
                self.assertIsNone(payload["recipient"])

    @unittest.skipUnless(find_spec("fastapi") and find_spec("httpx"), "FastAPI and httpx required")
    def test_http_contract(self):
        from fastapi.testclient import TestClient
        from app.api import app

        with patch.object(rag_answer, "pdf_pages", side_effect=lambda: iter(PAGES)), TestClient(app) as client:
            for code in ("E-404", "E-102", "E-999"):
                response = client.post("/triage", json={"message": code})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), triage(code))
            response = client.post("/query?purpose=priority", json={"question": "Priority of E-404?"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(set(response.json()), {"answer", "sources"})

    def test_legacy_query_callback_and_free_form_handoff(self):
        responses = [
            {"answer": "Do not restart before inspection.", "sources": [{"filename": "guide.pdf", "page": 1}]},
            {"answer": "E-404 is critical.", "sources": [{"filename": "codes.pdf", "page": 1}]},
        ]
        result = triage_message("E-404", rag_query=lambda q: responses.pop(0))
        self.assertEqual(result["forward_payload"]["proposed_solution"], result["answer"])


if __name__ == "__main__":
    unittest.main()
