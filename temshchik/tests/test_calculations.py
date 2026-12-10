import pytest

import calculations as c


def test_parse_number_variants():
    assert c.parse_number("1 200,5") == 1200.5
    assert c.parse_number("10%") == 10
    with pytest.raises(ValueError):
        c.parse_number("abc")
    with pytest.raises(ValueError):
        c.parse_number("nan")


def test_parse_args_positional_and_keyed():
    a = c.parse_args("100 40 комиссия=3", ["price", "var_cost", "commission"])
    assert a == {"price": 100, "var_cost": 40, "commission": 3}
    with pytest.raises(ValueError):
        c.parse_args("цвет=5", ["price"])
    with pytest.raises(ValueError):
        c.parse_args("1 2 3", ["price"])


def test_parse_items():
    items = c.parse_items("аренда 1200, оборудование: 5000; реклама=800")
    assert items == [("аренда", 1200), ("оборудование", 5000), ("реклама", 800)]
    with pytest.raises(ValueError):
        c.parse_items("просто текст")


def test_startup_costs():
    r = c.startup_costs([("a", 1000), ("b", 500)], monthly=200, reserve_months=3)
    assert r.one_time == 1500 and r.reserve == 600 and r.total == 2100
    with pytest.raises(ValueError):
        c.startup_costs([])
    with pytest.raises(ValueError):
        c.startup_costs([("a", -1)])
    assert "2 100" in c.format_startup(r)


def test_unit_economics():
    r = c.unit_economics(100, 40, commission=10, fixed=2000, cac=20)
    assert r.margin == 50
    assert r.margin_pct == 50
    assert r.margin_after_cac == 30
    assert r.breakeven_units == 40
    with pytest.raises(ValueError):
        c.unit_economics(0, 10)
    with pytest.raises(ValueError):
        c.unit_economics(100, 10, commission=100)


def test_unit_economics_negative_margin_warns():
    r = c.unit_economics(10, 20)
    assert r.margin < 0 and r.breakeven_units is None
    assert "⚠️" in c.format_unit(r)


def test_break_even():
    r = c.break_even(100, 40, 20000)
    assert r.units == pytest.approx(333.33, abs=0.01)
    assert r.units_ceil == 334
    assert r.revenue == 33400
    r2 = c.break_even(100, 40, 20000, target_profit=4000)
    assert r2.units_ceil == 400
    with pytest.raises(ValueError):
        c.break_even(40, 40, 100)


def test_pnl():
    r = c.pnl(50000, 20000, 15000, tax_profit=0, tax_revenue=5)
    assert r.gross == 30000
    assert r.operating == 15000
    assert r.tax == 2500
    assert r.net == 12500
    assert r.net_pct == 25
    r2 = c.pnl(1000, 800, 500, tax_profit=20)  # убыток — налог с прибыли не начисляется
    assert r2.tax == 0 and r2.net == -300
    with pytest.raises(ValueError):
        c.pnl(100, tax_profit=150)
    assert c.pnl(0).net_pct == 0


def test_fmt():
    assert c.fmt(1234567.5) == "1 234 567.5"
    assert c.fmt(12.0) == "12"
