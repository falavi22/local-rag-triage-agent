"""Static tests for Step 7 – the n8n workflow (n8n/triage-workflow.portable.json).

They check the routing rules without running n8n: the workflow calls /query,
routes on routing_priority only, sends everything that is not Routine or
Critical (including API errors) to manual review, records the email result,
and always answers the webhook with the route and the API result.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

N8N_DIR = Path(__file__).resolve().parent.parent / "n8n"
WORKFLOW = json.loads((N8N_DIR / "triage-workflow.portable.json").read_text(encoding="utf-8"))
CREDENTIALS = json.loads((N8N_DIR / "mailpit-smtp-credential.json").read_text(encoding="utf-8"))
START_SCRIPT = (N8N_DIR / "start-n8n.sh").read_text(encoding="utf-8")
NODES = {node["name"]: node for node in WORKFLOW["nodes"]}
RESPOND = "Respond with route and result"
MANUAL_REVIEW = "Prepare manual review"
RESPONSE_FIELDS = {"route", "workflow_status", "notification_status", "result", "error"}


def outputs(name: str) -> list[list[str]]:
    """Target node names per output of a node."""
    return [[c["node"] for c in output] for output in WORKFLOW["connections"].get(name, {}).get("main", [])]


def of_type(type_: str) -> list[dict]:
    return [n for n in WORKFLOW["nodes"] if n["type"] == f"n8n-nodes-base.{type_}"]


def assignments(name: str) -> dict[str, str]:
    return {a["name"]: a["value"] for a in NODES[name]["parameters"]["assignments"]["assignments"]}


def test_calls_query_with_the_message() -> None:
    [http] = of_type("httpRequest")
    assert http["parameters"]["url"] == "http://rag-api-v2:8000/query"
    assert http["parameters"]["bodyParameters"]["parameters"] == [
        {"name": "question", "value": "={{ $json.body.message }}"}]
    assert http["parameters"]["options"]["timeout"] >= 300000  # slow CPU-only hardware


def test_api_error_goes_to_manual_review() -> None:
    assert NODES["Query RAG API"]["onError"] == "continueErrorOutput"
    assert outputs("Query RAG API") == [["Route by routing priority"], [MANUAL_REVIEW]]
    assert "api_error" in assignments(MANUAL_REVIEW)["workflow_status"]


def test_switch_routes_on_routing_priority_only() -> None:
    [switch] = of_type("switch")
    rules = switch["parameters"]["rules"]["values"]
    assert [r["outputKey"] for r in rules] == ["Routine", "Critical"]
    for rule in rules:
        [condition] = rule["conditions"]["conditions"]
        assert condition["leftValue"] == "={{ $json.routing_priority }}"
        assert condition["operator"]["operation"] == "equals"
        assert rule["conditions"]["options"]["caseSensitive"] is True
    assert switch["parameters"]["options"]["fallbackOutput"] == "extra"  # third output: fallback
    assert outputs(switch["name"]) == [["Prepare routine ticket"], ["Prepare critical escalation"],
                                       [MANUAL_REVIEW]]


def test_no_node_reads_the_answer_text_for_routing() -> None:
    for node in of_type("switch") + of_type("if"):
        assert "answer" not in json.dumps(node["parameters"])


@pytest.mark.parametrize(("prepare", "route", "email"), [
    ("Prepare routine ticket", "routine", "Email maintenance team"),
    ("Prepare critical escalation", "critical", "Email shift supervisor"),
    (MANUAL_REVIEW, "manual_review", "Email support desk"),
])
def test_each_branch_emails_and_records_the_result(prepare: str, route: str, email: str) -> None:
    assert assignments(prepare)["route"] == route
    assert outputs(prepare) == [[email]]
    assert NODES[email]["onError"] == "continueErrorOutput"
    sent, failed = outputs(email)
    for [mark], status in ((sent, "sent"), (failed, "failed")):
        fields = assignments(mark)
        assert set(fields) == RESPONSE_FIELDS
        assert fields["notification_status"] == status
        assert f"$('{prepare}')" in fields["route"]
        assert outputs(mark) == [[RESPOND]]


def test_every_path_ends_in_the_webhook_response() -> None:
    [webhook] = of_type("webhook")
    assert webhook["parameters"]["responseMode"] == "responseNode"
    seen, stack, leaves = set(), [webhook["name"]], set()
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        targets = [t for output in outputs(name) for t in output]
        if not targets:
            leaves.add(name)
        stack += targets
    assert leaves == {RESPOND} and seen == set(NODES)  # every node reachable, one end
    assert NODES[RESPOND]["parameters"]["respondWith"] == "firstIncomingItem"


def test_no_data_table_and_descriptive_names() -> None:
    assert not of_type("dataTable")
    defaults = re.compile(r"^(Webhook|HTTP Request|Switch|Edit Fields|Send an Email|Respond to Webhook"
                          r"|Insert row|Update row\(s\))\d*$")
    assert not [name for name in NODES if defaults.match(name) or re.search(r"\d$", name)]


def test_emails_are_local_only() -> None:
    [credential] = CREDENTIALS
    assert credential["type"] == "smtp" and credential["data"]["host"] == "mailpit"
    assert credential["data"]["port"] == 1025
    for email in of_type("emailSend"):
        assert email["credentials"]["smtp"] == {"id": credential["id"], "name": credential["name"]}
    addresses = re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", json.dumps(WORKFLOW))
    assert addresses and all(a.endswith("@triage.local") for a in addresses)


def test_start_script_imports_credential_and_workflow() -> None:
    assert "import:credentials --input=/workflows/mailpit-smtp-credential.json" in START_SCRIPT
    assert "import:workflow --input=/workflows/triage-workflow.portable.json" in START_SCRIPT
    assert f'WORKFLOW_ID="{WORKFLOW["id"]}"' in START_SCRIPT
    assert START_SCRIPT.rstrip().endswith("exec n8n start")


def expressions() -> list[str]:
    """The JavaScript inside every {{ ... }} of the workflow."""
    found: list[str] = []

    def walk(value) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and value.startswith("="):
            found.extend(re.findall(r"\{\{(.*?)\}\}", value, re.DOTALL))

    walk(WORKFLOW["nodes"])
    return found


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_expressions_are_valid_javascript() -> None:
    script = ("const exprs = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
              "for (const e of exprs) { try { new Function('$json', '$', 'return (' + e + ');'); }"
              " catch (err) { console.log(err.message + ' in: ' + e); process.exitCode = 1; } }")
    result = subprocess.run(["node", "-e", script], input=json.dumps(expressions()),
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout


# --- email texts --------------------------------------------------------------

PREPARE = ["Prepare routine ticket", "Prepare critical escalation", MANUAL_REVIEW]
SOURCE = {"document": "Troubleshooting Guide", "filename": "troubleshooting.pdf", "page": 2,
          "section": "4.2 E-404"}
RESULT = {"answer": "Error code: E-404\nRequired handling: Report within 15 minutes.",
          "routing_reason": "documented priority of E-404", "sources": [SOURCE]}


def render(template: str, item: dict) -> str:
    """The email text n8n would build: each {{ ... }} evaluated with $json = item."""
    script = ("const [t, json] = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
              "const $ = () => ({first: () => ({json: {body: {message: 'MSG'}}})});"
              "process.stdout.write(t.slice(1).replace(/\\{\\{(.*?)\\}\\}/gs,"
              " (m, e) => String(new Function('$json', '$', 'return (' + e + ');')(json, $))));")
    result = subprocess.run(["node", "-e", script], input=json.dumps([template, item]),
                            capture_output=True, text=True, check=True)
    return result.stdout


def test_emails_have_no_n8n_footer() -> None:
    for email in of_type("emailSend"):
        assert email["parameters"]["options"] == {"appendAttribution": False}


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
@pytest.mark.parametrize("prepare", PREPARE)
def test_email_text(prepare: str) -> None:
    template = assignments(prepare)["email_text"]
    text = render(template, RESULT)
    assert text.count("Required handling") == 1  # only in the API answer
    assert "Sources:\n- Troubleshooting Guide (troubleshooting.pdf), page 2, section 4.2 E-404" in text
    assert "Sources" not in render(template, {**RESULT, "sources": []})


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_manual_review_email_states_only_the_actual_reason() -> None:
    template = assignments(MANUAL_REVIEW)["email_text"]
    first_line = render(template, {**RESULT, "routing_reason": "value contradicts E-403"}).splitlines()[0]
    assert first_line == "Manual review required: value contradicts E-403."
    api_error = render(template, {"error": "connect ECONNREFUSED"})
    assert api_error.splitlines()[0] == "Manual review required: RAG API error: connect ECONNREFUSED."
    assert "Sources" not in api_error and "undefined" not in api_error
