"""Market value across every share class.

Plain English: some companies have more than one kind of share. Volkswagen has ordinary shares (VOW) and preference shares
(VOW3); Roche has bearer shares (RO) and non-voting certificates (ROP); Porsche AG's ordinary shares aren't listed at all.
A data provider's "shares outstanding" for one ticker often counts only that ticker's class: VW's 206m preference shares
instead of all 501m shares. Multiply that by the price and the company looks 60% cheaper than it is (VW's P/E came out
at 2x instead of 5x).

The fix, in order of preference:
1. Known multi-class companies (the list below): add up shares × price for every listed class, plus any unlisted class
   valued at the price of the ticker you asked for (the usual convention). Each class's share count and price come live
   from Yahoo.
2. Any other company: Yahoo's implied share count (all classes, in units of this ticker), when it's larger than the
   ticker's own count by a believable amount (Alphabet, Berkshire).
3. Otherwise the ticker's own share count.

The result is expressed as a share count *in units of the ticker you asked for* (market cap ÷ this ticker's price), so
every per-share figure in the terminal (DCF value per share, owner-earnings value, P/E, yield) stays consistent with the
price on screen.
"""
from __future__ import annotations

import dataclasses

from ..core import cache

# company -> listed tickers (Yahoo) and unlisted classes {description: share count}. Unlisted counts are from the
# companies' annual reports and change rarely.
GROUPS: dict[str, dict] = {
    "Volkswagen": {"listed": ["VOW.DE", "VOW3.DE"]},
    "Porsche AG": {"listed": ["P911.DE"],
                   "unlisted": {"ordinary shares (not listed; held by Volkswagen and Porsche SE)": 455_500_000}},
    "Porsche SE": {"listed": ["PAH3.DE"],
                   "unlisted": {"ordinary shares (not listed; held by the Porsche and Piëch families)": 153_125_000}},
    "Roche": {"listed": ["RO.SW", "ROP.SW"]},
    "Henkel": {"listed": ["HEN.DE", "HEN3.DE"]},
    "Schindler": {"listed": ["SCHN.SW", "SCHP.SW"]},
    "Lindt & Sprüngli": {"listed": ["LISN.SW", "LISP.SW"]},
    "Sartorius": {"listed": ["SRT.DE", "SRT3.DE"]},
    "Fuchs": {"listed": ["FPE.DE", "FPE3.DE"]},
    "Sixt": {"listed": ["SIX2.DE", "SIX3.DE"]},
    "Drägerwerk": {"listed": ["DRW3.DE", "DRW8.DE"]},
    "Petrobras": {"listed": ["PETR3.SA", "PETR4.SA"]},
    "Itaú Unibanco": {"listed": ["ITUB3.SA", "ITUB4.SA"]},
    "Bradesco": {"listed": ["BBDC3.SA", "BBDC4.SA"]},
    "Gerdau": {"listed": ["GGBR3.SA", "GGBR4.SA"]},
}
TICKER_TO_GROUP = {t: g for g, d in GROUPS.items() for t in d["listed"]}
QUOTE_TTL = 6 * 3600


@dataclasses.dataclass
class ClassQuote:
    symbol: str
    price: float | None
    currency: str
    shares: float | None  # this class only
    implied: float | None  # Yahoo's all-class count in units of this class


def quote(sym: str) -> ClassQuote:
    """Price and share counts for one class (cached 6 h)."""
    key = f"shareclass|{sym}"
    if (hit := cache.get(key, QUOTE_TTL)) is not None:
        return ClassQuote(**hit)
    import yfinance as yf

    try:
        i = yf.Ticker(sym).info or {}
    except Exception:
        i = {}
    q = ClassQuote(sym, i.get("regularMarketPrice") or i.get("currentPrice"), i.get("currency") or "",
                   i.get("sharesOutstanding"), i.get("impliedSharesOutstanding"))
    if q.price:
        cache.put(key, dataclasses.asdict(q))
    return q


def group_market_cap(symbol: str, price: float, quote_fn=quote) -> tuple[float, list[str]] | None:
    """Sum of shares × price over every class of a known multi-class company, in this ticker's currency.
    Returns (market cap, explanation lines) or None if the company isn't in GROUPS or a class can't be priced."""
    g = TICKER_TO_GROUP.get(symbol.upper())
    if not g:
        return None
    total, parts = 0.0, []
    own_ccy = None
    for t in GROUPS[g]["listed"]:
        q = quote_fn(t)
        if t.upper() == symbol.upper():
            own_ccy = q.currency
            q = dataclasses.replace(q, price=price)
        if not (q.price and q.shares):
            return None  # one class unpriced: don't guess
        if own_ccy and q.currency and q.currency != own_ccy:
            return None
        total += q.shares * q.price
        parts.append(f"{t} {q.shares / 1e6:,.1f}m × {q.price:,.2f}")
    for what, n in GROUPS[g].get("unlisted", {}).items():
        total += n * price
        parts.append(f"{n / 1e6:,.1f}m {what} × {price:,.2f} (this ticker's price)")
    return total, parts


def total_shares(symbol: str, price: float, own_shares: float | None, implied: float | None = None,
                 quote_fn=quote) -> tuple[float | None, str]:
    """All-class share count in units of `symbol` (market cap ÷ its price) and a note saying how it was found ('' = unchanged)."""
    if price and price > 0:
        got = group_market_cap(symbol, price, quote_fn)
        if got:
            mcap, parts = got
            n = mcap / price
            if not own_shares or abs(n / own_shares - 1) > 0.02:
                return n, (f"Market value counts every share class: {' + '.join(parts)} = {mcap / 1e9:,.2f}bn; per-share figures "
                           f"use {n / 1e6:,.1f}m shares in {symbol} terms (Yahoo's {(own_shares or 0) / 1e6:,.1f}m counts one class only).")
            return own_shares, ""
    if implied and own_shares and 1.02 < implied / own_shares <= 4:
        return float(implied), (f"Shares: {implied / 1e6:,.1f}m across all share classes (Yahoo's implied count, in {symbol} terms); "
                                f"the ticker's own {own_shares / 1e6:,.1f}m counts one class only.")
    if symbol.upper() in TICKER_TO_GROUP:
        return own_shares, (f"Warning: {symbol} has other share classes that couldn't be priced right now, so market value and "
                            "per-share figures count this class only and are understated. Check the market cap before relying on P/E or yield.")
    return own_shares, ""
