import json
import logging
import os
from typing import Any, Dict, Optional

import httpx

from services.llm.provider import LLMProvider, get_llm_timeout_seconds

logger = logging.getLogger("oceanis.services.llm.openai")


class OpenAILLMProvider(LLMProvider):
    """
    OpenAI / OpenAI-compatible LLM provider for grounded OCEANIS explanations.
    API key is read strictly from backend environment variables and never logged.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
    ):
        self._api_key = api_key if api_key is not None else os.getenv("OPENAI_API_KEY", "").strip()
        self._model = model or os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
        self._base_url = (base_url or os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self._timeout = timeout_seconds if timeout_seconds is not None else get_llm_timeout_seconds()

    @property
    def provider_name(self) -> str:
        return "openai"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    def generate_sync(
        self,
        system_prompt: str,
        user_prompt: str,
        context: Optional[Dict[str, Any]] = None,
        json_mode: bool = False,
        temperature: float = 0.1,
    ) -> str:
        if not self._api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        full_user_prompt = user_prompt
        if context:
            full_user_prompt = (
                f"{user_prompt}\n\n"
                f"AUTHORITATIVE OCEANIS DECISION CONTEXT (JSON):\n"
                f"{json.dumps(context, ensure_ascii=False, default=str)}"
            )
        messages.append({"role": "user", "content": full_user_prompt})

        payload: Dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": 350,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        with httpx.Client(timeout=self._timeout) as client:
            resp = client.post(f"{self._base_url}/chat/completions", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            if not content or not str(content).strip():
                raise ValueError("Empty response content from OpenAI provider.")
            return str(content).strip()

