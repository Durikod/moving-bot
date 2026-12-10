"""Клиенты внешних API: STT, перевод (LLM), TTS. Один общий httpx.AsyncClient."""
from __future__ import annotations

import asyncio
import logging

import httpx

from config import Config

log = logging.getLogger(__name__)

TRANSLATE_SYSTEM_PROMPT = (
    "You are a fast, accurate interpreter. Translate the user's text from English "
    "into natural, conversational Russian. Keep names, numbers and tone. "
    "Output ONLY the Russian translation, with no quotes, notes or explanations."
)

_RETRY_STATUSES = {429, 500, 502, 503, 504}


class ServiceError(RuntimeError):
    """Ошибка внешнего сервиса с понятным текстом."""


def make_http_client(cfg: Config) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(cfg.http_timeout, connect=10.0),
        limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=60),
        http2=False,
    )


def build_translate_payload(model: str, text: str) -> dict:
    return {
        "model": model,
        "temperature": 0,
        "max_tokens": 1024,
        "messages": [
            {"role": "system", "content": TRANSLATE_SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
    }


def parse_translation(data: dict) -> str:
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ServiceError("Неожиданный ответ сервиса перевода") from exc
    return (content or "").strip()


def parse_transcript(data: dict) -> str:
    text = data.get("text") if isinstance(data, dict) else None
    if not isinstance(text, str):
        raise ServiceError("Неожиданный ответ сервиса распознавания")
    return text.strip()


async def _request(client: httpx.AsyncClient, method: str, url: str, *, retries: int = 1, **kwargs) -> httpx.Response:
    """HTTP-запрос с одним быстрым повтором на сетевые ошибки/429/5xx."""
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = await client.request(method, url, **kwargs)
            if resp.status_code in _RETRY_STATUSES and attempt < retries:
                log.warning("%s %s -> %s, повтор", method, url, resp.status_code)
                await asyncio.sleep(0.5)
                continue
            if resp.status_code >= 400:
                raise ServiceError(f"{url} вернул {resp.status_code}: {resp.text[:200]}")
            return resp
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            last_exc = exc
            if attempt < retries:
                await asyncio.sleep(0.3)
                continue
    raise ServiceError(f"Сеть/таймаут при обращении к {url}: {last_exc!r}")


class Services:
    def __init__(self, cfg: Config, client: httpx.AsyncClient | None = None) -> None:
        self.cfg = cfg
        self.client = client or make_http_client(cfg)

    async def close(self) -> None:
        await self.client.aclose()

    async def transcribe(self, audio: bytes, filename: str = "audio.ogg") -> str:
        """Whisper-совместимый /audio/transcriptions. OGG/Opus принимается напрямую."""
        data = {
            "model": self.cfg.stt_model,
            "response_format": "json",
            "temperature": "0",
        }
        if self.cfg.stt_language:
            data["language"] = self.cfg.stt_language
        resp = await _request(
            self.client,
            "POST",
            f"{self.cfg.stt_base_url.rstrip('/')}/audio/transcriptions",
            headers={"Authorization": f"Bearer {self.cfg.stt_api_key}"},
            data=data,
            files={"file": (filename, audio)},
        )
        return parse_transcript(resp.json())

    async def translate(self, text: str) -> str:
        resp = await _request(
            self.client,
            "POST",
            f"{self.cfg.llm_base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {self.cfg.llm_api_key}"},
            json=build_translate_payload(self.cfg.llm_model, text),
        )
        return parse_translation(resp.json())

    async def synthesize(self, text: str) -> tuple[bytes, str]:
        """Возвращает (аудио, имя файла). edge -> mp3, openai -> ogg/opus.

        Telegram sendVoice принимает OGG/Opus, MP3 и M4A, поэтому конвертация не нужна.
        """
        provider = self.cfg.tts_provider
        if provider == "openai":
            resp = await _request(
                self.client,
                "POST",
                f"{self.cfg.tts_base_url.rstrip('/')}/audio/speech",
                headers={"Authorization": f"Bearer {self.cfg.tts_api_key or self.cfg.llm_api_key}"},
                json={
                    "model": self.cfg.tts_model,
                    "voice": self.cfg.tts_voice,
                    "input": text,
                    "response_format": "opus",
                },
            )
            return resp.content, "translation.ogg"
        if provider == "edge":
            import edge_tts  # импорт здесь, чтобы тесты и режим none не требовали пакета

            communicate = edge_tts.Communicate(text, self.cfg.edge_tts_voice)
            buf = bytearray()
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    buf.extend(chunk["data"])
            if not buf:
                raise ServiceError("edge-tts вернул пустое аудио")
            return bytes(buf), "translation.mp3"
        raise ServiceError("Озвучка отключена (TTS_PROVIDER=none)")
