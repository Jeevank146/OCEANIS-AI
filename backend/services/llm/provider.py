from abc import ABC, abstractmethod
import asyncio
import json
import logging
import os
from typing import Any, Dict, Optional

logger = logging.getLogger("oceanis.services.llm.provider")


def get_llm_timeout_seconds() -> float:
    raw = os.getenv("LLM_TIMEOUT_SECONDS", "10.0")
    try:
        val = float(raw)
        return max(0.1, min(val, 15.0))
    except (TypeError, ValueError):
        return 10.0


def is_llm_enabled() -> bool:
    raw = os.getenv("LLM_ENABLED", "true").strip().lower()
    return raw not in ("false", "0", "no", "off", "disabled")


class LLMProvider(ABC):
    """
    Provider-agnostic interface for the OCEANIS Grounded LLM Explanation Layer.
    Never logs or exposes API keys.
    """

    @property
    @abstractmethod
    def provider_name(self) -> str:
        pass

    @property
    @abstractmethod
    def model_name(self) -> str:
        pass

    @property
    def is_configured(self) -> bool:
        return True

    @abstractmethod
    def generate_sync(
        self,
        system_prompt: str,
        user_prompt: str,
        context: Optional[Dict[str, Any]] = None,
        json_mode: bool = False,
        temperature: float = 0.1,
    ) -> str:
        """
        Synchronous generation with strict timeout enforcement.
        Raises an exception on network/timeout/provider error so caller can record telemetry and fall back.
        """
        pass

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Async generation interface required by P4 specification.
        """
        timeout_sec = get_llm_timeout_seconds()
        return await asyncio.wait_for(
            asyncio.to_thread(
                self.generate_sync,
                system_prompt,
                user_prompt,
                context,
            ),
            timeout=timeout_sec,
        )


class DeterministicFallbackProvider(LLMProvider):
    """
    Zero-latency deterministic fallback provider used when no external LLM API key
    is configured or when LLM_ENABLED=false.
    """

    @property
    def provider_name(self) -> str:
        return "deterministic_fallback"

    @property
    def model_name(self) -> str:
        return "oceanis-deterministic-v4"

    @property
    def is_configured(self) -> bool:
        return False

    def generate_sync(
        self,
        system_prompt: str,
        user_prompt: str,
        context: Optional[Dict[str, Any]] = None,
        json_mode: bool = False,
        temperature: float = 0.1,
    ) -> str:
        if json_mode:
            return json.dumps({
                "status": "deterministic_fallback",
                "message": "Structured rule engine active",
            })
        raise RuntimeError("External LLM provider not configured; use deterministic explanation formatter.")

