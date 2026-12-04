"""Emerging markets: country snapshot and stock screener.

Plain English:
- **Country snapshot**: for each market, the stock index's return over a year in local currency AND in US dollars (the
  difference is the currency move), the currency's change against the dollar, the 10-year government bond yield where a
  free live source exists, the country risk premium used in valuations, and the IMF's estimates of this year's growth
  and inflation. A high local return can vanish in dollars when the currency falls; that is the point of showing both.
- **Screener**: valuation multiples, size and one-year return for a list of JSE or emerging-market large caps, so you can
  sort and filter. Returns are shown in local currency and in your base currency.

Data: index and share prices, FX and multiples from Yahoo (yfinance); yields from SARB, ECB and FRED (see
analysis/country.py); policy rates and monthly inflation from the BIS; growth and annual inflation estimates from the
IMF World Economic Outlook. The real policy rate (policy rate minus latest inflation) shows how tight monetary policy is.
"""
from __future__ import annotations

import concurrent.futures as cf
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

from ..core import fx
from ..data import macro, registry
from ..data.base import DataSourceError
from . import country as ctry
from . import multiples

# country -> (benchmark index on Yahoo, index name)
MARKETS = {
    "South Africa": ("^J203.JO", "JSE All Share"), "Brazil": ("^BVSP", "Ibovespa"), "India": ("^NSEI", "Nifty 50"),
    "China": ("000001.SS", "SSE Composite"), "Taiwan": ("^TWII", "TAIEX"), "South Korea": ("^KS11", "KOSPI"),
    "Mexico": ("^MXX", "S&P/BMV IPC"), "Indonesia": ("^JKSE", "Jakarta Composite"), "Malaysia": ("^KLSE", "FTSE Bursa KLCI"),
    "Thailand": ("^SET.BK", "SET"), "Turkey": ("XU100.IS", "BIST 100"),
    # Yahoo serves only today's value for Tadawul and WIG20, so these use the iShares country ETFs (priced in USD)
    "Saudi Arabia": ("KSA", "iShares MSCI Saudi Arabia ETF"), "Poland": ("EPOL", "iShares MSCI Poland ETF"), "Egypt": ("^CASE30", "EGX 30"), "Colombia": ("^SPCOSLCP", "MSCI COLCAP"),
}
# developed markets, so country questions about Europe, the US or Japan work too
DEVELOPED = {
    "United States": ("^GSPC", "S&P 500"), "Germany": ("^GDAXI", "DAX"), "France": ("^FCHI", "CAC 40"),
    "United Kingdom": ("^FTSE", "FTSE 100"), "Japan": ("^N225", "Nikkei 225"), "Italy": ("FTSEMIB.MI", "FTSE MIB"),
    "Spain": ("^IBEX", "IBEX 35"), "Netherlands": ("^AEX", "AEX"), "Switzerland": ("^SSMI", "SMI"), "Sweden": ("^OMX", "OMX Stockholm 30"),
}
MARKETS.update(DEVELOPED)
BENCHMARK = ("EEM", "iShares MSCI Emerging Markets ETF (USD)")
DEFAULT_COUNTRIES = ["South Africa", "Brazil", "India", "China", "Mexico", "Indonesia", "Turkey", "Saudi Arabia", "Poland"]


def _ret(s: pd.Series, days: int = 365) -> float:
    s = s.dropna()
    if s.empty:
        return float("nan")
    past = s[s.index <= s.index[-1] - pd.Timedelta(days=days)]
    return float(s.iloc[-1] / past.iloc[-1] - 1) if len(past) else float("nan")


def usd_series(close: pd.Series, ccy: str) -> pd.Series:
    """Local-currency prices converted to USD at each day's FX rate."""
    if fx.normalise_currency(ccy)[0] == "USD":
        return close / fx.normalise_currency(ccy)[1]
    return fx.convert_series(close, ccy, "USD", period="2y")[0]


def market_row(country: str) -> dict:
    """One row of the country dashboard. Missing pieces become NaN with a note, never an exception."""
    sym, name = MARKETS[country]
    ccy = ctry.COUNTRIES.get(country, (0, ""))[1]
    row = {"Country": country, "Index": name, "Currency": ccy, "CRP": ctry.crp_for(country), "notes": []}
    try:
        h = registry.prices(sym, "2y")
        close = h.frame["Close"]
        local = close if fx.normalise_currency(h.currency)[0] == ccy else fx.convert_series(close, h.currency, ccy, period="2y")[0]
        row["Index 1y (local)"] = _ret(local)
        row["Index 1y (USD)"] = _ret(usd_series(close, h.currency))
        row["Index date"] = h.last_date.date()
    except DataSourceError as exc:
        row["notes"].append(f"index: {exc}")
    try:
        if ccy and ccy != "USD":
            fxs = registry.prices(fx.pair_symbol("USD", ccy), "2y").frame["Close"]
            row["Currency vs USD 1y"] = -_ret(fxs) / (1 + _ret(fxs)) if _ret(fxs) == _ret(fxs) else float("nan")  # + = stronger
    except DataSourceError as exc:
        row["notes"].append(f"FX: {exc}")
    got = ctry.live_govt_yield(ccy)
    row["10y yield"] = got[0] if got else float("nan")
    row["10y source"] = got[1] if got else "no free live source"
    iso = macro.COUNTRIES.get(country) or macro.IMF_ONLY.get(country)
    for label, col in (("Real GDP growth", "GDP growth (IMF est.)"), ("Inflation (CPI)", "Inflation (IMF est.)")):
        try:
            code = macro.INDICATORS[label][1]
            s = macro.imf(code, iso).series
            this = s[s.index.year == date.today().year]
            row[col] = float(this.iloc[0]) / 100 if len(this) else float("nan")
        except (DataSourceError, KeyError, TypeError) as exc:
            row["notes"].append(f"{label}: {exc}")
    return row


def add_rates(df: pd.DataFrame) -> pd.DataFrame:
    """Policy rate and latest monthly inflation from the BIS (one request each for all countries), and the real policy rate."""
    countries = list(df["Country"])
    euro = {"Germany", "France", "Italy", "Spain", "Netherlands", "Belgium", "Austria", "Finland", "Ireland", "Portugal", "Greece"}
    try:
        pol = macro.bis("WS_CBPOL", sorted({("Euro area" if c in euro else c) for c in countries}))
        if "Euro area" in pol:  # euro members share the ECB's rate
            pol.update({c: pol["Euro area"] for c in countries if c in euro})
        cpi = macro.bis("WS_LONG_CPI", countries, ".771")
    except DataSourceError as exc:
        df["notes"] = df["notes"].map(lambda n: n + [f"BIS rates: {exc}"])
        return df
    def last(d, c):
        return d[c].last if c in d else (None, float("nan"))
    df["Policy rate"] = [last(pol, c)[1] / 100 for c in countries]
    df["Policy rate date"] = [last(pol, c)[0] for c in countries]
    df["Inflation (latest)"] = [last(cpi, c)[1] / 100 for c in countries]
    df["Inflation date"] = [last(cpi, c)[0] for c in countries]
    df["Real policy rate"] = df["Policy rate"] - df["Inflation (latest)"]
    return df


def country_dashboard(countries: list[str] | None = None, workers: int = 6) -> pd.DataFrame:
    countries = [c for c in (countries or DEFAULT_COUNTRIES) if c in MARKETS]
    with cf.ThreadPoolExecutor(workers) as ex:
        rows = list(ex.map(market_row, countries))
    df = pd.DataFrame(rows)
    df = add_rates(df)
    df["notes"] = df["notes"].map(lambda n: "; ".join(n))
    for c in df.columns:
        if c not in ("Country", "Index", "Currency", "notes", "10y source", "Index date", "Policy rate date", "Inflation date"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


# ---------------------------------------------------------------- screener

def universe(market: str) -> dict[str, str]:
    """symbol -> sector for 'South Africa' (JSE large caps) or 'Emerging' (EM large caps), from the default peer lists."""
    out = {}
    for sector, regions in multiples.EM_PEERS.items():
        for s in regions.get(market, []):
            out.setdefault(s, sector)
    return out


def _screen_one(sym: str, sector: str, base: str) -> dict:
    row = {"Symbol": sym, "Sector": sector}
    try:
        k = registry.key_stats(sym)
        row.update({"Name": k.name, "Country": k.country, "P/E": k.pe, "EV/EBITDA": k.ev_ebitda, "P/B": k.pb,
                    "EV/Sales": k.ev_sales})
        if k.market_cap:
            mcap_ccy = fx.normalise_currency(k.currency)[0]  # Yahoo gives market cap in the major unit (rand, not cents)
            row["Mkt cap (base, bn)"] = k.market_cap * fx.latest_rate(mcap_ccy, base)[0] / 1e9
    except DataSourceError as exc:
        row["error"] = str(exc)
    try:
        h = registry.prices(sym, "2y")
        row["1y (local)"] = _ret(h.frame["Close"])
        if fx.normalise_currency(h.currency)[0] != base:
            conv = fx.convert_series(h.frame["Close"], h.currency, base, period="2y")[0]
            row[f"1y ({base})"] = _ret(conv)
        else:
            row[f"1y ({base})"] = row["1y (local)"]
    except DataSourceError as exc:
        row.setdefault("error", str(exc))
    return row


def screen(market: str = "South Africa", base: str = "ZAR", sectors: list[str] | None = None, workers: int = 8) -> pd.DataFrame:
    uni = {s: sec for s, sec in universe(market).items() if not sectors or sec in sectors}
    with cf.ThreadPoolExecutor(workers) as ex:
        rows = list(ex.map(lambda kv: _screen_one(kv[0], kv[1], base), uni.items()))
    df = pd.DataFrame(rows)
    for c in ("P/E", "EV/EBITDA", "P/B", "EV/Sales", "Mkt cap (base, bn)", "1y (local)", f"1y ({base})"):
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    fin = df["Sector"] == "Financial Services"
    for c in ("EV/EBITDA", "EV/Sales"):  # enterprise value is meaningless for banks and insurers (deposits aren't debt)
        if c in df:
            df.loc[fin, c] = np.nan
    if "Mkt cap (base, bn)" in df:
        df = df.sort_values("Mkt cap (base, bn)", ascending=False, na_position="last")
    return df.reset_index(drop=True)


def sector_medians(df: pd.DataFrame) -> pd.DataFrame:
    cols = [c for c in ("P/E", "EV/EBITDA", "P/B", "EV/Sales") if c in df]
    return df.groupby("Sector")[cols].median().round(2)


def as_of() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


__all__ = ["MARKETS", "DEFAULT_COUNTRIES", "country_dashboard", "market_row", "screen", "universe", "sector_medians", "np"]
