"""Numbers with units in free text (answers, excerpts, incoming messages).

Spaces between number and unit and trailing zeros are ignored ("30%" = "30 %",
"22.0 V" = "22 V"); unit spellings are normalised ("15 minutes" = "15 min").
"""

import re

# Longer units first, so "mm/s" is not read as "mm".
UNITS = {
    "m³/h": "m³/h", "m3/h": "m³/h", "mm/s": "mm/s", "m/min": "m/min",
    "ma": "mA", "°c": "°C", "kw": "kW", "hz": "Hz", "kg": "kg", "mm": "mm",
    "seconds": "s", "second": "s", "sec": "s", "s": "s",
    "minutes": "min", "minute": "min", "min": "min",
    "hours": "h", "hour": "h", "h": "h",
    "days": "day", "day": "day", "months": "month", "month": "month",
    "years": "year", "year": "year", "v": "V", "%": "%", "m": "m",
}
NUMBER_WITH_UNIT = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*("
    + "|".join(re.escape(unit) for unit in UNITS)
    + r")(?![\w/³])",
    re.IGNORECASE,
)

# Comparison words directly before a number in a message: the value is a bound.
RELATION_WORDS = {
    "below": "<", "under": "<", "less than": "<", "lower than": "<", "<": "<",
    "above": ">", "over": ">", "more than": ">", "higher than": ">", "greater than": ">", ">": ">",
}
RELATION_BEFORE = re.compile(
    r"((?<!\w)(?:" + "|".join(re.escape(w) for w in RELATION_WORDS if w not in "<>")
    + r")|[<>])\s*$",
    re.IGNORECASE,
)

# Units of time, with their length in seconds (for durations in messages).
SECONDS_PER_UNIT = {"s": 1, "min": 60, "h": 3600}
TIME_UNITS = {"s", "min", "h", "day", "month", "year"}


def values_with_units(text: str) -> list[tuple[float, str]]:
    """(value, normalised unit) pairs, e.g. "8 mm/s for 20 seconds" -> [(8.0, "mm/s"), (20.0, "s")]."""
    return [(float(value), UNITS[unit.lower()]) for value, unit in NUMBER_WITH_UNIT.findall(text)]


def values_with_relations(text: str) -> list[tuple[str, float, str]]:
    """(relation, value, unit) triples; the relation is "<" or ">" when a comparison
    word stands directly before the number ("below 15 m³/h" -> ("<", 15.0, "m³/h")),
    otherwise "=". Used for values in incoming messages, which may be bounds."""
    result = []
    for match in NUMBER_WITH_UNIT.finditer(text):
        before = RELATION_BEFORE.search(text[:match.start()])
        relation = RELATION_WORDS[before.group(1).lower()] if before else "="
        result.append((relation, float(match.group(1)), UNITS[match.group(2).lower()]))
    return result


def numbers_with_units(text: str) -> list[str]:
    """Normalised "value unit" strings, e.g. "30 %" -> "30 %", "22.0 V" -> "22 V"."""
    return [f"{value:g} {unit}" for value, unit in values_with_units(text)]


