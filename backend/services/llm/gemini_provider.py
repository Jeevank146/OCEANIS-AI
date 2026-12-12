
import json
import logging
import os
from typing import Any, Dict, Optional

from dotenv import load_dotenv
import httpx

from services.llm.provider import (
    LLMProvider,
    get_llm_timeout_seconds,
)

BACKEND_DIR = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
load_dotenv(os.path.join(BACKEND_DIR, ".env"), override=False)

logger = logging.getLogger("oceanis.services.llm.gemini")


class GeminiLLMProvider(LLMProvider):
    """
    Google Gemini API provider for OCEANIS.

    Features:
    - Environment-based API configuration
    - Configurable Gemini model
    - Grounded system instructions
    - JSON response support
    - HTTP error handling
    - Safe API key handling
    """

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    DEFAULT_MODEL = "gemini-2.5-flash"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
    ):
        raw_api_key = (
            api_key
            if api_key is not None
            else os.getenv("GEMINI_API_KEY", "")
        )
        self._api_key = (
            raw_api_key.strip() if isinstance(raw_api_key, str) else ""
        )

        explicit_model = model.strip() if isinstance(model, str) else ""
        env_model = (os.getenv("GEMINI_MODEL") or "").strip()
        self._model = explicit_model or env_model or self.DEFAULT_MODEL

        self._timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else get_llm_timeout_seconds()
        )

    @property
    def provider_name(self) -> str:
        return "gemini"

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
            raise RuntimeError(
                "GEMINI_API_KEY is not configured."
            )

        url = (
            f"{self.BASE_URL}/"
            f"{self._model}:generateContent"
        )

        # Prepare user prompt
        full_user_prompt = user_prompt

        if context:
            full_user_prompt += (
                "\n\n"
                "AUTHORITATIVE OCEANIS DECISION CONTEXT (JSON):\n"
                + json.dumps(
                    context,
                    ensure_ascii=False,
                    default=str,
                )
            )

        # Prepare request payload
        payload: Dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": full_user_prompt}
                    ],
                }
            ],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": 350,
            },
        }

        # Gemini system instruction
        if system_prompt:
            payload["systemInstruction"] = {
                "parts": [
                    {"text": system_prompt}
                ]
            }

        # JSON response mode
        if json_mode:
            payload["generationConfig"][
                "responseMimeType"
            ] = "application/json"

        headers = {
            "x-goog-api-key": self._api_key,
            "Content-Type": "application/json",
        }

        try:
            with httpx.Client(
                timeout=self._timeout
            ) as client:

                response = client.post(
                    url,
                    json=payload,
                    headers=headers,
                )

                response.raise_for_status()

                try:
                    data = response.json()
                except ValueError as error:
                    logger.error(
                        "Gemini API returned malformed JSON response (HTTP %s).",
                        response.status_code,
                    )
                    raise RuntimeError(
                        "Gemini API returned malformed JSON response."
                    ) from error

                if not isinstance(data, dict):
                    logger.error(
                        "Gemini API returned unexpected JSON payload type: %s",
                        type(data).__name__,
                    )
                    raise RuntimeError(
                        "Gemini API returned unexpected JSON payload structure."
                    )

                candidates = data.get("candidates", [])

                if not candidates:
                    feedback = data.get(
                        "promptFeedback", {}
                    )

                    raise RuntimeError(
                        "Gemini returned no candidates. "
                        f"Feedback: {feedback}"
                    )

                candidate = candidates[0]

                content = candidate.get("content", {})
                parts = content.get("parts", [])

                generated_text = "".join(
                    part.get("text", "")
                    for part in parts
                    if isinstance(part, dict)
                ).strip()

                if not generated_text:
                    raise ValueError(
                        "Gemini returned an empty response. "
                        f"Finish reason: "
                        f"{candidate.get('finishReason')}"
                    )

                logger.info(
                    "Gemini response generated successfully. "
                    "Model: %s",
                    self._model,
                )

                return generated_text

        except httpx.HTTPStatusError as error:

            status_code = error.response.status_code

            try:
                error_details = error.response.json()
            except ValueError:
                error_details = error.response.text[:1000]

            logger.error(
                "Gemini API HTTP error. Status: %s",
                status_code,
            )

            safe_details = str(error_details)
            if self._api_key:
                safe_details = safe_details.replace(self._api_key, "[REDACTED]")

            raise RuntimeError(
                f"Gemini API request failed "
                f"(HTTP {status_code}): {safe_details}"
            ) from error

        except httpx.TimeoutException as error:

            logger.error("Gemini API request timed out.")

            raise RuntimeError(
                "Gemini API request timed out. "
                "Check your network and timeout settings."
            ) from error

        except httpx.RequestError as error:

            logger.error(
                "Gemini API network request failed."
            )

            safe_error = str(error)
            if self._api_key:
                safe_error = safe_error.replace(self._api_key, "[REDACTED]")

            raise RuntimeError(
                f"Gemini API connection failed: {safe_error}"
            ) from error
