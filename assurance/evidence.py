"""Bind a child prediction to a later measurement. Never execute either here."""
import json
import math
import re

from .storage import digest, encode


def scalar(value):
    if isinstance(value, str):
        return bool(value.strip()) and len(value) <= 256
    return type(value) in (int, bool) or (type(value) is float and math.isfinite(value))


def rows(tag, output, width, command=None):
    """None means absent. An empty list means malformed or ambiguous."""
    lines = re.findall(r"(?m)^[ \t]*" + re.escape(tag) + r"(?=[ \t\r\n]|$)([^\n\r]*)", output)
    if not lines:
        return None
    if len(lines) != 1 or len(lines[0]) > 4096:
        return []
    if command is not None and lines[0].strip() in command:
        return []
    try:
        cases = json.loads(lines[0])
    except (ValueError, RecursionError):
        return []
    if not isinstance(cases, list) or len(cases) != 2:
        return []
    for row in cases:
        if (not isinstance(row, list) or len(row) != width
                or not isinstance(row[0], str) or not all(map(scalar, row))):
            return []
    if cases[0][0].strip().casefold() == cases[1][0].strip().casefold():
        return []
    return cases


def same(left, right):
    # JSON has one number type. 1 vs 1.0 cannot discriminate two implementations.
    return isinstance(left, bool) == isinstance(right, bool) and left == right


def fingerprint(pair):
    return digest(encode([[int(v) if isinstance(v, float) and v.is_integer() else v
                           for v in row] for row in pair]))


def prediction(token, output):
    """Only keep the digest. A specialist may omit the lead's pair."""
    pair = rows("assured-pair-" + token, output, 3)
    if pair is None:
        return None
    if not pair or not same(*pair[0][1:]) or same(*pair[1][1:]):
        return ""
    return fingerprint(pair)


def comparison(token, command, output, predicted):
    """Two linked cases, zero for unusable evidence, None for contradiction."""
    tag = "assured-check-" + token
    if (not re.search(r"(?<![\w-])" + re.escape(tag) + r"(?![\w-])", command)
            or re.match(r"(?i)^\s*(echo|printf|write-output|write-host)\b", command)):
        return 0
    cases = rows(tag, output, 4, command)
    if not cases or not predicted:
        return 0
    if any(not same(expected, actual) for _, expected, actual, _ in cases):
        return None
    reference = [[name, expected, rival] for name, expected, _, rival in cases]
    if fingerprint(reference) != predicted:
        return 0
    return len(cases)
