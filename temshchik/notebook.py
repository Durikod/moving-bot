"""Блокнот идей: SQLite. У каждого пользователя своя нумерация.

Раздел «закреплённые» (pinned=1) — текущие идеи; остальные — журнал новых идей.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone

MAX_IDEA_LEN = 1000
LOG_SHOW_LIMIT = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS ideas (
    user_id    INTEGER NOT NULL,
    n          INTEGER NOT NULL,
    text       TEXT    NOT NULL,
    pinned     INTEGER NOT NULL DEFAULT 0,
    source     TEXT    NOT NULL DEFAULT 'manual',
    created_at TEXT    NOT NULL,
    PRIMARY KEY (user_id, n)
);
CREATE TABLE IF NOT EXISTS user_state (
    user_id           INTEGER PRIMARY KEY,
    chat_id           INTEGER,
    pinned_message_id INTEGER,
    country           TEXT NOT NULL DEFAULT 'both'
);
"""


@dataclass
class Idea:
    n: int
    text: str
    pinned: bool
    source: str
    created_at: str


class Notebook:
    def __init__(self, path: str):
        self.path = path
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    # ------------------------------------------------------------ идеи
    def add(self, user_id: int, text: str, pinned: bool = False, source: str = "manual") -> Idea:
        text = " ".join(text.split())
        if not text:
            raise ValueError("Пустая идея.")
        text = text[:MAX_IDEA_LEN]
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._conn() as c:
            n = c.execute("SELECT COALESCE(MAX(n), 0) + 1 FROM ideas WHERE user_id=?", (user_id,)).fetchone()[0]
            c.execute("INSERT INTO ideas (user_id, n, text, pinned, source, created_at) VALUES (?,?,?,?,?,?)",
                      (user_id, n, text, int(pinned), source, now))
        return Idea(n, text, pinned, source, now)

    def _rows(self, user_id: int, where: str = "", params: tuple = ()) -> list[Idea]:
        with self._conn() as c:
            rows = c.execute(
                f"SELECT n, text, pinned, source, created_at FROM ideas WHERE user_id=? {where} ORDER BY n DESC",
                (user_id, *params)).fetchall()
        return [Idea(r[0], r[1], bool(r[2]), r[3], r[4]) for r in rows]

    def get(self, user_id: int, n: int) -> Idea | None:
        rows = self._rows(user_id, "AND n=?", (n,))
        return rows[0] if rows else None

    def pinned(self, user_id: int) -> list[Idea]:
        return sorted(self._rows(user_id, "AND pinned=1"), key=lambda i: i.n)

    def log(self, user_id: int) -> list[Idea]:
        """Не закреплённые идеи, новые сверху."""
        return self._rows(user_id, "AND pinned=0")

    def set_pinned(self, user_id: int, n: int, pinned: bool) -> bool:
        with self._conn() as c:
            cur = c.execute("UPDATE ideas SET pinned=? WHERE user_id=? AND n=?", (int(pinned), user_id, n))
        return cur.rowcount > 0

    def delete(self, user_id: int, n: int) -> bool:
        with self._conn() as c:
            cur = c.execute("DELETE FROM ideas WHERE user_id=? AND n=?", (user_id, n))
        return cur.rowcount > 0

    # ------------------------------------------------------------ состояние пользователя
    def get_state(self, user_id: int) -> dict:
        with self._conn() as c:
            row = c.execute("SELECT chat_id, pinned_message_id, country FROM user_state WHERE user_id=?",
                            (user_id,)).fetchone()
        if not row:
            return {"chat_id": None, "pinned_message_id": None, "country": "both"}
        return {"chat_id": row[0], "pinned_message_id": row[1], "country": row[2]}

    def _upsert_state(self, user_id: int, **fields) -> None:
        state = self.get_state(user_id)
        state.update(fields)
        with self._conn() as c:
            c.execute(
                "INSERT INTO user_state (user_id, chat_id, pinned_message_id, country) VALUES (?,?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET chat_id=excluded.chat_id, "
                "pinned_message_id=excluded.pinned_message_id, country=excluded.country",
                (user_id, state["chat_id"], state["pinned_message_id"], state["country"]))

    def set_pinned_message(self, user_id: int, chat_id: int | None, message_id: int | None) -> None:
        self._upsert_state(user_id, chat_id=chat_id, pinned_message_id=message_id)

    def set_country(self, user_id: int, country: str) -> None:
        if country not in ("ua", "us", "both"):
            raise ValueError("country должен быть ua, us или both")
        self._upsert_state(user_id, country=country)

    # ------------------------------------------------------------ отображение
    def render(self, user_id: int) -> str:
        pinned = self.pinned(user_id)
        log = self.log(user_id)
        lines = ["📌 ТЕКУЩИЕ ИДЕИ (закреплены)"]
        if pinned:
            lines += [f"{i.n}. {i.text}" for i in pinned]
        else:
            lines.append("— пока пусто. Закрепите идею: /pin номер")
        lines += ["", "🆕 ЖУРНАЛ НОВЫХ ИДЕЙ (сначала свежие)"]
        if log:
            for i in log[:LOG_SHOW_LIMIT]:
                lines.append(f"{i.n}. [{format_date(i.created_at)}] {i.text}")
            if len(log) > LOG_SHOW_LIMIT:
                lines.append(f"… и ещё {len(log) - LOG_SHOW_LIMIT} старых идей")
        else:
            lines.append("— пока пусто. Добавьте: /add текст идеи")
        return "\n".join(lines)


def format_date(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%d.%m %H:%M")
    except ValueError:
        return iso
