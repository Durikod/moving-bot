import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import Config, parse_bool, parse_int_set  # noqa: E402
from services import (  # noqa: E402
    ServiceError,
    Services,
    build_translate_payload,
    parse_transcript,
    parse_translation,
)
from utils import (  # noqa: E402
    Timings,
    audio_filename,
    format_reply,
    split_text,
    truncate_for_tts,
)

BASE = {"BOT_TOKEN": "123:abc", "STT_API_KEY": "k"}


def test_parse_bool_and_ids():
    assert parse_bool("1") and parse_bool("true") and not parse_bool("0")
    assert parse_bool(None, True) is True
    assert parse_int_set("1, 2,x,-3") == frozenset({1, 2, -3})


def test_config_defaults_and_llm_fallback():
    cfg = Config.from_env(BASE)
    assert cfg.stt_model == "whisper-large-v3-turbo"
    assert cfg.llm_api_key == "k" and cfg.llm_base_url == cfg.stt_base_url
    assert cfg.tts_provider == "edge"


def test_config_requires_secrets_and_valid_tts():
    with pytest.raises(RuntimeError, match="BOT_TOKEN"):
        Config.from_env({"STT_API_KEY": "k"})
    with pytest.raises(RuntimeError, match="TTS_PROVIDER"):
        Config.from_env({**BASE, "TTS_PROVIDER": "bad"})


def test_split_text_respects_limit_and_keeps_content():
    text = ("Hello world. " * 500).strip()
    parts = split_text(text, 200)
    assert all(len(p) <= 200 for p in parts)
    assert " ".join(parts).replace("  ", " ").count("Hello world.") == 500
    assert split_text("   ") == []


def test_format_reply_escapes_html():
    out = format_reply("a <b> & c", "x < y", "⏱ всего 1.0с")
    assert "&lt;b&gt;" in out and "&amp;" in out and "x &lt; y" in out
    assert "<code>" in out


def test_truncate_for_tts():
    assert truncate_for_tts("Коротко.", 100) == "Коротко."
    out = truncate_for_tts("Первое предложение. Второе предложение длиннее.", 30)
    assert out == "Первое предложение."


def test_audio_filename():
    assert audio_filename("audio/ogg") == "audio.ogg"
    assert audio_filename("video/mp4") == "audio.mp4"
    assert audio_filename(None) == "audio.ogg"


def test_timings_accumulate():
    t = Timings()
    with t.measure("stt"):
        pass
    with t.measure("stt"):
        pass
    assert "stt" in t.stages and "stt=" in t.as_log()
    assert "распознавание" in t.as_text() and "всего" in t.as_text()


def test_parsers():
    assert parse_transcript({"text": " hi "}) == "hi"
    assert parse_translation({"choices": [{"message": {"content": " привет "}}]}) == "привет"
    with pytest.raises(ServiceError):
        parse_transcript({})
    with pytest.raises(ServiceError):
        parse_translation({"oops": 1})
    payload = build_translate_payload("m", "Hello")
    assert payload["messages"][-1] == {"role": "user", "content": "Hello"} and payload["temperature"] == 0


def _services(handler) -> Services:
    cfg = Config.from_env(BASE)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Services(cfg, client)


def test_transcribe_and_translate_with_mock_transport():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen[request.url.path] = request
        if request.url.path.endswith("/audio/transcriptions"):
            assert request.headers["authorization"] == "Bearer k"
            assert b"whisper-large-v3-turbo" in request.content and b"audio.ogg" in request.content
            return httpx.Response(200, json={"text": "Hello there"})
        body = json.loads(request.content)
        assert body["messages"][1]["content"] == "Hello there"
        return httpx.Response(200, json={"choices": [{"message": {"content": "Привет"}}]})

    async def run():
        s = _services(handler)
        try:
            text = await s.transcribe(b"OggS...", "audio.ogg")
            return text, await s.translate(text)
        finally:
            await s.close()

    assert asyncio.run(run()) == ("Hello there", "Привет")


def test_retry_on_503_then_success_and_error_on_400():
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ок"}}]})

    async def ok():
        s = _services(flaky)
        try:
            return await s.translate("ok")
        finally:
            await s.close()

    assert asyncio.run(ok()) == "ок" and calls["n"] == 2

    async def bad():
        s = _services(lambda r: httpx.Response(400, text="nope"))
        try:
            await s.translate("x")
        finally:
            await s.close()

    with pytest.raises(ServiceError, match="400"):
        asyncio.run(bad())


def test_openai_tts_returns_ogg():
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["response_format"] == "opus"
        return httpx.Response(200, content=b"OggS-audio")

    async def run():
        cfg = Config.from_env({**BASE, "TTS_PROVIDER": "openai", "TTS_API_KEY": "t"})
        s = Services(cfg, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        try:
            return await s.synthesize("привет")
        finally:
            await s.close()

    assert asyncio.run(run()) == (b"OggS-audio", "translation.ogg")
