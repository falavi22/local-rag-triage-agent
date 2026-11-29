"""Match a reported repeat fault to the count and time window in a cited policy."""

import re

_SMALL = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_VALUES = {word: n for n, word in enumerate(_SMALL)}
_VALUES.update({word: n * 10 for n, word in enumerate(_TENS, 2)})
_VALUES.update({"a": 1, "an": 1})
_ORDINALS = dict(zip("first second third fourth fifth sixth seventh eighth ninth tenth".split(), range(1, 11)))
_NUMBER = (rf"(?:\d{{1,8}}|(?:{'|'.join(_TENS)})(?:[- ](?:{'|'.join(_SMALL[1:10])}))?"
           rf"|{'|'.join(_SMALL)}|an?)")
_DURATION = rf"(?P<span>{_NUMBER})[ -]*(?P<unit>minutes?|mins?|hours?|hrs?|h|days?|weeks?)"
_MINUTES = {"minute": 1, "min": 1, "hour": 60, "hr": 60, "h": 60, "day": 1440, "week": 10080}

# The manual and its compact rendering express the same conditional rule.
_RULE_SUBJECT = rf"(?P<count>{_NUMBER}) routine errors of the same type"
_RULES = (
    re.compile(rf"if {_RULE_SUBJECT} (?:happen|occur) within {_DURATION}, treat them as critical"),
    re.compile(rf"treat {_RULE_SUBJECT} within {_DURATION} as critical"),
)


def number(text):
    if text.isdigit():
        return int(text)
    return sum(_VALUES[word] for word in re.split("[- ]", text))


def minutes(match):
    return number(match["span"]) * _MINUTES[match["unit"].rstrip("s")]


def documented_rules(answer):
    # Only complete affirmative policy sentences are executable. A caveat or
    # exception added to the sentence needs its own interpretation.
    text = re.sub(r"\[\d+\]", "", answer.casefold())
    for sentence in re.split(r"[.!?\n]", text):
        sentence = " ".join(sentence.split()).removeprefix("- ").removeprefix("handling: ")
        for pattern in _RULES:
            match = pattern.fullmatch(sentence)
            if match:
                yield number(match["count"]), minutes(match)


_CODE = r"\be-\d{3,4}\b"
_EVENT = r"(?:(?:has |had )?(?:occurred|happened|appeared|recurred|repeated)|(?:was |has been )?(?:reported|seen|observed|logged|triggered))"
_WINDOW = (rf"\s+(?:(?P<day>today|yesterday|on the same day|(?:within|in|over|during) (?:a single|the same|the (?:last|past)) day)"
           rf"|(?:within|in|over|during) (?:the )?(?:last |past )?{_DURATION})\b")
_FORWARD = re.compile(
    rf"(?P<code>{_CODE})\s*[,:-]?\s*(?:{_EVENT}\s+)?(?:at least\s+)?"
    rf"(?:(?P<count>{_NUMBER})\s+(?:times?|occurrences?)|(?P<twice>twice)){_WINDOW}"
)
_REVERSE = re.compile(
    rf"(?<![.\d])\b(?P<count>{_NUMBER})\s+(?:occurrences?|instances?|reports?) of (?:error )?"
    rf"(?P<code>{_CODE}){_WINDOW}"
)
_COUNTED_CODE = re.compile(
    rf"(?<![.\d])\b(?P<count>{_NUMBER})\s+(?P<code>{_CODE}) (?:errors?|faults?|alarms?){_WINDOW}"
)
_ORDINAL_REPORT = re.compile(
    rf"(?P<code>{_CODE}) (?:{_EVENT} )?(?:for )?the (?P<count>{'|'.join(_ORDINALS)}) time{_WINDOW}"
)
_UNCONFIRMED = re.compile(
    r"\b(?:if|unless|hypothetically|would|could|might|may|possibly|not|never|"
    r"fewer than|less than|up to|at most|no more than|no evidence|unconfirmed|whether)\b|n['’]t\b"
)


def recurrence_applies(message, code, answers):
    rules = {rule for answer in answers for rule in documented_rules(answer)}
    if len(rules) != 1 or not code:
        return False
    threshold, window = rules.pop()
    for part in re.finditer(r"(.+?)([!?;\n]|\.(?!\d)|$)", message.casefold(), re.S):
        clause = " ".join(part[1].split())
        if part[2] == "?" or _UNCONFIRMED.search(clause):
            continue
        for pattern in (_FORWARD, _REVERSE, _COUNTED_CODE, _ORDINAL_REPORT):
            for match in pattern.finditer(clause):
                if match["code"] != code.casefold():
                    continue
                if pattern is _ORDINAL_REPORT:
                    count = _ORDINALS[match["count"]]
                else:
                    count = number(match["count"]) if match["count"] else 2
                span = 1440 if match["day"] else minutes(match)
                if count >= threshold and 0 < span <= window:
                    return True
    return False
