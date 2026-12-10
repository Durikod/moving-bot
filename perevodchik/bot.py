"""Telegram-бот «Переводчик»: голосовое EN -> текст + перевод RU + озвучка."""
from __future__ import annotations

import logging

from dotenv import load_dotenv
from telegram import Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from config import Config
from services import ServiceError, Services
from utils import (
    Timings,
    audio_filename,
    format_reply,
    split_text,
    truncate_for_tts,
)

log = logging.getLogger("perevodchik")

HELP_TEXT = (
    "🎙 <b>Переводчик</b>\n\n"
    "Пришлите голосовое сообщение на английском — я расшифрую его, переведу на русский "
    "и отвечу текстом и голосом.\n\n"
    "Поддерживаются голосовые, кружки (video note) и аудиофайлы.\n\n"
    "<b>Команды</b>\n"
    "/start — приветствие\n"
    "/help — эта справка\n"
    "/voice — включить/выключить озвучку перевода\n"
    "/debug — показывать тайминги по этапам\n\n"
    "Telegram не умеет «живой» стриминг в ботах: я получаю сообщение только после того, "
    "как вы закончили запись. Обычно ответ приходит через 2–5 секунд."
)


def _is_allowed(cfg: Config, update: Update) -> bool:
    if not cfg.allowed_user_ids:
        return True
    user = update.effective_user
    return bool(user and user.id in cfg.allowed_user_ids)


def _pick_media(message: Message):
    """Возвращает (объект с file_id, длительность, mime, имя) или None."""
    if message.voice:
        v = message.voice
        return v, v.duration, v.mime_type or "audio/ogg"
    if message.audio:
        a = message.audio
        return a, a.duration, a.mime_type
    if message.video_note:
        n = message.video_note
        return n, n.duration, "video/mp4"
    doc = message.document
    if doc and (doc.mime_type or "").startswith(("audio/", "video/")):
        return doc, None, doc.mime_type
    return None


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(context.application.bot_data["cfg"], update):
        return
    await update.effective_message.reply_text(
        "Привет! Я «Переводчик». Отправьте мне голосовое сообщение на английском — "
        "и я пришлю расшифровку, перевод на русский и озвучку.\n\nСправка: /help",
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(context.application.bot_data["cfg"], update):
        return
    await update.effective_message.reply_text(HELP_TEXT, parse_mode=ParseMode.HTML)


async def cmd_debug(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg: Config = context.application.bot_data["cfg"]
    if not _is_allowed(cfg, update):
        return
    current = context.user_data.get("debug", cfg.debug_timings)
    context.user_data["debug"] = not current
    await update.effective_message.reply_text(
        "Тайминги включены ⏱" if not current else "Тайминги выключены"
    )


async def cmd_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg: Config = context.application.bot_data["cfg"]
    if not _is_allowed(cfg, update):
        return
    if cfg.tts_provider == "none":
        await update.effective_message.reply_text("Озвучка отключена в настройках сервера (TTS_PROVIDER=none).")
        return
    current = context.user_data.get("tts", True)
    context.user_data["tts"] = not current
    await update.effective_message.reply_text(
        "Озвучка включена 🔊" if not current else "Озвучка выключена 🔇"
    )


async def _send_chat_action(message: Message, action: str) -> None:
    try:
        await message.chat.send_action(action)
    except TelegramError:
        pass


async def handle_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg: Config = context.application.bot_data["cfg"]
    services: Services = context.application.bot_data["services"]
    message = update.effective_message
    if message is None or not _is_allowed(cfg, update):
        return
    picked = _pick_media(message)
    if picked is None:
        return
    media, duration, mime = picked

    if duration and duration > cfg.max_duration_sec:
        await message.reply_text(
            f"Сообщение слишком длинное ({duration} с). Максимум — {cfg.max_duration_sec} с."
        )
        return

    debug = context.user_data.get("debug", cfg.debug_timings)
    want_tts = cfg.tts_provider != "none" and context.user_data.get("tts", True)
    timings = Timings()
    await _send_chat_action(message, ChatAction.TYPING)

    try:
        # 1. Скачиваем в память, без записи на диск и конвертаций.
        with timings.measure("download"):
            tg_file = await media.get_file()
            audio = bytes(await tg_file.download_as_bytearray())

        # 2. Распознавание (Whisper принимает OGG/Opus напрямую).
        with timings.measure("stt"):
            transcript = await services.transcribe(audio, audio_filename(mime))
        if not transcript:
            await message.reply_text("Не удалось разобрать речь. Попробуйте сказать чётче и ближе к микрофону.")
            return

        # 3. Перевод.
        with timings.measure("translate"):
            translation = await services.translate(transcript)
        if not translation:
            raise ServiceError("Пустой перевод")
    except ServiceError as exc:
        log.error("Ошибка сервиса: %s | %s", exc, timings.as_log())
        await message.reply_text("Не получилось обработать сообщение: сервис распознавания/перевода сейчас недоступен. Попробуйте ещё раз.")
        return
    except TelegramError as exc:
        log.error("Ошибка Telegram при скачивании: %s", exc)
        await message.reply_text("Не удалось скачать файл (Telegram ограничивает ботов 20 МБ). Пришлите сообщение короче.")
        return

    # 4. Текст уходит сразу, не дожидаясь озвучки.
    single = format_reply(transcript, translation)
    text_message: Message | None = None
    timings_sent_inline = False
    if len(single) <= 4000:
        text_message = await message.reply_text(single, parse_mode=ParseMode.HTML)
    else:
        for chunk in split_text(f"🇬🇧 {transcript}", 3500):
            await message.reply_text(chunk)
        for chunk in split_text(f"🇷🇺 {translation}", 3500):
            await message.reply_text(chunk)

    # 5. Озвучка отдельным сообщением.
    if want_tts:
        await _send_chat_action(message, ChatAction.RECORD_VOICE)
        try:
            with timings.measure("tts"):
                voice, name = await services.synthesize(truncate_for_tts(translation, cfg.tts_max_chars))
            await _send_chat_action(message, ChatAction.UPLOAD_VOICE)
            with timings.measure("upload"):
                await message.reply_voice(voice=(name, voice))
        except (ServiceError, TelegramError) as exc:
            log.error("Озвучка не удалась: %s", exc)
            await message.reply_text("Озвучить перевод не получилось, текст выше.")
        except Exception:  # edge-tts бросает собственные исключения
            log.exception("Неожиданная ошибка озвучки")
            await message.reply_text("Озвучить перевод не получилось, текст выше.")

    log.info("user=%s dur=%s %s", update.effective_user.id if update.effective_user else "?", duration, timings.as_log())

    if debug:
        if text_message is not None:
            try:
                await text_message.edit_text(
                    format_reply(transcript, translation, timings.as_text()), parse_mode=ParseMode.HTML
                )
                timings_sent_inline = True
            except TelegramError:
                pass
        if not timings_sent_inline:
            await message.reply_text(timings.as_text())


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("Необработанная ошибка", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text("Что-то пошло не так. Попробуйте ещё раз чуть позже.")
        except TelegramError:
            pass


async def post_init(app: Application) -> None:
    cfg: Config = app.bot_data["cfg"]
    app.bot_data["services"] = Services(cfg)
    log.info("Переводчик запущен: STT=%s, LLM=%s, TTS=%s", cfg.stt_model, cfg.llm_model, cfg.tts_provider)


async def post_shutdown(app: Application) -> None:
    services: Services | None = app.bot_data.get("services")
    if services:
        await services.close()


def build_application(cfg: Config) -> Application:
    app = (
        ApplicationBuilder()
        .token(cfg.bot_token)
        .concurrent_updates(True)  # несколько голосовых обрабатываются параллельно
        .connection_pool_size(16)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.bot_data["cfg"] = cfg
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("debug", cmd_debug))
    app.add_handler(CommandHandler("voice", cmd_voice))
    app.add_handler(
        MessageHandler(
            filters.VOICE | filters.AUDIO | filters.VIDEO_NOTE | filters.Document.AUDIO,
            handle_media,
        )
    )
    app.add_error_handler(on_error)
    return app


def main() -> None:
    load_dotenv()
    cfg = Config.from_env()
    logging.basicConfig(
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        level=getattr(logging, cfg.log_level, logging.INFO),
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # не светим токен в URL
    build_application(cfg).run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
