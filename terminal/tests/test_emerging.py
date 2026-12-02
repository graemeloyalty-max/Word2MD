import pytest

from gterm.analysis import country as ctry
from gterm.analysis import multiples
from gterm.data import yfinance_source


def test_regions_and_peers():
    assert multiples.region_of("South Africa", "NPN.JO") == "South Africa"
    assert multiples.region_of("United Kingdom", "AGL.JO") == "South Africa"  # JSE listing wins
    assert multiples.region_of("Brazil", "PETR4.SA") == "Emerging"
    assert multiples.region_of("Germany", "SAP.DE") == "Europe" and multiples.region_of("United States", "AAPL") == "US"
    p = multiples.default_peers("NPN.JO", "Consumer Cyclical", "South Africa")
    assert "NPN.JO" not in p and all(x.endswith(".JO") for x in p)
    thin = multiples.default_peers("EXX.JO", "Energy", "South Africa")  # only one JSE energy name: topped up from EM
    assert "EXX.JO" not in thin and "PETR4.SA" in thin and len(thin) >= 4
    assert len(set(p)) == len(p)


def test_risk_free_subtracts_default_spread_offline():
    rf, label = ctry.risk_free("ZAR", live=False)
    assert ctry.default_spread("ZAR") == pytest.approx(0.039 / 1.5, abs=1e-4)
    assert rf == pytest.approx(ctry.RISK_FREE_DEFAULTS["ZAR"] - ctry.default_spread("ZAR"))
    assert "default spread" in label and "placeholder" in label
    rf_us, label_us = ctry.risk_free("USD", live=False)
    assert rf_us == ctry.RISK_FREE_DEFAULTS["USD"] and "default spread" not in label_us
    assert ctry.risk_free("EUR", live=False)[0] == ctry.RISK_FREE_DEFAULTS["EUR"]  # EUR priced off German/AAA bonds


def test_terminal_growth_cap_by_currency():
    assert ctry.terminal_growth_cap("USD") == 0.025 and ctry.terminal_growth_cap("ZAR") == 0.04
    assert ctry.terminal_growth_cap("TRY") > 0.1


def test_every_country_has_a_currency_default():
    missing = [ccy for _, (_, ccy) in ctry.COUNTRIES.items() if ccy not in ctry.RISK_FREE_DEFAULTS and ccy != "ARS"]
    assert not missing
    assert ctry.is_emerging("South Africa") and ctry.is_emerging("Kenya") and not ctry.is_emerging("Greece")


def test_ev_multiples_converted_when_reporting_currency_differs(monkeypatch):
    import gterm.core.fx as fx

    monkeypatch.setattr(fx, "latest_rate", lambda a, b, fetch=None: (18.0, "test") if (a, b) == ("USD", "ZAR") else (1.0, ""))
    info = {"enterpriseValue": 527e9, "ebitda": 529e6, "totalRevenue": 7e9}  # rand EV, dollar EBITDA (Naspers-like)
    ev_ebitda, ev_sales = yfinance_source.YFinanceSource._ev_multiples_fx(info, "ZAR", "USD")
    assert ev_ebitda == pytest.approx(527e9 / (529e6 * 18)) and ev_sales == pytest.approx(527e9 / (7e9 * 18))
    assert yfinance_source.YFinanceSource._ev_multiples_fx({"enterpriseValue": -1}, "ZAR", "USD") == (None, None)


def test_statement_currency_detects_usd_mislabelled_as_local():
    import pandas as pd

    inc = pd.DataFrame({pd.Timestamp("2025-12-31"): {"revenue": 89e9}})
    detect = yfinance_source.YFinanceSource._statement_currency
    rate = lambda a, b: (5.3, "")  # noqa: E731
    assert detect({"totalRevenue": 590e9}, {"income": inc}, "BRL", rate) == "USD"  # Petrobras-like
    assert detect({"totalRevenue": 95e9}, {"income": inc}, "BRL", rate) == "BRL"  # genuinely in reais
    assert detect({"totalRevenue": 130e9}, {"income": inc}, "TRY", lambda a, b: (42.0, "")) == "TRY"  # inflation, not FX


def test_emerging_returns_universe_and_screen(monkeypatch):
    import numpy as np
    import pandas as pd

    from gterm.analysis import emerging as em
    from gterm.data.base import KeyStats

    idx = pd.date_range("2025-01-01", "2026-12-01", freq="D")
    s = pd.Series(np.linspace(100, 200, len(idx)), idx)
    assert em._ret(s) == pytest.approx(200 / float(s[s.index <= idx[-1] - pd.Timedelta(days=365)].iloc[-1]) - 1)
    assert np.isnan(em._ret(s.iloc[-30:]))  # less than a year of data
    uni = em.universe("South Africa")
    assert all(k.endswith(".JO") for k in uni) and uni["FSR.JO"] == "Financial Services"

    def fake_row(sym, sector, base):
        return {"Symbol": sym, "Sector": sector, "P/E": 10.0, "EV/EBITDA": 5.0, "EV/Sales": 1.0, "Mkt cap (base, bn)": 1.0}

    monkeypatch.setattr(em, "_screen_one", fake_row)
    df = em.screen("South Africa", "ZAR", ["Financial Services", "Energy"])
    assert set(df["Sector"]) == {"Financial Services", "Energy"}
    assert df[df["Sector"] == "Financial Services"]["EV/EBITDA"].isna().all()  # EV multiples blanked for banks
    assert df[df["Sector"] == "Energy"]["EV/EBITDA"].notna().all()
    assert "P/E" in em.sector_medians(df).columns


def test_ai_tools_registered():
    from gterm.ai import team, tools

    assert {"get_country_snapshot", "screen_stocks"} <= set(tools.TOOLS)
    assert tools.execute("get_country_snapshot", {"country": "Atlantis"})["error"].startswith("No market data")
    cfg = {c.name: c for c in team.DEFAULTS}
    assert "get_country_snapshot" in cfg["Macro"].tools and "screen_stocks" in cfg["Valuation"].tools


def test_bis_csv_parse():
    from gterm.data import macro

    text = ("FREQ,REF_AREA,TIME_PERIOD,OBS_VALUE\nM,BR,2026-09,15.0\nM,BR,2026-10,13.75\nM,TR,2026-10,36\nM,TR,2026-11,\n")
    out = macro.parse_bis_csv(text)
    assert out["BR"].iloc[-1] == 13.75 and str(out["BR"].index[-1].date()) == "2026-10-31"
    assert len(out["TR"]) == 1  # blank observation dropped


def test_add_rates_real_rate(monkeypatch):
    import pandas as pd

    from gterm.analysis import emerging as em
    from gterm.data import macro

    def fake_bis(flow, countries, suffix="", years=6):
        val = {"WS_CBPOL": 13.75, "WS_LONG_CPI": 4.63}[flow]
        s = pd.Series([val], index=[pd.Timestamp("2026-10-31")])
        return {"Brazil": macro.MacroSeries("x", "x", "%", s, "BIS", "", None)}

    monkeypatch.setattr(macro, "bis", fake_bis)
    df = em.add_rates(pd.DataFrame({"Country": ["Brazil", "Kenya"], "notes": [[], []]}))
    assert df.loc[0, "Real policy rate"] == pytest.approx(0.1375 - 0.0463)
    assert pd.isna(df.loc[1, "Policy rate"])  # no BIS data: blank, not an error


def test_cvm_rows_to_raw_standard_codes():
    import pandas as pd

    from gterm.data import cvm_source

    d1, d2 = pd.Timestamp("2024-12-31"), pd.Timestamp("2025-12-31")
    rows = []
    for d, k in ((d1, 1.0), (d2, 1.1)):
        for code, desc, v in [("3.01", "Receita de Venda", 500), ("3.03", "Resultado Bruto", 250), ("3.05", "Resultado Antes do Resultado Financeiro e dos Tributos", 150),
                              ("3.06.02", "Despesas Financeiras", -20), ("3.07", "Resultado Antes dos Tributos sobre o Lucro", 130),
                              ("3.08", "Imposto de Renda e Contribuição Social", -40), ("3.11", "Lucro/Prejuízo Consolidado do Período", 90),
                              ("3.11.01", "Atribuído a Sócios da Empresa Controladora", 85),
                              ("1", "Ativo Total", 1000), ("1.01.01", "Caixa e Equivalentes", 50), ("1.01.02", "Aplicações Financeiras", 30),
                              ("2.01", "Passivo Circulante", 200), ("2.02", "Passivo Não Circulante", 300),
                              ("2.01.04", "Empréstimos e Financiamentos", 60), ("2.02.01", "Empréstimos e Financiamentos", 240),
                              ("2.02.01.03", "Financiamento por Arrendamento", 40),
                              ("2.03", "Patrimônio Líquido Consolidado", 500), ("2.03.09", "Participação dos Acionistas Não Controladores", 20),
                              ("6.01", "Caixa Líquido Atividades Operacionais", 180), ("6.02.01", "Aquisições de imobilizado e intangível", -70),
                              ("6.03.04", "Amortizações de juros - financiamentos", -15), ("6.03.05", "Dividendos pagos", -50),
                              ("6.03.06", "Juros sobre o capital próprio pagos", -10)]:
            rows.append({"DT_FIM_EXERC": d, "CD_CONTA": code, "DS_CONTA": desc, "VL": v * k})
    t = cvm_source._rows_to_raw(pd.DataFrame(rows))
    assert t.at["Net Income Common Stockholders", d2] == pytest.approx(85 * 1.1)  # owners of the parent
    assert t.at["Stockholders Equity", d1] == 480 and t.at["Total Debt", d1] == 300 and t.at["Capital Lease Obligations", d1] == 40
    assert t.at["Tax Provision", d1] == 40 and t.at["Cash Cash Equivalents And Short Term Investments", d1] == 80
    assert t.at["Cash Dividends Paid", d1] == -60  # dividends + interest on capital (JCP, a Brazilian dividend)
    assert t.at["Interest Paid Cff", d1] == -15  # JCP is not interest
