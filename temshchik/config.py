"""Настройки из переменных окружения (.env). Секретов в коде нет."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv


@dataclass
class Config:
    bot_token: str
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    db_path: str = "temshchik.db"
    history_limit: int = 12
    llm_timeout: float = 90.0
    allowed_user_ids: set[int] = field(default_factory=set)

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_api_key.strip())


def load_config() -> Config:
    load_dotenv()
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN не задан. Скопируйте .env.example в .env и впишите токен от @BotFather.")
    allowed = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x.strip().isdigit()}
    return Config(
        bot_token=token,
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/"),
        llm_model=os.getenv("LLM_MODEL", "gpt-4o-mini").strip(),
        db_path=os.getenv("DB_PATH", "temshchik.db").strip(),
        history_limit=int(os.getenv("HISTORY_LIMIT", "12")),
        llm_timeout=float(os.getenv("LLM_TIMEOUT", "90")),
        allowed_user_ids=allowed,
    )
