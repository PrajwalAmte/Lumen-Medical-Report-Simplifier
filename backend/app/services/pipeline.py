"""
Document analysis pipeline — everything between "file on disk" and
"patient-facing result", with no knowledge of jobs, queues or databases.

    extract_pages → parse → normalize units → validate → RAG → LLM → reconcile

The deterministic part (parse → normalize → validate) lives in
``app.services.facts`` so other front ends — the MCP server — reuse it
without the LLM.  Progress is reported through an ``on_stage`` callback so the caller decides
how to persist it.  Blocking steps (OCR, parsing) run in worker threads.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable

from app.core import errors
from app.core.constants import STAGE_GENERATING_EXPLANATION, STAGE_PARSING
from app.core.logging import get_logger
from app.services.facts import build_llm_payload, extract_facts
from app.services.llm import generate_explanation_async
from app.services.llm_providers import MODEL_KEY
from app.services.ocr import extract_pages
from app.services.reconciler import reconcile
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

    on_stage(STAGE_PARSING)
    extraction, payload = await asyncio.to_thread(extract_facts, pages)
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


__all__ = ["Analysis", "analyse_document", "build_llm_payload"]
