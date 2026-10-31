"""
Explanation service: asks the configured LLM provider to explain the
extracted data, with retries and a deterministic fallback.

Provider details live in ``llm_providers/``.  Whatever comes back is
reconciled against the extraction afterwards (app.services.reconciler), so
the fallback only needs to supply the document skeleton — the reconciler
fills in every test and medicine from the catalog.
"""

import asyncio
from typing import List, Optional

from app.core.config import settings
from app.core.logging import get_logger
from app.services.llm_providers import MODEL_KEY, get_provider

logger = get_logger(__name__)

MAX_BACKOFF_SEC = 8
FALLBACK_MODEL_LABEL = "standard explanations (AI unavailable)"


async def generate_explanation_async(
    parsed_data: dict,
    retrieval_context: Optional[List[str]] = None,
) -> dict:
    """Explanation from the LLM, retried with linear backoff; never raises."""
    provider = get_provider()
    attempts = settings.LLM_RETRY_COUNT

    for attempt in range(1, attempts + 1):
        try:
            logger.info("LLM attempt %d/%d (provider=%s)", attempt, attempts, settings.LLM_PROVIDER)
            return await provider.generate(parsed_data, retrieval_context)
        except Exception as exc:
            logger.warning("LLM attempt %d failed: %s", attempt, exc)
            if attempt < attempts:
                await asyncio.sleep(min(settings.LLM_RETRY_BACKOFF_SEC * attempt, MAX_BACKOFF_SEC))

    logger.error("All LLM attempts failed; using standard explanations")
    return fallback_explanation()


def fallback_explanation() -> dict:
    """Skeleton result used when no LLM answer is available.

    ``_fallback`` tells the reconciler to write the summary, next steps and
    questions itself from the reconciled values.
    """
    return {
        "disclaimer": "This explanation is automated and not a medical diagnosis. Always consult your doctor.",
        "input_summary": {
            "document_type": "medical_report",
            "detected_language": "en",
            "detected_hospital": None,
            "date_of_report": None,
        },
        "abnormal_values": [],
        "normal_values": [],
        "medicines": [],
        "urgency_level": "routine",
        "red_flags": [],
        "overall_summary": "",
        "questions_to_ask_doctor": [],
        "next_steps": [],
        "confidence_score": 0.0,
        "_fallback": True,
        MODEL_KEY: FALLBACK_MODEL_LABEL,
    }
