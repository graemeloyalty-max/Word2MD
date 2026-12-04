"""European market screener: ~950 European index members, screened on Yahoo's key figures.

Plain English:
- **Universe:** current members of 22 European indices (DAX/MDAX/SDAX, CAC 40, FTSE 100/250, AEX/AMX/AScX, SMI/SMI MID,
  BEL 20, IBEX 35, FTSE MIB/Italia Mid Cap, OMX Stockholm/Helsinki/Copenhagen, OBX, PSI, ATX, ISEQ) with their Yahoo tickers,
  taken from the Coverage Check results (coverage/europe_index_yahoo_coverage.csv). Delisted companies are left out.
- **Figures:** market cap (in euros), P/E, forward P/E, EV/EBITDA, EV/Sales, P/B, dividend yield, revenue growth (latest
  quarter vs a year earlier), operating and net margin, ROE, debt/equity and 1-year share-price return, from Yahoo.
- **Currency fix:** where a company reports in a different currency from the one its shares trade in (Shell: dollars vs pence;
  Unilever: euros vs pence), Yahoo's EV/EBITDA and EV/Sales mix the two (Shell 3.8x instead of 4.9x). They're recomputed at
  today's FX rate. P/E and P/B are Yahoo's own (its per-share figures are already converted).
- **Snapshot:** building checks each company at a safe pace (~15-20 minutes for ~950 the first time; each company is cached
  for 24 h, so a stopped build resumes). The result is saved to data/eu_screener.csv, so the page opens instantly.
- **Starting snapshot:** a snapshot built on 4 Dec 2026 ships with the app (coverage/eu_screener_snapshot.csv), so the screener
  works before your first build; it's labelled with its date, and your own build replaces it on your machine.

Build from a terminal:  cd terminal && python -m gterm.data.eu_screener --build
"""
from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from ..core import cache, config
from ..core.fx import latest_rate, normalise_currency

COVERAGE_CSV = Path(__file__).resolve().parents[2] / "coverage" / "europe_index_yahoo_coverage.csv"
ROW_TTL = 24 * 3600
SIZE_BANDS = {"Micro (< €300m)": (0, 3e8), "Small (€300m–2bn)": (3e8, 2e9), "Mid (€2–10bn)": (2e9, 1e10),
              "Large (€10–100bn)": (1e10, 1e11), "Mega (> €100bn)": (1e11, np.inf)}
COLUMNS = ["symbol", "company", "country", "index", "sector", "industry", "currency", "mcap_eur", "pe", "forward_pe", "ev_ebitda",
           "ev_sales", "pb", "div_yield", "revenue_growth", "operating_margin", "net_margin", "roe", "debt_equity", "return_1y",
           "fx_fixed", "as_of"]


def snapshot_path() -> Path:
    return config.DATA_DIR / "eu_screener.csv"


def universe() -> pd.DataFrame:
    """Tickers to screen: covered companies from the coverage check (any company with a Yahoo ticker that still trades)."""
    if not COVERAGE_CSV.exists():
        raise FileNotFoundError("Coverage results not found (coverage/europe_index_yahoo_coverage.csv).")
    df = pd.read_csv(COVERAGE_CSV, dtype=str)
    df = df[df["yahoo_symbol"].notna() & (df["yahoo_symbol"] != "") & ~df["reason"].fillna("").str.startswith("not currently traded")]
    df = df.drop_duplicates("yahoo_symbol")
    return df[["yahoo_symbol", "company", "country", "index"]].rename(columns={"yahoo_symbol": "symbol"}).reset_index(drop=True)


def _num(info: dict, k: str):
    v = info.get(k)
    return float(v) if isinstance(v, (int, float)) and np.isfinite(v) else None


def row_from_info(sym: str, info: dict, fx=latest_rate) -> dict:
    """Yahoo info -> screener row (euros, fractions, currency-consistent multiples)."""
    px_ccy = normalise_currency(info.get("currency") or "")[0]
    fin_ccy = info.get("financialCurrency") or px_ccy
    mcap = _num(info, "marketCap")  # Yahoo gives market cap in the major unit (pounds, not pence)
    ev = _num(info, "enterpriseValue")
    pe, pb = _num(info, "trailingPE"), _num(info, "priceToBook")
    ev_ebitda, ev_sales = _num(info, "enterpriseToEbitda"), _num(info, "enterpriseToRevenue")
    fixed = False
    if px_ccy and fin_ccy and px_ccy != fin_ccy:
        try:
            r = fx(fin_ccy, px_ccy)[0]  # reporting currency -> trading currency
            fixed = True

            def ratio(num, den):
                return num / (den * r) if num and den and den > 0 else None

            # Only the EV multiples mix currencies (EV in the trading currency, EBITDA/revenue in the reporting one).
            # Yahoo's P/E and P/B use per-share figures it already converts (checked: Unilever P/E 13.8 matches margin x revenue).
            ev_ebitda, ev_sales = ratio(ev, _num(info, "ebitda")), ratio(ev, _num(info, "totalRevenue"))
        except Exception:
            ev_ebitda = ev_sales = None  # better blank than wrong
    mcap_eur = None
    if mcap and px_ccy:
        try:
            mcap_eur = mcap * (1.0 if px_ccy == "EUR" else fx(px_ccy, "EUR")[0])
        except Exception:
            mcap_eur = None
    pct = lambda k: (_num(info, k) / 100.0) if _num(info, k) is not None else None  # noqa: E731  Yahoo gives these in percent
    return {"symbol": sym, "sector": info.get("sector") or "", "industry": info.get("industry") or "", "currency": px_ccy,
            "mcap_eur": mcap_eur, "pe": pe if pe and pe > 0 else None, "forward_pe": _num(info, "forwardPE"),
            "ev_ebitda": ev_ebitda if ev_ebitda and ev_ebitda > 0 else None, "ev_sales": ev_sales, "pb": pb,
            "div_yield": pct("dividendYield"), "revenue_growth": _num(info, "revenueGrowth"),
            "operating_margin": _num(info, "operatingMargins"), "net_margin": _num(info, "profitMargins"),
            "roe": _num(info, "returnOnEquity"), "debt_equity": pct("debtToEquity"), "return_1y": _num(info, "52WeekChange"),
            "fx_fixed": fixed, "as_of": datetime.now(timezone.utc).strftime("%Y-%m-%d")}


def fetch_row(sym: str, pause: float = 0.8) -> dict | None:
    """One company (cached 24 h); retries politely on rate limits."""
    key = f"eu_screen|{sym}"
    if (hit := cache.get(key, ROW_TTL)) is not None:
        return hit
    import yfinance as yf

    for attempt in range(3):
        try:
            info = yf.Ticker(sym).info or {}
            break
        except Exception as exc:
            if "Too Many Requests" in str(exc) or "Rate limited" in str(exc):
                time.sleep(45 * (attempt + 1))
                continue
            return None
    else:
        return None
    time.sleep(pause)
    if not info.get("marketCap") and not info.get("trailingPE"):
        return None
    row = row_from_info(sym, info)
    cache.put(key, row)
    return row


def build(progress=None, limit: int | None = None, log=print) -> pd.DataFrame:
    """Screen the whole universe and save the snapshot. progress(i, n) is called after each company."""
    uni = universe()
    if limit:
        uni = uni.head(limit)
    rows = []
    for i, r in enumerate(uni.to_dict("records"), 1):
        got = fetch_row(r["symbol"])
        if got:
            rows.append({**got, "company": r["company"], "country": r["country"], "index": r["index"]})
        if progress:
            progress(i, len(uni))
        if i % 100 == 0:
            log(f"{i}/{len(uni)} screened")
    df = pd.DataFrame(rows, columns=COLUMNS)
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    df.to_csv(snapshot_path(), index=False)
    return df


PRIMARY_ORDER = [".L", ".DE", ".PA", ".AS", ".SW", ".MI", ".MC", ".ST", ".CO", ".HE", ".OL", ".BR", ".VI", ".LS", ".IR", ".AT"]
NUMERIC = ["mcap_eur", "pe", "forward_pe", "ev_ebitda", "ev_sales", "pb", "div_yield", "revenue_growth", "operating_margin",
           "net_margin", "roe", "debt_equity", "return_1y"]


def _name_key(name: str) -> str:
    import re

    n = re.sub(r"[^a-z0-9 ]", " ", str(name).lower())
    n = re.sub(r"\b(plc|ag|se|sa|nv|n v|spa|ab|asa|oyj|a s|holding|holdings|group|international|the)\b", " ", n)
    return " ".join(n.split())


def clean(df: pd.DataFrame) -> pd.DataFrame:
    """Numbers as numbers; EV multiples blank for banks/insurers; one line per company (dual listings: Shell in London and
    Amsterdam, AstraZeneca in London and Stockholm) keeping the home-market listing (first in PRIMARY_ORDER)."""
    df = df.copy()
    for c in NUMERIC:
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    from ..analysis import sanity

    fin = df["sector"].fillna("") == "Financial Services"
    df.loc[fin, ["ev_ebitda", "ev_sales"]] = np.nan
    # debt ratios mean nothing for banks/insurers, and for car makers they mostly measure the finance arm's loan book
    captive = df.get("industry", pd.Series("", index=df.index)).fillna("").isin(sanity.CAPTIVE_INDUSTRIES)
    col = lambda c: df[c] if c in df else pd.Series(np.nan, index=df.index)  # noqa: E731
    if "debt_equity" in df:
        df.loc[fin | captive, "debt_equity"] = np.nan
    df["data_check"] = [", ".join(sanity.outlier_flags(pe, dy, pb)) for pe, dy, pb in zip(col("pe"), col("div_yield"), col("pb"))]
    rank = {s: i for i, s in enumerate(PRIMARY_ORDER)}
    df["_key"] = df["company"].map(_name_key)
    df["_rank"] = df["symbol"].map(lambda s: next((rank[x] for x in rank if str(s).upper().endswith(x)), 99))
    df = df.sort_values(["_key", "_rank"]).drop_duplicates("_key", keep="first")
    return df.drop(columns=["_key", "_rank"]).sort_values("mcap_eur", ascending=False, na_position="last").reset_index(drop=True)


SHIPPED = Path(__file__).resolve().parents[2] / "coverage" / "eu_screener_snapshot.csv"


def source_of_snapshot() -> str:
    """'local' (built on this machine), 'shipped' (the starting snapshot that comes with the app) or 'none'."""
    return "local" if snapshot_path().exists() else ("shipped" if SHIPPED.exists() else "none")


def load() -> pd.DataFrame | None:
    """This machine's snapshot if it has built one; otherwise the starting snapshot shipped with the app (dated)."""
    p = snapshot_path() if snapshot_path().exists() else (SHIPPED if SHIPPED.exists() else None)
    if p is None:
        return None
    return clean(pd.read_csv(p))


def screen(df: pd.DataFrame, countries=None, sectors=None, size_bands=None, max_pe=None, max_ev_ebitda=None, min_div_yield=None,
           min_roe=None, min_growth=None, min_operating_margin=None) -> pd.DataFrame:
    v = df.copy()
    if countries:
        v = v[v["country"].isin(countries)]
    if sectors:
        v = v[v["sector"].isin(sectors)]
    if size_bands:
        keep = pd.Series(False, index=v.index)
        for b in size_bands:
            lo, hi = SIZE_BANDS[b]
            keep |= v["mcap_eur"].between(lo, hi, inclusive="left")
        v = v[keep]
    for col, lim, kind in [("pe", max_pe, "max"), ("ev_ebitda", max_ev_ebitda, "max"), ("div_yield", min_div_yield, "min"),
                           ("roe", min_roe, "min"), ("revenue_growth", min_growth, "min"), ("operating_margin", min_operating_margin, "min")]:
        if lim is not None:
            v = v[v[col] <= lim] if kind == "max" else v[v[col] >= lim]
    return v


if __name__ == "__main__":
    if "--build" in sys.argv:
        out = build()
        print(f"Saved {len(out)} companies to {snapshot_path()}")
    else:
        print(__doc__)
