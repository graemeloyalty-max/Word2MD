import pandas as pd
import pytest

from gterm.core import config
from gterm.data import alpaca as al


def test_missing_keys_message():
    with pytest.raises(al.AlpacaError, match="ALPACA_API_KEY"):
        al.account()


def test_refuses_non_paper_endpoints(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "k")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "s")
    with pytest.raises(al.AlpacaError, match="non-paper"):
        al._request("GET", "https://api.alpaca.markets/v2/account")  # the LIVE trading host


def test_order_body_validation():
    assert al.OrderRequest("aapl", "buy", qty=2).body() == {"symbol": "AAPL", "side": "buy", "type": "market", "time_in_force": "day", "qty": "2"}
    assert al.OrderRequest("MSFT", "buy", notional=150.456).body()["notional"] == "150.46"
    b = al.OrderRequest("SPY", "sell", qty=1, type="limit", limit_price=700.123).body()
    assert b["limit_price"] == "700.12" and b["type"] == "limit"
    for bad in (al.OrderRequest("X", "buy"), al.OrderRequest("X", "buy", qty=1, notional=5),
                al.OrderRequest("X", "hold", qty=1), al.OrderRequest("X", "buy", qty=1, type="limit")):
        with pytest.raises(al.AlpacaError):
            bad.body()


def test_parse_positions_and_orders():
    pos = al.parse_positions([{"symbol": "AAPL", "qty": "3", "avg_entry_price": "300", "current_price": "350", "market_value": "1050",
                               "unrealized_pl": "150", "unrealized_plpc": "0.1667", "extra": "x"}])
    assert pos.loc[0, "market_value"] == 1050.0 and list(pos.columns)[0] == "symbol"
    assert al.parse_positions([]).empty
    o = al.parse_orders([{"id": "1", "symbol": "AAPL", "side": "buy", "type": "market", "qty": "3", "filled_qty": "3",
                          "filled_avg_price": "349.5", "status": "filled", "submitted_at": "2026-11-30T15:00:00Z",
                          "filled_at": "2026-11-30T15:00:01Z"}])
    assert o.loc[0, "filled_avg_price"] == 349.5 and o.loc[0, "filled_at"].year == 2026


def test_rebalance_orders_sells_first_and_closes_dropped_names():
    current = al.parse_positions([
        {"symbol": "AAPL", "qty": "10", "avg_entry_price": "300", "current_price": "350", "market_value": "3500", "unrealized_pl": "0", "unrealized_plpc": "0"},
        {"symbol": "XOM", "qty": "20", "avg_entry_price": "100", "current_price": "110", "market_value": "2200", "unrealized_pl": "0", "unrealized_plpc": "0"}])
    orders = al.rebalance_orders({"AAPL": 0.25, "MSFT": 0.25}, current, equity=10000, prices={"AAPL": 350, "MSFT": 500, "XOM": 110})
    sides = [(o.symbol, o.side) for o in orders]
    assert sides == [("AAPL", "sell"), ("XOM", "sell"), ("MSFT", "buy")]  # sells before buys
    aapl = orders[0]
    assert aapl.qty == pytest.approx(1000 / 350, rel=1e-4)  # 3500 -> 2500
    assert orders[1].qty == 20  # XOM not in targets: sold completely
    assert orders[2].notional == 2500.0
    assert al.rebalance_orders({"AAPL": 0.35}, current.iloc[:1], 10000, {"AAPL": 350}) == []  # already on target
