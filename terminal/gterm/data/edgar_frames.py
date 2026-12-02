"""US company screener from SEC EDGAR "frames": one figure for EVERY US filer in a single request.

Plain English: instead of asking about companies one at a time, the SEC's frames API returns, say, revenue for calendar
2025 for all ~5,000 companies that reported it. About 18 such requests (revenue for two years, profit, cash flow, capex,
equity, assets, cash, debt, shares) build a table of every US-listed company, small caps included. Cached for 7 days.

Market data (price, market cap, P/E…) isn't in SEC filings, so it's added from Yahoo for a shortlist you choose.

Calendar alignment: the SEC assigns each company's fiscal year to the nearest calendar year (e.g. Apple's year to
September 2025 counts as CY2025). Figures are as filed, in USD; foreign filers reporting in other currencies are left out.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

from ..core import cache
from .base import DataSourceError
from .edgar_source import _get_json

FRAME_URL = "https://data.sec.gov/api/xbrl/frames/{tax}/{concept}/{unit}/{period}.json"
EXCHANGE_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
TTL = 7 * 86400
MIN_GROWTH_BASE = 5e6

FLOWS = {  # field -> concepts in priority order (per company, the first concept it reported wins)
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax",
                "SalesRevenueNet", "RevenuesNetOfInterestExpense"],
    "operating_income": ["OperatingIncomeLoss"],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "operating_cash_flow": ["NetCashProvidedByUsedInOperatingActivities"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment"],
}
INSTANTS = {
    "equity": ["StockholdersEquity"],
    "assets": ["Assets"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "debt": ["LongTermDebt", "LongTermDebtNoncurrent"],
}


def frame(concept: str, period: str, ua: str, unit: str = "USD", tax: str = "us-gaap") -> pd.DataFrame:
    """cik -> value for one concept and period (e.g. 'CY2025' annual, 'CY2025Q4I' instant). Empty if the frame doesn't exist."""
    key = f"edgar|frame|{tax}|{concept}|{unit}|{period}"
    if (hit := cache.get(key, TTL)) is not None:
        return hit
    try:
        d = _get_json(FRAME_URL.format(tax=tax, concept=concept, unit=unit, period=period), ua)
    except DataSourceError as exc:
        if "404" in str(exc):
            df = pd.DataFrame(columns=["cik", "val", "end"])
            cache.put(key, df)
            return df
        raise
    df = pd.DataFrame(d.get("data", []))
    df = df[["cik", "val", "end", "entityName"]] if not df.empty else pd.DataFrame(columns=["cik", "val", "end", "entityName"])
    cache.put(key, df)
    return df


def _field(concepts: list, period: str, ua: str) -> pd.DataFrame:
    out = pd.DataFrame(columns=["val", "end"])
    for c in concepts:
        f = frame(c, period, ua).set_index("cik")
        out = pd.concat([out, f.loc[~f.index.isin(out.index), ["val", "end"]]])
    return out


def listings(ua: str) -> pd.DataFrame:
    """cik -> ticker, name, exchange (first ticker per company)."""
    hit = cache.get("edgar|exchange", TTL)
    if hit is None:
        d = _get_json(EXCHANGE_URL, ua)
        hit = pd.DataFrame(d["data"], columns=d["fields"])
        cache.put("edgar|exchange", hit)
    return hit.drop_duplicates("cik").set_index("cik")


def latest_full_year() -> int:
    """Latest calendar year whose 10-Ks are mostly filed (by ~April the following year)."""
    t = date.today()
    return t.year - 1 if t.month >= 4 else t.year - 2


def universe(ua: str, year: int | None = None) -> pd.DataFrame:
    """Every US filer with revenue or net income for `year`: fundamentals, ratios and listing details."""
    year = year or latest_full_year()
    cy, prev, inst = f"CY{year}", f"CY{year - 1}", f"CY{year}Q4I"
    cols = {}
    for name, concepts in FLOWS.items():
        f = _field(concepts, cy, ua)
        cols[name] = f["val"]
        if name == "revenue":
            cols["period_end"] = f["end"]
    cols["revenue_prev"] = _field(FLOWS["revenue"], prev, ua)["val"]
    for name, concepts in INSTANTS.items():
        cols[name] = _field(concepts, inst, ua)["val"]
    sh = pd.Series(dtype=float)
    for q in (f"CY{year + 1}Q3I", f"CY{year + 1}Q2I", f"CY{year + 1}Q1I", inst):  # most recent share count available
        f = frame("EntityCommonStockSharesOutstanding", q, ua, unit="shares", tax="dei").set_index("cik")["val"]
        sh = pd.concat([sh, f[~f.index.isin(sh.index)]])
    cols["shares"] = sh
    df = pd.DataFrame(cols)
    df = df[df["revenue"].notna() | df["net_income"].notna()]
    for c in df.columns:
        if c != "period_end":
            df[c] = pd.to_numeric(df[c], errors="coerce")
    lst = listings(ua)
    df = df.join(lst, how="inner")  # only companies with a listed ticker
    df.index.name = "cik"
    df["capex"] = -df["capex"].abs()
    df["fcf"] = df["operating_cash_flow"] + df["capex"].fillna(0)
    rev = df["revenue"].where(df["revenue"] > 0)
    # growth only from a base of at least $5m: below that, percentages like +20,000% say nothing useful
    df["revenue_growth"] = rev / df["revenue_prev"].where(df["revenue_prev"] >= MIN_GROWTH_BASE) - 1
    df["operating_margin"] = df["operating_income"] / rev
    df["net_margin"] = df["net_income"] / rev
    df["fcf_margin"] = df["fcf"] / rev
    df["roe"] = df["net_income"] / df["equity"].where(df["equity"] > 0)
    df["year"] = year
    return df.reset_index()


def add_market_data(df: pd.DataFrame, prices: dict) -> pd.DataFrame:
    """Add price-based ratios given {ticker: price in USD}."""
    out = df.copy()
    out["price"] = out["ticker"].map(prices)
    out["market_cap"] = out["price"] * out["shares"]
    ok = out["market_cap"] > 0
    out["pe"] = (out["market_cap"] / out["net_income"].where(out["net_income"] > 0)).where(ok)
    out["ps"] = (out["market_cap"] / out["revenue"].where(out["revenue"] > 0)).where(ok)
    out["pb"] = (out["market_cap"] / out["equity"].where(out["equity"] > 0)).where(ok)
    out["fcf_yield"] = (out["fcf"] / out["market_cap"]).where(ok)
    out["ev"] = out["market_cap"] + out["debt"].fillna(0) - out["cash"].fillna(0)
    out["ev_ebit"] = (out["ev"] / out["operating_income"].where(out["operating_income"] > 0)).where(ok)
    for c in ("price", "market_cap", "pe", "ps", "pb", "fcf_yield", "ev", "ev_ebit"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    return out


SIZE_BANDS = {"Micro (< $300m)": (0, 3e8), "Small ($300m–2bn)": (3e8, 2e9), "Mid ($2–10bn)": (2e9, 1e10),
              "Large ($10–200bn)": (1e10, 2e11), "Mega (> $200bn)": (2e11, np.inf)}


def as_of() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
