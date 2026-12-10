"""Клиент OpenAI-совместимого API (chat/completions)."""
from __future__ import annotations

import logging

import httpx

log = logging.getLogger(__name__)


class LLMError(Exception):
    pass


class LLMClient:
    def __init__(self, api_key: str, base_url: str, model: str, timeout: float = 90.0):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    async def complete(self, messages: list[dict], temperature: float = 0.6) -> str:
        if not self.configured:
            raise LLMError("AI не настроен")
        payload = {"model": self.model, "messages": messages, "temperature": temperature}
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
        except httpx.HTTPError as exc:
            log.warning("LLM network error: %s", exc.__class__.__name__)
            raise LLMError("Не удалось связаться с AI-сервисом. Попробуйте позже.") from exc
        if resp.status_code != 200:
            log.warning("LLM HTTP %s: %s", resp.status_code, resp.text[:300])
            raise LLMError(f"AI-сервис вернул ошибку {resp.status_code}. Проверьте LLM_API_KEY / LLM_MODEL / LLM_BASE_URL.")
        try:
            return resp.json()["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError, ValueError, AttributeError) as exc:
            raise LLMError("AI-сервис вернул неожиданный ответ.") from exc
