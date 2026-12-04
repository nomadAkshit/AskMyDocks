"""LLM provider interface and Gemini API implementation."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from functools import lru_cache

from google import genai
from google.genai import types

from app.core.config import get_settings


class LLMError(Exception):
    """Raised when the configured LLM provider fails or is misconfigured."""


class LLMProvider(ABC):
    """Abstract interface for chat/completion LLM providers."""

    @abstractmethod
    async def generate(self, system_prompt: str, user_prompt: str) -> str:
        """Generate a complete response for the given system and user prompts."""

    @abstractmethod
    async def stream(self, system_prompt: str, user_prompt: str) -> AsyncIterator[str]:
        """Yield response text chunks as they are generated."""
        yield ""  # pragma: no cover


class GeminiProvider(LLMProvider):
    """Gemini API provider using the official google-genai SDK."""

    def __init__(self, api_key: str, model: str, timeout_seconds: float = 25.0) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout_seconds = timeout_seconds
        self._client: genai.Client | None = None

    def _get_client(self) -> genai.Client:
        if not self._api_key:
            raise LLMError(
                "GEMINI_API_KEY is not configured. Set it in your environment variables."
            )
        if self._client is None:
            self._client = genai.Client(
                api_key=self._api_key,
                http_options=types.HttpOptions(timeout=int(self._timeout_seconds * 1000)),
            )
        return self._client

    async def generate(self, system_prompt: str, user_prompt: str) -> str:
        client = self._get_client()
        try:
            response = await client.aio.models.generate_content(
                model=self._model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.1,
                ),
            )
            return (response.text or "").strip()
        except Exception as exc:
            raise LLMError(f"Gemini generation failed: {exc}") from exc

    async def stream(self, system_prompt: str, user_prompt: str) -> AsyncIterator[str]:
        client = self._get_client()
        try:
            response_stream = await client.aio.models.generate_content_stream(
                model=self._model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.1,
                ),
            )
            async for chunk in response_stream:
                if chunk.text:
                    yield chunk.text
        except Exception as exc:
            raise LLMError(f"Gemini streaming failed: {exc}") from exc


@lru_cache
def get_llm_provider() -> LLMProvider:
    """Factory returning the configured LLMProvider singleton."""
    settings = get_settings()
    if settings.llm_provider == "gemini":
        return GeminiProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
        )
    raise ValueError(f"Unsupported LLM provider: {settings.llm_provider}")
