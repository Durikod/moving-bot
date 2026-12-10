"""Бизнес-расчёты «Темщика». Вся математика — здесь, в коде, а не в LLM."""
from __future__ import annotations

import re
from dataclasses import dataclass

# Канонические имена параметров и их русские/английские псевдонимы.
ALIASES: dict[str, str] = {
    "цена": "price", "price": "price", "p": "price",
    "расход": "var_cost", "себестоимость": "var_cost", "переменные": "var_cost",
    "cost": "var_cost", "vc": "var_cost",
    "комиссия": "commission", "commission": "commission",
    "постоянные": "fixed", "фикс": "fixed", "fixed": "fixed",
    "cac": "cac", "привлечение": "cac",
    "прибыль": "target_profit", "цель": "target_profit", "target": "target_profit",
    "выручка": "revenue", "revenue": "revenue",
    "cogs": "cogs", "опер": "opex", "opex": "opex", "расходы": "opex",
    "налог": "tax_profit", "налог_выручка": "tax_revenue",
    "ежемес": "monthly", "месяц": "monthly", "monthly": "monthly",
    "запас": "reserve_months", "reserve": "reserve_months",
}


def parse_number(raw: str) -> float:
    """'1 200,5' / '10%' / '1200.5' -> float. ValueError с русским текстом."""
    s = raw.strip().replace("\u00a0", "").replace(" ", "").replace("%", "")
    s = s.replace(",", ".")
    try:
        value = float(s)
    except ValueError:
        raise ValueError(f"Не понял число: «{raw}»") from None
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(f"Некорректное число: «{raw}»")
    return value


def parse_args(text: str, order: list[str]) -> dict[str, float]:
    """Разбирает аргументы вида `цена=100 расход=40` и/или позиционные `100 40`.

    order — канонические имена для позиционных аргументов.
    """
    result: dict[str, float] = {}
    positional: list[str] = []
    for token in text.split():
        if "=" in token:
            key, _, val = token.partition("=")
            canon = ALIASES.get(key.strip().lower())
            if canon is None:
                raise ValueError(f"Неизвестный параметр: «{key}»")
            result[canon] = parse_number(val)
        else:
            positional.append(token)
    free = [name for name in order if name not in result]
    if len(positional) > len(free):
        raise ValueError("Слишком много аргументов.")
    for name, token in zip(free, positional):
        result[name] = parse_number(token)
    return result


def parse_items(text: str) -> list[tuple[str, float]]:
    """'аренда 1200, оборудование 5000; реклама 800' -> [(name, amount), ...]."""
    items: list[tuple[str, float]] = []
    for chunk in re.split(r"[,;\n]+", text):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = chunk.replace(":", " ").replace("=", " ").rsplit(None, 1)
        if len(parts) != 2:
            raise ValueError(f"Не понял статью: «{chunk}» (нужно «название сумма»)")
        items.append((parts[0].strip(), parse_number(parts[1])))
    return items


def _nonneg(name: str, value: float) -> None:
    if value < 0:
        raise ValueError(f"«{name}» не может быть отрицательным.")


def fmt(value: float, digits: int = 2) -> str:
    text = f"{value:,.{digits}f}".replace(",", " ")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


# ---------------------------------------------------------------- стартовые расходы

@dataclass
class StartupCosts:
    items: list[tuple[str, float]]
    one_time: float
    monthly: float
    reserve_months: float
    reserve: float
    total: float


def startup_costs(items: list[tuple[str, float]], monthly: float = 0.0,
                  reserve_months: float = 3.0) -> StartupCosts:
    if not items and monthly <= 0:
        raise ValueError("Нужна хотя бы одна статья расходов.")
    for name, amount in items:
        _nonneg(name, amount)
    _nonneg("ежемес", monthly)
    _nonneg("запас", reserve_months)
    one_time = sum(a for _, a in items)
    reserve = monthly * reserve_months
    return StartupCosts(items, one_time, monthly, reserve_months, reserve, one_time + reserve)


def format_startup(r: StartupCosts) -> str:
    lines = ["💰 Стартовые расходы", ""]
    for name, amount in r.items:
        lines.append(f"• {name}: {fmt(amount)}")
    lines += ["", f"Единоразовые: {fmt(r.one_time)}"]
    if r.monthly:
        lines.append(f"Ежемесячные: {fmt(r.monthly)} × {fmt(r.reserve_months)} мес. запаса = {fmt(r.reserve)}")
    lines.append(f"ИТОГО нужно на старт: {fmt(r.total)}")
    lines.append("\nСовет: добавьте 15–20% на непредвиденное — в реальности оно почти всегда нужно.")
    return "\n".join(lines)


# ---------------------------------------------------------------- юнит-экономика

@dataclass
class UnitEconomics:
    price: float
    commission_amount: float
    var_cost: float
    margin: float
    margin_pct: float
    cac: float
    margin_after_cac: float
    breakeven_units: float | None


def unit_economics(price: float, var_cost: float, commission: float = 0.0,
                   fixed: float = 0.0, cac: float = 0.0) -> UnitEconomics:
    if price <= 0:
        raise ValueError("Цена должна быть больше нуля.")
    for n, v in (("расход", var_cost), ("комиссия", commission), ("постоянные", fixed), ("cac", cac)):
        _nonneg(n, v)
    if commission >= 100:
        raise ValueError("Комиссия должна быть меньше 100%.")
    commission_amount = price * commission / 100
    margin = price - commission_amount - var_cost
    breakeven = None
    if fixed > 0 and margin > 0:
        breakeven = fixed / margin
    return UnitEconomics(price, commission_amount, var_cost, margin, margin / price * 100,
                         cac, margin - cac, breakeven)


def format_unit(r: UnitEconomics) -> str:
    lines = [
        "📦 Юнит-экономика (на 1 единицу)", "",
        f"Цена: {fmt(r.price)}",
        f"Комиссия/эквайринг: −{fmt(r.commission_amount)}",
        f"Переменные расходы: −{fmt(r.var_cost)}",
        f"Маржа с единицы: {fmt(r.margin)} ({fmt(r.margin_pct, 1)}%)",
    ]
    if r.cac:
        lines.append(f"Стоимость привлечения клиента (CAC): −{fmt(r.cac)}")
        lines.append(f"Маржа после CAC: {fmt(r.margin_after_cac)}")
    if r.breakeven_units is not None:
        lines.append(f"Точка безубыточности: {fmt(r.breakeven_units, 1)} ед./мес. (с учётом постоянных расходов)")
    if r.margin <= 0:
        lines.append("\n⚠️ Маржа ≤ 0: каждая продажа увеличивает убыток. Пересмотрите цену или себестоимость.")
    elif r.cac and r.margin_after_cac <= 0:
        lines.append("\n⚠️ Одна продажа не окупает привлечение клиента — нужны повторные покупки или дешевле трафик.")
    return "\n".join(lines)


# ---------------------------------------------------------------- безубыточность

@dataclass
class BreakEven:
    margin: float
    units: float
    units_ceil: int
    revenue: float
    target_profit: float


def break_even(price: float, var_cost: float, fixed: float, target_profit: float = 0.0) -> BreakEven:
    if price <= 0:
        raise ValueError("Цена должна быть больше нуля.")
    _nonneg("расход", var_cost)
    _nonneg("постоянные", fixed)
    margin = price - var_cost
    if margin <= 0:
        raise ValueError("Цена не выше переменных расходов — безубыточности не достичь.")
    units = (fixed + target_profit) / margin
    units_ceil = int(-(-units // 1))
    return BreakEven(margin, units, units_ceil, units_ceil * price, target_profit)


def format_break_even(r: BreakEven) -> str:
    goal = "для целевой прибыли" if r.target_profit else "для выхода в ноль"
    lines = [
        "⚖️ Точка безубыточности", "",
        f"Маржа с единицы: {fmt(r.margin)}",
        f"Нужно продать {goal}: {r.units_ceil} ед. (точно: {fmt(r.units, 1)})",
        f"Выручка в этой точке: {fmt(r.revenue)}",
    ]
    if r.target_profit:
        lines.append(f"Целевая прибыль: {fmt(r.target_profit)}")
    return "\n".join(lines)


# ---------------------------------------------------------------- простой P&L

@dataclass
class PnL:
    revenue: float
    cogs: float
    gross: float
    gross_pct: float
    opex: float
    operating: float
    tax: float
    net: float
    net_pct: float


def pnl(revenue: float, cogs: float = 0.0, opex: float = 0.0,
        tax_profit: float = 0.0, tax_revenue: float = 0.0) -> PnL:
    if revenue < 0:
        raise ValueError("Выручка не может быть отрицательной.")
    _nonneg("cogs", cogs)
    _nonneg("опер", opex)
    for n, v in (("налог", tax_profit), ("налог_выручка", tax_revenue)):
        if not 0 <= v <= 100:
            raise ValueError(f"«{n}» — процент от 0 до 100.")
    gross = revenue - cogs
    operating = gross - opex
    tax = revenue * tax_revenue / 100 + max(operating, 0) * tax_profit / 100
    net = operating - tax
    pct = (lambda x: x / revenue * 100 if revenue else 0.0)
    return PnL(revenue, cogs, gross, pct(gross), opex, operating, tax, net, pct(net))


def format_pnl(r: PnL) -> str:
    lines = [
        "📊 Простой P&L (за период)", "",
        f"Выручка: {fmt(r.revenue)}",
        f"Себестоимость (COGS): −{fmt(r.cogs)}",
        f"Валовая прибыль: {fmt(r.gross)} ({fmt(r.gross_pct, 1)}%)",
        f"Операционные расходы: −{fmt(r.opex)}",
        f"Операционная прибыль: {fmt(r.operating)}",
        f"Налоги: −{fmt(r.tax)}",
        f"ЧИСТАЯ ПРИБЫЛЬ: {fmt(r.net)} ({fmt(r.net_pct, 1)}%)",
    ]
    if r.net < 0:
        lines.append("\n⚠️ Период убыточный.")
    lines.append("\nСтавки налогов задаёте вы сами — проверьте актуальные для ФОП/LLC у бухгалтера.")
    return "\n".join(lines)
