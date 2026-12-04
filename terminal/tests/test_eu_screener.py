import pandas as pd
import pytest

from gterm.data import eu_screener as eu


def fx(a, b):
    rates = {("USD", "GBP"): 0.75, ("GBP", "EUR"): 1.2, ("CHF", "EUR"): 1.05, ("EUR", "GBP"): 0.85}
    return (rates[(a, b)], "test")


def test_row_fixes_mixed_currency_ev_multiples_only():
    shell = {"currency": "GBp", "financialCurrency": "USD", "marketCap": 211e9, "enterpriseValue": 256e9, "ebitda": 67.6e9,
             "totalRevenue": 321e9, "trailingPE": 8.74, "priceToBook": 1.45, "enterpriseToEbitda": 3.796, "dividendYield": 3.19,
             "debtToEquity": 38.13, "returnOnEquity": 0.174, "52WeekChange": 0.36}
    r = eu.row_from_info("SHEL.L", shell, fx)
    assert r["ev_ebitda"] == pytest.approx(256e9 / (67.6e9 * 0.75)) and r["fx_fixed"] is True
    assert r["pe"] == 8.74 and r["pb"] == 1.45  # Yahoo's per-share-based multiples kept
    assert r["mcap_eur"] == pytest.approx(211e9 * 1.2) and r["currency"] == "GBP"
    assert r["div_yield"] == pytest.approx(0.0319) and r["debt_equity"] == pytest.approx(0.3813)
    sap = {"currency": "EUR", "financialCurrency": "EUR", "marketCap": 220e9, "enterpriseToEbitda": 17.5, "trailingPE": -5}
    r2 = eu.row_from_info("SAP.DE", sap, fx)
    assert r2["ev_ebitda"] == 17.5 and r2["fx_fixed"] is False and r2["pe"] is None  # negative P/E blanked


def test_screen_filters():
    df = pd.DataFrame([
        {"symbol": "A", "country": "Germany", "sector": "Technology", "mcap_eur": 5e9, "pe": 12, "ev_ebitda": 8, "div_yield": 0.03,
         "roe": 0.2, "revenue_growth": 0.1, "operating_margin": 0.2},
        {"symbol": "B", "country": "France", "sector": "Energy", "mcap_eur": 50e9, "pe": 30, "ev_ebitda": 15, "div_yield": 0.0,
         "roe": 0.05, "revenue_growth": -0.1, "operating_margin": 0.05},
        {"symbol": "C", "country": "Germany", "sector": "Technology", "mcap_eur": 1e9, "pe": None, "ev_ebitda": None, "div_yield": None,
         "roe": None, "revenue_growth": None, "operating_margin": None}])
    assert list(eu.screen(df, countries=["Germany"])["symbol"]) == ["A", "C"]
    assert list(eu.screen(df, size_bands=["Mid (€2–10bn)"])["symbol"]) == ["A"]
    assert list(eu.screen(df, max_pe=20, min_div_yield=0.02)["symbol"]) == ["A"]  # missing values don't pass a numeric filter


def test_universe_from_coverage_skips_untraded():
    u = eu.universe()
    assert len(u) > 800 and u["symbol"].is_unique
    assert "BOKA.AS" not in set(u["symbol"])  # Boskalis: taken private, "not currently traded"


def test_ai_tool_without_snapshot(monkeypatch):
    from gterm.ai import tools

    monkeypatch.setattr(eu, "load", lambda: None)
    assert "hasn't been built" in tools.execute("screen_eu_stocks", {})["error"]
    df = pd.DataFrame([{"symbol": "SAP.DE", "company": "SAP", "country": "Germany", "sector": "Technology", "mcap_eur": 2.2e11, "pe": 28.0,
                        "ev_ebitda": 17.5, "pb": 4.8, "div_yield": 0.013, "revenue_growth": 0.13, "operating_margin": 0.29, "roe": 0.18,
                        "return_1y": -0.13, "as_of": "2026-12-04"}])
    monkeypatch.setattr(eu, "load", lambda: df)
    out = tools.execute("screen_eu_stocks", {"countries": ["germany"], "size": "mega"})
    assert out["shown"] == 1 and out["stocks"][0]["symbol"] == "SAP.DE"


def test_clean_dedupes_dual_listings_and_blanks_bank_ev():
    df = pd.DataFrame([
        {"symbol": "AZN.ST", "company": "AstraZeneca", "sector": "Healthcare", "mcap_eur": "2.7e11", "forward_pe": 174.7, "ev_ebitda": 13.7, "ev_sales": 4.7},
        {"symbol": "AZN.L", "company": "AstraZeneca PLC", "sector": "Healthcare", "mcap_eur": 2.7e11, "forward_pe": 17.2, "ev_ebitda": 15.2, "ev_sales": 5.2},
        {"symbol": "HSBA.L", "company": "HSBC", "sector": "Financial Services", "mcap_eur": 2.6e11, "forward_pe": 9.2, "ev_ebitda": None, "ev_sales": -2.21},
        {"symbol": "RO.SW", "company": "Roche (bearer share)", "sector": "Healthcare", "mcap_eur": 3.6e11, "forward_pe": 19, "ev_ebitda": 15, "ev_sales": 5.8},
        {"symbol": "ROP.SW", "company": "Roche Holding AG", "sector": "Healthcare", "mcap_eur": 3.5e11, "forward_pe": 19, "ev_ebitda": 15, "ev_sales": 5.6}])
    c = eu.clean(df)
    assert list(c[c["company"].str.startswith("Astra")]["symbol"]) == ["AZN.L"]  # home listing kept, Stockholm duplicate dropped
    assert pd.isna(c.loc[c["symbol"] == "HSBA.L", "ev_sales"]).all() and c["mcap_eur"].dtype.kind == "f"
    assert len(c) == 4  # Roche's two share classes differ in name: both kept


def test_shipped_snapshot_used_until_a_local_build(tmp_path, monkeypatch):
    from gterm.core import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert eu.source_of_snapshot() == "shipped"
    df = eu.load()
    assert df is not None and len(df) > 800 and df["symbol"].is_unique
    df.head(3).to_csv(tmp_path / "eu_screener.csv", index=False)
    assert eu.source_of_snapshot() == "local" and len(eu.load()) == 3
