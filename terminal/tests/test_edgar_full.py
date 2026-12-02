import pandas as pd
import pytest

from gterm.data import edgar_frames as ef
from gterm.data import edgar_source as es


def _flow(vals, form="10-K"):
    return [{"start": f"{y - 1}-10-01", "end": f"{y}-09-30", "val": v, "form": form, "filed": f"{y}-11-01"} for y, v in vals.items()]


def _inst(vals):
    return [{"end": f"{y}-09-30", "val": v, "form": "10-K", "filed": f"{y}-11-01"} for y, v in vals.items()]


FACTS = {"facts": {"us-gaap": {
    # revenue tag switches in 2019: priority per year must stitch both
    "SalesRevenueNet": {"units": {"USD": _flow({2016: 80, 2017: 90, 2018: 100})}},
    "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": _flow({2019: 110, 2020: 120})}},
    "OperatingIncomeLoss": {"units": {"USD": _flow({2017: 20, 2018: 22, 2019: 25, 2020: 30})}},
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": {"units": {"USD": _flow({2016: 14, 2017: 18, 2018: 20, 2019: 23, 2020: 28})}},
    "InterestExpense": {"units": {"USD": _flow({2016: 2, 2017: 2, 2018: 2, 2019: 2, 2020: 2})}},
    "IncomeTaxExpenseBenefit": {"units": {"USD": _flow({2016: 3, 2017: 4, 2018: 4, 2019: 5, 2020: 6})}},
    "NetIncomeLoss": {"units": {"USD": _flow({2016: 11, 2017: 14, 2018: 16, 2019: 18, 2020: 22}) + [
        {"start": "2020-07-01", "end": "2020-09-30", "val": 6, "form": "10-K", "filed": "2020-11-01"}]}},  # a quarter inside a 10-K
    "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": _flow({2016: 15, 2017: 18, 2018: 20, 2019: 24, 2020: 30})}},
    "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": _flow({2016: 5, 2017: 5, 2018: 6, 2019: 6, 2020: 7})}},
    "Assets": {"units": {"USD": _inst({2016: 200, 2017: 210, 2018: 220, 2019: 230, 2020: 240})}},
    "StockholdersEquity": {"units": {"USD": _inst({2016: 100, 2017: 105, 2018: 110, 2019: 115, 2020: 120})}},
    "CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": _inst({2019: 30, 2020: 35})}},
    "ShortTermInvestments": {"units": {"USD": _inst({2020: 5})}},
    "LongTermDebt": {"units": {"USD": _inst({2019: 50, 2020: 45})}},
    "FinanceLeaseLiability": {"units": {"USD": _inst({2020: 4})}},
    "OperatingLeaseLiability": {"units": {"USD": _inst({2020: 9})}},
}}}


def test_full_statements_stitches_tags_and_follows_conventions():
    st, notes, info = es.full_statements(FACTS)
    inc, bal, cf = st["income"], st["balance"], st["cashflow"]
    assert list(inc.loc["revenue"]) == [80, 90, 100, 110, 120]  # both revenue tags used, one per year
    assert info["years"] == (2016, 2020) and info["concepts"]["Total Revenue"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert inc.loc["net_income"].iloc[-1] == 22  # the 3-month figure inside the 10-K is ignored
    assert inc.loc["operating_income"].iloc[0] == 16  # 2016 missing: pre-tax 14 + interest 2
    assert any("approximated as pre-tax income" in n for n in notes)
    assert cf.loc["capex"].iloc[-1] == -7 and cf.loc["free_cash_flow"].iloc[-1] == 23
    assert bal.loc["cash"].iloc[-1] == 40  # cash + short-term investments
    assert bal.loc["total_debt"].iloc[-1] == 49  # borrowings + finance leases, NOT the 9 of operating leases
    assert any("Operating-lease liabilities" in n for n in notes)


def test_no_gaap_data_raises():
    with pytest.raises(es.DataSourceError):
        es.full_statements({"facts": {"ifrs-full": {}}})


def test_fill_gaps_same_year_only_and_recomputes_net_debt():
    e = pd.DataFrame({pd.Timestamp("2025-09-27"): {"total_debt": float("nan"), "cash": 10.0},
                      pd.Timestamp("2015-09-27"): {"total_debt": 5.0, "cash": 1.0}})
    y = pd.DataFrame({pd.Timestamp("2025-09-30"): {"total_debt": 30.0, "cash": 99.0, "minority_interest": 2.0}})
    out, n = es.fill_gaps({"balance": e}, {"balance": y})
    b = out["balance"]
    assert b.at["total_debt", pd.Timestamp("2025-09-27")] == 30 and b.at["cash", pd.Timestamp("2025-09-27")] == 10  # EDGAR wins
    assert b.at["net_debt", pd.Timestamp("2025-09-27")] == 20 and n == 2  # debt + minority filled


def test_is_us_symbol():
    assert es.is_us_symbol("AAPL") and es.is_us_symbol("BRK-B")
    assert not any(es.is_us_symbol(s) for s in ["SAP.DE", "^GSPC", "EURUSD=X", "NPN.JO", ""])


def test_registry_mode(monkeypatch):
    from gterm.core import config
    from gterm.data import registry

    monkeypatch.setattr(config, "load_settings", lambda: {"us_statements": "auto", "sec_user_agent": ""})
    assert registry.us_statement_mode() == "yahoo"
    monkeypatch.setattr(config, "load_settings", lambda: {"us_statements": "auto", "sec_user_agent": "Me me@x.org"})
    assert registry.us_statement_mode() == "edgar"
    monkeypatch.setattr(config, "load_settings", lambda: {"us_statements": "edgar", "sec_user_agent": ""})
    assert registry.us_statement_mode() == "yahoo"  # can't use EDGAR without a contact


def test_frames_universe_and_market_ratios(monkeypatch):
    data = {"Revenues": {1: 100e6, 2: 1e9}, "NetIncomeLoss": {1: 10e6, 2: -5e6}, "OperatingIncomeLoss": {1: 15e6, 2: 1e6},
            "NetCashProvidedByUsedInOperatingActivities": {1: 20e6, 2: 50e6}, "PaymentsToAcquirePropertyPlantAndEquipment": {1: 5e6},
            "StockholdersEquity": {1: 50e6, 2: 400e6}, "Assets": {1: 80e6}, "CashAndCashEquivalentsAtCarryingValue": {1: 10e6},
            "LongTermDebt": {2: 100e6}, "EntityCommonStockSharesOutstanding": {1: 10e6, 2: 100e6}}
    prev = {"Revenues": {1: 80e6, 2: 1e9}}

    def fake_frame(concept, period, ua, unit="USD", tax="us-gaap"):
        src = prev if period.startswith("CY2024") and not period.endswith("I") else data
        vals = src.get(concept, {})
        return pd.DataFrame([{"cik": k, "val": v, "end": "2025-12-31", "entityName": "x"} for k, v in vals.items()],
                            columns=["cik", "val", "end", "entityName"])

    monkeypatch.setattr(ef, "frame", fake_frame)
    monkeypatch.setattr(ef, "listings", lambda ua: pd.DataFrame({"name": ["Small Co", "Big Co"], "ticker": ["SML", "BIG"],
                                                                "exchange": ["Nasdaq", "NYSE"]}, index=pd.Index([1, 2], name="cik")))
    u = ef.universe("ua", 2025).set_index("ticker")
    assert u.at["SML", "revenue_growth"] == pytest.approx(0.25) and u.at["SML", "fcf"] == pytest.approx(15e6)
    assert u.at["SML", "operating_margin"] == pytest.approx(0.15) and u.at["BIG", "fcf"] == pytest.approx(50e6)  # no capex -> 0
    m = ef.add_market_data(u.reset_index(), {"SML": 20.0, "BIG": 10.0}).set_index("ticker")
    assert m.at["SML", "market_cap"] == 200e6 and m.at["SML", "pe"] == pytest.approx(20)
    assert pd.isna(m.at["BIG", "pe"])  # loss-making: no P/E
    assert m.at["BIG", "ev"] == pytest.approx(1e9 + 100e6)
