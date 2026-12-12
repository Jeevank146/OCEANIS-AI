import os
from typing import Optional

from services.llm.gemini_provider import GeminiLLMProvider
from services.llm.openai_provider import OpenAILLMProvider
from services.llm.prompts import GROUNDED_EXPLANATION_SYSTEM_PROMPT
from services.llm.provider import (
    DeterministicFallbackProvider,
    LLMProvider,
    get_llm_timeout_seconds,
    is_llm_enabled,
)


def create_llm_provider(provider_override: Optional[str] = None) -> LLMProvider:
    """
    Factory that resolves the configured LLMProvider from environment variables
    without hardcoding any vendor or exposing credentials.
    """
    if not is_llm_enabled():
        return DeterministicFallbackProvider()

    selected = (provider_override or os.getenv("LLM_PROVIDER", "auto")).strip().lower()

    if selected in ("deterministic", "fallback", "none", "disabled"):
        return DeterministicFallbackProvider()

    if selected in ("openai", "azure"):
        provider = OpenAILLMProvider()
        return provider if provider.is_configured else DeterministicFallbackProvider()

    if selected in ("gemini", "google"):
        provider = GeminiLLMProvider()
        return provider if provider.is_configured else DeterministicFallbackProvider()

    # Auto-detect based on configured keys
    if os.getenv("OPENAI_API_KEY", "").strip():
        return OpenAILLMProvider()
    if os.getenv("GEMINI_API_KEY", "").strip():
        return GeminiLLMProvider()

    return DeterministicFallbackProvider()


__all__ = [
    "LLMProvider",
    "OpenAILLMProvider",
    "GeminiLLMProvider",
    "DeterministicFallbackProvider",
    "GROUNDED_EXPLANATION_SYSTEM_PROMPT",
    "create_llm_provider",
    "get_llm_timeout_seconds",
    "is_llm_enabled",
]

