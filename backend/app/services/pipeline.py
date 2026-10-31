"""
Document analysis pipeline — everything between "file on disk" and
"patient-facing result", with no knowledge of jobs, queues or databases.

    extract_pages → parse → normalize units → validate → RAG → LLM → reconcile

Progress is reported through an ``on_stage`` callback so the caller decides
how to persist it.  Blocking steps (OCR, parsing) run in worker threads.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable, List

from app.core import errors
from app.core.constants import STAGE_GENERATING_EXPLANATION, STAGE_PARSING
from app.core.logging import get_logger
from app.models.extraction import ExtractionResult, PageContent
from app.services.llm import generate_explanation_async
from app.services.llm_providers import MODEL_KEY
from app.services.medical_validator import validate
from app.services.ocr import extract_pages
from app.services.ontology import normalize
from app.services.parser import parse_pages
from app.services.reconciler import compute_status, reconcile
from app.services.retrieval import retrieve_context

logger = get_logger(__name__)

StageCallback = Callable[[str], None]


@dataclass(frozen=True)
class Analysis:
    explanation: dict       # reconciled, patient-facing result body
    model: str              # LLM that wrote the explanation (or the fallback label)
    extraction_tier: str    # least reliable tier used on any page


async def analyse_document(file_path: str, on_stage: StageCallback, default_model: str) -> Analysis:
    pages = await asyncio.to_thread(extract_pages, file_path)
    if not any(p.raw_text.strip() for p in pages):
        raise errors.UserFacingError(errors.NO_TEXT_FOUND)

    # Units are normalized before validation so hard limits are checked in
    # canonical units (5.5 mmol/L glucose is not "below 10 mg/dL").
    on_stage(STAGE_PARSING)
    extraction = await asyncio.to_thread(lambda: validate(normalize(parse_pages(pages))))
    payload = build_llm_payload(extraction, pages)
    summary = payload["document_summary"]
    logger.info(
        "Parsed %d tests, %d medicines, %d rejected (tier=%s, sex=%s, confidence=%.2f)",
        summary["total_tests"], summary["total_medicines"], summary["rejected_values"],
        extraction.extraction_tier, extraction.patient_sex, summary["avg_confidence"],
    )

    on_stage(STAGE_GENERATING_EXPLANATION)
    retrieval_context = await asyncio.to_thread(retrieve_context, payload)
    explanation = await generate_explanation_async(payload, retrieval_context=retrieval_context)
    model = explanation.pop(MODEL_KEY, default_model)

    return Analysis(
        explanation=reconcile(explanation, payload),
        model=model,
        extraction_tier=extraction.extraction_tier,
    )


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
