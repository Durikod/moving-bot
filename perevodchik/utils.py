"""Чистая логика без сети и Telegram: тайминги, форматирование, нарезка текста."""
from __future__ import annotations

import html
import time
from contextlib import contextmanager
from typing import Iterator

TELEGRAM_LIMIT = 4096
_STAGE_TITLES = {
    "download": "скачивание",
    "stt": "распознавание",
    "translate": "перевод",
    "tts": "озвучка",
    "upload": "отправка голоса",
}


class Timings:
    """Замер времени по этапам (в секундах)."""

    def __init__(self) -> None:
        self.stages: dict[str, float] = {}
        self._start = time.perf_counter()

    @contextmanager
    def measure(self, name: str) -> Iterator[None]:
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.stages[name] = self.stages.get(name, 0.0) + (time.perf_counter() - t0)

    def total(self) -> float:
        return time.perf_counter() - self._start

    def as_log(self) -> str:
        parts = [f"{k}={v:.2f}s" for k, v in self.stages.items()]
        return " ".join(parts + [f"total={self.total():.2f}s"])

    def as_text(self) -> str:
        """Человекочитаемая строка таймингов."""
        items = []
        for name, value in self.stages.items():
            items.append(f"{_STAGE_TITLES.get(name, name)} {value:.1f}с")
        items.append(f"всего {self.total():.1f}с")
        return "⏱ " + " · ".join(items)


def split_text(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    """Режет текст на части <= limit, стараясь резать по абзацам/предложениям/пробелам."""
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    chunks: list[str] = []
    while len(text) > limit:
        window = text[:limit]
        cut = max(window.rfind("\n"), window.rfind(". "), window.rfind("! "), window.rfind("? "))
        if cut < limit // 2:
            cut = window.rfind(" ")
        if cut < limit // 2:
            cut = limit - 1
        chunks.append(text[: cut + 1].strip())
        text = text[cut + 1 :].strip()
    if text:
        chunks.append(text)
    return chunks


def format_reply(original: str, translation: str, timings_text: str | None = None) -> str:
    """HTML-сообщение: оригинал + перевод (+ тайминги). Всё экранируется."""
    msg = (
        f"🇬🇧 <i>{html.escape(original)}</i>\n\n"
        f"🇷🇺 <b>{html.escape(translation)}</b>"
    )
    if timings_text:
        msg += f"\n\n<code>{html.escape(timings_text)}</code>"
    return msg


def truncate_for_tts(text: str, max_chars: int) -> str:
    """Обрезает текст для озвучки по границе предложения/слова."""
    text = text.strip()
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    for sep in (". ", "! ", "? ", "; ", ", ", " "):
        idx = cut.rfind(sep)
        if idx >= max_chars // 2:
            return cut[: idx + 1].strip()
    return cut.strip()


def audio_filename(mime_type: str | None, default_ext: str = "ogg") -> str:
    """Имя файла для multipart, чтобы STT-сервис определил формат по расширению."""
    mapping = {
        "audio/ogg": "ogg",
        "audio/opus": "ogg",
        "audio/mpeg": "mp3",
        "audio/mp3": "mp3",
        "audio/mp4": "m4a",
        "audio/x-m4a": "m4a",
        "audio/m4a": "m4a",
        "audio/wav": "wav",
        "audio/x-wav": "wav",
        "audio/webm": "webm",
        "audio/flac": "flac",
        "video/mp4": "mp4",
        "video/webm": "webm",
    }
    ext = mapping.get((mime_type or "").lower().split(";")[0].strip(), default_ext)
    return f"audio.{ext}"
