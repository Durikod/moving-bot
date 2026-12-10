import bot
from config import Config


def test_looks_like_idea():
    assert bot.looks_like_idea("Хочу открыть мини-пекарню в Одессе, как думаешь?")
    assert bot.looks_like_idea("Есть идея: возить мебель между штатами")
    assert not bot.looks_like_idea("Привет")
    assert not bot.looks_like_idea("Сколько стоит ФОП в год, если оборот небольшой?")


def test_split_text_respects_limit():
    text = "\n".join(["строка " * 20] * 100)
    parts = bot.split_text(text, 1000)
    assert all(len(p) <= 1000 for p in parts)
    assert "".join(p.replace("\n", "") for p in parts).replace(" ", "") == text.replace("\n", "").replace(" ", "")


def test_calc_handlers():
    assert "Маржа" in bot._unit("100 40 3 20000 15")
    assert "безубыточности" in bot._breakeven("100 40 20000").lower()
    assert "ЧИСТАЯ ПРИБЫЛЬ" in bot._pnl("выручка=50000 cogs=20000 опер=15000 налог_выручка=5")
    assert "ИТОГО" in bot._costs("аренда 1200, оборудование 5000 | ежемес=2000 запас=3")


def test_system_prompt_includes_pinned_ideas(tmp_path):
    from notebook import Notebook
    nb = Notebook(str(tmp_path / "x.db"))
    nb.add(1, "кофейня", pinned=True)
    prompt = bot.build_system_prompt("ua", nb.pinned(1))
    assert "кофейня" in prompt and "Украина" in prompt


def test_build_app_without_llm_key(tmp_path):
    cfg = Config(bot_token="123:TEST", db_path=str(tmp_path / "a.db"))
    app = bot.build_app(cfg)
    assert not app.bot_data["llm"].configured
    assert not cfg.llm_configured
