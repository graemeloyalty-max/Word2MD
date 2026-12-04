import pandas as pd

from gterm import coverage as cov


def test_yahoo_symbol_rules():
    assert cov.yahoo_symbol("BT.A", ".L") == "BT-A.L"
    assert cov.yahoo_symbol("SIX: BAER", ".SW") == "BAER.SW"
    assert cov.yahoo_symbol("ATCO A", ".ST") == "ATCO-A.ST"
    assert cov.yahoo_symbol("AC.PA", ".PA") == "AC.PA"
    assert cov.yahoo_symbol("RR.", ".L") == "RR.L"
    assert cov.yahoo_symbol("NOVO B", ".CO") == "NOVO-B.CO"
    assert cov.yahoo_symbol("AIR.PA", ".DE") == "AIR.PA"  # listed on another exchange: kept


def test_constituents_table_skips_history_and_navboxes():
    html = """<table><tr><th>Year</th><th>Closing level</th></tr>""" + "".join(f"<tr><td>{y}</td><td>1</td></tr>" for y in range(2000, 2020)) + """</table>
    <table><tr><th>vteStock market indices</th><th>x</th></tr>""" + "".join("<tr><td>Global</td><td>a</td></tr>" for _ in range(30)) + """</table>
    <table><tr><th>Company</th><th>Ticker</th></tr>""" + "".join(f"<tr><td>Co {i}</td><td>T{i}</td></tr>" for i in range(12)) + "</table>"
    t = cov.constituents_table(html)
    assert t is not None and len(t) == 12 and "ticker" in t.columns


def test_check_statements_verdicts(monkeypatch):
    from gterm.data import yfinance_source
    from gterm.data.base import DataSourceError

    cols = pd.to_datetime(["2022-12-31", "2023-12-31", "2024-12-31", "2025-12-31"])
    good = pd.DataFrame(1.0, index=["revenue", "net_income"], columns=cols)

    class F:
        name = "X"

        def __init__(self, inc):
            self.statements = {"income": inc, "balance": good, "cashflow": good}

    calls = {"n": 0}

    def fake(self, symbol, profile_only=False):
        if symbol == "GOOD":
            return F(good)
        if symbol == "THIN":
            return F(good.iloc[:, -2:])
        if symbol == "LIMIT" and calls["n"] == 0:
            calls["n"] += 1
            raise DataSourceError("Too Many Requests. Rate limited.")
        if symbol == "LIMIT":
            return F(good)
        raise DataSourceError("yfinance has no financial statements for NONE")

    monkeypatch.setattr(yfinance_source.YFinanceSource, "get_fundamentals", fake)
    monkeypatch.setattr(cov.time, "sleep", lambda s: None)
    assert cov.check_statements("GOOD")["covered"] is True
    thin = cov.check_statements("THIN")
    assert thin["covered"] is False and thin["reason"] == "fewer than 3 years"
    assert cov.check_statements("NONE")["reason"] == "no statements on Yahoo"
    assert cov.check_statements("LIMIT")["covered"] is True  # retried after the rate limit


def test_name_variants_and_share_classes():
    v = cov.name_variants("Dürr AG")
    assert "Durr" in v and "Duerr" in v
    assert "Klockner & Co" in cov.name_variants("Klöckner & Co SE") or "Klockner" in cov.name_variants("Klöckner & Co SE")
    assert cov.yahoo_symbol("LISN / LISP", ".SW") == "LISN.SW"
