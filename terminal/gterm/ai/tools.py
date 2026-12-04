"""The terminal's own functions, exposed as tools the AI can call.

Every result includes `source` and `as_of`, so answers can cite where each number came
from (ground rule 2). Results are kept compact: tokens cost quota on free tiers.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from ..analysis import country as ctry
from ..analysis import dcf, multiples, quality
from ..analysis import emerging as emerging_markets
from ..core import fx, indicators
from ..core.statements import latest, series
from ..data import macro, news, registry
from ..data.base import DataSourceError


def _r(x, n=4):
    try:
        return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), n)
    except (TypeError, ValueError):
        return None


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def get_quote(symbol: str) -> dict:
    q = registry.quote(symbol)
    return {"symbol": q.symbol, "name": q.name, "price": _r(q.price), "currency": q.currency,
            "change_pct": _r(q.change_pct, 2), "price_date": f"{q.price_date:%Y-%m-%d}", "source": q.source, "as_of": _now()}


def get_price_performance(symbol: str, period: str = "1y") -> dict:
    h = registry.prices(symbol, period, "1d")
    c = h.frame["Close"]
    return {"symbol": symbol, "period": period, "currency": h.currency, "last_close": _r(h.last_close),
            "total_return": _r(indicators.total_return(c)), "annualised_volatility": _r(indicators.annualised_volatility(c)),
            "max_drawdown": _r(indicators.max_drawdown(c)), "start": f"{c.index[0]:%Y-%m-%d}", "end": f"{c.index[-1]:%Y-%m-%d}",
            "source": h.source, "as_of": _now()}


def get_fundamentals(symbol: str) -> dict:
    f = registry.fundamentals(symbol)
    inc, bal, cf = f.statements["income"], f.statements["balance"], f.statements["cashflow"]
    lines = {"revenue": inc, "operating_income": inc, "net_income": inc, "operating_margin": inc,
             "free_cash_flow": cf, "net_debt": bal, "total_equity": bal}
    years = {}
    for line, df in lines.items():
        for d, v in series(df, line).items():
            years.setdefault(str(d.year), {})[line] = _r(v / 1e6 if line != "operating_margin" else v)
    years = dict(sorted(years.items())[-10:])  # last 10 years keeps the AI's context small
    return {"symbol": symbol, "name": f.name, "sector": f.sector, "country": f.country,
            "statement_currency": f.financial_currency, "units": "millions (margins as fractions)",
            "basis": "reported annual results (actuals) by fiscal year end; not forecasts",
            "fiscal_years": years, "adjustments": f.adjustments, "source": f.source, "as_of": _now()}


def run_dcf(symbol: str, growth_years_1_5: float | None = None, terminal_growth: float | None = None,
            equity_risk_premium: float = ctry.MATURE_ERP) -> dict:
    """DCF with the same defaults as the Equity Research page; growth defaults to revenue CAGR (capped -5%..20%)."""
    f = registry.fundamentals(symbol)
    if f.sector == "Financial Services":
        return {"symbol": symbol, "error": "DCF not meaningful for banks/insurers; use P/B and P/E instead."}
    inc, bal, cf = f.statements["income"], f.statements["balance"], f.statements["cashflow"]
    fcf, rev = series(cf, "free_cash_flow"), series(inc, "revenue")
    cagr = (rev.iloc[-1] / rev.iloc[0]) ** (1 / (len(rev) - 1)) - 1 if len(rev) > 1 and rev.iloc[0] > 0 else 0.05
    g = float(np.clip(cagr, -0.05, 0.20)) if growth_years_1_5 is None else growth_years_1_5
    fin = f.financial_currency
    rf, rf_src = ctry.risk_free(fin, live=registry.active_source_name() != "demo")
    if terminal_growth is None:  # 0.5% real + the currency's long-run inflation, capped at the risk-free rate
        terminal_growth = dcf.default_terminal_growth(rf, ctry.terminal_growth_cap(fin))
    tax = latest(inc, "tax_rate")
    tax = 0.21 if np.isnan(tax) else tax
    beta = f.beta if f.beta is not None and f.beta >= 0.3 else 1.0
    p2f = fx.latest_rate(f.price_currency, fin)[0]
    f2p = fx.latest_rate(fin, f.price_currency)[0]
    debt, cash = latest(bal, "total_debt", 0.0), latest(bal, "cash", 0.0)
    minority = latest(bal, "minority_interest", 0.0)
    from ..analysis import sanity

    assets = latest(bal, "total_assets")
    basis = sanity.debt_basis(f.sector, f.industry, symbol, debt / assets if assets and assets == assets and assets > 0 else None)
    warn = []
    if basis == "financial":
        warn.append("Bank/insurer: a free-cash-flow DCF doesn't fit (debt and deposits are raw material); use P/B and P/E instead.")
    elif basis == "captive":
        d_r, c_r, note = sanity.debt_for_ratios(basis, symbol, debt, cash)
        if d_r is None:
            warn.append("Finance arm: group debt mostly funds customer car loans/leases, so this value subtracts debt that isn't "
                        "industrial and is NOT reliable. Ask the user for the industrial net cash from the annual report.")
        else:
            debt, cash = d_r, c_r
            warn.append(note)
    i = dcf.DCFInputs(base_fcf=float(fcf.iloc[-1]), growth_high=g, terminal_growth=terminal_growth, risk_free=rf, beta=beta,
                      equity_risk_premium=equity_risk_premium, country_risk_premium=ctry.crp_for(f.country),
                      pre_tax_cost_of_debt=rf + 0.015, tax_rate=tax, equity_value_market=f.price * p2f * f.shares,
                      debt=debt, cash=cash, minority_interest=0.0 if np.isnan(minority) else minority,
                      shares=f.shares)
    r = dcf.run(i)
    vps = r.value_per_share * f2p
    return {"symbol": symbol, "price": _r(f.price), "price_currency": f.price_currency, "value_per_share": _r(vps, 2),
            "upside": _r(vps / f.price - 1), "wacc": _r(r.wacc), "cost_of_equity": _r(r.cost_of_equity),
            "assumptions": {"growth_years_1_5": _r(g), "terminal_growth": terminal_growth, "risk_free": _r(rf),
                            "risk_free_source": rf_src, "beta": _r(beta), "equity_risk_premium": equity_risk_premium,
                            "country_risk_premium": ctry.crp_for(f.country), "tax_rate": _r(tax)},
            "terminal_value_share": _r(r.terminal_share), "warnings": warn + list(r.warnings),
            "implied_growth_at_market_price": _r(dcf.implied_growth(i, f.price * p2f)),
            "source": f"{f.source} statements; model gterm.analysis.dcf", "as_of": _now()}


def get_peer_multiples(symbol: str) -> dict:
    f = registry.fundamentals(symbol)
    target = registry.key_stats(symbol)
    peers = []
    for p in multiples.default_peers(symbol, f.sector, f.country, industry=f.industry):
        try:
            peers.append(registry.key_stats(p))
        except DataSourceError:
            pass
    from ..analysis import sanity

    bal = f.statements["balance"]
    debt, assets = latest(bal, "total_debt", 0.0), latest(bal, "total_assets")
    captive = sanity.debt_basis(f.sector, f.industry, symbol, debt / assets if assets and assets == assets and assets > 0 else None) == "captive"
    imp = multiples.implied_prices(target, peers, f.price, skip_ev=captive)
    return {"symbol": symbol, "price": _r(f.price), "currency": f.price_currency, "peers": [p.symbol for p in peers],
            "multiples": [{k: (_r(v) if not isinstance(v, str) else v) for k, v in row.items()} for row in imp.to_dict("records")],
            "source": target.source, "as_of": _now()}


def get_quality_score(symbol: str) -> dict:
    f = registry.fundamentals(symbol)
    q = quality.compute(f.statements, f.sector, industry=f.industry, symbol=symbol)
    return {"symbol": symbol, "overall_0_100": _r(q.overall, 1), "values": {k: _r(v) for k, v in q.values.items()},
            "scores": {k: _r(v, 1) for k, v in q.scores.items()}, "notes": q.notes, "source": f.source, "as_of": _now()}



# ---------------------------------------------------------------- forgiving names
# Over MCP, outside AIs (Claude) see these parameters as free text without the list of valid values, so they ask for
# "GDP growth", "UK" or "Bank of England". Map everyday names to the terminal's labels; otherwise reply with the valid list.
INDICATOR_SYNONYMS = {"gdp": "Real GDP growth", "gdp growth": "Real GDP growth", "growth": "Real GDP growth",
                      "economic growth": "Real GDP growth", "real gdp": "Real GDP growth",
                      "inflation": "Inflation (CPI)", "cpi": "Inflation (CPI)", "consumer prices": "Inflation (CPI)",
                      "unemployment": "Unemployment", "unemployment rate": "Unemployment", "jobless rate": "Unemployment",
                      "current account": "Current account balance", "trade": "Trade (exports + imports)",
                      "debt": "Government debt", "public debt": "Government debt", "government debt to gdp": "Government debt",
                      "debt to gdp": "Government debt"}
COUNTRY_SYNONYMS = {"uk": "United Kingdom", "britain": "United Kingdom", "great britain": "United Kingdom", "england": "United Kingdom",
                    "us": "United States", "usa": "United States", "u.s.": "United States", "america": "United States",
                    "eurozone": "Euro area", "euro zone": "Euro area", "euro area": "Euro area", "ea": "Euro area",
                    "korea": "South Korea", "republic of korea": "South Korea", "turkiye": "Turkey", "türkiye": "Turkey",
                    "rsa": "South Africa", "sa": "South Africa", "uae": "United Arab Emirates", "holland": "Netherlands",
                    "the netherlands": "Netherlands", "czechia": "Czech Republic", "ksa": "Saudi Arabia"}
BANK_SYNONYMS = {"fed": "US Fed funds (effective)", "federal reserve": "US Fed funds (effective)", "fomc": "US Fed funds (effective)",
                 "us": "US Fed funds (effective)", "united states": "US Fed funds (effective)", "fed funds": "US Fed funds (effective)",
                 "ecb": "ECB deposit facility", "european central bank": "ECB deposit facility", "euro area": "ECB deposit facility",
                 "eurozone": "ECB deposit facility", "ecb refinancing": "ECB main refinancing", "ecb mro": "ECB main refinancing",
                 "boe": "United Kingdom policy rate (BIS)", "bank of england": "United Kingdom policy rate (BIS)",
                 "uk": "United Kingdom policy rate (BIS)", "united kingdom": "United Kingdom policy rate (BIS)",
                 "sarb": "South Africa policy rate (BIS)", "south african reserve bank": "South Africa policy rate (BIS)",
                 "boj": "Japan policy rate (BIS)", "bank of japan": "Japan policy rate (BIS)", "rbi": "India policy rate (BIS)",
                 "bcb": "Brazil policy rate (BIS)", "selic": "Brazil policy rate (BIS)", "banxico": "Mexico policy rate (BIS)",
                 "pboc": "China policy rate (BIS)", "cbrt": "Turkey policy rate (BIS)"}


def _norm(x: str) -> str:
    return re.sub(r"\s+", " ", str(x or "").strip().lower())


def resolve(value: str, options, synonyms: dict, what: str) -> str:
    """Exact label (any case) -> synonym -> unique partial match -> ValueError listing the valid options."""
    opts = list(options)
    v = _norm(value)
    for o in opts:
        if _norm(o) == v:
            return o
    if v in synonyms and synonyms[v] in opts:
        return synonyms[v]
    hits = [o for o in opts if v and (v in _norm(o) or _norm(o) in v)]
    if len(hits) == 1:
        return hits[0]
    raise ValueError(f"Unknown {what} {value!r}. Use one of: {', '.join(opts)}.")


def resolve_bank(value: str) -> str:
    """Also accepts a country name: 'Brazil' -> 'Brazil policy rate (BIS)'; euro members -> the ECB."""
    labels = list(macro.POLICY_RATES)
    v = _norm(value)
    if v in {_norm(c) for c in EURO_MEMBERS}:
        return "ECB deposit facility"
    for o in labels:
        if _norm(o) == f"{v} policy rate (bis)":
            return o
    return resolve(value, labels, BANK_SYNONYMS, "central bank")


EURO_MEMBERS = {"Germany", "France", "Italy", "Spain", "Netherlands", "Belgium", "Austria", "Finland", "Ireland", "Portugal",
                "Greece", "Luxembourg", "Slovakia", "Slovenia", "Estonia", "Latvia", "Lithuania", "Croatia", "Cyprus", "Malta"}


def get_macro_indicator(indicator: str, country: str, source: str = "World Bank") -> dict:
    indicator = resolve(indicator, macro.INDICATORS, INDICATOR_SYNONYMS, "indicator")
    country = resolve(country, macro.COUNTRIES, COUNTRY_SYNONYMS, "country")
    source = "IMF" if _norm(source) in ("imf", "imf weo", "world economic outlook") else "World Bank"
    note = None
    try:
        ms = macro.country_indicator(indicator, country, source)
    except DataSourceError as exc:
        if source != "IMF":
            raise
        ms = macro.country_indicator(indicator, country, "World Bank")  # IMF unreachable or missing: actuals instead
        note = f"IMF unavailable ({str(exc)[:80]}); World Bank actuals used instead, so no forecasts."
    s = ms.series.tail(8)
    out = {"indicator": indicator, "country": country, "units": ms.units, "values": {str(d.year): _r(v, 2) for d, v in s.items()},
           "includes_forecasts_from": f"{ms.forecast_from:%Y}" if ms.forecast_from is not None else None,
           "source": ms.source, "url": ms.url, "as_of": _now()}
    if note:
        out["note"] = note
    return out


EM_PEERS = ["South Africa", "Brazil", "India", "China"]


def compare_countries(indicator: str, countries: list | None = None) -> dict:
    """Latest values of one indicator for several countries (default: South Africa vs emerging-market peers)."""
    indicator = resolve(indicator, macro.INDICATORS, INDICATOR_SYNONYMS, "indicator")
    rows, errors = {}, {}
    for c0 in countries or EM_PEERS:
        try:
            c = resolve(c0, macro.COUNTRIES, COUNTRY_SYNONYMS, "country")
        except ValueError as exc:
            errors[str(c0)] = str(exc)[:300]
            continue
        try:
            ms = macro.country_indicator(indicator, c, "World Bank")
            s = ms.series.dropna()
            if s.empty:
                errors[c] = "no data for this indicator"
                continue
            rows[c] = {"latest": _r(s.iloc[-1], 2), "year": int(s.index[-1].year),
                       "5y_average": _r(s.tail(5).mean(), 2), "previous": _r(s.iloc[-2], 2) if len(s) > 1 else None}
        except (DataSourceError, KeyError) as exc:
            errors[c] = str(exc)[:100]
    out = {"indicator": indicator, "units": macro.INDICATORS[indicator][2], "countries": rows, "source": "World Bank", "as_of": _now()}
    if errors:
        out["errors"] = errors
    return out


def get_shipping_traffic(location: str) -> dict:
    """Ship traffic through a chokepoint (e.g. 'Strait of Hormuz', 'Suez Canal') or a port (e.g. 'Durban'): IMF PortWatch."""
    from ..data import portwatch as pw

    loc = location.strip().lower()
    cp = pw.chokepoints()
    hit = cp[cp["portname"].str.lower().str.contains(loc, regex=False)]
    if not hit.empty:
        d = pw.chokepoint_daily([hit.iloc[0]["portid"]], 400)
        kind, val = "chokepoint", "n_total"
    else:
        pr = pw.ports()
        hit = pr[pr["portname"].str.lower() == loc]
        if hit.empty:
            hit = pr[pr["portname"].str.lower().str.contains(loc, regex=False)]
        if hit.empty:
            return {"error": f"No chokepoint or port matching '{location}'. Chokepoints: {', '.join(cp['portname'])}."}
        d = pw.port_daily([hit.iloc[0]["portid"]], 400)
        kind, val = "port", "portcalls"
    if d.empty:
        return {"error": f"No recent daily data for {hit.iloc[0]['portname']}."}
    s = pw.summarise(d, "portname", val).iloc[0]
    out = {"location": s["portname"], "type": kind, "measure": "ships per day" if kind == "chokepoint" else "port calls per day",
           "data_to": str(s["latest date"]), "last_7d_avg": _r(s["last 7d avg"], 2), "prior_1y_avg": _r(s["1y avg"], 2),
           "change_vs_1y_avg": _r(s["vs 1y avg"]), "change_vs_same_week_last_year": _r(s["vs same week last year"]),
           "status": pw.flag(s["vs 1y avg"]), "source": "IMF PortWatch (AIS-based estimates)", "as_of": _now()}
    if kind == "chokepoint":
        tank = pw.summarise(d, "portname", "n_tanker").iloc[0]
        out["tankers_last_7d_avg"], out["tankers_change_vs_1y_avg"] = _r(tank["last 7d avg"], 2), _r(tank["vs 1y avg"])
    return out


def get_sarb_rates() -> dict:
    """South African Reserve Bank's current headline rates (repo, prime, CPI, bond yields, ZARONIA…)."""
    df, url = macro.sarb_rates()
    return {"rates": [{"indicator": r.Indicator, "value": _r(r.Value, 4), "date": f"{r.Date:%Y-%m-%d}" if r.Date == r.Date else None}
                      for r in df.itertuples()], "source": "South African Reserve Bank", "url": url, "as_of": _now()}


def get_policy_rate(bank: str) -> dict:
    bank = resolve_bank(bank)
    ms = macro.policy_rate(bank)
    d, v = ms.last
    return {"rate": bank, "level_pct": _r(v, 3), "date": f"{d:%Y-%m-%d}", "source": ms.source, "as_of": _now()}


def search_news(query: str, max_items: int = 8) -> dict:
    df = news.to_frame(news.google_news(query))
    items = [{"title": r.title, "publisher": r.publisher, "published": f"{r.published:%Y-%m-%d}" if r.published == r.published else None,
              "url": r.url} for r in df.head(max_items).itertuples()]
    return {"query": query, "articles": items, "source": "Google News", "as_of": _now()}


def get_custom_series(name: str, last: int = 24) -> dict:
    """One of your own data sources (Data & Export page), latest values."""
    from .. import custom_data

    try:
        df = custom_data.load(name)
    except custom_data.CustomDataError as exc:
        return {"error": str(exc)}
    tail = df.tail(last)
    src = custom_data.get_source(name)
    return {"name": name, "columns": list(df.columns), "values": {f"{d:%Y-%m-%d}": {c: _r(v) for c, v in row.items()} for d, row in tail.iterrows()},
            "rows_total": len(df), "source": f"custom source '{name}' ({src.kind}: {src.location})", "as_of": src.last_refreshed or _now()}


def get_country_snapshot(country: str) -> dict:
    """Emerging-market snapshot: stock index 1y return in local currency and USD, currency vs USD, 10y yield, CRP, IMF growth/inflation."""
    from ..analysis import emerging

    country = resolve(country, emerging.MARKETS, COUNTRY_SYNONYMS, "country")
    r = emerging.add_rates(pd.DataFrame([emerging.market_row(country)])).iloc[0].to_dict()
    return {"country": country, "index": r["Index"], "index_date": str(r.get("Index date", "")),
            "index_return_1y_local": _r(r.get("Index 1y (local)")), "index_return_1y_usd": _r(r.get("Index 1y (USD)")),
            "currency": r["Currency"], "currency_vs_usd_1y": _r(r.get("Currency vs USD 1y")),
            "govt_10y_yield": _r(r.get("10y yield")), "govt_10y_source": r.get("10y source"),
            "country_risk_premium": r["CRP"], "crp_source": ctry.CRP_SOURCE,
            "policy_rate": _r(r.get("Policy rate")), "inflation_latest_yoy": _r(r.get("Inflation (latest)")),
            "rates_month": str(r.get("Policy rate date", ""))[:10], "real_policy_rate": _r(r.get("Real policy rate")),
            "gdp_growth_this_year_imf": _r(r.get("GDP growth (IMF est.)")), "inflation_this_year_imf": _r(r.get("Inflation (IMF est.)")),
            "gaps": r["notes"] or None, "source": "Yahoo (index, FX), SARB/ECB/FRED (yields), BIS (policy rate, inflation), IMF WEO (growth)", "as_of": _now()}


def screen_stocks(market: str = "South Africa", sector: str | None = None, sort_by: str = "P/E", top: int = 10,
                  base_currency: str = "USD") -> dict:
    """Screen JSE ('South Africa') or emerging-market ('Emerging') large caps by a multiple or return."""
    from ..analysis import emerging

    df = emerging.screen(market, base_currency, [sector] if sector else None)
    if df.empty:
        return {"error": f"No stocks in the {market} universe for sector {sector!r}."}
    ret_col = f"1y ({base_currency})"
    col = {"return": ret_col, "market_cap": "Mkt cap (base, bn)"}.get(sort_by, sort_by)
    if col not in df:
        return {"error": f"Can't sort by {sort_by}; use P/E, EV/EBITDA, P/B, EV/Sales, return or market_cap."}
    asc = col in ("P/E", "EV/EBITDA", "P/B", "EV/Sales")  # cheapest first for multiples, biggest first otherwise
    df = df.dropna(subset=[col]).sort_values(col, ascending=asc).head(int(top))
    keep = [c for c in ["Symbol", "Name", "Sector", "Country", "P/E", "EV/EBITDA", "P/B", "Mkt cap (base, bn)", "1y (local)", ret_col] if c in df]
    rows = [{k: (_r(v) if isinstance(v, float) else v) for k, v in rec.items()} for rec in df[keep].to_dict("records")]
    return {"market": market, "sector": sector, "sorted_by": col, "base_currency": base_currency, "stocks": rows,
            "note": "EV/EBITDA is not meaningful for banks and insurers. Universe = the terminal's default JSE/EM peer lists.",
            "source": "Yahoo (yfinance) key stats and prices", "as_of": _now()}


def screen_us_stocks(min_revenue_m: float = 50, max_revenue_m: float | None = 2500, min_growth: float | None = None,
                     min_operating_margin: float | None = None, positive_fcf: bool = True, sort_by: str = "revenue_growth",
                     top: int = 15, with_prices: bool = True) -> dict:
    """Screen all US-listed companies (Nasdaq/NYSE) on SEC-filed fundamentals; optionally add Yahoo prices and ratios."""
    from ..core import config
    from ..data import edgar_frames as ef

    ua = config.load_settings().get("sec_user_agent", "")
    if "@" not in ua:
        return {"error": "The SEC contact (User-Agent) isn't set. Ask the user to add their name and email in Settings."}
    u = ef.universe(ua)
    v = u[u["exchange"].isin(["Nasdaq", "NYSE"]) & (u["revenue"] >= min_revenue_m * 1e6)]
    if max_revenue_m:
        v = v[v["revenue"] <= max_revenue_m * 1e6]
    if min_growth is not None:
        v = v[v["revenue_growth"] >= min_growth]
    if min_operating_margin is not None:
        v = v[v["operating_margin"] >= min_operating_margin]
    if positive_fcf:
        v = v[v["fcf"] > 0]
    if sort_by not in ("revenue_growth", "operating_margin", "fcf_margin", "roe", "revenue"):
        return {"error": "sort_by must be revenue_growth, operating_margin, fcf_margin, roe or revenue."}
    total = len(v)
    v = v.sort_values(sort_by, ascending=False).head(int(top))
    if with_prices and len(v):
        v = ef.add_market_data(v, registry.last_prices(list(v["ticker"])))
    keep = [c for c in ["ticker", "name", "exchange", "revenue", "revenue_growth", "operating_margin", "net_margin", "fcf", "roe",
                        "market_cap", "pe", "ps", "fcf_yield", "ev_ebit"] if c in v]
    rows = [{k: (_r(val) if isinstance(val, float) else val) for k, val in r.items()} for r in v[keep].to_dict("records")]
    return {"fiscal_year": int(u["year"].iloc[0]), "companies_passing": total, "shown": len(rows), "sorted_by": sort_by,
            "stocks": rows, "units": "revenue, fcf, market_cap in USD; growth/margins as fractions",
            "source": "SEC EDGAR XBRL frames (fundamentals); Yahoo (prices)", "as_of": _now()}


def screen_eu_stocks(countries: list | None = None, sector: str | None = None, size: str | None = None, max_pe: float | None = None,
                     max_ev_ebitda: float | None = None, min_dividend_yield: float | None = None, min_roe: float | None = None,
                     min_revenue_growth: float | None = None, sort_by: str = "market_cap", top: int = 15) -> dict:
    """Screen ~950 European index members (UK, DE, FR, IT, NL, CH, ES, Nordics, Benelux, AT, PT, IE) from the saved snapshot."""
    from ..data import eu_screener as eu

    df = eu.load()
    if df is None or df.empty:
        return {"error": "The European screener snapshot hasn't been built yet: open the European Screener page and press "
                         "'Build / refresh snapshot' (or run: python -m gterm.data.eu_screener --build)."}
    cs = [resolve(c, sorted(df["country"].dropna().unique()), COUNTRY_SYNONYMS, "country") for c in (countries or [])]
    sec = [resolve(sector, sorted(df["sector"].dropna().unique()), {}, "sector")] if sector else None
    band = None
    if size:
        band = [resolve(size, list(eu.SIZE_BANDS), {"small": "Small (€300m–2bn)", "mid": "Mid (€2–10bn)", "large": "Large (€10–100bn)",
                                                    "mega": "Mega (> €100bn)", "micro": "Micro (< €300m)",
                                                    "small cap": "Small (€300m–2bn)", "mid cap": "Mid (€2–10bn)",
                                                    "large cap": "Large (€10–100bn)"}, "size band")]
    v = eu.screen(df, cs or None, sec, band, max_pe, max_ev_ebitda, min_dividend_yield, min_roe, min_revenue_growth)
    keys = {"market_cap": ("mcap_eur", False), "pe": ("pe", True), "ev_ebitda": ("ev_ebitda", True), "dividend_yield": ("div_yield", False),
            "roe": ("roe", False), "revenue_growth": ("revenue_growth", False), "return_1y": ("return_1y", False)}
    col, asc = keys.get(sort_by, keys["market_cap"])
    total = len(v)
    v = v.sort_values(col, ascending=asc, na_position="last").head(int(top))
    keep = ["symbol", "company", "country", "sector", "mcap_eur", "pe", "ev_ebitda", "pb", "div_yield", "revenue_growth", "operating_margin",
            "roe", "return_1y"]
    rows = [{k: (_r(val) if isinstance(val, float) else val) for k, val in r.items()} for r in v[keep].to_dict("records")]
    return {"companies_passing": total, "shown": len(rows), "sorted_by": sort_by, "stocks": rows,
            "units": "mcap_eur in euros; yields, growth, margins, ROE and returns as fractions",
            "source": "Yahoo (yfinance) key statistics, EV multiples currency-corrected"
                      + (" (starting snapshot shipped with the app: say how old it is)" if eu.source_of_snapshot() == "shipped" else ""),
            "as_of": str(df["as_of"].max())}


def investor_lens(symbol: str) -> dict:
    """Lynch and Buffett tests for one company: Lynch category, PEG, dividend-adjusted PEG, debt, ROE consistency, margins,
    owner earnings, debt repayment, interest cover, $1 test, owner-earnings yield vs bond yield, owner-earnings value."""
    from ..analysis import lenses, sanity

    res, f, ctx = lenses.for_symbol(symbol)
    pack = lambda cs: [{"test": c.name, "value": c.value, "threshold": c.threshold,  # noqa: E731
                        "passed": c.passed} for c in cs]
    iv = res.intrinsic
    return {"symbol": symbol, "name": f.name, "currency": ctx["currency"],
            "lynch_category": res.lynch_category, "lynch_category_reason": res.lynch_category_reason,
            "lynch_score": "{}/{}".format(*res.score("lynch")), "lynch_tests": pack(res.lynch),
            "buffett_score": "{}/{}".format(*res.score("buffett")), "buffett_tests": pack(res.buffett),
            "owner_earnings_value_per_share": _r(iv["value_per_share"], 2), "buy_below_with_margin_of_safety": _r(iv["buy_below"], 2),
            "price_in_statement_currency": _r(iv["price"], 2), "assumptions": {"growth_used": _r(iv["growth_used"]),
                                                                               "discount_rate": _r(iv["discount_rate"]),
                                                                               "margin_of_safety": iv["margin_of_safety"]},
            "market_cap_all_share_classes": _r(res.metrics["market_cap"], 0), "pe": _r(res.metrics["pe"], 2),
            "dividend_yield": _r(res.metrics["div_yield"]), "price_to_book": _r(res.metrics["pb"], 3),
            "data_checks": ([sanity.outlier_message(res.data_flags)] if res.data_flags else []),
            "notes": res.notes, "source": f"{ctx['statements_source']}; bond yield: {ctx['bond_source']}", "as_of": _now()}


def find_ticker(name: str) -> dict:
    """Company name -> matching tickers, main listing first (use before other tools when only a name is known)."""
    from .. import symbols

    matches = symbols.search(name)
    if not matches:
        return {"error": f"No listed company found for '{name}'. Try another spelling."}
    return {"query": name, "matches": [{"symbol": m["symbol"], "name": m.get("name", ""), "exchange": m.get("exchange", "")} for m in matches],
            "note": "First match is usually the main (home-market) listing; US OTC and Frankfurt copies come last.",
            "source": "terminal's European list + Yahoo search", "as_of": _now()}


def _schema(props: dict, required: list) -> dict:
    return {"type": "object", "properties": props, "required": required}


SYM = {"type": "string", "description": "Yahoo-style ticker, e.g. AAPL, SAP.DE, SHEL.L, ^GSPC, EURUSD=X"}
TOOLS = {
    "find_ticker": (find_ticker, "Find a company's ticker from its name (e.g. 'shoprite' -> SHP.JO, 'novo nordisk' -> NOVO-B.CO). Use it whenever you only know the company name.",
                    _schema({"name": {"type": "string"}}, ["name"])),
    "get_quote": (get_quote, "Latest price and daily change for a ticker.", _schema({"symbol": SYM}, ["symbol"])),
    "get_price_performance": (get_price_performance, "Total return, volatility and max drawdown over a period.",
                              _schema({"symbol": SYM, "period": {"type": "string", "enum": ["1mo", "3mo", "6mo", "1y", "2y", "5y"]}}, ["symbol"])),
    "get_fundamentals": (get_fundamentals, "Normalised annual (US: SEC 10-K filings, up to ~15 years; others: Yahoo, ~4 years) revenue, operating income, net income, margin, free cash flow, net debt, equity (millions).",
                         _schema({"symbol": SYM}, ["symbol"])),
    "run_dcf": (run_dcf, "Discounted cash flow valuation with the terminal's default assumptions (local-currency risk-free rate net of default spread; terminal growth = 0.5% + the currency's long-run inflation, capped at risk-free); optionally override growth/terminal growth/ERP (fractions, e.g. 0.06).",
                _schema({"symbol": SYM, "growth_years_1_5": {"type": "number"}, "terminal_growth": {"type": "number"},
                         "equity_risk_premium": {"type": "number"}}, ["symbol"])),
    "get_peer_multiples": (get_peer_multiples, "P/E, EV/EBITDA, P/B, EV/Sales vs regional sector peers (US, Europe, JSE or emerging markets), with implied prices.",
                           _schema({"symbol": SYM}, ["symbol"])),
    "get_quality_score": (get_quality_score, "Quality score 0-100 from ROIC, margin stability, leverage, cash conversion.",
                          _schema({"symbol": SYM}, ["symbol"])),
    "get_macro_indicator": (get_macro_indicator, "Annual macro data for a country (World Bank actuals or IMF incl. forecasts).",
                            _schema({"indicator": {"type": "string", "enum": list(macro.INDICATORS)},
                                     "country": {"type": "string", "enum": list(macro.COUNTRIES)},
                                     "source": {"type": "string", "enum": ["World Bank", "IMF"]}}, ["indicator", "country"])),
    "compare_countries": (compare_countries, "Compare one macro indicator across countries (latest, previous, 5-year average). Defaults to South Africa vs Brazil, India, China.",
                          _schema({"indicator": {"type": "string", "enum": list(macro.INDICATORS)},
                                   "countries": {"type": "array", "items": {"type": "string", "enum": list(macro.COUNTRIES)}}}, ["indicator"])),
    "get_shipping_traffic": (get_shipping_traffic, "Daily ship traffic through a chokepoint (Strait of Hormuz, Suez Canal, Bab el-Mandeb, Panama Canal, Cape of Good Hope, Malacca…) or at a port (Durban, Rotterdam…), last 7 days vs the past year.",
                             _schema({"location": {"type": "string"}}, ["location"])),
    "get_sarb_rates": (get_sarb_rates, "South African Reserve Bank current rates: repo (policy) rate, prime, CPI, government bond yields, ZARONIA.",
                       _schema({}, [])),
    "get_policy_rate": (get_policy_rate, "Latest central bank policy rate.",
                        _schema({"bank": {"type": "string", "enum": list(macro.POLICY_RATES)}}, ["bank"])),
    "get_country_snapshot": (get_country_snapshot, "Country snapshot (emerging and developed markets): stock index 1y return in local currency and USD, currency vs USD, 10y government yield, country risk premium, IMF growth and inflation for this year.",
                             _schema({"country": {"type": "string", "enum": list(emerging_markets.MARKETS)}}, ["country"])),
    "screen_stocks": (screen_stocks, "Screen JSE ('South Africa') or emerging-market ('Emerging') large caps: cheapest by a multiple or best/biggest by return or market cap, optionally within one sector.",
                      _schema({"market": {"type": "string", "enum": ["South Africa", "Emerging"]},
                               "sector": {"type": "string", "enum": ["Technology", "Communication Services", "Consumer Cyclical", "Consumer Defensive", "Healthcare", "Financial Services", "Industrials", "Energy", "Basic Materials", "Utilities", "Real Estate"]},
                               "sort_by": {"type": "string", "enum": ["P/E", "EV/EBITDA", "P/B", "EV/Sales", "return", "market_cap"]},
                               "top": {"type": "integer"}, "base_currency": {"type": "string", "enum": ["USD", "ZAR", "EUR"]}}, [])),
    "screen_us_stocks": (screen_us_stocks, "Screen ALL US-listed companies (incl. small caps) on SEC-filed fundamentals: revenue range ($m), growth, operating margin, positive free cash flow; adds price, market cap, P/E, FCF yield, EV/EBIT for the top results.",
                         _schema({"min_revenue_m": {"type": "number"}, "max_revenue_m": {"type": "number"},
                                  "min_growth": {"type": "number", "description": "fraction, e.g. 0.15"},
                                  "min_operating_margin": {"type": "number", "description": "fraction"},
                                  "positive_fcf": {"type": "boolean"},
                                  "sort_by": {"type": "string", "enum": ["revenue_growth", "operating_margin", "fcf_margin", "roe", "revenue"]},
                                  "top": {"type": "integer"}, "with_prices": {"type": "boolean"}}, [])),
    "screen_eu_stocks": (screen_eu_stocks, "Screen ~950 European listed companies (UK, Germany, France, Italy, Netherlands, Switzerland, Spain, Nordics, Benelux, Austria, Portugal, Ireland) by country, sector, size band, max P/E, max EV/EBITDA, min dividend yield / ROE / revenue growth (fractions, e.g. 0.03); sorted by market cap, P/E, EV/EBITDA, dividend yield, ROE, growth or 1y return.",
                         _schema({"countries": {"type": "array", "items": {"type": "string"}},
                                  "sector": {"type": "string", "enum": ["Technology", "Communication Services", "Consumer Cyclical", "Consumer Defensive", "Healthcare", "Financial Services", "Industrials", "Energy", "Basic Materials", "Utilities", "Real Estate"]},
                                  "size": {"type": "string", "enum": ["Micro (< €300m)", "Small (€300m–2bn)", "Mid (€2–10bn)", "Large (€10–100bn)", "Mega (> €100bn)"]},
                                  "max_pe": {"type": "number"}, "max_ev_ebitda": {"type": "number"},
                                  "min_dividend_yield": {"type": "number"}, "min_roe": {"type": "number"}, "min_revenue_growth": {"type": "number"},
                                  "sort_by": {"type": "string", "enum": ["market_cap", "pe", "ev_ebitda", "dividend_yield", "roe", "revenue_growth", "return_1y"]},
                                  "top": {"type": "integer"}}, [])),
    "investor_lens": (investor_lens, "Evaluate a company through Peter Lynch's and Warren Buffett's published tests: Lynch category (slow grower, stalwart, fast grower, cyclical, turnaround, asset play), PEG and dividend-adjusted PEG, debt, ROE consistency, margins, owner earnings, $1 retained-earnings test, owner-earnings yield vs bond yield, and an owner-earnings intrinsic value with margin of safety.",
                      _schema({"symbol": SYM}, ["symbol"])),
    "get_custom_series": (get_custom_series, "Latest values of one of the user's own data sources (named on the Data & Export page).",
                          _schema({"name": {"type": "string"}, "last": {"type": "integer"}}, ["name"])),
    "search_news": (search_news, "Recent news headlines for a company, country or topic.",
                    _schema({"query": {"type": "string"}}, ["query"])),
}


def definitions(include_mcp: bool = False) -> list[dict]:
    """The terminal's own tools, plus (optionally) tools from enabled MCP servers."""
    defs = [{"name": n, "description": d, "parameters": p} for n, (_, d, p) in TOOLS.items()]
    if include_mcp:
        from . import mcp_client

        defs += mcp_client.definitions()[0]
    return defs


def execute(name: str, args: dict) -> dict:
    if name.startswith("mcp__"):
        from . import mcp_client

        return mcp_client.call(name, args)
    if name not in TOOLS:
        return {"error": f"Unknown tool {name}"}
    fn = TOOLS[name][0]
    try:
        return fn(**args)
    except TypeError as exc:
        return {"error": f"Bad arguments for {name}: {exc}"}
    except (DataSourceError, ValueError) as exc:
        return {"error": str(exc)}
    except Exception as exc:  # never let one tool crash the whole answer: report it to the model instead
        return {"error": f"{name} failed unexpectedly: {type(exc).__name__}: {str(exc)[:150]}"}
