import pandas as pd
import pytest

from gterm.data import esef_source as es


def _fact(concept, period, value, unit="iso4217:EUR", **extra):
    return {"value": str(value), "dimensions": {"concept": f"ifrs-full:{concept}", "entity": "scheme:LEI", "period": period,
                                                 "unit": unit, **extra}}


FY25, FY24 = "2025-01-01T00:00:00/2026-01-01T00:00:00", "2024-01-01T00:00:00/2025-01-01T00:00:00"
DOC = {"facts": {
    "a": _fact("Revenue", FY25, 120), "b": _fact("Revenue", FY24, 100),
    "c": _fact("Revenue", "2025-07-01T00:00:00/2026-01-01T00:00:00", 65),  # half-year: ignored
    "d": _fact("Revenue", FY25, 50, **{"ifrs-full:SegmentsAxis": "x"}),  # a segment: ignored
    "e": _fact("Assets", "2026-01-01T00:00:00", 300), "f": _fact("Assets", "2025-01-01T00:00:00", 280),
    "g": _fact("ProfitLoss", FY25, 12), "h": _fact("ProfitLossAttributableToOwnersOfParent", FY25, 11),
    "i": _fact("CashFlowsFromUsedInOperatingActivities", FY25, 30), "j": _fact("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities", FY25, 8),
    "k": _fact("InterestPaidClassifiedAsFinancingActivities", FY25, 2),
    "l": _fact("NoncurrentPortionOfNoncurrentBorrowings", "2026-01-01T00:00:00", 40),
    "m": _fact("CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings", "2026-01-01T00:00:00", 10),
    "n": _fact("LeaseLiabilities", "2026-01-01T00:00:00", 5), "o": _fact("CashAndCashEquivalents", "2026-01-01T00:00:00", 20),
    "p": {"value": "text", "dimensions": {"concept": "ifrs-full:NameOfReportingEntity", "entity": "x", "period": FY25}},
}}


def test_period_and_parse():
    assert es._period(FY25)[:2] == ("flow", pd.Timestamp("2025-12-31"))
    assert es._period("2026-01-01T00:00:00")[:2] == ("instant", pd.Timestamp("2025-12-31"))
    facts, ccys = es.parse_report(DOC)
    assert facts[("Revenue", pd.Timestamp("2025-12-31"))] == 120 and ccys == {"EUR"}
    assert len([k for k in facts if k[0] == "Revenue"]) == 2  # half-year and segment facts dropped


def test_statements_from_report(monkeypatch):
    import json

    monkeypatch.setattr(es, "filings", lambda lei: [{"period_end": "2025-12-31", "json_url": "/x.json", "error_count": 0}])
    monkeypatch.setattr(es, "_get", lambda url, ttl, raw=False: json.dumps(DOC).encode())
    monkeypatch.setattr(es.cache, "get", lambda k, t: None)
    monkeypatch.setattr(es.cache, "put", lambda k, v: None)
    st, notes, info = es.statements("LEI")
    inc, bal, cf = st["income"], st["balance"], st["cashflow"]
    assert list(inc.loc["revenue"]) == [100, 120] and inc.loc["net_income"].iloc[-1] == 11  # owners of parent preferred
    assert bal.loc["total_debt"].iloc[-1] == 55  # borrowings 40 + 10 + leases 5 (IFRS: all leases)
    assert cf.loc["operating_cash_flow"].iloc[-1] == 28  # interest paid in financing moved to operating (IFRS -> US GAAP style)
    assert cf.loc["free_cash_flow"].iloc[-1] == 20 and info["currency"] == "EUR"


def test_annual_reports_only_and_alternate_years():
    fl = [{"period_end": f"{y}-{md}", "json_url": "/j", "error_count": 0} for y in (2023, 2024, 2025) for md in ("03-31", "06-30", "09-30", "12-31")]
    assert es.annual_month_day(fl) == "12-31"
    fl2 = [{"period_end": f"{y}-12-31", "json_url": "/j", "error_count": 0} for y in range(2019, 2026)]
    assert [r["period_end"][:4] for r in es.pick_reports(fl2, 3)] == ["2025", "2023", "2021"]


def test_name_matching(monkeypatch):
    monkeypatch.setattr(es, "_overrides", lambda: {})
    monkeypatch.setattr(es, "search_entities", lambda w: [{"lei": "CAR", "name": "Volvo Car AB"}, {"lei": "AB", "name": "Aktiebolaget Volvo"},
                                                           {"lei": "LV", "name": "LVMH MOET HENNESSY LOUIS VUITTON"}])
    assert es.find_lei("VOLV-B.ST", "AB Volvo (publ)")[0] == "AB"
    assert es.find_lei("MC.PA", "LVMH Moët Hennessy - Louis Vuitton, Société Européenne")[0] == "LV"
    with pytest.raises(es.DataSourceError):
        es.find_lei("XX.PA", "Completely Different Name")


def test_merge_guards():
    y = pd.DataFrame({pd.Timestamp("2024-12-31"): {"revenue": 100.0, "net_income": 10.0},
                      pd.Timestamp("2025-12-31"): {"revenue": 110.0, "net_income": 12.0}})
    e = pd.DataFrame({pd.Timestamp("2022-12-31"): {"revenue": 90.0, "net_income": 8.0, "gross_profit": 40.0},
                      pd.Timestamp("2024-12-31"): {"revenue": 100.0, "net_income": 13.0, "gross_profit": 45.0}})
    out, added, filled, held = es.merge({"income": y}, {"income": e})
    inc = out["income"]
    assert added == [2022] and inc.at["revenue", pd.Timestamp("2022-12-31")] == 90  # agrees in 2024 -> spliced
    assert "net_income" in held and pd.isna(inc.at["net_income", pd.Timestamp("2022-12-31")])  # 13 vs 10 -> held back
    assert inc.at["gross_profit", pd.Timestamp("2024-12-31")] == 45 and filled >= 1  # blank filled
    jump = pd.DataFrame({pd.Timestamp("2023-12-31"): {"revenue": 900.0}})
    out2, _, _, held2 = es.merge({"income": y}, {"income": jump})
    assert "revenue" in held2  # 9x jump at the join -> not spliced
