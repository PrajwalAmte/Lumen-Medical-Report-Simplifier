"""
Report analysis for the MCP server: run Lumen's pipeline, then shape a result
that is cheap for an agent to read.

The agent's model writes the explanation, so by default the result carries
facts only — values, ranges, status, warnings.  Catalog explanations (what a
value means, common causes, questions for the doctor) are a ``lookup_test``
call away, or ``include_explanations=True`` for this report's abnormal values.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional

from app.core import errors
from app.models.extraction import ExtractionResult, PageContent
from app.services.facts import extract_facts
from app.services.narrative import extract_narrative
from app.services.reconciler import reconcile

GUIDANCE = (
    "Explain in plain language. Use values, units, ranges and directions exactly as given; never recompute or round. "
    "Never diagnose: the patient's doctor interprets results with their history. "
    "Mention every `warnings` and `check` item and tell the patient to verify those on the original report. "
    "A range marked (typical) is a typical adult range because the lab's own was not readable. "
    "Advise prompt medical contact if anything looks urgent. "
    "For what a value means or its causes, use lookup_test (or re-run with include_explanations=true)."
)

NARRATIVE_GUIDANCE = (
    "This is a narrative report (imaging or ECG), not a lab panel: `narrative` holds the doctor's findings and "
    "impression. Explain them in plain language, term by term. Do not add findings that are not in the text; "
    "treat the impression as the doctor's summary and say so; never diagnose beyond what is written; "
    "suggest discussing it with the doctor who ordered the test."
)


@dataclass(frozen=True)
class Analysis:
    pages: List[PageContent]
    extraction: ExtractionResult
    payload: dict            # structured facts (tests, medicines, rejected values)
    result: dict             # reconciled entries, with catalog explanations
    narrative: Optional[dict]


def analyse_pages(pages: List[PageContent]) -> Analysis:
    if not any(p.raw_text.strip() for p in pages):
        raise errors.UserFacingError(errors.NO_TEXT_FOUND)
    extraction, payload = extract_facts(pages)
    # No LLM text: the reconciler fills explanations from the catalog and the
    # host's model does the writing.
    result = reconcile({}, payload)
    narrative = extract_narrative(pages) if not payload["tests"] else None
    return Analysis(pages, extraction, payload, result, narrative)


def render(analysis: Analysis, source: str, include_explanations: bool = False) -> dict[str, Any]:
    """The compact tool result for one analysed report."""
    payload, result = analysis.payload, analysis.result
    units = {t["id"]: t.get("unit", "") for t in payload["tests"]}
    multi_page = len(analysis.pages) > 1

    notes: List[str] = []
    normal_rows: List[str] = []
    for entry in result["normal_values"]:
        normal_rows.append(_normal_row(entry, units))
        for key in ("review_note", "conversion_note"):
            if entry.get(key):
                notes.append(f"{entry['test_name']}: {entry[key]}")

    warnings = list(result["extraction_warnings"])
    if not payload["tests"] and not result["medicines"] and not analysis.narrative:
        warnings.append(result["overall_summary"])

    return compact({
        "source": source,
        "read_from": analysis.extraction.extraction_tier,
        "patient_sex": analysis.extraction.patient_sex,
        "summary": compact({
            "tests_found": len(payload["tests"]),
            "outside_range": len(result["abnormal_values"]),
            "medicines_found": len(result["medicines"]),
            "values_rejected_as_unrealistic": len(payload["extraction_artifacts"]) or None,
        }),
        "abnormal_values": [_abnormal_row(e, units, multi_page, include_explanations) for e in result["abnormal_values"]],
        "normal_values": normal_rows,
        "check": notes,
        "medicines": [compact(m) for m in result["medicines"]],
        "narrative": analysis.narrative,
        "warnings": warnings,
        "guidance": NARRATIVE_GUIDANCE if analysis.narrative else GUIDANCE,
    })


def _abnormal_row(entry: dict, units: dict, multi_page: bool, explain: bool) -> dict:
    row = {
        "test": entry["test_name"],
        "value": entry["value"],
        "range": _range(entry, units),
        "direction": entry.get("direction"),
        "severity": None if entry.get("severity") == "unknown" else entry.get("severity"),
        "page": entry.get("source_page") if multi_page else None,
        "check": entry.get("review_note"),
        "converted": entry.get("conversion_note"),
    }
    if explain:
        row.update(
            meaning=entry.get("what_it_means"),
            common_causes=entry.get("common_causes"),
            ask_doctor=entry.get("what_to_ask_doctor"),
        )
    return compact(row)


def _normal_row(entry: dict, units: dict) -> str:
    rng = _range(entry, units)
    return f"{entry['test_name']}: {entry['value']}" + (f" (range {rng})" if rng else "")


def _range(entry: dict, units: dict) -> Optional[str]:
    """The printed range without repeating the unit already shown in the value."""
    rng = entry.get("normal_range") or ""
    if not rng or rng == "Not available":
        return None
    unit = units.get(entry.get("test_id", ""), "")
    if unit and rng.endswith(" " + unit):
        rng = rng[: -len(unit) - 1]
    return rng + (" (typical)" if entry.get("range_source") == "catalog" else "")


def compact(d: dict[str, Any]) -> dict[str, Any]:
    """Drop empty fields so the host model sees only what's known."""
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}
