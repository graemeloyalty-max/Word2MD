from gterm import symbols as S


def test_ticker_or_name():
    for t in ["KO", "AAPL", "SAP.DE", "BRK-B", "^GSPC", "EURUSD=X", "NOVO-B.CO", "600519.SS"]:
        assert S.looks_like_ticker(t), t
    for n in ["coca cola", "Shoprite", "apple", "novo nordisk", "nestle", "Sap"]:
        assert not S.looks_like_ticker(n), n


def test_ranking_prefers_home_listing_and_drops_futures():
    yahoo = lambda q: [  # noqa: E731
        {"symbol": "SRGHY", "name": "Shoprite Holdings Ltd", "exchange": "OTC Markets", "type": "EQUITY"},
        {"symbol": "HY7.F", "name": "Shoprite Holdings Ltd", "exchange": "Frankfurt", "type": "EQUITY"},
        {"symbol": "SHP.JO", "name": "Shoprite Holdings Ltd", "exchange": "Johannesburg Stock Exchange", "type": "EQUITY"},
        {"symbol": "SHPF=F", "name": "Shoprite future", "exchange": "CME", "type": "FUTURE"}]
    out = S.search("shoprite", yahoo=yahoo)
    assert [r["symbol"] for r in out] == ["SHP.JO", "SRGHY", "HY7.F"]


def test_terminal_list_beats_us_copy():
    yahoo = lambda q: [{"symbol": "NVO", "name": "Novo Nordisk A/S", "exchange": "NYSE", "type": "EQUITY"}]  # noqa: E731
    out = S.search("novo nordisk", yahoo=yahoo)
    assert out[0]["symbol"] == "NOVO-B.CO" and out[0]["from"] == "terminal list" and "NVO" in [r["symbol"] for r in out]
