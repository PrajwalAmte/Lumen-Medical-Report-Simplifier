"""Builds the LLMProvider selected by LLM_PROVIDER (groq | openai | llama | ollama)."""

from functools import lru_cache

from app.core.config import settings
from app.core.logging import get_logger
from app.services.llm_providers.base import LLMProvider

logger = get_logger(__name__)


@lru_cache(maxsize=1)
def get_provider() -> LLMProvider:
    """Process-wide provider singleton (call ``get_provider.cache_clear()`` in tests)."""
    name = settings.LLM_PROVIDER.lower().strip()
    logger.info("Initialising LLM provider: %s", name)

    if name == "groq":
        from app.services.llm_providers.openai_compatible import GroqProvider
        return GroqProvider()
    if name == "openai":
        from app.services.llm_providers.openai_compatible import OpenAIProvider
        return OpenAIProvider()
    if name in ("llama", "ollama"):
        from app.services.llm_providers.llama_provider import LlamaProvider
        return LlamaProvider()
    raise ValueError(f"Unknown LLM_PROVIDER={name!r}. Supported: groq, openai, llama, ollama")
