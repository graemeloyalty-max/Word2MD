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
    assert tools.execute("get_country_snapshot", {"country": "Atlantis"})["error"].startswith("Unknown country")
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


def test_save_settings_keeps_other_keys(tmp_path, monkeypatch):
    from gterm.core import config

    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(config, "_ensure_dirs", lambda: None)
    config.save_settings({"dashboard_widgets": ["Portfolio"], "ai_provider": "Groq"})
    config.save_settings({"base_currency": "ZAR"})  # the Settings form saves only its own fields
    s = config.load_settings()
    assert s["dashboard_widgets"] == ["Portfolio"] and s["ai_provider"] == "Groq" and s["base_currency"] == "ZAR"


def test_tesouro_parse_picks_ten_year_ntnf():
    from gterm.data import macro

    csv = ("Tipo Titulo;Data Vencimento;Data Base;Taxa Compra Manha;Taxa Venda Manha;PU Compra Manha;PU Venda Manha;PU Base Manha\n"
           "Tesouro Prefixado com Juros Semestrais;01/01/2037;01/12/2026;14,23;14,35;1;1;1\n"
           "Tesouro Prefixado com Juros Semestrais;01/01/2031;01/12/2026;13,95;14,07;1;1;1\n"
           "Tesouro Prefixado com Juros Semestrais;01/01/2037;28/11/2026;14,40;14,52;1;1;1\n"
           "Tesouro IPCA+;15/05/2035;01/12/2026;7,47;7,59;1;1;1\n").encode("latin1")
    y, bond, d = macro.parse_tesouro(csv)
    assert y == 14.23 and bond == "NTN-F Jan 2037" and str(d.date()) == "2026-12-01"


def test_yield_override_and_last_good(monkeypatch):
    from gterm.analysis import country as ctry
    from gterm.core import cache, config

    monkeypatch.setattr(config, "load_settings", lambda: {"yield_overrides": {"TRY": {"value": 31.5, "set": "2026-12-02"}}})
    assert ctry.live_govt_yield("TRY")[0] == pytest.approx(0.315)
    monkeypatch.setattr(config, "load_settings", lambda: {})
    store = {"lastgood|yield|BRL": (0.14, "Brazil NTN-F 14.00% on 2026-11-30")}
    monkeypatch.setattr(cache, "get", lambda k, t: store.get(k))
    monkeypatch.setattr(cache, "put", lambda k, v: store.__setitem__(k, v))
    monkeypatch.setattr(ctry, "_fetch_live_yield", lambda c: None)  # today's fetch fails
    y, label = ctry.live_govt_yield("BRL")
    assert y == 0.14 and "last good value" in label


def test_turkey_strip_picker_and_yield(monkeypatch):
    from datetime import date

    import pandas as pd

    from gterm.data import macro

    lst = [{"SERIE_CODE": "TP.TRT050935A14", "SERIE_NAME_ENG": "TRT050935A14 ( 17.09.2025 05.09.2035 )  Value (121T2A050935)"},
           {"SERIE_CODE": "TP.TRT050935A14.ORAN", "SERIE_NAME_ENG": "TRT050935A14 ( 17.09.2025 05.09.2035 )  Coupon Rate (121T2A050935)"},
           {"SERIE_CODE": "TP.TRT070933A14", "SERIE_NAME_ENG": "TRT070933A14 ( 20.09.2023 07.09.2033 ) Value (121T2DA070933)"},  # inflation-linked
           {"SERIE_CODE": "TP.TRT131032A14", "SERIE_NAME_ENG": "TRT131032A14 ( 26.10.2022 13.10.2032 ) Value (121T2A131032)"},
           {"SERIE_CODE": "TP.TRT050935K12", "SERIE_NAME_ENG": "TRT050935K12 ( 17.09.2025 05.09.2035 )  Value (121T2K12050935)"}]  # a coupon strip
    pick = macro.pick_turkey_strip(lst, date(2026, 12, 2))
    assert pick["code"] == "TP.TRT050935A14" and pick["maturity"] == date(2035, 9, 5)

    def fake_evds(path, ttl):
        if path.startswith("serieList"):
            return lst
        return {"items": [{"Tarih": "01-12-2026", "TP_TRT050935A14": "7.636"}, {"Tarih": "02-12-2026", "TP_TRT050935A14": "7.837"},
                          {"Tarih": "03-12-2026", "TP_TRT050935A14": None}]}

    monkeypatch.setattr(macro, "_evds", fake_evds)
    monkeypatch.setattr(macro, "_now", lambda: pd.Timestamp("2026-12-03"))
    y, bond, when = macro.turkey_10y()
    years = (pd.Timestamp("2035-09-05") - pd.Timestamp("2026-12-02")).days / 365
    assert y == pytest.approx(((100 / 7.837) ** (1 / years) - 1) * 100) and str(when.date()) == "2026-12-02"


def test_evds_without_key_is_a_clear_error(monkeypatch):
    from gterm.core import config
    from gterm.data import macro

    monkeypatch.setattr(config, "get_key", lambda name: None)
    with pytest.raises(macro.DataSourceError, match="EVDS API key"):
        macro._evds("serieList/type=json&code=x", 60)


def test_china_parsers():
    from gterm.data import macro

    payload = {"records": [{"newDateValueCN": "2026-12-02", "yearTermStr": "7.0", "maturityYieldStr": "1.3772"},
                           {"newDateValueCN": "2026-12-02", "yearTermStr": "10.0", "maturityYieldStr": "1.5511"}]}
    assert macro.parse_chinamoney(payload) == (1.5511, macro.pd.Timestamp("2026-12-02"))
    html = "<td>2026-12-02</td><td>3Mo</td><td>1.18</td> <td>7Yr</td><td>1.38</td><td>10Yr</td><td>1.55</td><td>-1.17</td>"
    assert macro.parse_mof_curve(html) == (1.55, macro.pd.Timestamp("2026-12-02"))
    with pytest.raises(macro.DataSourceError):
        macro.parse_chinamoney({"records": []})


def test_everyday_names_resolve_for_outside_ais():
    from gterm.ai import tools
    from gterm.data import macro

    r = lambda v: tools.resolve(v, macro.INDICATORS, tools.INDICATOR_SYNONYMS, "indicator")  # noqa: E731
    assert r("GDP growth") == "Real GDP growth" and r("inflation") == "Inflation (CPI)" and r("real gdp growth") == "Real GDP growth"
    assert tools.resolve("UK", macro.COUNTRIES, tools.COUNTRY_SYNONYMS, "country") == "United Kingdom"
    assert tools.resolve_bank("Bank of England") == "United Kingdom policy rate (BIS)"
    assert tools.resolve_bank("ECB") == "ECB deposit facility" and tools.resolve_bank("Germany") == "ECB deposit facility"
    assert tools.resolve_bank("Brazil") == "Brazil policy rate (BIS)" and tools.resolve_bank("Fed") == "US Fed funds (effective)"
    with pytest.raises(ValueError, match="Use one of"):
        r("happiness")


def test_mcp_descriptions_list_valid_values():
    from gterm import mcp_server
    from gterm.ai import tools

    d = mcp_server.describe(tools.TOOLS["get_macro_indicator"][1], tools.TOOLS["get_macro_indicator"][2])
    assert "Real GDP growth" in d and "Germany" in d
