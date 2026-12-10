"""«Темщик» — Telegram-бот для обсуждения бизнес-идей (Украина / США)."""
from __future__ import annotations

import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.error import BadRequest, TelegramError
from telegram.ext import (Application, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, TypeHandler, filters)

import calculations as calc
import prompts
from config import Config, load_config
from llm import LLMClient, LLMError
from notebook import Notebook

log = logging.getLogger("temshchik")

TG_LIMIT = 4000
AI_OFF = ("🤖 AI не настроен: в .env не задан LLM_API_KEY. Блокнот и расчёты (/costs, /unit, /breakeven, /pnl) "
          "работают, а для обсуждения идей, /research, /plan и /otgovori нужен ключ — см. README.")

HELP = """Я — Темщик 🧐 Обсуждаю бизнес-идеи (Украина и США), считаю цифры и честно говорю, если идея слабая.

💬 Просто пишите мне — отвечу как скептичный бизнес-партнёр.

Обсуждение:
/otgovori <идея> — отговорю: минусы, риски, плюсы, вердикт
/research <идея> — рынок и конкуренты
/plan <идея> — пошаговый план запуска
/country ua|us|both — на какую страну ориентироваться
/reset — забыть текущий разговор

Расчёты (считаю в коде, без AI):
/costs аренда 1200, оборудование 5000 | ежемес=2000 запас=3 — стартовые расходы
/unit цена расход [комиссия%] [постоянные] [cac] — юнит-экономика
  пример: /unit 100 40 3 20000 15
/breakeven цена расход постоянные [целевая_прибыль] — точка безубыточности
  пример: /breakeven 100 40 20000
/pnl выручка [cogs] [опер] [налог%] [налог_выручка%] — простой P&L
  пример: /pnl выручка=50000 cogs=20000 опер=15000 налог_выручка=5

Блокнот идей:
/notebook — 📌 текущие идеи сверху, ниже журнал новых
/add <текст> — записать идею в журнал
/pin <№> /unpin <№> — закрепить / открепить идею
/del <№> — удалить идею
/pinmsg — закреплённое сообщение в чате с текущими идеями (обновляется само)
/unpinmsg — убрать его"""


# ------------------------------------------------------------------ утилиты

def split_text(text: str, limit: int = TG_LIMIT) -> list[str]:
    parts: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip("\n")
    if text.strip():
        parts.append(text)
    return parts or [""]


async def reply(update: Update, text: str, **kwargs) -> None:
    for part in split_text(text):
        await update.effective_message.reply_text(part, **kwargs)


IDEA_PATTERN = re.compile(
    r"(хочу\s+(открыть|запустить|начать|создать|сделать|организовать)|есть\s+идея|идея\s*[:\-—]|"
    r"а\s+что\s+если|думаю\s+(открыть|запустить|начать|сделать)|планирую\s+(открыть|запустить|начать)|"
    r"мысль\s*[:\-—]|надумал|придумал|такая\s+идея|хотел\s+бы\s+(открыть|запустить))",
    re.IGNORECASE,
)


def looks_like_idea(text: str) -> bool:
    return len(text.strip()) >= 20 and bool(IDEA_PATTERN.search(text))


def build_system_prompt(country: str, pinned_ideas: list, extra: str = "") -> str:
    parts = [prompts.BASE_PROMPT, prompts.COUNTRY_HINTS.get(country, prompts.COUNTRY_HINTS["both"])]
    if pinned_ideas:
        ideas = "\n".join(f"{i.n}. {i.text}" for i in pinned_ideas)
        parts.append("Текущие (закреплённые) идеи пользователя из блокнота:\n" + ideas)
    if extra:
        parts.append(extra)
    return "\n\n".join(parts)


def services(context: ContextTypes.DEFAULT_TYPE) -> tuple[Config, Notebook, LLMClient]:
    d = context.application.bot_data
    return d["config"], d["notebook"], d["llm"]


def remember_chat(update: Update, nb: Notebook) -> None:
    user, chat = update.effective_user, update.effective_chat
    st = nb.get_state(user.id)
    if st["chat_id"] != chat.id and st["pinned_message_id"] is None:
        nb.set_pinned_message(user.id, chat.id, None)


async def refresh_pinned_message(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> None:
    """Обновляет закреплённое сообщение со списком текущих идей, если оно есть."""
    _, nb, _ = services(context)
    st = nb.get_state(user_id)
    if not st["pinned_message_id"] or not st["chat_id"]:
        return
    try:
        await context.bot.edit_message_text(pinned_text(nb, user_id), chat_id=st["chat_id"],
                                            message_id=st["pinned_message_id"])
    except BadRequest as exc:
        if "not modified" in str(exc).lower():
            return
        log.warning("Не удалось обновить закреплённое сообщение: %s", exc)
        nb.set_pinned_message(user_id, st["chat_id"], None)
    except TelegramError as exc:
        log.warning("Ошибка обновления закреплённого сообщения: %s", exc)


def pinned_text(nb: Notebook, user_id: int) -> str:
    pinned = nb.pinned(user_id)
    lines = ["📌 ТЕКУЩИЕ ИДЕИ"]
    lines += [f"{i.n}. {i.text}" for i in pinned] or ["— пока пусто (/pin номер)"]
    return "\n".join(lines)[:TG_LIMIT]


# ------------------------------------------------------------------ доступ

async def access_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg, _, _ = services(context)
    user = update.effective_user
    if cfg.allowed_user_ids and (user is None or user.id not in cfg.allowed_user_ids):
        if update.effective_message:
            await update.effective_message.reply_text("Этот бот приватный. 🔒")
        raise ApplicationHandlerStop


# ------------------------------------------------------------------ общие команды

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg, nb, _ = services(context)
    remember_chat(update, nb)
    name = update.effective_user.first_name or "друг"
    note = "" if cfg.llm_configured else "\n\n" + AI_OFF
    await reply(update, f"Привет, {name}! 👋\n\n{HELP}{note}")


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await reply(update, HELP)


async def country_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _, nb, _ = services(context)
    arg = (context.args[0].lower() if context.args else "")
    names = {"ua": "Украина 🇺🇦", "us": "США 🇺🇸", "both": "Украина и США"}
    if arg not in names:
        cur = nb.get_state(update.effective_user.id)["country"]
        await reply(update, f"Сейчас фокус: {names[cur]}.\nИзменить: /country ua | us | both")
        return
    nb.set_country(update.effective_user.id, arg)
    await reply(update, f"Ок, фокус: {names[arg]}.")


async def reset_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("history", None)
    await reply(update, "Контекст разговора очищен. Блокнот не тронут. ✅")


# ------------------------------------------------------------------ расчёты

async def _calc(update: Update, fn, usage: str) -> None:
    text = " ".join(update.effective_message.text.split(maxsplit=1)[1:]) if update.effective_message.text else ""
    if not text.strip():
        await reply(update, usage)
        return
    try:
        await reply(update, fn(text))
    except ValueError as exc:
        await reply(update, f"⚠️ {exc}\n\n{usage}")


def _costs(text: str) -> str:
    segments = text.split("|")
    items = calc.parse_items(segments[0]) if segments[0].strip() else []
    opts = calc.parse_args(" ".join(segments[1:]), ["monthly", "reserve_months"])
    return calc.format_startup(calc.startup_costs(items, opts.get("monthly", 0.0), opts.get("reserve_months", 3.0)))


def _unit(text: str) -> str:
    a = calc.parse_args(text, ["price", "var_cost", "commission", "fixed", "cac"])
    if "price" not in a or "var_cost" not in a:
        raise ValueError("Нужны минимум цена и расход.")
    return calc.format_unit(calc.unit_economics(a["price"], a["var_cost"], a.get("commission", 0.0),
                                                a.get("fixed", 0.0), a.get("cac", 0.0)))


def _breakeven(text: str) -> str:
    a = calc.parse_args(text, ["price", "var_cost", "fixed", "target_profit"])
    if not {"price", "var_cost", "fixed"} <= a.keys():
        raise ValueError("Нужны цена, расход и постоянные расходы.")
    return calc.format_break_even(calc.break_even(a["price"], a["var_cost"], a["fixed"], a.get("target_profit", 0.0)))


def _pnl(text: str) -> str:
    a = calc.parse_args(text, ["revenue", "cogs", "opex", "tax_profit", "tax_revenue"])
    if "revenue" not in a:
        raise ValueError("Нужна выручка.")
    return calc.format_pnl(calc.pnl(a["revenue"], a.get("cogs", 0.0), a.get("opex", 0.0),
                                    a.get("tax_profit", 0.0), a.get("tax_revenue", 0.0)))


async def costs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _calc(update, _costs, "Пример: /costs аренда 1200, оборудование 5000, реклама 800 | ежемес=2000 запас=3")


async def unit_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _calc(update, _unit, "Пример: /unit 100 40 3 20000 15\n(цена, расход на единицу, комиссия %, постоянные в мес., CAC)")


async def breakeven_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _calc(update, _breakeven, "Пример: /breakeven 100 40 20000 5000\n(цена, расход на единицу, постоянные, целевая прибыль)")


async def pnl_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _calc(update, _pnl, "Пример: /pnl выручка=50000 cogs=20000 опер=15000 налог_выручка=5\n(налог = % от прибыли, налог_выручка = % от выручки)")


# ------------------------------------------------------------------ блокнот

async def notebook_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _, nb, _ = services(context)
    remember_chat(update, nb)
    await reply(update, nb.render(update.effective_user.id))


async def add_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _, nb, _ = services(context)
    text = " ".join(context.args)
    if not text.strip():
        await reply(update, "Напишите идею: /add открыть мини-пекарню в Одессе")
        return
    idea = nb.add(update.effective_user.id, text, source="manual")
    await reply(update, f"✅ Записал в журнал как №{idea.n}. Закрепить: /pin {idea.n}")
    await refresh_pinned_message(context, update.effective_user.id)


def _number_arg(context: ContextTypes.DEFAULT_TYPE) -> int | None:
    if context.args and context.args[0].lstrip("#").isdigit():
        return int(context.args[0].lstrip("#"))
    return None


async def pin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _set_pin(update, context, True)


async def unpin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _set_pin(update, context, False)


async def _set_pin(update: Update, context: ContextTypes.DEFAULT_TYPE, pinned: bool) -> None:
    _, nb, _ = services(context)
    cmd = "pin" if pinned else "unpin"
    n = _number_arg(context)
    if n is None:
        await reply(update, f"Укажите номер идеи: /{cmd} 3")
        return
    if not nb.set_pinned(update.effective_user.id, n, pinned):
        await reply(update, f"Идеи №{n} нет. Список: /notebook")
        return
    await reply(update, f"📌 Идея №{n} закреплена." if pinned else f"Идея №{n} откреплена и осталась в журнале.")
    await refresh_pinned_message(context, update.effective_user.id)


async def del_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _, nb, _ = services(context)
    n = _number_arg(context)
    if n is None:
        await reply(update, "Укажите номер идеи: /del 3")
        return
    if nb.delete(update.effective_user.id, n):
        await reply(update, f"🗑 Идея №{n} удалена.")
        await refresh_pinned_message(context, update.effective_user.id)
    else:
        await reply(update, f"Идеи №{n} нет. Список: /notebook")


async def pinmsg_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _, nb, _ = services(context)
    uid, chat_id = update.effective_user.id, update.effective_chat.id
    old = nb.get_state(uid)
    if old["pinned_message_id"] and old["chat_id"]:
        try:
            await context.bot.unpin_chat_message(old["chat_id"], old["pinned_message_id"])
        except TelegramError:
            pass
    msg = await update.effective_message.reply_text(pinned_text(nb, uid))
    nb.set_pinned_message(uid, chat_id, msg.message_id)
    try:
        await context.bot.pin_chat_message(chat_id, msg.message_id, disable_notification=True)
        await reply(update, "📌 Готово: сообщение закреплено и будет обновляться при изменении текущих идей.")
    except TelegramError as exc:
        log.warning("pin_chat_message: %s", exc)
        await reply(update, "Сообщение создал и буду обновлять, но закрепить не смог "
                            "(в группах боту нужны права администратора). Закрепите вручную.")


async def unpinmsg_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _, nb, _ = services(context)
    uid = update.effective_user.id
    st = nb.get_state(uid)
    if st["pinned_message_id"] and st["chat_id"]:
        try:
            await context.bot.unpin_chat_message(st["chat_id"], st["pinned_message_id"])
        except TelegramError:
            pass
    nb.set_pinned_message(uid, update.effective_chat.id, None)
    await reply(update, "Закреплённое сообщение больше не обновляется.")


# ------------------------------------------------------------------ AI

def _history(context: ContextTypes.DEFAULT_TYPE) -> list[dict]:
    return context.user_data.setdefault("history", [])


async def ask_llm(update: Update, context: ContextTypes.DEFAULT_TYPE, user_text: str,
                  mode_prompt: str = "", remember: bool = True) -> None:
    cfg, nb, llm = services(context)
    if not llm.configured:
        await reply(update, AI_OFF)
        return
    uid = update.effective_user.id
    state = nb.get_state(uid)
    system = build_system_prompt(state["country"], nb.pinned(uid), mode_prompt)
    history = _history(context)
    messages = [{"role": "system", "content": system}, *history[-cfg.history_limit:],
                {"role": "user", "content": user_text}]
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)
    try:
        answer = await llm.complete(messages)
    except LLMError as exc:
        await reply(update, f"⚠️ {exc}")
        return
    if remember:
        history += [{"role": "user", "content": user_text}, {"role": "assistant", "content": answer}]
        del history[:-cfg.history_limit * 2]
    await reply(update, answer)


async def _mode_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE, mode_prompt: str, usage: str,
                    label: str) -> None:
    idea = " ".join(context.args).strip()
    if not idea:
        await reply(update, usage)
        return
    await ask_llm(update, context, f"{label}: {idea}", mode_prompt)


async def research_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _mode_cmd(update, context, prompts.RESEARCH_PROMPT, "Пример: /research доставка еды для собак в Киеве", "Исследуй идею")


async def plan_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _mode_cmd(update, context, prompts.PLAN_PROMPT, "Пример: /plan небольшая клининговая компания в Остине, США", "Составь план запуска для идеи")


async def otgovori_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _mode_cmd(update, context, prompts.OTGOVORI_PROMPT, "Пример: /otgovori открыть кофейню у метро в Одессе", "Отговори меня от идеи")


# ------------------------------------------------------------------ обычный чат

async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _, nb, _ = services(context)
    remember_chat(update, nb)
    text = update.effective_message.text or ""
    await ask_llm(update, context, text)
    if looks_like_idea(text):
        pending = context.user_data.setdefault("pending", {})
        key = str(update.effective_message.message_id)
        pending[key] = text
        for old in list(pending)[:-10]:
            pending.pop(old, None)
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("💾 В журнал", callback_data=f"save:{key}"),
            InlineKeyboardButton("📌 Сохранить и закрепить", callback_data=f"savepin:{key}"),
            InlineKeyboardButton("Не надо", callback_data=f"skip:{key}"),
        ]])
        await update.effective_message.reply_text("Похоже на новую идею. Записать в блокнот?", reply_markup=kb)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _, nb, _ = services(context)
    query = update.callback_query
    await query.answer()
    action, _, key = (query.data or "").partition(":")
    text = context.user_data.get("pending", {}).pop(key, None)
    if action == "skip":
        await query.edit_message_text("Ок, не записываю.")
        return
    if text is None or action not in ("save", "savepin"):
        await query.edit_message_text("Эта подсказка устарела. Запишите идею вручную: /add текст")
        return
    idea = nb.add(update.effective_user.id, text, pinned=action == "savepin", source="auto")
    where = "закреплена в «Текущих идеях»" if idea.pinned else "записана в журнал"
    await query.edit_message_text(f"✅ Идея №{idea.n} {where}. Весь блокнот: /notebook")
    await refresh_pinned_message(context, update.effective_user.id)


# ------------------------------------------------------------------ ошибки и запуск

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("Необработанная ошибка", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text("Что-то пошло не так 😕 Попробуйте ещё раз чуть позже.")
        except TelegramError:
            pass


COMMANDS = [
    ("start", "Начать"), ("help", "Список команд"), ("otgovori", "Отговорить от идеи"),
    ("research", "Рынок и конкуренты"), ("plan", "План запуска"), ("costs", "Стартовые расходы"),
    ("unit", "Юнит-экономика"), ("breakeven", "Точка безубыточности"), ("pnl", "Простой P&L"),
    ("notebook", "Блокнот идей"), ("add", "Добавить идею"), ("pin", "Закрепить идею"),
    ("unpin", "Открепить идею"), ("del", "Удалить идею"), ("pinmsg", "Закреплённое сообщение"),
    ("country", "Страна: ua/us/both"), ("reset", "Очистить контекст"),
]


async def post_init(app: Application) -> None:
    from telegram import BotCommand
    await app.bot.set_my_commands([BotCommand(c, d) for c, d in COMMANDS])


def build_app(cfg: Config) -> Application:
    app = Application.builder().token(cfg.bot_token).post_init(post_init).build()
    app.bot_data["config"] = cfg
    app.bot_data["notebook"] = Notebook(cfg.db_path)
    app.bot_data["llm"] = LLMClient(cfg.llm_api_key, cfg.llm_base_url, cfg.llm_model, cfg.llm_timeout)

    app.add_handler(TypeHandler(Update, access_guard), group=-1)
    handlers = {
        "start": start, "help": help_cmd, "country": country_cmd, "reset": reset_cmd,
        "costs": costs_cmd, "unit": unit_cmd, "breakeven": breakeven_cmd, "pnl": pnl_cmd,
        "notebook": notebook_cmd, "add": add_cmd, "pin": pin_cmd, "unpin": unpin_cmd, "del": del_cmd,
        "pinmsg": pinmsg_cmd, "unpinmsg": unpinmsg_cmd,
        "research": research_cmd, "plan": plan_cmd, "otgovori": otgovori_cmd,
    }
    for name, fn in handlers.items():
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(on_callback, pattern=r"^(save|savepin|skip):"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(error_handler)
    return app


def main() -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # в URL запросов Telegram есть токен
    cfg = load_config()
    log.info("Запуск Темщика. AI: %s", f"вкл ({cfg.llm_model})" if cfg.llm_configured else "выкл (нет LLM_API_KEY)")
    build_app(cfg).run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
