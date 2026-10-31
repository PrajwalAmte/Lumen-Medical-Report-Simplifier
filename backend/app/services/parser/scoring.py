"""Candidate scoring: which of several readings of the same test is the real result?"""

from app.services.medical_validator import ALLOWED_UNIT_CLASSES, HARD_LIMITS
from app.services.ontology import convert_to_canonical
from app.services.parser.lines import LINE_FORMULA, LINE_HEADER, LINE_RANGE, LINE_RX
from app.services.units import normalize_unit, unit_in, units_equal

_LINE_PENALTY = {
    LINE_FORMULA: -5,
    LINE_RANGE: -4,   # beats any single positive signal (unit match = +3)
    LINE_RX: -4,
    LINE_HEADER: -4,
}


def score_candidate(
    value: float,
    unit: str,
    test_id: str,
    alias: str,
    line_type: str,
    catalog_unit: str,
    has_report_range: bool = False,
) -> int:
    """Higher = more likely to be the real result.  Below 0 the candidate is dropped.

    The hard-limit check runs on the value converted to the catalog unit, so
    "Glucose 5.5 mmol/L" is judged as 99 mg/dL rather than as an impossible 5.5.
    """
    score = _LINE_PENALTY.get(line_type, 0)

    if unit and catalog_unit:
        allowed = ALLOWED_UNIT_CLASSES.get(test_id)
        if units_equal(normalize_unit(unit), normalize_unit(catalog_unit)):
            score += 3
        elif (allowed and unit_in(unit, allowed)) or convert_to_canonical(test_id, value, unit)[2]:
            score += 2
        elif normalize_unit(unit) != unit:
            score += 1

    limits = HARD_LIMITS.get(test_id)
    if limits:
        canonical_value, _, _ = convert_to_canonical(test_id, value, unit)
        if canonical_value is None or not limits[0] <= canonical_value <= limits[1]:
            score -= 5

    if len(alias) >= 6:
        score += 1
    if has_report_range:
        score += 1
    return score
