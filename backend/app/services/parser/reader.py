"""
Row reader: everything printed after a test name.

Reads  <flag?> <qualifier?> number <multiplier?> <unit?> <flag?> <range?>
from the text segment that follows a matched test name, e.g.

    "  (Hb)  L 11.2 g/dL   13.0 - 17.0"
    "  CLIA   5.8  uIU/mL  0.27 - 4.2"
    "  < 5    mg/L"
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

from app.services.catalog import TEST_CATALOG, UNITS
from app.services.units import count_unit_factor, normalize_unit, unit_key

Range = Tuple[Optional[float], Optional[float], str]


@dataclass(frozen=True)
class Reading:
    raw_value: str
    value: float
    qualifier: str          # "" | "<" | ">"
    minus: bool             # a "-" touched the number ("-0.05"); only signed tests use it
    unit: str               # catalog spelling when known
    flag: str               # "" | "H" | "L"
    ref_min: Optional[float]
    ref_max: Optional[float]
    ref_raw: str

    @property
    def has_range(self) -> bool:
        return self.ref_min is not None or self.ref_max is not None


_DELIMS = " \t:=|,;~#*-–—•·"
_PARENS = {"(": ")", "[": "]"}
_MAX_PARENTHETICAL_LEN = 45

_FLAG_RE = re.compile(r"(?:high|low|h|l|[↑↓])(?![\w])", re.IGNORECASE)
_TRAILING_FLAG_RE = re.compile(r"\s*[*(]?\s*(high|low|h|l|[↑↓])\s*\)?(?![\w])", re.IGNORECASE)
_WORD_RE = re.compile(r"[A-Za-zµμ][A-Za-z0-9µμ.\-/%]*")
_NUMBER_RE = re.compile(
    r"(?P<qual>[<>≤≥]\s*=?)?\s*"
    # Grouped thousands ("11,800", "2,50,000"); OCR sometimes adds a space
    # after the comma ("11, 800"), accepted only before a full 3-digit group.
    r"(?P<num>\d{1,3}(?:,(?:\d{2,3}|\s\d{3}(?!\d)))+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
)
_DATE_RE = re.compile(r"\d{1,4}[/.\-]\d{1,2}[/.\-]\d{1,4}")
# "GLUCOSE, POST PRANDIAL (PP), 2 123 mg/dL": a label fragment ("2 HOURS",
# wrapped onto the next line) leaves a bare number right before the value.
_NEXT_NUMBER_WITH_UNIT_RE = re.compile(r"\s+(?=\d)(?P<num>[\d,]*\d(?:\.\d+)?)\s*(?P<unit>[A-Za-zµμ%/][^\s]*)")
_MULTIPLIER_RE = re.compile(
    r"\s*(?:[x×*]\s*10\s*(?:\^|\*|e)?\s*(?P<e1>\d{1,2})"
    r"|10\s*(?:\^|\*)\s*(?P<e2>\d{1,2})"
    r"|[x×*]?\s*10(?P<e3>[³⁶⁹]|¹²))",
    re.IGNORECASE,
)
_UNIT_RE = re.compile(
    r"\s*(?P<unit>(?:[A-Za-zµμ%/][A-Za-z0-9µμ%.\^²³·]*)(?:\s?/\s?[A-Za-z0-9µμ.²³^]+)*)"
)
_SUPER_TO_CARET = {"³": "^3", "⁶": "^6", "⁹": "^9", "¹²": "^12"}
_RANGE_RE = re.compile(
    r"(?P<lo>\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(?P<hi>\d+(?:\.\d+)?)"
    r"|(?:<\s*=?|≤|\bup\s*to\b|\bupto\b|\bless\s+than\b|\bbelow\b)\s*(?P<ltv>\d+(?:\.\d+)?)"
    r"|(?:>\s*=?|≥|\bmore\s+than\b|\bgreater\s+than\b|\babove\b)\s*(?P<gtv>\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_SEXED_RANGE_RE = re.compile(
    r"\b(?P<sex>male|female|men|women|m|f)\s*[:\-]?\s*"
    r"(?P<lo>\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(?P<hi>\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def parse_number(text) -> Optional[float]:
    """Float from a printed number, tolerating Indian digit grouping ("2,50,000")."""
    try:
        return float(str(text).replace(",", "").replace(" ", "").strip())
    except (TypeError, ValueError):
        return None


def read_value(segment: str, max_gap_words: int, sex: Optional[str] = None) -> Optional[Reading]:
    """Read the value printed after a test name, or None if the segment has no value."""
    start = _skip_to_number(segment, max_gap_words)
    if start is None:
        return None
    pos, flag, unit_hint = start

    if _DATE_RE.match(segment, pos):
        return None
    nm = _NUMBER_RE.match(segment, pos)
    if not nm:
        return None
    end = nm.end()
    nxt = _NEXT_NUMBER_WITH_UNIT_RE.match(segment, end)
    if nxt and not nm.group("qual") and not _MULTIPLIER_RE.match(segment, end) and _looks_like_unit(nxt.group("unit")):
        pos = nxt.start("num")
        nm = _NUMBER_RE.match(segment, pos)
        end = nm.end()
    # A number glued to letters ("2nd", "25OH") is part of a word, not a value.
    if end < len(segment) and segment[end].isalpha() and not _UNIT_RE.match(segment, end):
        return None
    value = parse_number(nm.group("num"))
    if value is None:
        return None
    qualifier = (nm.group("qual") or "").replace(" ", "").replace("=", "")
    qualifier = {"≤": "<", "≥": ">"}.get(qualifier, qualifier)

    unit, flag, rest_pos = _read_unit(segment, end, flag, unit_hint)
    rest = segment[rest_pos:]
    trailing = _TRAILING_FLAG_RE.match(rest)
    if trailing:
        flag = flag or _flag_letter(trailing.group(1))
        rest = rest[trailing.end():]

    ref_min, ref_max, ref_raw = extract_reference_range(rest, sex)
    return Reading(
        raw_value=nm.group("num"),
        value=value,
        qualifier=qualifier,
        minus=pos > 0 and segment[pos - 1] in "-−" and (pos == 1 or segment[pos - 2] in " \t:("),
        unit=normalize_unit(unit) if unit else "",
        flag=flag,
        ref_min=ref_min,
        ref_max=ref_max,
        ref_raw=ref_raw,
    )


def _skip_to_number(segment: str, max_gap_words: int) -> Optional[Tuple[int, str, str]]:
    """Skip delimiters, parentheticals, flags and a few method words.

    Returns (position of the number, flag seen, unit seen before the number).
    """
    pos, words, flag, unit_hint = 0, 0, "", ""
    n = len(segment)
    while pos < n:
        ch = segment[pos]
        if ch in _DELIMS:
            pos += 1
            continue
        if ch in _PARENS:
            close = segment.find(_PARENS[ch], pos + 1)
            if close == -1:
                pos += 1  # truncated "(DE" — step over the lone bracket
                continue
            if close - pos > _MAX_PARENTHETICAL_LEN:
                return None
            inner = segment[pos + 1:close].strip()
            if _looks_like_unit(inner):
                unit_hint = inner
            pos = close + 1
            continue
        fm = _FLAG_RE.match(segment, pos)
        if fm and (fm.end() >= n or not segment[fm.end()].isalpha()):
            flag = _flag_letter(fm.group(0))
            pos = fm.end()
            continue
        if ch.isdigit() or ch in "<>≤≥.":
            return pos, flag, unit_hint
        wm = _WORD_RE.match(segment, pos)
        if not wm:
            return None
        if _looks_like_unit(wm.group(0)):
            unit_hint = wm.group(0)
        else:
            words += 1
            if words > max_gap_words:
                return None
        pos = wm.end()
    return None


def _read_unit(segment: str, pos: int, flag: str, unit_hint: str) -> Tuple[str, str, int]:
    """Read '<multiplier?> <flag?> <unit?>' after the number.  Returns (unit, flag, new_pos)."""
    multiplier = ""
    mm = _MULTIPLIER_RE.match(segment, pos)
    if mm:
        exp = mm.group("e1") or mm.group("e2") or mm.group("e3")
        multiplier = "x10" + _SUPER_TO_CARET.get(exp, "^" + exp)
        pos = mm.end()

    unit = ""
    for _ in range(2):  # "10.8 L g/dL" / "11,800 H /cumm" — a flag may sit between value and unit
        um = _UNIT_RE.match(segment, pos)
        if not um:
            break
        fm = _FLAG_RE.match(segment, um.start("unit"))
        if fm and (fm.end() == len(segment) or segment[fm.end()].isspace()):
            flag = flag or _flag_letter(fm.group(0))
            pos = fm.end()
            continue
        token = um.group("unit")
        if _is_known_unit(token):
            unit = token
            pos = um.end()
        break  # a method word ("Automated", "Calculated") is not a unit

    unit = unit or unit_hint
    if multiplier:
        unit = multiplier + ("/" + unit.lstrip("/") if unit else "")
    return unit, flag, pos


# Every unit spelling the catalog knows, plus the units.json spellings.
_KNOWN_UNIT_KEYS = {
    unit_key(u)
    for meta in TEST_CATALOG.values()
    for u in [meta.get("unit", ""), *(meta.get("allowed_unit_classes") or [])]
    if u
} | {unit_key(u) for u in UNITS} | {unit_key(u) for u in UNITS.values()}


def _is_known_unit(token: str) -> bool:
    key = unit_key(token)
    return (
        key in _KNOWN_UNIT_KEYS
        or unit_key(normalize_unit(token)) in _KNOWN_UNIT_KEYS
        or count_unit_factor(token) is not None
        or _looks_like_unit(token)
    )


def _flag_letter(token: str) -> str:
    t = token.strip().lower()
    if t in {"h", "high", "↑"}:
        return "H"
    if t in {"l", "low", "↓"}:
        return "L"
    return ""


def _looks_like_unit(token: str) -> bool:
    t = token.strip().lower()
    if not t:
        return False
    if t in UNITS or t.replace(" ", "") in UNITS:
        return True
    return "/" in t and len(t) <= 15 and not t[:1].isdigit()


def extract_reference_range(text: str, sex: Optional[str] = None) -> Range:
    """The printed reference range in *text*: (min, max, as printed).

    One-sided ranges keep the open side as None ("< 200" → (None, 200)).  When
    male and female ranges are both printed, the patient's is chosen.
    """
    if sex:
        sexed = list(_SEXED_RANGE_RE.finditer(text))
        if len(sexed) >= 2:
            for m in sexed:
                is_female = m.group("sex").lower() in {"female", "women", "f"}
                lo, hi = parse_number(m.group("lo")), parse_number(m.group("hi"))
                if (sex == "female") == is_female and lo is not None and hi is not None and lo < hi:
                    return lo, hi, m.group(0)

    m = _RANGE_RE.search(text)
    if not m:
        return None, None, ""
    if m.group("lo") is not None:
        lo, hi = parse_number(m.group("lo")), parse_number(m.group("hi"))
        if lo is not None and hi is not None and lo < hi:
            return lo, hi, m.group(0).strip()
        return None, None, ""
    if m.group("ltv") is not None:
        return None, parse_number(m.group("ltv")), m.group(0).strip()
    return parse_number(m.group("gtv")), None, m.group(0).strip()
