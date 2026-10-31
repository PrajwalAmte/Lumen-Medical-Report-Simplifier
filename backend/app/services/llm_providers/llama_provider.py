"""
Local Llama models via Ollama or vLLM.

Endpoints containing "/v1/" are treated as vLLM (OpenAI-compatible JSON over
plain HTTP); anything else uses Ollama's /api/chat.
"""

from typing import Tuple

import httpx

from app.core.config import settings
from app.services.llm_providers.base import LLMProvider


class LlamaProvider(LLMProvider):
    name = "llama"

    def __init__(self) -> None:
        self._endpoint = settings.LLAMA_ENDPOINT
        self._is_vllm = "/v1/" in self._endpoint

    def choose_model(self, parsed_data: dict) -> Tuple[str, int]:
        return settings.LLAMA_MODEL, settings.LLAMA_MAX_TOKENS

    async def _complete(self, model: str, max_tokens: int, messages: list) -> str:
        if self._is_vllm:
            url = self._endpoint
            payload = {
                "model": model,
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": settings.LLM_TEMPERATURE,
                "stream": False,
            }
        else:
            url = self._endpoint.rstrip("/")
            if not url.endswith("/api/chat"):
                url = f"{url}/api/chat"
            payload = {
                "model": model,
                "messages": messages,
                "stream": False,
                "options": {"num_predict": max_tokens, "temperature": settings.LLM_TEMPERATURE},
            }

        async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT_SEC) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            data = response.json()

        if self._is_vllm:
            return data["choices"][0]["message"]["content"]
        return data.get("message", {}).get("content", "")
