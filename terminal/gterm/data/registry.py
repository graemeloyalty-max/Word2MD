"""Picks the active data source and wraps it with the local cache.

Pages call `prices()` / `quote()` here and never import a concrete source.
"""
from __future__ import annotations

import dataclasses
from functools import lru_cache

from ..core import cache, config
from . import edgar_source
from .base import DataSource, DataSourceError, Fundamentals, KeyStats, Ownership, PriceHistory, Quote
from .demo_source import DemoSource
from .yfinance_source import YFinanceSource

SOURCES = {"yfinance": YFinanceSource, "demo": DemoSource}

# Cache lifetimes. Daily bars barely change intraday; quotes go stale fast.
PRICE_TTL_S = 6 * 3600
QUOTE_TTL_S = 5 * 60
FUNDAMENTALS_TTL_S = 24 * 3600


@lru_cache(maxsize=1)
def _yfinance_reachable() -> bool:
    try:
        YFinanceSource().get_prices("SPY", "1mo", "1d")
        return True
    except Exception:
        return False


def active_source_name() -> str:
    choice = config.load_settings().get("data_source", "auto")
    if choice == "auto":
        return "yfinance" if _yfinance_reachable() else "demo"
    return choice


def get_source(name: str | None = None) -> DataSource:
    return SOURCES[name or active_source_name()]()


def _mark_cached(obj):
    return dataclasses.replace(obj, from_cache=True) if isinstance(obj, PriceHistory) else obj


def prices(symbol: str, period: str = "1y", interval: str = "1d", use_cache: bool = True) -> PriceHistory:
    symbol = symbol.strip().upper()
    src = active_source_name()
    key = f"prices|{src}|{symbol}|{period}|{interval}"
    if use_cache and (hit := cache.get(key, PRICE_TTL_S)) is not None:
        return _mark_cached(hit)
    result = get_source(src).get_prices(symbol, period, interval)
    cache.put(key, result)
    return result


def quote(symbol: str, use_cache: bool = True) -> Quote:
    symbol = symbol.strip().upper()
    src = active_source_name()
    key = f"quote|{src}|{symbol}"
    if use_cache and (hit := cache.get(key, QUOTE_TTL_S)) is not None:
        return hit
    result = get_source(src).get_quote(symbol)
    cache.put(key, result)
    return result


US_SOURCES = {"edgar": "SEC EDGAR first (official 10-K filings; Yahoo fills gaps)",
              "yahoo+history": "Yahoo, plus older years from SEC EDGAR",
              "yahoo": "Yahoo only"}


def us_statement_mode() -> str:
    """Which source supplies US statements. 'auto' (the default) = EDGAR when an SEC contact is set, otherwise Yahoo."""
    s = config.load_settings()
    mode = s.get("us_statements", "auto")
    has_ua = "@" in (s.get("sec_user_agent") or "")
    if mode == "auto":
        return "edgar" if has_ua else "yahoo"
    return mode if (has_ua or mode == "yahoo") else "yahoo"


def _edgar_fundamentals(symbol: str, src: str, ua: str, use_cache: bool) -> Fundamentals:
    """US company: statements from SEC EDGAR, profile and price from the market source, gaps filled from Yahoo."""
    key = f"fund_edgar1|{src}|{symbol}"
    if use_cache and (hit := cache.get(key, FUNDAMENTALS_TTL_S)) is not None:
        return hit
    stmts, notes, info = edgar_source.full_statements(edgar_source.company_facts(symbol, ua))
    try:
        y = _yahoo_fundamentals(symbol, src, use_cache)
        stmts, filled = edgar_source.fill_gaps(stmts, y.statements)
        if filled:
            notes.append(f"{filled} missing value(s) filled from {y.source} for the same fiscal years.")
        base = y
    except DataSourceError:  # small caps Yahoo has no statements for: profile only
        base = get_source(src).get_fundamentals(symbol, profile_only=True)
    f = dataclasses.replace(base, statements=stmts, adjustments=notes, financial_currency="USD",
                            source=f"SEC EDGAR + {base.source}", history_source=f"(10-K {info['years'][0]}–{info['years'][1]})")
    cache.put(key, f)
    return f


def _yahoo_fundamentals(symbol: str, src: str, use_cache: bool) -> Fundamentals:
    key = f"fund2|{src}|{symbol}"  # v2: statement-currency check (Dec 2026)
    f = cache.get(key, FUNDAMENTALS_TTL_S) if use_cache else None
    if f is None:
        f = get_source(src).get_fundamentals(symbol)
        cache.put(key, f)
    return f


def fundamentals(symbol: str, use_edgar: bool | None = None, use_cache: bool = True) -> Fundamentals:
    """Normalised statements. US companies come from SEC EDGAR when that's the chosen source (Settings), falling back to
    Yahoo with a note if EDGAR fails. use_edgar=True forces 'Yahoo plus older EDGAR years' (kept for older callers)."""
    symbol = symbol.strip().upper()
    src = active_source_name()
    mode = "yahoo+history" if use_edgar else us_statement_mode()
    ua = config.load_settings().get("sec_user_agent", "")
    us = src != "demo" and edgar_source.is_us_symbol(symbol)
    if us and mode == "edgar":
        try:
            return _edgar_fundamentals(symbol, src, ua, use_cache)
        except DataSourceError as exc:
            f = _yahoo_fundamentals(symbol, src, use_cache)
            return dataclasses.replace(f, adjustments=[f"SEC EDGAR unavailable ({exc}); statements from Yahoo."] + list(f.adjustments))
    f = _yahoo_fundamentals(symbol, src, use_cache)
    if us and mode == "yahoo+history":
        hist = edgar_source.fetch_history(symbol, ua)  # raises DataSourceError with a clear message
        stmts, note = edgar_source.merge_history(f.statements, hist)
        f = dataclasses.replace(f, statements=stmts, history_source=note)
    return f


def key_stats(symbol: str) -> KeyStats:
    symbol = symbol.strip().upper()
    src = active_source_name()
    key = f"stats2|{src}|{symbol}"  # v2: EV multiples FX-corrected (Dec 2026)
    if (hit := cache.get(key, FUNDAMENTALS_TTL_S)) is not None:
        return hit
    result = get_source(src).get_key_stats(symbol)
    cache.put(key, result)
    return result


def last_prices(symbols: list[str]) -> dict[str, float]:
    """{symbol: latest close} for many symbols at once; cached 1 hour per symbol."""
    out, missing = {}, []
    for s in symbols:
        hit = cache.get(f"lastpx|{s}", 3600)
        if hit is not None:
            out[s] = hit
        else:
            missing.append(s)
    src = get_source()
    if missing and hasattr(src, "last_prices"):
        for i in range(0, len(missing), 100):  # batches of 100 keep Yahoo happy
            got = src.last_prices(missing[i:i + 100])
            for k, v in got.items():
                cache.put(f"lastpx|{k}", v)
            out.update(got)
    return out


def search(query: str) -> list[dict]:
    return get_source().search(query) if query.strip() else []


__all__ = ["prices", "quote", "search", "active_source_name", "get_source", "DataSourceError"]


def risk_free_usd() -> tuple[float, str] | None:
    """Live US 10-year Treasury yield from ^TNX (quoted in percent), or None if unavailable."""
    if active_source_name() == "demo":
        return None
    try:
        h = prices("^TNX", "1mo", "1d")
        return h.last_close / 100.0, f"US 10y Treasury (^TNX) {h.last_close:.2f}% on {h.last_date:%Y-%m-%d}, {h.source}"
    except DataSourceError:
        return None


def options_chain(symbol: str, max_expiries: int = 12):
    """(chain, spot, currency). Crypto 'BTC'/'ETH' via Deribit, everything else via the active source."""
    from . import deribit

    symbol = symbol.strip().upper()
    if symbol in ("BTC", "ETH"):
        return deribit.options_chain(symbol)
    if active_source_name() == "demo":
        raise DataSourceError("The demo source has no options data.")
    key = f"options|{symbol}|{max_expiries}"
    if (hit := cache.get(key, 15 * 60)) is not None:
        return hit
    res = get_source().get_options_chain(symbol, max_expiries)
    cache.put(key, res)
    return res


def risk_free_usd_short() -> tuple[float, str] | None:
    """Live US 13-week T-bill yield (^IRX, percent): the right rate for options, which mostly mature within a year."""
    if active_source_name() == "demo":
        return None
    try:
        h = prices("^IRX", "1mo", "1d")
        return h.last_close / 100.0, f"US 13-week T-bill (^IRX) {h.last_close:.2f}% on {h.last_date:%Y-%m-%d}, {h.source}"
    except DataSourceError:
        return None


def ownership(symbol: str) -> Ownership:
    symbol = symbol.strip().upper()
    src = active_source_name()
    key = f"own|{src}|{symbol}"
    if (hit := cache.get(key, FUNDAMENTALS_TTL_S)) is not None:
        return hit
    result = get_source(src).get_ownership(symbol)
    cache.put(key, result)
    return result
