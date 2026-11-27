"""
Deterministic facts from extracted pages: parse → normalize units → validate,
then the structured payload the explanation layer (LLM or MCP host) consumes.

No LLM, network or database here — shared by the web pipeline and the MCP server.
"""

from __future__ import annotations

from typing import List, Tuple

from app.models.extraction import ExtractionResult, PageContent
from app.services.medical_validator import validate
from app.services.ontology import normalize
from app.services.parser import parse_pages
from app.services.reconciler import compute_status


def extract_facts(pages: List[PageContent]) -> Tuple[ExtractionResult, dict]:
    """Units are normalized before validation so hard limits are checked in
    canonical units (5.5 mmol/L glucose is not "below 10 mg/dL")."""
    extraction = validate(normalize(parse_pages(pages)))
    return extraction, build_llm_payload(extraction, pages)


def build_llm_payload(result: ExtractionResult, pages: List[PageContent]) -> dict:
    """The structured input for the explanation LLM (and the reconciler).

    The LLM never sees raw OCR text.  Rejected (physiologically impossible)
    values go to ``extraction_artifacts`` instead of ``tests``.  Abnormal
    status is pre-computed so the LLM never has to classify.
    """
    tests, artifacts = [], []
    for v in result.values:
        if v.validator_status == "rejected":
            artifacts.append({
                "test_id": v.test_id,
                "raw_value": v.raw_value,
                "unit": v.unit,
                "source_line": v.source_line,
                "source_page": v.source_page,
                "rejection_note": v.validator_note,
            })
            continue
        is_abnormal, direction = compute_status(
            v.value_numeric, v.ref_min, v.ref_max, v.report_flag, v.value_qualifier
        )
        tests.append({
            "id": v.test_id,
            "name": v.raw_name,
            "value": v.value_numeric,
            "value_qualifier": v.value_qualifier,
            "unit": v.unit,
            "normal_min": v.ref_min,
            "normal_max": v.ref_max,
            "ref_source": v.ref_source,
            "report_flag": v.report_flag,
            "is_abnormal": is_abnormal,
            "direction": direction,
            "source_page": v.source_page,
            "extraction_confidence": v.confidence,
            "extraction_tier": v.extraction_tier,
            "validator_status": v.validator_status,
            "validator_note": v.validator_note if v.validator_status == "flagged" else "",
            "original_value": v.original_value,
            "original_unit": v.original_unit,
        })

    confidences = [t["extraction_confidence"] for t in tests]
    return {
        "tests": tests,
        "medicines": [{"id": m.id, "name": m.name, "category": m.category} for m in result.medicines],
        "extraction_artifacts": artifacts,
        "detected_sections": list(dict.fromkeys(s for p in pages for s in p.detected_sections)),
        "document_summary": {
            "total_tests": len(tests),
            "total_medicines": len(result.medicines),
            "rejected_values": len(artifacts),
            "extraction_tier": result.extraction_tier,
            "avg_confidence": round(sum(confidences) / len(confidences), 3) if confidences else 0.0,
        },
    }
