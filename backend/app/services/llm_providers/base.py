"""
LLM provider contract (template method).

``generate`` is fixed: build messages → ``_complete`` → parse/repair JSON →
sanitize → tag the model.  Concrete providers only implement the transport
(``_complete``) and, optionally, model selection (``choose_model``).
"""

from abc import ABC, abstractmethod
from typing import List, Optional, Tuple

from app.core.config import settings
from app.core.logging import get_logger
from app.services.llm_providers.prompts import build_messages, parse_or_repair_json
from app.services.result_sanitizer import sanitize_result

logger = get_logger(__name__)

# Key under which providers report the model that actually answered.
MODEL_KEY = "_llm_model_used"


class LLMProvider(ABC):
    name = "llm"

    async def generate(self, parsed_data: dict, retrieval_context: Optional[List[str]] = None) -> dict:
        model, max_tokens = self.choose_model(parsed_data)
        messages = build_messages(parsed_data, retrieval_context)
        logger.info("Calling %s model=%s max_tokens=%d", self.name, model, max_tokens)

        text = (await self._complete(model, max_tokens, messages)).strip()
        if not text:
            raise RuntimeError(f"Empty response from {self.name}")

        result = sanitize_result(parse_or_repair_json(text))
        result[MODEL_KEY] = model
        return result

    def choose_model(self, parsed_data: dict) -> Tuple[str, int]:
        """Light model for short medicine-only documents, heavy model otherwise."""
        medicines = parsed_data.get("medicines", [])
        if not parsed_data.get("tests") and 0 < len(medicines) <= 2:
            return settings.LLM_MODEL_LIGHT, settings.LLM_MAX_TOKENS_LIGHT
        return settings.LLM_MODEL_HEAVY, settings.LLM_MAX_TOKENS_HEAVY

    @abstractmethod
    async def _complete(self, model: str, max_tokens: int, messages: list) -> str:
        """Send chat messages, return the raw text of the reply."""
