"""
Context rules that decide which test a reading really belongs to.

Reports reuse plain test names for different measurements: "NEUTROPHILS" is
both a percentage and an absolute count, "RBC" appears in blood and in urine,
and "BILIRUBIN (DIRECT)" or "NON-HDL CHOLESTEROL" contain another test's name.
Getting this wrong puts a real number under the wrong test, which is worse
than missing it, so these rules prefer dropping a reading to guessing.
"""

from __future__ import annotations

import re
from typing import Optional

from app.services.units import count_unit_factor, unit_key

# Same name, different measurement — decided by the printed unit.
_ABSOLUTE_COUNTS = {
    "neutrophils": "neutrophils_absolute",
    "lymphocytes": "lymphocytes_absolute",
    "eosinophils": "eosinophils_absolute",
    "monocytes": "monocytes_absolute",
    "basophils": "basophils_absolute",
}
_PER_HIGH_POWER_FIELD = {
    "rbc_count": "urine_rbc",
    "wbc_count": "urine_pus_cells",
}

# Words between a name and its value that turn it into a different analyte:
# "Lymphocyte ratio", "Bilirubin (Direct)", "Thyroxine Free".
_QUALIFIER_RE = re.compile(r"\b(ratio|index|direct|indirect|conjugated|unconjugated|free)\b", re.IGNORECASE)
# "NON-HDL Cholesterol" is not HDL.
_NEGATING_PREFIX_RE = re.compile(r"\bnon[\s-]*$", re.IGNORECASE)


def route_by_unit(test_id: str, unit: str) -> str:
    """The test a reading belongs to, given the unit printed next to it."""
    if test_id in _ABSOLUTE_COUNTS and count_unit_factor(unit) is not None:
        return _ABSOLUTE_COUNTS[test_id]
    if test_id in _PER_HIGH_POWER_FIELD and unit_key(unit) == "/hpf":
        return _PER_HIGH_POWER_FIELD[test_id]
    return test_id


def changed_analyte(line: str, name_start: int, alias: str, gap_text: str) -> Optional[str]:
    """Why this match measures something other than the named test, or None."""
    if _NEGATING_PREFIX_RE.search(line[:name_start]):
        return "negated name (non-…)"
    m = _QUALIFIER_RE.search(gap_text)
    if m and m.group(1).lower() not in alias.lower():
        return f"qualifier {m.group(1)!r}"
    return None
