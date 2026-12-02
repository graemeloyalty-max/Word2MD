"""The terminal's own functions, exposed as tools the AI can call.

Every result includes `source` and `as_of`, so answers can cite where each number came
from (ground rule 2). Results are kept compact: tokens cost quota on free tiers.
"""
from __future__ import annotations

from datetime import datetime, timezone

import numpy as np

from ..analysis import country as ctry
from ..analysis import dcf, multiples, quality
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
    live = registry.risk_free_usd() if fin == "USD" else None
    rf, rf_src = live if live else (ctry.risk_free_default(fin), ctry.RF_SOURCE)
    if terminal_growth is None:
        terminal_growth = dcf.default_terminal_growth(rf)  # capped at the risk-free rate
    tax = latest(inc, "tax_rate")
    tax = 0.21 if np.isnan(tax) else tax
    beta = f.beta if f.beta is not None and f.beta >= 0.3 else 1.0
    p2f = fx.latest_rate(f.price_currency, fin)[0]
    f2p = fx.latest_rate(fin, f.price_currency)[0]
    debt = latest(bal, "total_debt", 0.0)
    minority = latest(bal, "minority_interest", 0.0)
    i = dcf.DCFInputs(base_fcf=float(fcf.iloc[-1]), growth_high=g, terminal_growth=terminal_growth, risk_free=rf, beta=beta,
                      equity_risk_premium=equity_risk_premium, country_risk_premium=ctry.crp_for(f.country),
                      pre_tax_cost_of_debt=rf + 0.015, tax_rate=tax, equity_value_market=f.price * p2f * f.shares,
                      debt=debt, cash=latest(bal, "cash", 0.0), minority_interest=0.0 if np.isnan(minority) else minority,
                      shares=f.shares)
    r = dcf.run(i)
    vps = r.value_per_share * f2p
    return {"symbol": symbol, "price": _r(f.price), "price_currency": f.price_currency, "value_per_share": _r(vps, 2),
            "upside": _r(vps / f.price - 1), "wacc": _r(r.wacc), "cost_of_equity": _r(r.cost_of_equity),
            "assumptions": {"growth_years_1_5": _r(g), "terminal_growth": terminal_growth, "risk_free": _r(rf),
                            "risk_free_source": rf_src, "beta": _r(beta), "equity_risk_premium": equity_risk_premium,
                            "country_risk_premium": ctry.crp_for(f.country), "tax_rate": _r(tax)},
            "terminal_value_share": _r(r.terminal_share), "warnings": r.warnings,
            "implied_growth_at_market_price": _r(dcf.implied_growth(i, f.price * p2f)),
            "source": f"{f.source} statements; model gterm.analysis.dcf", "as_of": _now()}


def get_peer_multiples(symbol: str) -> dict:
    f = registry.fundamentals(symbol)
    target = registry.key_stats(symbol)
    peers = []
    for p in multiples.default_peers(symbol, f.sector, f.country):
        try:
            peers.append(registry.key_stats(p))
        except DataSourceError:
            pass
    imp = multiples.implied_prices(target, peers, f.price)
    return {"symbol": symbol, "price": _r(f.price), "currency": f.price_currency, "peers": [p.symbol for p in peers],
            "multiples": [{k: (_r(v) if not isinstance(v, str) else v) for k, v in row.items()} for row in imp.to_dict("records")],
            "source": target.source, "as_of": _now()}


def get_quality_score(symbol: str) -> dict:
    f = registry.fundamentals(symbol)
    q = quality.compute(f.statements, f.sector)
    return {"symbol": symbol, "overall_0_100": _r(q.overall, 1), "values": {k: _r(v) for k, v in q.values.items()},
            "scores": {k: _r(v, 1) for k, v in q.scores.items()}, "notes": q.notes, "source": f.source, "as_of": _now()}


def get_macro_indicator(indicator: str, country: str, source: str = "World Bank") -> dict:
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
    rows, errors = {}, {}
    for c in countries or EM_PEERS:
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


def _schema(props: dict, required: list) -> dict:
    return {"type": "object", "properties": props, "required": required}


SYM = {"type": "string", "description": "Yahoo-style ticker, e.g. AAPL, SAP.DE, SHEL.L, ^GSPC, EURUSD=X"}
TOOLS = {
    "get_quote": (get_quote, "Latest price and daily change for a ticker.", _schema({"symbol": SYM}, ["symbol"])),
    "get_price_performance": (get_price_performance, "Total return, volatility and max drawdown over a period.",
                              _schema({"symbol": SYM, "period": {"type": "string", "enum": ["1mo", "3mo", "6mo", "1y", "2y", "5y"]}}, ["symbol"])),
    "get_fundamentals": (get_fundamentals, "Normalised annual revenue, operating income, net income, margin, free cash flow, net debt, equity (millions).",
                         _schema({"symbol": SYM}, ["symbol"])),
    "run_dcf": (run_dcf, "Discounted cash flow valuation with the terminal's default assumptions (terminal growth defaults to min(2.5%, risk-free)); optionally override growth/terminal growth/ERP (fractions, e.g. 0.06).",
                _schema({"symbol": SYM, "growth_years_1_5": {"type": "number"}, "terminal_growth": {"type": "number"},
                         "equity_risk_premium": {"type": "number"}}, ["symbol"])),
    "get_peer_multiples": (get_peer_multiples, "P/E, EV/EBITDA, P/B, EV/Sales vs regional sector peers, with implied prices.",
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
