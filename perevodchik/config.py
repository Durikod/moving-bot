"""Конфигурация из переменных окружения (.env). Секреты в коде не хранятся."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on", "y", "да"}


def parse_int_set(value: str | None) -> frozenset[int]:
    result: set[int] = set()
    for part in (value or "").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            result.add(int(part))
    return frozenset(result)


@dataclass(frozen=True)
class Config:
    bot_token: str
    stt_api_key: str
    stt_base_url: str = "https://api.groq.com/openai/v1"
    stt_model: str = "whisper-large-v3-turbo"
    stt_language: str = "en"
    llm_api_key: str = ""
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "llama-3.1-8b-instant"
    tts_provider: str = "edge"
    edge_tts_voice: str = "ru-RU-DmitryNeural"
    tts_api_key: str = ""
    tts_base_url: str = "https://api.openai.com/v1"
    tts_model: str = "gpt-4o-mini-tts"
    tts_voice: str = "alloy"
    tts_max_chars: int = 700
    max_duration_sec: int = 180
    http_timeout: float = 30.0
    debug_timings: bool = False
    allowed_user_ids: frozenset[int] = field(default_factory=frozenset)
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        e = dict(os.environ if env is None else env)

        def get(name: str, default: str = "") -> str:
            value = e.get(name)
            return default if value is None or value.strip() == "" else value.strip()

        bot_token = get("BOT_TOKEN")
        stt_key = get("STT_API_KEY")
        stt_url = get("STT_BASE_URL", "https://api.groq.com/openai/v1")
        missing = [n for n, v in (("BOT_TOKEN", bot_token), ("STT_API_KEY", stt_key)) if not v]
        if missing:
            raise RuntimeError(
                "Не заданы обязательные переменные окружения: " + ", ".join(missing)
                + ". Скопируйте .env.example в .env и заполните."
            )
        provider = get("TTS_PROVIDER", "edge").lower()
        if provider not in {"edge", "openai", "none"}:
            raise RuntimeError("TTS_PROVIDER должен быть edge, openai или none")
        return cls(
            bot_token=bot_token,
            stt_api_key=stt_key,
            stt_base_url=stt_url,
            stt_model=get("STT_MODEL", "whisper-large-v3-turbo"),
            stt_language=get("STT_LANGUAGE", "en"),
            # LLM по умолчанию использует тот же ключ/endpoint, что и STT
            llm_api_key=get("LLM_API_KEY", stt_key),
            llm_base_url=get("LLM_BASE_URL", stt_url),
            llm_model=get("LLM_MODEL", "llama-3.1-8b-instant"),
            tts_provider=provider,
            edge_tts_voice=get("EDGE_TTS_VOICE", "ru-RU-DmitryNeural"),
            tts_api_key=get("TTS_API_KEY"),
            tts_base_url=get("TTS_BASE_URL", "https://api.openai.com/v1"),
            tts_model=get("TTS_MODEL", "gpt-4o-mini-tts"),
            tts_voice=get("TTS_VOICE", "alloy"),
            tts_max_chars=int(get("TTS_MAX_CHARS", "700")),
            max_duration_sec=int(get("MAX_DURATION_SEC", "180")),
            http_timeout=float(get("HTTP_TIMEOUT", "30")),
            debug_timings=parse_bool(e.get("DEBUG_TIMINGS")),
            allowed_user_ids=parse_int_set(e.get("ALLOWED_USER_IDS")),
            log_level=get("LOG_LEVEL", "INFO").upper(),
        )
