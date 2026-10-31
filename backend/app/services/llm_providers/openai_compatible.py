"""Providers that speak the OpenAI chat-completions API (OpenAI itself, Groq)."""

from functools import cached_property
from typing import Optional

from openai import AsyncOpenAI

from app.core.config import settings
from app.core.logging import get_logger
from app.services.llm_providers.base import LLMProvider

logger = get_logger(__name__)


class OpenAICompatibleProvider(LLMProvider):
    api_key: Optional[str] = None
    base_url: Optional[str] = None

    @cached_property
    def client(self) -> AsyncOpenAI:
        return AsyncOpenAI(api_key=self.api_key, base_url=self.base_url)

    async def _complete(self, model: str, max_tokens: int, messages: list) -> str:
        response = await self.client.chat.completions.create(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=settings.LLM_TEMPERATURE,
            timeout=settings.LLM_TIMEOUT_SEC,
            response_format={"type": "json_object"},
        )
        usage = getattr(response, "usage", None)
        if usage:
            logger.info(
                "%s tokens: prompt=%s completion=%s total=%s",
                self.name, usage.prompt_tokens, usage.completion_tokens, usage.total_tokens,
            )
        return response.choices[0].message.content or ""


class GroqProvider(OpenAICompatibleProvider):
    name = "groq"

    def __init__(self) -> None:
        self.api_key = settings.GROQ_API_KEY
        self.base_url = settings.GROQ_BASE_URL


class OpenAIProvider(OpenAICompatibleProvider):
    name = "openai"

    def __init__(self) -> None:
        self.api_key = settings.OPENAI_API_KEY
