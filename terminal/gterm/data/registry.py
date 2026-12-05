"""Picks the active data source and wraps it with the local cache.

Pages call `prices()` / `quote()` here and never import a concrete source.
"""
from __future__ import annotations

import dataclasses
from functools import lru_cache

from ..core import cache, config
from . import cvm_source, edgar_source, esef_source, sec_foreign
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
    key = f"fund_edgar2|{src}|{symbol}"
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
    key = f"fund5|{src}|{symbol}"  # v4: + SEC 20-F for non-US companies (Dec 2026)
    f = cache.get(key, FUNDAMENTALS_TTL_S) if use_cache else None
    if f is None:
        f = get_source(src).get_fundamentals(symbol)
        cache.put(key, f)
    return f


def _with_esef(symbol: str, src: str, use_cache: bool) -> Fundamentals:
    """European company: Yahoo statements plus official ESEF filings (older years, gaps). ESEF alone if Yahoo has none."""
    yahoo_error = None
    try:
        f = _yahoo_fundamentals(symbol, src, use_cache)
    except DataSourceError as exc:
        yahoo_error = exc
        try:
            f = get_source(src).get_fundamentals(symbol, profile_only=True)
        except DataSourceError:
            raise exc from None
    f = _with_sec_foreign(f)
    if not any(f.statements[k].shape[1] for k in f.statements) and f.country not in esef_source.COVERED:
        raise yahoo_error or DataSourceError(f"No financial statements for {symbol}.")
    if f.country not in esef_source.COVERED:
        return f
    try:
        lei, matched, score = esef_source.find_lei(symbol, f.name)
        stmts, notes, info = esef_source.statements(lei)
    except DataSourceError as exc:
        if not any(f.statements[k].shape[1] for k in f.statements):
            raise
        return dataclasses.replace(f, adjustments=list(f.adjustments) + [f"ESEF filings not used: {exc}"])
    if info["currency"] and info["currency"] != f.financial_currency and any(f.statements[k].shape[1] for k in f.statements):
        return dataclasses.replace(f, adjustments=list(f.adjustments) + [
            f"ESEF filings are in {info['currency']}, Yahoo's statements in {f.financial_currency}: not combined."])
    merged, added, filled, held = esef_source.merge(f.statements, stmts)
    msg = [f"Official ESEF annual reports (filings.xbrl.org, LEI {lei} = {matched}): "
           + (f"added {', '.join(map(str, added))}" if added else "no extra years") + f"; {filled} blank value(s) filled."]
    if held:
        msg.append(f"ESEF lines not spliced onto older years because they disagree with Yahoo by >10% in a shared year "
                   f"(the company changed its definition): {', '.join(sorted(set(held)))}.")
    fin = f.financial_currency if any(f.statements[k].shape[1] for k in f.statements) else (info["currency"] or f.financial_currency)
    hist = f"+ ESEF ({min(added)}–{max(added)})" if added else "+ ESEF"
    return dataclasses.replace(f, statements=merged, adjustments=list(f.adjustments) + msg, financial_currency=fin,
                               history_source=hist, source=f.source)


def _with_sec_foreign(f: Fundamentals) -> Fundamentals:
    """Add a non-US company's SEC 20-F filings (IFRS, ~11 years) to its statements, when it files with the SEC."""
    s = config.load_settings()
    if not s.get("sec_foreign", True):
        return f
    ua = s.get("sec_user_agent", "")
    if not ua or "@" not in ua:
        return dataclasses.replace(f, adjustments=list(f.adjustments) + [
            "SEC 20-F filings not checked: add your SEC contact in Settings (big European companies listed in New York have "
            "~11 years of official statements there)."])
    try:
        stmts, notes, info = sec_foreign.statements(f.name, ua)
    except DataSourceError:
        return f  # doesn't file with the SEC (most companies): nothing to say
    has = any(f.statements[k].shape[1] for k in f.statements)
    head = f"Official SEC 20-F annual reports ({info['name']}, CIK {info['cik']}, {info['years'][0]}–{info['years'][1]}, IFRS)"
    if not has:
        return dataclasses.replace(f, statements=stmts, financial_currency=info["currency"], adjustments=[f"{head}, used alone."] + notes,
                                   history_source=f"(SEC 20-F {info['years'][0]}–{info['years'][1]})")
    if info["currency"] != f.financial_currency:
        return dataclasses.replace(f, adjustments=list(f.adjustments) + [
            f"{head} are in {info['currency']}, Yahoo's statements in {f.financial_currency}: not combined."])
    merged, added, filled, held = esef_source.merge(f.statements, stmts)
    msg = [f"{head}: " + (f"added {', '.join(map(str, added))}" if added else "no extra years") + f"; {filled} blank value(s) filled."]
    if held:
        msg.append(f"SEC lines not spliced onto older years (disagree with Yahoo by >10% in a shared year): {', '.join(sorted(set(held)))}.")
    return dataclasses.replace(f, statements=merged, adjustments=list(f.adjustments) + msg,
                               history_source=f"+ SEC 20-F ({min(added)}–{max(added)})" if added else f.history_source)


def _with_cvm(symbol: str, src: str, use_cache: bool) -> Fundamentals:
    """Brazilian company: Yahoo + CVM filings (older years, gaps). If Yahoo's statements aren't in reais (Petrobras, Vale:
    dollars from US filings), CVM's statements in reais replace them so they match the share price."""
    try:
        f = _yahoo_fundamentals(symbol, src, use_cache)
        has_yahoo = any(f.statements[k].shape[1] for k in f.statements)
    except DataSourceError as yerr:
        try:
            f = get_source(src).get_fundamentals(symbol, profile_only=True)
        except DataSourceError:
            raise yerr from None
        has_yahoo = False
    try:
        stmts, notes, info = cvm_source.statements(symbol)
    except DataSourceError as exc:
        if not has_yahoo:
            raise
        return dataclasses.replace(f, adjustments=list(f.adjustments) + [f"CVM filings not used: {exc}"])
    head = f"Official CVM annual statements (dados.cvm.gov.br, CNPJ {info['cnpj']})"
    if info.get("shares"):
        when, n = info["shares"]
        if f.shares and n < f.shares / 100:
            n *= 1000  # some companies report share counts in thousands (Itaú, Vale); all classes can't be < one class
        if not f.shares or abs(n / f.shares - 1) > 0.02:
            notes = list(notes) + [f"Shares: {n / 1e6:,.0f}m, all share classes less treasury shares (CVM, {when}); Yahoo's "
                                   f"{(f.shares or 0) / 1e6:,.0f}m counts only this ticker's class, which would overstate "
                                   "value per share for dual-class companies."]
            f = dataclasses.replace(f, shares=float(n))
    if not has_yahoo or f.financial_currency != "BRL":
        why = "Yahoo has no statements" if not has_yahoo else f"Yahoo's statements are in {f.financial_currency}, not reais"
        return dataclasses.replace(f, statements=stmts, financial_currency="BRL", source=f"CVM + {f.source}",
                                   adjustments=[f"{head}, {info['years'][0]}–{info['years'][1]}, used instead of Yahoo's ({why})."] + notes,
                                   history_source=f"(CVM {info['years'][0]}–{info['years'][1]})")
    merged, added, filled, held = esef_source.merge(f.statements, stmts)
    share_note = [n for n in notes if n.startswith("Shares:")]
    msg = share_note + [f"{head}: " + (f"added {', '.join(map(str, added))}" if added else "no extra years") + f"; {filled} blank value(s) filled."]
    if held:
        msg.append(f"CVM lines not spliced onto older years (disagree with Yahoo by >10% in a shared year): {', '.join(sorted(set(held)))}.")
    return dataclasses.replace(f, statements=merged, adjustments=list(f.adjustments) + msg,
                               history_source=f"+ CVM ({min(added)}–{max(added)})" if added else "+ CVM")


def fundamentals(symbol: str, use_edgar: bool | None = None, use_cache: bool = True) -> Fundamentals:
    """Statements from the best available source (see _fundamentals_core), plus any annual-report PDF figures you approved."""
    from .. import pdf_statements

    from . import ixbrl_report

    symbol = symbol.strip().upper()
    rec = pdf_statements.load_approved(symbol)
    try:
        uploaded = ixbrl_report.statements_for(symbol)
    except DataSourceError:
        uploaded = None
    if rec is None and uploaded is None:
        return _fundamentals_core(symbol, use_edgar, use_cache)
    try:
        f = _fundamentals_core(symbol, use_edgar, use_cache)
        has = any(f.statements[k].shape[1] for k in f.statements)
    except DataSourceError as err:
        try:
            f = get_source().get_fundamentals(symbol, profile_only=True)
        except (DataSourceError, TypeError):
            raise err from None
        has = False
    if uploaded is not None:
        f = _with_uploaded(f, uploaded, has)
        has = any(f.statements[k].shape[1] for k in f.statements)
    if rec is None:
        return f
    stmts, notes = pdf_statements.to_statements(rec)
    ccy = rec.get("currency") or f.financial_currency
    if has and ccy != f.financial_currency:
        return dataclasses.replace(f, adjustments=list(f.adjustments) + [
            f"Your annual-report PDF figures are in {ccy}, the other statements in {f.financial_currency}: not combined."])
    if not has:
        return dataclasses.replace(f, statements=stmts, adjustments=notes, financial_currency=ccy,
                                   source=f"annual report PDF + {f.source}", history_source="(annual report PDF)")
    merged, added, filled, held = esef_source.merge(f.statements, stmts)
    msg = [notes[0] + (f" Added {', '.join(map(str, added))}" if added else " No extra years") + f"; {filled} blank value(s) filled."]
    if held:
        msg.append(f"PDF lines not spliced onto older years (disagree with the main source by >10% in a shared year): "
                   f"{', '.join(sorted(set(held)))}.")
    return dataclasses.replace(f, statements=merged, adjustments=list(f.adjustments) + msg,
                               history_source=(f.history_source + " + annual report PDF").strip())


def _with_uploaded(f: Fundamentals, uploaded: tuple, has: bool) -> Fundamentals:
    """Add the official ESEF/iXBRL reports you uploaded for this company (exact tagged figures)."""
    stmts, notes, info = uploaded
    head = f"Official annual reports you uploaded (ESEF/iXBRL: {', '.join(info['files'])}; {info['years'][0]}–{info['years'][1]})"
    if not has:
        return dataclasses.replace(f, statements=stmts, financial_currency=info["currency"] or f.financial_currency,
                                   adjustments=[f"{head}, used alone."] + notes, source=f"uploaded reports + {f.source}",
                                   history_source=f"(uploaded reports {info['years'][0]}–{info['years'][1]})")
    if info["currency"] and info["currency"] != f.financial_currency:
        return dataclasses.replace(f, adjustments=list(f.adjustments) + [
            f"{head} are in {info['currency']}, the other statements in {f.financial_currency}: not combined."])
    merged, added, filled, held = esef_source.merge(f.statements, stmts)
    msg = [f"{head}: " + (f"added {', '.join(map(str, added))}" if added else "no extra years") + f"; {filled} blank value(s) filled."]
    if held:
        msg.append(f"Uploaded-report lines not spliced onto older years (disagree by >10% in a shared year): {', '.join(sorted(set(held)))}.")
    return dataclasses.replace(f, statements=merged, adjustments=list(f.adjustments) + msg,
                               history_source=(f.history_source + (f" + uploaded reports ({min(added)}–{max(added)})" if added
                                                                   else " + uploaded reports")).strip())


def _fundamentals_core(symbol: str, use_edgar: bool | None = None, use_cache: bool = True) -> Fundamentals:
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
    if symbol.endswith(".SA") and src != "demo" and config.load_settings().get("br_filings", True):
        return _with_cvm(symbol, src, use_cache)
    if not us and src != "demo" and config.load_settings().get("eu_filings", True):
        return _with_esef(symbol, src, use_cache)
    f = _yahoo_fundamentals(symbol, src, use_cache)
    if not us and src != "demo":
        f = _with_sec_foreign(f)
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
