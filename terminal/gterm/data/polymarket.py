"""Polymarket prediction markets (public read-only APIs, no key).

Plain English: on a prediction market people trade contracts that pay $1 if an event happens.
A price of $0.27 means traders collectively put roughly a 27% chance on it. Treat these as a
live read of crowd expectations, not forecasts: thin markets (low liquidity) can be moved by a
few traders, and prices include a small premium for risk and fees. This terminal only reads data;
it does not trade. Whether trading is allowed depends on where you live.

APIs: gamma-api.polymarket.com (events, markets) and clob.polymarket.com (price history).
"""
from __future__ import annotations

import json
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone

import pandas as pd

from .base import DataSourceError
from .macro import _get

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
TTL_S = 5 * 60
TOPICS = {"Fed & interest rates": "fed-rates", "Economy": "economy", "Geopolitics": "geopolitics", "Elections": "elections",
          "Crypto": "crypto", "Finance": "finance", "Politics": "politics", "Business": "business"}


@dataclass
class Market:
    id: str
    question: str
    label: str  # short outcome label within its event (e.g. "25 bps decrease")
    outcomes: list
    prices: list  # implied probabilities per outcome, 0..1
    token_ids: list
    volume_24h: float
    liquidity: float
    end_date: str
    one_day_change: float | None = None


@dataclass
class Event:
    id: str
    title: str
    slug: str
    volume_24h: float
    volume: float
    liquidity: float
    end_date: str
    markets: list = field(default_factory=list)
    tags: list = field(default_factory=list)

    @property
    def url(self) -> str:
        return f"https://polymarket.com/event/{self.slug}"


def _jl(v):
    """Polymarket returns some lists as JSON strings."""
    if isinstance(v, str):
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return []
    return v or []


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def parse_events(payload: list) -> list[Event]:
    out = []
    for e in payload or []:
        markets = []
        for m in e.get("markets", []):
            if m.get("closed") or not m.get("active", True):
                continue
            prices = [_f(p) for p in _jl(m.get("outcomePrices"))]
            markets.append(Market(str(m.get("id")), m.get("question", ""), m.get("groupItemTitle") or m.get("question", ""),
                                  _jl(m.get("outcomes")), prices, _jl(m.get("clobTokenIds")), _f(m.get("volume24hr")),
                                  _f(m.get("liquidity", m.get("liquidityNum"))), m.get("endDate", ""),
                                  _f(m.get("oneDayPriceChange"), None)))
        if not markets:
            continue
        markets.sort(key=lambda m: -(m.prices[0] if m.prices else 0))
        out.append(Event(str(e.get("id")), e.get("title", ""), e.get("slug", ""), _f(e.get("volume24hr")), _f(e.get("volume")),
                         _f(e.get("liquidity")), e.get("endDate", ""), markets, [t.get("label") for t in e.get("tags", [])]))
    return out


def events(tag_slug: str | None = None, limit: int = 30) -> list[Event]:
    q = {"limit": limit, "active": "true", "closed": "false", "order": "volume24hr", "ascending": "false"}
    if tag_slug:
        q["tag_slug"] = tag_slug
    try:
        return parse_events(json.loads(_get(f"{GAMMA}/events?{urllib.parse.urlencode(q)}", TTL_S)))
    except json.JSONDecodeError as exc:
        raise DataSourceError("Polymarket returned an unexpected response") from exc


def parse_history(payload: dict) -> pd.Series:
    pts = payload.get("history", []) if isinstance(payload, dict) else []
    s = pd.Series({datetime.fromtimestamp(p["t"], timezone.utc).replace(tzinfo=None): _f(p["p"]) for p in pts}, dtype=float)
    return s.sort_index()


def price_history(token_id: str, interval: str = "max", fidelity_minutes: int = 720) -> pd.Series:
    """Probability over time for one outcome token. interval: 1d, 1w, 1m, max."""
    q = urllib.parse.urlencode({"market": token_id, "interval": interval, "fidelity": fidelity_minutes})
    return parse_history(json.loads(_get(f"{CLOB}/prices-history?{q}", TTL_S)))


def to_frame(evts: list[Event]) -> pd.DataFrame:
    rows = []
    for e in evts:
        top = e.markets[0]
        yes = top.prices[0] if top.prices else None
        rows.append({"Event": e.title, "Leading outcome": top.label if len(e.markets) > 1 else (top.outcomes[0] if top.outcomes else ""),
                     "Probability": yes, "Outcomes": len(e.markets) if len(e.markets) > 1 else len(top.outcomes),
                     "24h volume ($)": e.volume_24h, "Liquidity ($)": e.liquidity, "Ends": (e.end_date or "")[:10], "Link": e.url})
    return pd.DataFrame(rows)
