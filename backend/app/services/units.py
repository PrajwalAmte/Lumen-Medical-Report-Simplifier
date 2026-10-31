"""
Unit spelling, comparison and cell-count scaling.

Single home for unit handling shared by the parser, the ontology normalizer
and the medical validator, so "µIU/mL", "uIU/ml" and "μIU/mL" are treated
identically everywhere.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

from app.services.catalog import UNITS


def unit_key(unit: str) -> str:
    """Comparison key: lowercase, ASCII micro sign, no whitespace."""
    return (unit or "").lower().replace("μ", "u").replace("µ", "u").replace(" ", "").strip()


def units_equal(a: str, b: str) -> bool:
    return unit_key(a) == unit_key(b)


def unit_in(unit: str, allowed: Iterable[str]) -> bool:
    key = unit_key(unit)
    return any(unit_key(a) == key for a in allowed)


def normalize_unit(raw: str) -> str:
    """Map a printed unit to its catalog spelling ("gm/dl" → "g/dL").

    Unknown units are returned unchanged, except for a single OCR-misread
    character that unambiguously matches a known unit (see _ocr_corrected).
    """
    raw = (raw or "").strip()
    key = raw.lower()
    if key in UNITS:
        return UNITS[key]
    compact = key.replace(" ", "")
    if compact in UNITS:
        return UNITS[compact]
    return _ocr_corrected(compact) or raw


def _ocr_corrected(key: str) -> Optional[str]:
    """Repair one OCR-misread character ("g/aL" → g/dL, "ulU/mL" → μIU/mL).

    Only same-length, one-character substitutions are considered, and only
    when exactly one known unit fits — "mg/l" is itself valid and is never
    "corrected" to mg/dL.
    """
    if len(key) < 4:
        return None
    matches = {
        canonical
        for known, canonical in UNITS.items()
        if len(known) == len(key) and sum(a != b for a, b in zip(known, key)) == 1
    }
    return matches.pop() if len(matches) == 1 else None


# ---------------------------------------------------------------------------
#  Cell-count units (WBC, platelets, RBC, absolute counts)
# ---------------------------------------------------------------------------
#
# The same platelet count is printed as "2.5 lakh/cumm", "250 x10^3/uL",
# "2,50,000 /cumm", "250 K/uL" or "250 x10^9/L" depending on the lab.  All of
# them reduce to cells per µL.

_SUPERSCRIPTS = {"¹²": "^12", "¹⁰": "^10", "³": "^3", "⁶": "^6", "⁹": "^9"}
_PER_UL_VOLUMES = {"/ul", "/mcl", "/cumm", "/cmm", "/mm3", "/mm^3", "/cu.mm", "/cumm."}
_EXPONENT_RE = re.compile(r"^(?:x|\*)?10(?:\^|\*|e)?(\d{1,2})")
_PREFIX_RE = re.compile(
    r"^(?P<word>thousands?|thou|k|lakhs?|lacs?|millions?|mill|mil|m)(?=/|cells?)"
)
_PREFIX_FACTORS = {
    "k": 1e3, "thou": 1e3, "thousand": 1e3, "thousands": 1e3,
    "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
    "m": 1e6, "mil": 1e6, "mill": 1e6, "million": 1e6, "millions": 1e6,
}


def count_unit_factor(unit: str) -> Optional[float]:
    """Factor that turns a value in *unit* into cells per µL, or None if not a count unit."""
    if not unit:
        return None
    u = unit.strip()
    for sup, rep in _SUPERSCRIPTS.items():
        u = u.replace(sup, rep)
    u = unit_key(u).replace("×", "x")

    factor = 1.0
    m = _EXPONENT_RE.match(u)
    if m:
        factor = 10.0 ** int(m.group(1))
        u = u[m.end():]
    else:
        m = _PREFIX_RE.match(u)
        if m:
            factor = _PREFIX_FACTORS[m.group("word")]
            u = u[m.end():]

    u = re.sub(r"^cells?", "", u)
    if u and not u.startswith("/"):
        u = "/" + u
    if u in _PER_UL_VOLUMES:
        return factor
    if u == "/l":
        return factor / 1e6
    return None
