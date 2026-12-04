import numpy as np
import pandas as pd
import pytest

from gterm.analysis import lenses as L
from gterm.analysis import quality, sanity
from gterm.data import esef_source, share_classes
from gterm.data.share_classes import ClassQuote


# ---------------------------------------------------------------- 1. every share class
def fake_quotes(table):
    return lambda sym: ClassQuote(sym, *table[sym])


def test_vw_sums_both_classes():
    q = fake_quotes({"VOW.DE": (64.2, "EUR", 295_089_818, 501_295_263), "VOW3.DE": (64.0, "EUR", 206_205_445, 501_295_263)})
    n, note = share_classes.total_shares("VOW3.DE", 64.0, 206_205_445, 501_295_263, quote_fn=q)
    mcap = 295_089_818 * 64.2 + 206_205_445 * 64.0
    assert n * 64.0 == pytest.approx(mcap)
    assert "every share class" in note and "VOW.DE" in note


def test_unlisted_class_valued_at_listed_price():
    q = fake_quotes({"P911.DE": (45.61, "EUR", 455_500_000, 911_000_000)})
    n, note = share_classes.total_shares("P911.DE", 45.61, 455_500_000, quote_fn=q)
    assert n == pytest.approx(911_000_000)
    assert "not listed" in note


def test_unpriced_class_warns():
    q = fake_quotes({"RO.SW": (421.4, "CHF", 106_691_000, 796_765_913), "ROP.SW": (None, "CHF", None, None)})
    n, note = share_classes.total_shares("RO.SW", 421.4, 106_691_000, 796_765_913, quote_fn=q)
    assert n == 106_691_000 and "understated" in note
    q = fake_quotes({"HEN3.DE": (89.0, "EUR", 151e6, 404e6), "HEN.DE": (None, "EUR", None, None)})
    n, note = share_classes.total_shares("HEN3.DE", 89.0, 151e6, 404e6, quote_fn=q)
    assert n == 404e6 and "implied" in note  # believable implied count still used


def test_single_class_unchanged_and_implausible_implied_ignored():
    q = fake_quotes({})
    assert share_classes.total_shares("SAP.DE", 191.0, 1.15e9, 1.15e9, quote_fn=q) == (1.15e9, "")
    assert share_classes.total_shares("LISN.SW", 85500.0, 133_905, 1_086_190, quote_fn=lambda s: ClassQuote(s, None, "CHF", None, None))[0] == 133_905
    assert share_classes.total_shares("X.L", 100.0, 1e6, 10e6, quote_fn=q) == (1e6, "")  # 10x: not believable


# ---------------------------------------------------------------- 3. outlier flags
def test_outlier_flags():
    assert sanity.outlier_flags(2.0, 0.05, 1.0) == ["P/E 2.0 is below 3"]
    assert sanity.outlier_flags(10.0, 0.21, 0.05) == ["dividend yield 21.0% is above 15%", "P/B 0.05 is below 0.1"]
    assert sanity.outlier_flags(float("nan"), None, 1.0) == []
    assert sanity.outlier_flags(-5.0, 0.0, 2.0) == []  # loss-making: no P/E, not an outlier
    assert "data error" in sanity.outlier_message(["x"])


# ---------------------------------------------------------------- 4. debt by business type
def test_debt_basis():
    assert sanity.debt_basis("Financial Services", "Banks - Regional") == "financial"
    assert sanity.debt_basis("Consumer Cyclical", "Auto Manufacturers", "VOW3.DE", 0.30) == "captive"
    assert sanity.debt_basis("Consumer Cyclical", "Auto Manufacturers", "TSLA", 0.10) == "normal"  # no big finance arm
    assert sanity.debt_basis("Industrials", "Specialty Industrial Machinery", "DE") == "captive"
    assert sanity.debt_basis("Technology", "Software", "SAP.DE", 0.2) == "normal"


def stmts(ni, eq, debt, cash, assets, op_margin, rev=1000.0):
    idx = pd.date_range("2021-12-31", periods=len(ni), freq="YE")
    inc = pd.DataFrame({"net_income": ni, "revenue": [rev] * len(ni), "operating_income": [m * rev for m in op_margin],
                        "depreciation": [10.0] * len(ni), "interest_expense": [5.0] * len(ni), "ebitda": [m * rev + 10 for m in op_margin]},
                       index=idx).T
    inc.loc["operating_margin"] = inc.loc["operating_income"] / inc.loc["revenue"]
    bal = pd.DataFrame({"total_equity": [eq] * len(ni), "total_debt": [debt] * len(ni), "cash": [cash] * len(ni),
                        "total_assets": [assets] * len(ni), "net_debt": [debt - cash] * len(ni)}, index=idx).T
    cf = pd.DataFrame({"capex": [-8.0] * len(ni), "operating_cash_flow": [x * 1.1 for x in ni], "dividends_paid": [-5.0] * len(ni),
                       "free_cash_flow": [x for x in ni]}, index=idx).T
    return {"income": inc, "balance": bal, "cashflow": cf}


CAR = dict(ni=[110.0, 120.0, 100.0, 60.0], eq=2000.0, debt=1900.0, cash=300.0, assets=6000.0, op_margin=[0.08, 0.08, 0.06, 0.03])


def test_car_maker_debt_tests_need_industrial_net_cash():
    m = L.metrics(stmts(**CAR), 6.0, 50.0, "Consumer Cyclical", "Auto Manufacturers", "VOW3.DE")
    assert m["debt_basis"] == "captive"
    assert np.isnan(m["debt_equity"]) and np.isnan(m["net_cash_per_share"]) and np.isnan(m["debt_years"])
    assert "finance arm" in m["debt_note"]
    sanity.set_industrial_net_cash("VOW3.DE", 400.0, "2025-12-31")  # net cash
    m = L.metrics(stmts(**CAR), 6.0, 50.0, "Consumer Cyclical", "Auto Manufacturers", "VOW3.DE")
    assert m["debt_equity"] == 0.0 and m["net_cash_per_share"] == pytest.approx(400.0 / 50.0)
    q = quality.compute(stmts(**CAR), "Consumer Cyclical", industry="Auto Manufacturers", symbol="VOW3.DE")
    assert q.values["leverage"] < 0  # net cash
    sanity.set_industrial_net_cash("VOW3.DE", None)
    q = quality.compute(stmts(**CAR), "Consumer Cyclical", industry="Auto Manufacturers", symbol="VOW3.DE")
    assert np.isnan(q.values["leverage"]) and any("Leverage not scored" in n for n in q.notes)


def test_bank_has_no_debt_ratios():
    m = L.metrics(stmts(**CAR), 6.0, 50.0, "Financial Services", "Banks - Diversified", "BNP.PA")
    assert all(np.isnan(m[k]) for k in ("debt_equity", "net_cash_per_share", "debt_years", "interest_cover", "cash_conversion"))
    checks = L.buffett_checks(m, 0.03)
    assert next(c for c in checks if c.name == "Interest cover").passed is None


def test_car_maker_is_cyclical_and_low_pe_on_falling_earnings_is_a_warning():
    # mcap 300 (P/E 5) with earnings down 40% and margins shrinking, P/B 0.15 (would otherwise be an "asset play")
    m = L.metrics(stmts(**CAR), 6.0, 50.0, "Consumer Cyclical", "Auto Manufacturers", "VOW3.DE", dividend_yield=0.08)
    cat, why = L.lynch_category(m)
    assert cat == "Cyclical" and "Auto Manufacturers" in why
    checks = {c.name: c for c in L.lynch_checks(m, cat)}
    assert checks["Earnings direction"].passed is False
    assert checks["Margin direction"].passed is False
    assert checks["Cyclical P/E"].passed is False and "fits here" in checks["Cyclical P/E"].why
    assert m["div_yield"] == 0.08 and m["div_yield_basis"].startswith("dividend per share")


def test_evaluate_carries_flags_and_notes():
    s = stmts(ni=[100.0, 100.0, 100.0], eq=5000.0, debt=10.0, cash=5.0, assets=6000.0, op_margin=[0.1] * 3)
    res = L.evaluate(s, 2.0, 100.0, "Technology", 0.03, industry="Software", symbol="X")  # mcap 200: P/E 2, P/B 0.04
    assert "P/E 2.0 is below 3" in res.data_flags and any("P/B" in f for f in res.data_flags)


# ---------------------------------------------------------------- 2. group accounts, not parent-only
def test_esef_keeps_group_figures_and_skips_separate():
    P = "2025-01-01T00:00:00/2026-01-01T00:00:00"
    base = {"entity": "lei:X", "period": P, "unit": "iso4217:EUR"}
    doc = {"facts": {
        "a": {"value": "100", "dimensions": {**base, "concept": "ifrs-full:Revenue"}},
        "b": {"value": "40", "dimensions": {**base, "concept": "ifrs-full:ProfitLoss",
                                            esef_source.SCOPE_AXIS: "ifrs-full:SeparateMember"}},
        "c": {"value": "25", "dimensions": {**base, "concept": "ifrs-full:ProfitLoss"}},
        "d": {"value": "900", "dimensions": {**base, "concept": "ifrs-full:Assets",
                                             esef_source.SCOPE_AXIS: "ifrs-full:SeparateMember"}},
        "e": {"value": "110", "dimensions": {**base, "concept": "ifrs-full:Revenue",
                                             esef_source.SCOPE_AXIS: "ifrs-full:ConsolidatedMember"}},
    }}
    out, ccys = esef_source.parse_report(doc)
    end = pd.Timestamp("2025-12-31")
    assert out[("ProfitLoss", end)] == 25.0  # group, not the parent's 40
    assert ("Assets", end) not in out  # parent-only balance sheet skipped
    assert out[("Revenue", end)] == 110.0  # explicitly consolidated wins
    assert ccys == {"EUR"}


def test_eu_screener_flags_and_blanks_debt():
    from gterm.data import eu_screener as eu

    df = pd.DataFrame([
        {"symbol": "VOW3.DE", "company": "Volkswagen", "sector": "Consumer Cyclical", "industry": "Auto Manufacturers", "pe": 4.8,
         "div_yield": 0.08, "pb": 0.17, "debt_equity": 1.04, "mcap_eur": 3.2e10, "ev_ebitda": 3.0, "ev_sales": 0.4},
        {"symbol": "BNP.PA", "company": "BNP", "sector": "Financial Services", "industry": "Banks - Diversified", "pe": 7.0,
         "div_yield": 0.07, "pb": 0.6, "debt_equity": 5.0, "mcap_eur": 7e10, "ev_ebitda": 9.0, "ev_sales": 2.0},
        {"symbol": "X.L", "company": "Trust", "sector": "Financial Services", "industry": "Asset Management", "pe": 1.7,
         "div_yield": None, "pb": 0.9, "debt_equity": 0.1, "mcap_eur": 1e9, "ev_ebitda": None, "ev_sales": None},
    ])
    out = eu.clean(df).set_index("symbol")
    assert np.isnan(out.loc["VOW3.DE", "debt_equity"]) and np.isnan(out.loc["BNP.PA", "debt_equity"])
    assert out.loc["X.L", "data_check"] == "P/E 1.7 is below 3" and out.loc["VOW3.DE", "data_check"] == ""
