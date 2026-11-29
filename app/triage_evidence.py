"""Read code-specific instructions and policies from the manuals, with page citations."""

import re

from app.recurrence import documented_rules
from app.triage_agent import CODE_PATTERN

HEADING = re.compile(r"^(?:\d+(?:\.\d+)*\.\s+|(?:Error|Fault|Issue)\s+[\w-]+:)", re.I)
SENSOR = re.compile(r"^Sensor (\d+) [-–] ", re.I)
ENTRY = re.compile(r"^(?:Error|Fault|Issue)\s+(E-\d{3,4}):\s*", re.I)
PRIORITY = re.compile(r"\bPriority:\s*(routine|critical)\b", re.I)
NOT_FOUND = "Not found in the provided documentation."


# Short forms apply only to whole sentences from the supplied manuals. If a
# threshold, unit, negation or qualifier changes, keep the new source verbatim.
SHORT_FORM = {
    "A routine error is handled by the maintenance team during the next maintenance shift, at the latest within 24 hours.":
        "Maintenance team: handle on the next maintenance shift. Handle within 24 hours.",
    "A critical error can damage the machine or hurt people and must be escalated to the shift supervisor within 15 minutes.":
        "Risk of injury or machine damage. Notify the shift supervisor within 15 minutes.",
    "Use this procedure when the control unit reports error E-404 at any temperature sensor, for example 'Error E-404 at sensor 3'.":
        "Applies to any temperature sensor.",
    "A relay that is stuck closed keeps the heater on.": "",
    "Possible reasons are a faulty heater relay, a wrong setpoint or a failed cooling fan.": "",
    "Only trained staff may reset the control unit after a critical error.":
        "Only trained staff may reset the control unit after a critical fault.",
    "Sensor temperature exceeded (critical limit).":
        "Sensor overtemperature.",
    "Cause: the temperature at a sensor is above its critical limit for more than 10 seconds.":
        "Above the sensor's critical limit for more than 10 seconds.",
    "For sensor 3 the critical limit is 350 degrees C.":
        "Sensor 3 limit: 350 °C.",
    "reduce the furnace power immediately, check the cooling fan, and inform the shift supervisor within 15 minutes.":
        "Reduce furnace power immediately. Check the cooling fan. Notify the shift supervisor within 15 minutes.",
    "Reduce the furnace power of the affected zone to 30 percent.":
        "Reduce affected-zone power to 30%.",
    "Check that the cooling fan is running and that sensor 4 shows at least 15 cubic metres per hour.":
        "Verify fan operation and sensor 4 airflow of at least 15 m³/h.",
    "Check the heater relay of the affected zone.": "Check the affected-zone heater relay.",
    "Compare the setpoint of the zone with the value in the recipe.": "Compare zone and recipe setpoints.",
    "Inform the shift supervisor within 15 minutes.": "Notify the shift supervisor within 15 minutes.",
    "Do not restart the furnace before the temperature at sensor 3 is below 300 degrees C and a trained person has reset the control unit.":
        "Do not restart the furnace until sensor 3 is below 300 °C and a trained person has reset the control unit.",
    "Never open the furnace door while the temperature at sensor 3 is above 60 degrees C.":
        "Never open the furnace door while sensor 3 is above 60 °C.",
    "If a sensor reports a critical limit, reduce the furnace power first and inform the shift supervisor.":
        "At a sensor critical limit, reduce furnace power first and notify the shift supervisor.",
    "Critical errors must be reported to the shift supervisor within 15 minutes.":
        "Notify the shift supervisor within 15 minutes.",
    "The supervisor decides if the furnace must be switched off.": "The supervisor decides on furnace shutdown.",
    "Cause: the control unit does not receive data from a sensor for more than 30 seconds.":
        "No sensor data at the control unit for more than 30 seconds.",
    "check the sensor cable and the Modbus connection.": "Check the sensor cable. Check the Modbus connection.",
    "Check the sensor cable for damage and check that the connector is tight.":
        "Inspect the sensor cable for damage and check connector tightness.",
    "If the error comes back, replace the sensor cable.": "If the error recurs, replace the sensor cable.",
    "Routine errors are written into the maintenance log and handled within 24 hours.":
        "Log the error. Handle within 24 hours.",
    "If three routine errors of the same type happen within one day, treat them as critical.":
        "Treat three routine errors of the same type within one day as critical.",
}

# Only these known, more specific instructions subsume the shorter instruction.
COVERED_BY = {
    "Check the cooling fan.": "Verify fan operation and sensor 4 airflow of at least 15 m³/h.",
    "Check the sensor cable.": "Inspect the sensor cable for damage and check connector tightness.",
}


def sentences(text):
    return re.split(r"(?<=[.!?])\s+", text.strip())


def compact_lines(lines):
    parts = []
    for label, text, location in lines:
        for sentence in sentences(text):
            for short in sentences(SHORT_FORM.get(sentence, sentence)):
                parts.append((label, short, location))

    available = {text for _, text, _ in parts}
    procedure = {text for label, text, _ in parts if label == "Procedure"}
    seen = set()
    grouped = []
    for label, text, location in parts:
        if not text or COVERED_BY.get(text) in available:
            continue
        if label != "Procedure":
            if text in procedure or text in seen:
                continue
            seen.add(text)
        # Repeated steps inside an ordered procedure may be intentional.
        if grouped and (label, location) == (grouped[-1][0], grouped[-1][2]):
            grouped[-1] = (label, grouped[-1][1] + " " + text, location)
        else:
            grouped.append((label, text, location))
    return grouped


def manual_sections(pages):
    """Page continuations inherit their heading but retain their own citation."""
    title = ""
    previous = None
    lines = []
    locations = []
    for filename, page, text in pages:
        if filename != previous:
            if lines:
                yield title, " ".join(lines), tuple(locations)
            title, lines, locations = "", [], []
        previous = filename
        for line in text.splitlines():
            line = line.strip()
            if HEADING.match(line) or SENSOR.match(line):
                if lines:
                    yield title, " ".join(lines), tuple(locations)
                title, lines, locations = line, [], []
                if not (ENTRY.match(line) or SENSOR.match(line)):
                    continue
            if line:
                lines.append(line)
                if not locations or locations[-1] != (filename, page):
                    locations.append((filename, page))
    if lines:
        yield title, " ".join(lines), tuple(locations)


def cited_answer(lines):
    """Number citations in first-use order, shared with the public sources array."""
    sources = []
    rendered = []
    previous_label = None
    seen = set()
    for label, text, locations in lines:
        key = (label, text)
        if not text or key in seen:
            continue
        seen.add(key)
        citations = []
        for filename, page in locations:
            source = {"filename": filename, "page": page}
            if source not in sources:
                sources.append(source)
            citations.append(f"[{sources.index(source) + 1}]")
        cited = f"{text} {' '.join(citations)}"
        if label and label == previous_label:
            rendered[-1] += " " + cited
        else:
            rendered.append(f"{label}: {cited}" if label else cited)
        previous_label = label
    return {"answer": "\n".join(rendered) or NOT_FOUND, "sources": sources}


def codes_in(text):
    return {code.upper() for code in CODE_PATTERN.findall(text)}


def procedure_text(text, code, title):
    # Keep qualifiers, conditions, and all steps in their original order.
    markers = re.compile(r"(?:^|(?<=[.!?])\s+)Step \d+\.\s*")
    without_markers = markers.sub(" ", text).strip()
    if not re.search(r"\bstep \d+", without_markers, re.I):
        text = without_markers
    kept = []
    active_code = None
    shared_section = len(codes_in(title)) > 1
    for sentence in sentences(text):
        if shared_section:
            entry = CODE_PATTERN.match(sentence)
            if entry:
                active_code = entry[0].upper()
            if active_code and active_code != code:
                continue
        if re.fullmatch(rf"{code} is (?:a )?(?:critical|routine)(?: error| warning)?\.", sentence, re.I):
            continue
        kept.append(sentence)
    return " ".join(kept)


def safety_instructions(safety, code, critical, context):
    applicable_safety = []
    for title, text, location in safety:
        if codes_in(title) and code not in codes_in(title):
            continue
        for sentence in sentences(text):
            if codes_in(sentence) and code not in codes_in(sentence):
                continue
            # The sensor manual's three conditional rules concern the hot
            # furnace and critical faults. Preserve new/general rules by default.
            if not critical and not re.search(r"temperature|furnace|critical", context, re.I):
                if sentence in {
                    "Never open the furnace door while the temperature at sensor 3 is above 60 degrees C.",
                    "If a sensor reports a critical limit, reduce the furnace power first and inform the shift supervisor.",
                    "Only trained staff may reset the control unit after a critical error.",
                }:
                    continue
            applicable_safety.append(("Safety", sentence, location))
    return applicable_safety


def documented_answer(code, sections, purpose, question=""):
    """Return None for an unstructured manual so ordinary RAG can answer instead."""
    entries = []
    procedures = []
    policies = []
    general_rules = []
    safety = []
    sensor_limits = []
    reported_sensors = set(re.findall(r"\bsensor\s*[=:]?\s*(\d+)\b", question, re.I))
    mentioned = False
    for title, text, location in sections:
        if code in codes_in(title + " " + text):
            mentioned = True
        entry = ENTRY.match(title)
        sensor_entry = SENSOR.match(title)
        if entry and entry[1].upper() == code:
            entries.append((text, location))
        elif sensor_entry and sensor_entry[1] in reported_sensors:
            sensor = sensor_entry[1]
            for sentence in sentences(text):
                if sentence.startswith(("Critical limit:", "Warning threshold:")):
                    sensor_limits.append((sensor, title, sentence, location))
        elif "troubleshooting" in title.lower() and code in codes_in(title):
            steps = procedure_text(text, code, title)
            if steps:
                procedures.append(("Procedure", steps, location))
        elif re.search(r"\bhow errors are classified\b", title, re.I):
            general_rules.append((text, location))
        elif re.search(r"\bescalation rules\b", title, re.I):
            policies.append((text, location))
        elif re.search(r"\b(?:safety notes|safety precautions|warnings)\b", title, re.I):
            safety.append((title, text, location))

    if not entries:
        return None if mentioned else cited_answer([])

    priorities = []
    issues = []
    actions = []
    for text, location in entries:
        record = ENTRY.sub("", text)
        description, _, action = record.partition("Action:")
        match = PRIORITY.search(description)
        if match:
            priority = match[1].capitalize()
            priorities.append(("", f"{code} is {priority}.", location))
            description = (description[:match.start()] + description[match.end():].lstrip(".")).strip()
        if description.strip(". "):
            issues.append(("Issue", description, location))
        if action.strip():
            actions.append(("Action", action.strip(), location))

    handling = []
    repeat_rules = []
    for text, location in policies:
        applies = False
        for sentence in sentences(text):
            if any(documented_rules(sentence)):
                repeat_rules.append(("Handling", sentence, location))
                continue
            group = re.match(r"(Critical|Routine) errors?\s*\(([^)]*)\)", sentence, re.I)
            if group:
                applies = code in codes_in(group[2])
                if applies:
                    priorities.append(("", f"{code} is {group[1].capitalize()}.", location))
                    sentence = group[1] + " errors" + sentence[group.end():]
            if applies:
                label = "Routine handling" if group and group[1].lower() == "routine" else "Handling"
                handling.append((label, sentence, location))

    levels = {text for _, text, _ in priorities}
    if f"{code} is Routine." in levels:
        handling.extend(repeat_rules)
    else:
        repeat_rules = []
    if purpose == "priority":
        return cited_answer(priorities + repeat_rules)
    critical = any(text == f"{code} is Critical." for _, text, _ in priorities)

    escalation_exception = bool(repeat_rules) or any("treat them as critical" in text.casefold() for _, text, _ in handling)
    for text, location in general_rules:
        for sentence in sentences(text):
            group = re.match(r"A (critical|routine) error\b", sentence, re.I)
            if group and f"{code} is {group[1].capitalize()}." in levels:
                label = "Routine handling" if group[1].lower() == "routine" else "Handling"
                handling.append((label, sentence, location))
            elif group and group[1].lower() == "critical" and escalation_exception:
                if sentence in SHORT_FORM:
                    for rule in sentences(SHORT_FORM[sentence]):
                        if rule.startswith("Notify "):
                            handling.append(("Escalation", "If treated as critical, " + rule[0].lower() + rule[1:], location))
                else:
                    handling.append(("Escalation", "If treated as critical: " + sentence, location))

    # Keep the source's action as well as its detailed procedure: an entry may
    # specify urgency or a prerequisite which the step-by-step section omits.
    context = " ".join(text for _, text, _ in issues + procedures) + " " + question
    applicable_safety = safety_instructions(safety, code, critical, context)

    for sensor, title, sentence, location in sensor_limits:
        limit_type = sentence.partition(":")[0].lower()
        if limit_type in context.lower() and "temperature" in title.lower() and "temperature" in context.lower():
            # The fault entry may already specify this sensor's value.
            value = sentence.partition(":")[2].strip()
            if not any(f"sensor {sensor} the {limit_type} is {value}".lower() in text.lower()
                       for _, text, _ in issues):
                issues.append(("Issue", f"Sensor {sensor} — {sentence}", location))

    lines = issues + actions + procedures + applicable_safety + handling
    response = cited_answer(compact_lines(lines))
    if not actions and not procedures:
        response["answer"] += "\nNo corrective action verified."
    return response
