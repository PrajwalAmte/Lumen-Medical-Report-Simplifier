"""Line classification: is this row a result, a formula, a range note or a prescription?"""

import re

LINE_RESULT = "RESULT"
LINE_RANGE = "RANGE"
LINE_FORMULA = "FORMULA"
LINE_HEADER = "HEADER"
LINE_RX = "RX"
LINE_UNKNOWN = "UNKNOWN"

# Scientific-notation multipliers ("x 10^3/uL", "10*3/uL", "x10³") are part of
# a unit, not arithmetic — they are masked before formula detection.
_SCI_NOTATION_RE = re.compile(
    r"[x×*]?\s*10\s*(?:\^|\*)\s*\d{1,2}"
    r"|[x×*]\s*10\s*\d{1,2}(?=\s*/)"
    r"|[x×*]?\s*10(?:[³⁶⁹]|¹²)",
    re.IGNORECASE,
)

_FORMULA_RE = re.compile(
    r"""
    \d\s*[×x\*]\s*\d                   # product e.g. 28.7 × 1.5
    | \(\s*\d[\d.]*\s*[×x\*\+\-]\s*\d  # parenthesised arithmetic
    | \b(?:eag|conversion|equation)\b     # not "formula": "CKD-EPI Formula" is a method name
    | =\s*\(?\s*\d[\d.]*\s*[×x\*/]     # "= 28.7 x HbA1c"
    """,
    re.IGNORECASE | re.VERBOSE,
)

_RANGE_LINE_RE = re.compile(
    r"""
    \b(?:normal\s*(?:range)?
        |ref(?:erence)?\s*(?:range)?
        |expected\s*(?:range)?
        |lower\s*limit
        |upper\s*limit
        |reference\s*interval
    )\s*:?\s*\d
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Dosage language only.  Lab units such as "IU/L" or "mcg/dL" are deliberately
# absent — they would push real results like "SGPT 35 IU/L" below zero.
_RX_CONTEXT_RE = re.compile(
    r"""
    \b(?:tablets?|tab\.?|caps?(?:ule)?s?|syrup|syp|inj(?:ection)?\.?
        |dose|daily|bd|tds|od|sos|qid|tid|hs
        |prescribed|twice|thrice|once
        |before\s+food|after\s+food|with\s+food|empty\s+stomach
        |morning|evening|night|bedtime
        |for\s+\d+\s+(?:days?|weeks?|months?)
        |\d+\s*-\s*\d+\s*-\s*\d+
    )\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

_SECTION_HEADER_RE = re.compile(
    r"""^\s*
    (?:prescription|rx\.?|doctor\'?s?\s+(?:order|prescription)
       |medication|medications?|advised|treatment\s+plan
    )\s*:?\s*$""",
    re.IGNORECASE | re.VERBOSE,
)


def classify_line(line: str) -> str:
    """Classify one line of report text.  Priority: HEADER > FORMULA > RANGE > RX > UNKNOWN.

    UNKNOWN is treated as a potential result line by the scoring system.
    """
    if _SECTION_HEADER_RE.search(line):
        return LINE_HEADER
    if _FORMULA_RE.search(_SCI_NOTATION_RE.sub(" ", line)):
        return LINE_FORMULA
    if _RANGE_LINE_RE.search(line):
        return LINE_RANGE
    if _RX_CONTEXT_RE.search(line):
        return LINE_RX
    return LINE_UNKNOWN
