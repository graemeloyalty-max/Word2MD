"""Alpaca paper trading (practice money only).

Plain English: Alpaca gives every account a free *paper* (simulated) trading account with fake money and
real market prices. This module only ever talks to the paper endpoint; it refuses live trading.
Orders are previewed on the page and sent only when you press the confirm button.

Keys: ALPACA_API_KEY (key ID) and ALPACA_SECRET_KEY, sent as the APCA-API-KEY-ID / APCA-API-SECRET-KEY headers.
APIs: paper-api.alpaca.markets (account, positions, orders), data.alpaca.markets (prices; free IEX feed).
Free market data is top-of-book from the IEX exchange only: there is no full order book (level 2) on the free plan.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

import pandas as pd

from ..core import config
from .base import DataSourceError

TRADING = "https://paper-api.alpaca.markets"  # paper only, by design
DATA = "https://data.alpaca.markets"
USER_AGENT = "GlobalEquityTerminal/1.0 (personal research tool)"


class AlpacaError(DataSourceError):
    pass


def _headers() -> dict:
    kid, sec = config.get_key("ALPACA_API_KEY"), config.get_key("ALPACA_SECRET_KEY")
    if not kid or not sec:
        raise AlpacaError("Add your Alpaca paper keys (ALPACA_API_KEY, ALPACA_SECRET_KEY) in Settings.")
    return {"APCA-API-KEY-ID": kid, "APCA-API-SECRET-KEY": sec, "User-Agent": USER_AGENT, "Accept": "application/json"}


def _request(method: str, url: str, body: dict | None = None):
    if not url.startswith((TRADING, DATA)):
        raise AlpacaError("Refusing to call a non-paper Alpaca endpoint.")
    data = json.dumps(body).encode() if body is not None else None
    headers = _headers()
    if data:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        if exc.code in (401, 403):
            raise AlpacaError(f"Alpaca rejected the keys (HTTP {exc.code}). Use the PAPER account's key ID and secret. {detail}") from exc
        if exc.code == 422:
            raise AlpacaError(f"Alpaca refused the order: {detail}") from exc
        raise AlpacaError(f"Alpaca HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        hint = " The network blocked this host." if "Tunnel" in str(exc) else ""
        raise AlpacaError(f"Alpaca request failed: {exc}.{hint}") from exc


# ---------------------------------------------------------------- account & portfolio

def account() -> dict:
    return _request("GET", f"{TRADING}/v2/account")


def positions() -> pd.DataFrame:
    return parse_positions(_request("GET", f"{TRADING}/v2/positions"))


def parse_positions(rows: list) -> pd.DataFrame:
    cols = ["symbol", "qty", "avg_entry_price", "current_price", "market_value", "unrealized_pl", "unrealized_plpc"]
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows)[cols]
    for c in cols[1:]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def orders(status: str = "all", limit: int = 100) -> pd.DataFrame:
    q = urllib.parse.urlencode({"status": status, "limit": limit, "direction": "desc"})
    return parse_orders(_request("GET", f"{TRADING}/v2/orders?{q}"))


def parse_orders(rows: list) -> pd.DataFrame:
    cols = ["id", "submitted_at", "filled_at", "symbol", "side", "type", "qty", "notional", "filled_qty", "filled_avg_price",
            "limit_price", "status"]
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows).reindex(columns=cols)
    for c in ("qty", "notional", "filled_qty", "filled_avg_price", "limit_price"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in ("submitted_at", "filled_at"):
        df[c] = pd.to_datetime(df[c], errors="coerce", utc=True)
    return df


@dataclass
class OrderRequest:
    symbol: str
    side: str  # buy | sell
    qty: float | None = None
    notional: float | None = None  # dollar amount instead of qty (market orders, fractional)
    type: str = "market"  # market | limit
    limit_price: float | None = None
    time_in_force: str = "day"

    def body(self) -> dict:
        if (self.qty is None) == (self.notional is None):
            raise AlpacaError("Give either a quantity or a dollar amount, not both.")
        if self.side not in ("buy", "sell"):
            raise AlpacaError("Side must be buy or sell.")
        b = {"symbol": self.symbol.upper(), "side": self.side, "type": self.type, "time_in_force": self.time_in_force}
        if self.qty is not None:
            b["qty"] = str(round(self.qty, 6))
        else:
            b["notional"] = str(round(self.notional, 2))
        if self.type == "limit":
            if not self.limit_price:
                raise AlpacaError("A limit order needs a limit price.")
            b["limit_price"] = str(round(self.limit_price, 2))
        return b


def submit(order: OrderRequest) -> dict:
    return _request("POST", f"{TRADING}/v2/orders", order.body())


def cancel(order_id: str) -> None:
    _request("DELETE", f"{TRADING}/v2/orders/{urllib.parse.quote(order_id)}")


# ---------------------------------------------------------------- rebalancing ("run a strategy against the paper account")

def rebalance_orders(targets: dict[str, float], current: pd.DataFrame, equity: float, prices: dict[str, float],
                     min_trade: float = 1.0) -> list[OrderRequest]:
    """Orders that move the paper portfolio to target weights (fractions of equity). Sells first, then buys.
    Positions not in `targets` are sold. Uses dollar amounts (fractional shares) for buys, share counts for sells."""
    held = {r.symbol: float(r.market_value) for r in current.itertuples()} if not current.empty else {}
    qty = {r.symbol: float(r.qty) for r in current.itertuples()} if not current.empty else {}
    sells, buys = [], []
    for sym in sorted(set(held) | set(targets)):
        want = equity * targets.get(sym, 0.0)
        diff = want - held.get(sym, 0.0)
        if abs(diff) < min_trade:
            continue
        if diff < 0:
            px = prices.get(sym) or (held[sym] / qty[sym] if qty.get(sym) else None)
            if not px:
                continue
            q = qty[sym] if targets.get(sym, 0.0) == 0 else min(qty[sym], -diff / px)
            sells.append(OrderRequest(sym, "sell", qty=round(q, 6)))
        else:
            buys.append(OrderRequest(sym, "buy", notional=round(diff, 2)))
    return sells + buys


# ---------------------------------------------------------------- market data (free IEX feed)

def latest_quote(symbol: str) -> dict:
    q = _request("GET", f"{DATA}/v2/stocks/{urllib.parse.quote(symbol.upper())}/quotes/latest?feed=iex").get("quote", {})
    return {"bid": q.get("bp"), "bid_size": q.get("bs"), "ask": q.get("ap"), "ask_size": q.get("as"), "time": q.get("t"),
            "source": "Alpaca (IEX feed)"}


def bars(symbol: str, days: int = 180) -> pd.DataFrame:
    start = (pd.Timestamp.utcnow() - pd.Timedelta(days=days)).strftime("%Y-%m-%dT00:00:00Z")
    q = urllib.parse.urlencode({"timeframe": "1Day", "start": start, "feed": "iex", "limit": 10000, "adjustment": "all"})
    rows = _request("GET", f"{DATA}/v2/stocks/{urllib.parse.quote(symbol.upper())}/bars?{q}").get("bars") or []
    if not rows:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    df = pd.DataFrame(rows).rename(columns={"t": "Date", "o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume"})
    df["Date"] = pd.to_datetime(df["Date"]).dt.tz_localize(None)
    return df.set_index("Date")[["Open", "High", "Low", "Close", "Volume"]]
