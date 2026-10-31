"""
Ontology Normalizer — canonical unit conversions and catalog range back-fill.

Runs BEFORE medical_validator.validate() so hard physiological limits are
always compared in the catalog's canonical unit (a glucose of 5.5 mmol/L must
not be rejected for being "below 10 mg/dL").

Two responsibilities:
  1. Unit conversion — transforms region-specific or SI units to the canonical
     unit used in tests.json so that range comparison is apples-to-apples.
     e.g. IFCC HbA1c mmol/mol → NGSP %, glucose mmol/L → mg/dL,
     platelets 2,50,000 /cumm → 2.5 lakh/mcL.
     The report's own reference range is converted with the same function so
     value and range always share a unit.

  2. Catalog range back-fill — if the report did not contain a reference range
     for a test, look it up from tests.json (sex-specific when the patient's
     sex was detected) so the LLM has a concrete threshold.

Unit conversions are deterministic, closed-form arithmetic — no LLM calls.
"""

from __future__ import annotations

from typing import Callable, Optional, Tuple

from app.models.extraction import ExtractedValue, ExtractionResult
from app.services.catalog import TEST_CATALOG
from app.services.units import count_unit_factor, unit_key


#
# Structure: { test_id: { source_unit_lowercase: conversion_lambda } }
# The lambda receives the numeric value in the source unit and returns the
# value in the canonical unit (matching tests.json).

_CONVERSIONS: dict[str, dict[str, Callable[[float], float]]] = {
    # HbA1c: IFCC (mmol/mol) → NGSP (%)
    # Equation: NGSP % = (IFCC / 10.929) + 2.15  (IFCC–NGSP Master Equation)
    "hba1c": {
        "mmol/mol": lambda v: round((v / 10.929) + 2.15, 1),
    },

    # Glucose: mmol/L → mg/dL (multiply by molecular weight factor 18.016)
    "fasting_glucose":  {"mmol/l": lambda v: round(v * 18.016, 1)},
    "pp_glucose":       {"mmol/l": lambda v: round(v * 18.016, 1)},
    "random_glucose":   {"mmol/l": lambda v: round(v * 18.016, 1)},

    # Creatinine: μmol/L → mg/dL
    "creatinine": {
        "umol/l":  lambda v: round(v / 88.4, 2),
        "mmol/l":  lambda v: round(v * 11.312, 2),
    },

    # Uric acid: μmol/L → mg/dL
    "uric_acid": {
        "umol/l": lambda v: round(v / 59.485, 1),
    },

    # Calcium: mmol/L → mg/dL
    "calcium": {
        "mmol/l": lambda v: round(v * 4.008, 1),
    },

    # Lipids: mmol/L → mg/dL
    "total_cholesterol": {"mmol/l": lambda v: round(v * 38.67, 1)},
    "ldl":               {"mmol/l": lambda v: round(v * 38.67, 1)},
    "hdl":               {"mmol/l": lambda v: round(v * 38.67, 1)},
    "triglycerides":     {"mmol/l": lambda v: round(v * 88.57, 1)},
    "vldl":              {"mmol/l": lambda v: round(v * 88.57, 1)},

    # Hemoglobin: g/L → g/dL
    "hemoglobin": {
        "g/l": lambda v: round(v / 10.0, 1),
    },

    # Vitamin D: nmol/L → ng/mL
    "vitamin_d": {
        "nmol/l": lambda v: round(v / 2.496, 1),
    },

    # Vitamin B12: pmol/L → pg/mL
    "vitamin_b12": {
        "pmol/l": lambda v: round(v * 1.3554, 1),
    },
}


def _hard_limits(test_id: str) -> Optional[Tuple[float, float]]:
    meta = TEST_CATALOG.get(test_id) or {}
    if "hard_limit_min" in meta and "hard_limit_max" in meta:
        return float(meta["hard_limit_min"]), float(meta["hard_limit_max"])
    return None


def _plausible(test_id: str, value: float) -> bool:
    limits = _hard_limits(test_id)
    return limits is None or limits[0] <= value <= limits[1]


def _count_conversion(test_id: str, value: float, unit: str) -> Optional[Callable[[float], float]]:
    """Build a converter for count tests (catalog unit like 'lakh/mcL')."""
    canonical = (TEST_CATALOG.get(test_id) or {}).get("unit", "")
    target = count_unit_factor(canonical)
    if target is None:
        return None

    source = count_unit_factor(unit) if unit else None
    if source is not None:
        if source == target:
            # Same magnitude, different spelling ("/cumm" vs "cells/mcL").
            return None if unit_key(unit) == unit_key(canonical) else (lambda v: v)
        return lambda v: round(v * source / target, 2)

    if unit:
        return None  # some other, non-count unit — leave it to the validator

    # No unit printed.  Labs drop the unit column surprisingly often; pick the
    # first conventional magnitude that yields a physiologically possible value.
    if _plausible(test_id, value):
        return None
    for assumed in (1e3, 1e5, 1e6, 1.0):
        candidate = value * assumed / target
        if _plausible(test_id, candidate):
            return lambda v, a=assumed: round(v * a / target, 2)
    return None


def convert_to_canonical(test_id: str, value: Optional[float], unit: str) -> Tuple[Optional[float], str, bool]:
    """Convert *value* (in *unit*) to the catalog's canonical unit for *test_id*.

    Returns ``(value, unit, converted)``.  Pure function — used both by the
    parser (to score candidates in the right unit) and by ``normalize``.
    """
    fn = _converter(test_id, value, unit)
    if fn is None or value is None:
        return value, unit, False
    canonical = (TEST_CATALOG.get(test_id) or {}).get("unit") or unit
    return fn(value), canonical, True


def _converter(test_id: str, value: Optional[float], unit: str) -> Optional[Callable[[float], float]]:
    if value is None:
        return None
    fn = (_CONVERSIONS.get(test_id) or {}).get(unit_key(unit or ""))
    if fn is not None:
        return fn
    return _count_conversion(test_id, value, unit or "")


def _apply_unit_conversion(v: ExtractedValue) -> None:
    """Mutate v in-place: convert value, unit AND the report's range to canonical form."""
    fn = _converter(v.test_id, v.value_numeric, v.unit)
    if fn is None:
        return

    original_unit = v.unit
    original_value = v.value_numeric
    v.value_numeric = fn(original_value)
    if v.ref_min is not None:
        v.ref_min = fn(v.ref_min)
    if v.ref_max is not None:
        v.ref_max = fn(v.ref_max)

    canonical_unit = (TEST_CATALOG.get(v.test_id) or {}).get("unit", "")
    if canonical_unit:
        v.unit = canonical_unit

    # Only record a conversion the patient would notice — not a respelling
    # like "lakhs/cumm" → "lakh/mcL".
    if v.value_numeric != original_value:
        v.original_value, v.original_unit = original_value, original_unit


def catalog_range(test_id: str, sex: Optional[str] = None) -> Tuple[Optional[float], Optional[float]]:
    """Typical range from tests.json, sex-specific when available."""
    entry = TEST_CATALOG.get(test_id) or {}
    ranges = entry.get("ranges") or {}
    chosen = (ranges.get(sex) if sex else None) or ranges.get("all") or {}
    lo = chosen.get("min", entry.get("normal_min"))
    hi = chosen.get("max", entry.get("normal_max"))
    return (
        float(lo) if lo is not None else None,
        float(hi) if hi is not None else None,
    )


def _apply_catalog_ranges(v: ExtractedValue, sex: Optional[str] = None) -> None:
    """Fill ref_min / ref_max from the catalog if the report did not supply any range.

    A one-sided printed range ("< 200", "> 40") is the lab's intent and is kept
    as-is rather than being completed with catalog numbers.
    """
    if v.ref_min is not None or v.ref_max is not None:
        v.ref_source = v.ref_source or "report"
        return

    lo, hi = catalog_range(v.test_id, sex)
    if lo is None and hi is None:
        return
    v.ref_min, v.ref_max = lo, hi
    v.ref_source = "catalog"


def normalize(result: ExtractionResult) -> ExtractionResult:
    """
    Apply unit conversions and catalog range back-fill to all non-rejected values.

    Returns the same ExtractionResult with mutations applied in place.
    """
    for v in result.values:
        if v.validator_status == "rejected":
            continue
        _apply_unit_conversion(v)
        _apply_catalog_ranges(v, result.patient_sex)

    return result
