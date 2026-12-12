from abc import ABC, abstractmethod
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import load_dotenv

from services.llm.provider import get_llm_timeout_seconds, is_llm_enabled

load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)

logger = logging.getLogger("oceanis.conversation.llm")


def _redact_secret(message: str, secret: str) -> str:
    if not secret:
        return message
    return message.replace(secret, "[REDACTED]")


class BaseLLMClient(ABC):
    """
    Abstract LLM Provider interface.
    Decouples OCEANIS conversational intelligence from specific LLM vendors.
    """

    @property
    @abstractmethod
    def provider_name(self) -> str:
        pass

    @abstractmethod
    def generate_text(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        json_mode: bool = False,
        temperature: float = 0.1,
    ) -> str:
        """
        Generates completion text or JSON string from the underlying LLM or rule engine.
        """
        pass


class DeterministicRuleLLMClient(BaseLLMClient):
    """
    High-performance deterministic rule-based fallback LLM client.
    Operates completely offline with 0 external network requests or API keys.
    Used when no external LLM key is configured, during automated test runs,
    or when low-latency edge deployment is active.
    """

    @property
    def provider_name(self) -> str:
        return "deterministic_rule_engine"

    def generate_text(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        json_mode: bool = False,
        temperature: float = 0.1,
    ) -> str:
        if json_mode:
            # Generate structured mock JSON response for parser
            return json.dumps({
                "status": "deterministic_fallback",
                "message": "Structured rule parsing used",
            })
        return "Deterministic rule-based response generated."


class OpenAICompatibleLLMClient(BaseLLMClient):
    """
    Client for OpenAI and OpenAI-compatible API providers (vLLM, Ollama, Azure OpenAI).
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
    ):
        raw_key = api_key if api_key is not None else os.getenv("OPENAI_API_KEY", "")
        raw_base_url = base_url if base_url is not None else os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        raw_model = model if model is not None else os.getenv("OPENAI_MODEL", "gpt-4o-mini")

        self.api_key = (raw_key or "").strip()
        self.base_url = (raw_base_url or "").strip() or "https://api.openai.com/v1"
        self.model = (raw_model or "").strip() or "gpt-4o-mini"

    @property
    def provider_name(self) -> str:
        return f"openai_compatible ({self.model})"

    def generate_text(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        json_mode: bool = False,
        temperature: float = 0.1,
    ) -> str:
        if not self.api_key:
            return DeterministicRuleLLMClient().generate_text(prompt, system_prompt, json_mode, temperature)

        try:
            import httpx

            messages = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": prompt})

            payload: Dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
            }
            if json_mode:
                payload["response_format"] = {"type": "json_object"}

            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }

            with httpx.Client(timeout=get_llm_timeout_seconds()) as client:
                res = client.post(f"{self.base_url.rstrip('/')}/chat/completions", json=payload, headers=headers)
                res.raise_for_status()
                data = res.json()
                return data["choices"][0]["message"]["content"]
        except Exception as e:
            logger.warning(
                "OpenAI LLM call failed (%s), falling back to rule engine: %s",
                type(e).__name__,
                _redact_secret(str(e), self.api_key),
            )
            return DeterministicRuleLLMClient().generate_text(prompt, system_prompt, json_mode, temperature)


class GeminiLLMClient(BaseLLMClient):
    """
    Client for Google Gemini API.
    """

    DEFAULT_MODEL = "gemini-2.5-flash"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
    ):
        raw_key = api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")
        raw_model = model if model is not None else os.getenv("GEMINI_MODEL", self.DEFAULT_MODEL)

        self.api_key = (raw_key or "").strip()
        self.model = (raw_model or "").strip() or self.DEFAULT_MODEL

    @property
    def provider_name(self) -> str:
        return f"google_gemini ({self.model})"

    def generate_text(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        json_mode: bool = False,
        temperature: float = 0.1,
    ) -> str:
        if not self.api_key:
            return DeterministicRuleLLMClient().generate_text(prompt, system_prompt, json_mode, temperature)

        try:
            import httpx

            url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
            headers = {
                "x-goog-api-key": self.api_key,
                "Content-Type": "application/json",
            }
            payload: Dict[str, Any] = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": temperature,
                },
            }
            if system_prompt:
                payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
            if json_mode:
                payload["generationConfig"]["responseMimeType"] = "application/json"

            with httpx.Client(timeout=get_llm_timeout_seconds()) as client:
                res = client.post(url, json=payload, headers=headers)
                res.raise_for_status()
                data = res.json()
                return data["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as e:
            logger.warning(
                "Gemini LLM call failed (%s), falling back to rule engine: %s",
                type(e).__name__,
                _redact_secret(str(e), self.api_key),
            )
            return DeterministicRuleLLMClient().generate_text(prompt, system_prompt, json_mode, temperature)


class LLMClientFactory:
    """
    Factory for instantiating the appropriate LLM client based on environment configuration.
    """

    @classmethod
    def get_client(cls, provider: Optional[str] = None) -> BaseLLMClient:
        if not is_llm_enabled():
            return DeterministicRuleLLMClient()

        selected_provider = (provider or os.getenv("LLM_PROVIDER", "auto")).strip().lower()

        if selected_provider == "deterministic":
            return DeterministicRuleLLMClient()

        openai_key = os.getenv("OPENAI_API_KEY", "").strip()
        gemini_key = os.getenv("GEMINI_API_KEY", "").strip()

        if selected_provider in ("openai", "azure") or (selected_provider == "auto" and openai_key):
            if openai_key:
                return OpenAICompatibleLLMClient()

        if selected_provider in ("gemini", "google") or (selected_provider == "auto" and gemini_key):
            if gemini_key:
                return GeminiLLMClient()

        # Default fallback
        return DeterministicRuleLLMClient()
