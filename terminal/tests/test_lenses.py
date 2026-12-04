import numpy as np
import pandas as pd
import pytest

from gterm.analysis import lenses as L


def stmts(ni, rev, eq, debt=100.0, cash=50.0, dep=None, capex=None, ocf=None, divs=None, op=None, interest=10.0, gross=None, eps=None):
    idx = pd.date_range("2020-12-31", periods=len(ni), freq="YE")
    inc = pd.DataFrame({"net_income": ni, "revenue": rev, "operating_income": op or [x * 1.3 for x in ni],
                        "depreciation": dep or [10.0] * len(ni), "interest_expense": [interest] * len(ni)}, index=idx).T
    inc.loc["operating_margin"] = inc.loc["operating_income"] / inc.loc["revenue"]
    if gross:
        inc.loc["gross_profit"] = gross
    if eps:
        inc.loc["diluted_eps"] = eps
    bal = pd.DataFrame({"total_equity": eq, "total_debt": [debt] * len(ni), "cash": [cash] * len(ni)}, index=idx).T
    cf = pd.DataFrame({"capex": capex or [-8.0] * len(ni), "operating_cash_flow": ocf or [x * 1.1 for x in ni],
                       "dividends_paid": divs or [-20.0] * len(ni), "buybacks": [0.0] * len(ni)}, index=idx).T
    return {"income": inc, "balance": bal, "cashflow": cf}


def test_categories():
    fast = L.metrics(stmts([100, 125, 156, 195, 244], [1000] * 5, [500] * 5), 10.0, 100.0)
    assert L.lynch_category(fast)[0] == "Fast grower"
    slow = L.metrics(stmts([100, 101, 102, 103, 104], [1000] * 5, [500] * 5), 10.0, 100.0)
    assert L.lynch_category(slow)[0] == "Slow grower"
    turn = L.metrics(stmts([50, -20, -10, 30, 60], [1000] * 5, [500] * 5), 10.0, 100.0)
    assert L.lynch_category(turn)[0] == "Turnaround"
    asset = L.metrics(stmts([10, 10.5, 11, 11.5, 12], [1000] * 5, [5000] * 5), 10.0, 100.0)  # mcap 1000 vs equity 5000
    assert L.lynch_category(asset)[0] == "Asset play"
    cyc = L.metrics(stmts([100, 30, 160, 40, 150], [1000] * 5, [500] * 5), 10.0, 100.0, "Basic Materials")
    assert L.lynch_category(cyc)[0] == "Cyclical"


def test_peg_and_buffett_numbers():
    s = stmts([100, 110, 121, 133.1, 146.41], [1000, 1050, 1100, 1150, 1200], [500] * 5, debt=200, cash=300)
    m = L.metrics(s, 20.0, 100.0)  # mcap 2000, P/E = 2000/146.41
    assert m["pe"] == pytest.approx(2000 / 146.41)
    assert m["earnings_growth"] == pytest.approx(0.10, abs=0.002)
    lyn = {c.name: c for c in L.lynch_checks(m, "Stalwart")}
    peg = m["pe"] / 10.0
    assert lyn["PEG ratio"].value == f"{peg:.2f}" and lyn["Net cash per share vs price"].passed is True
    assert m["owner_earnings"] == pytest.approx(146.41 + 10 - 8)
    assert m["debt_years"] == pytest.approx(200 / 146.41)
    buf = {c.name: c for c in L.buffett_checks(m, 0.04)}
    assert buf["Return on equity (average)"].passed is True  # 100/500 … 146/500 -> avg ~24.4%
    assert buf["Interest cover"].passed is True  # EBIT 190 / interest 10


def test_owner_earnings_value_and_retained_test():
    v = L.owner_earnings_value(100.0, 10.0, 0.0, 0.10, years=10, terminal=0.0)
    assert v == pytest.approx(100.0 / 0.10 / 10.0, rel=1e-6)  # no growth: a perpetuity of 100 at 10% = 1000, per share 100
    assert np.isnan(L.owner_earnings_value(-5, 10, 0.05, 0.1))
    s = stmts([100] * 5, [1000] * 5, [500] * 5, divs=[-40.0] * 5)
    rt = L.retained_earnings_test(s, price_now=30.0, price_then=20.0, shares=10.0, years=5)
    assert rt["retained"] == 300 and rt["ratio"] == pytest.approx(10 / 30)  # $10 price gain per $30 retained per share


def test_evaluate_end_to_end():
    s = stmts([100, 110, 121, 133.1, 146.41], [1000, 1050, 1100, 1150, 1200], [500] * 5, gross=[600] * 5)
    r = L.evaluate(s, 20.0, 100.0, "Technology", 0.04, price_then=15.0, years_then=5)
    w, t = r.score("buffett")
    assert t >= 9 and 0 <= w <= t and r.lynch_category in ("Stalwart", "Fast grower")
    assert r.intrinsic["discount_rate"] == pytest.approx(0.07) and r.intrinsic["buy_below"] < r.intrinsic["value_per_share"]
    assert any("$1 test" in c.name for c in r.buffett)
