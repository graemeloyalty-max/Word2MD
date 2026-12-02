"""SEC EDGAR XBRL adapter: longer annual statement history for US filers (free).

yfinance holds about 4-5 years of statements. EDGAR's "companyfacts" API holds
every 10-K figure since ~2009. We pull a handful of core lines and merge them
into the normalised statements for the years yfinance doesn't cover.

SEC rules: every request must send a User-Agent naming you and a contact email
(set it in Settings), and stay under 10 requests/second.
Docs: https://www.sec.gov/search-filings/edgar-application-programming-interfaces
"""
from __future__ import annotations

import json
import urllib.request

import pandas as pd

from ..core import cache
from .base import DataSourceError

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

# standard line -> (statement, [us-gaap concepts, first with data wins], is_flow)
CONCEPTS = {
    "revenue": ("income", ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"], True),
    "operating_income": ("income", ["OperatingIncomeLoss"], True),
    "pretax_income": ("income", ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                                 "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"], True),
    "tax_provision": ("income", ["IncomeTaxExpenseBenefit"], True),
    "net_income": ("income", ["NetIncomeLoss"], True),
    "depreciation": ("income", ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization"], True),
    "total_assets": ("balance", ["Assets"], False),
    "total_equity": ("balance", ["StockholdersEquity"], False),
    "cash": ("balance", ["CashAndCashEquivalentsAtCarryingValue"], False),
    "operating_cash_flow": ("cashflow", ["NetCashProvidedByUsedInOperatingActivities"], True),
    "capex": ("cashflow", ["PaymentsToAcquirePropertyPlantAndEquipment"], True),
}


def _get_json(url: str, user_agent: str) -> dict:
    if not user_agent or "@" not in user_agent:
        raise DataSourceError("SEC EDGAR needs a User-Agent with your name and email. Set it in Settings.")
    req = urllib.request.Request(url, headers={"User-Agent": user_agent, "Accept-Encoding": "identity"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except Exception as exc:
        raise DataSourceError(f"SEC EDGAR request failed ({url.split('/')[2]}): {exc}") from exc


def cik_for(ticker: str, user_agent: str) -> int:
    mapping = cache.get("edgar|tickers", 7 * 86400)
    if mapping is None:
        raw = _get_json(TICKERS_URL, user_agent)
        mapping = {v["ticker"].upper(): int(v["cik_str"]) for v in raw.values()}
        cache.put("edgar|tickers", mapping)
    t = ticker.upper().replace(".", "-")
    if t not in mapping:
        raise DataSourceError(f"{ticker} is not an SEC filer (EDGAR covers US-listed companies).")
    return mapping[t]


def annual_lines(facts: dict) -> dict[str, pd.DataFrame]:
    """Turn a companyfacts JSON into {'income','balance','cashflow'} frames of annual (10-K) values."""
    gaap = facts.get("facts", {}).get("us-gaap", {})
    out: dict[str, dict] = {"income": {}, "balance": {}, "cashflow": {}}
    for line, (stmt, concepts, is_flow) in CONCEPTS.items():
        for concept in concepts:
            units = gaap.get(concept, {}).get("units", {})
            rows = units.get("USD")
            if not rows:
                continue
            df = pd.DataFrame(rows)
            df = df[df["form"].isin(["10-K", "10-K/A"])].copy()
            df["end"] = pd.to_datetime(df["end"])
            if is_flow:  # keep full-year durations only (drop quarters reported inside 10-Ks)
                df["start"] = pd.to_datetime(df["start"])
                df = df[(df["end"] - df["start"]).dt.days.between(350, 380)]
            if df.empty:
                continue
            # The same period appears in several filings: keep the most recently filed value.
            df = df.sort_values("filed").drop_duplicates("end", keep="last")
            s = df.set_index("end")["val"].astype(float).sort_index()
            if line == "capex":
                s = -s.abs()
            out[stmt][line] = s
            break
    frames = {}
    for stmt, d in out.items():
        df = pd.DataFrame(d).T if d else pd.DataFrame()
        if not df.empty:
            df = df.reindex(sorted(df.columns), axis=1)
            if stmt == "cashflow" and {"operating_cash_flow", "capex"} <= set(df.index):
                df.loc["free_cash_flow"] = df.loc["operating_cash_flow"] + df.loc["capex"]
            if stmt == "income" and {"operating_income", "revenue"} <= set(df.index):
                df.loc["operating_margin"] = df.loc["operating_income"] / df.loc["revenue"]
        frames[stmt] = df
    return frames


def fetch_history(ticker: str, user_agent: str) -> dict[str, pd.DataFrame]:
    key = f"edgar|facts|{ticker.upper()}"
    facts = cache.get(key, 86400)
    if facts is None:
        facts = _get_json(FACTS_URL.format(cik=cik_for(ticker, user_agent)), user_agent)
        cache.put(key, facts)
    return annual_lines(facts)


def merge_history(stmts: dict, history: dict) -> tuple[dict, str]:
    """Add EDGAR years that are older than yfinance's earliest year. yfinance values win where both exist."""
    merged, years = {}, set()
    for k, df in stmts.items():
        h = history.get(k, pd.DataFrame())
        if h.empty or df.empty:
            merged[k] = df
            continue
        first = df.columns.min()
        # Fiscal year-ends can differ by a few days between sources; treat within 20 days as the same year.
        older = [c for c in h.columns if c < first - pd.Timedelta(days=20)]
        add = h[older].reindex(df.index.union(h.index))
        merged[k] = pd.concat([add, df.reindex(add.index)], axis=1).dropna(how="all")
        merged[k] = merged[k].reindex(sorted(merged[k].columns), axis=1)
        years.update(c.year for c in older)
    note = f"+ SEC EDGAR ({min(years)}-{max(years)})" if years else ""
    return merged, note


# ================================================================ full statements (EDGAR as the main US source)
# Each standard line lists us-gaap concepts in priority order. Companies switch tags over time (e.g. SalesRevenueNet ->
# RevenueFromContractWithCustomer... in 2018), so for EVERY fiscal year we take the first concept that has a value,
# rather than the first concept that has any data at all. Output uses Yahoo-style labels so the same normaliser
# (core/statements.py) applies identical adjustments to both sources.
FULL = {
    # label in core.statements maps -> (kind, unit, [concepts])   kind: flow (12-month duration) | instant (balance date)
    "Total Revenue": ("flow", "USD", ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                                      "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet",
                                      "SalesRevenueGoodsNet", "SalesRevenueServicesNet", "RevenuesNetOfInterestExpense"]),
    "Gross Profit": ("flow", "USD", ["GrossProfit"]),
    "Operating Income": ("flow", "USD", ["OperatingIncomeLoss"]),
    "Reconciled Depreciation": ("flow", "USD", ["DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet",
                                                "DepreciationAndAmortization", "Depreciation"]),
    "Interest Expense": ("flow", "USD", ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"]),
    "Pretax Income": ("flow", "USD", ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                                      "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"]),
    "Tax Provision": ("flow", "USD", ["IncomeTaxExpenseBenefit"]),
    "Net Income Common Stockholders": ("flow", "USD", ["NetIncomeLossAvailableToCommonStockholdersBasic", "NetIncomeLoss", "ProfitLoss"]),
    "Diluted EPS": ("flow", "USD/shares", ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"]),
    "Diluted Average Shares": ("flow", "shares", ["WeightedAverageNumberOfDilutedSharesOutstanding"]),
    "Total Assets": ("instant", "USD", ["Assets"]),
    "Total Liabilities Net Minority Interest": ("instant", "USD", ["Liabilities"]),
    "Stockholders Equity": ("instant", "USD", ["StockholdersEquity"]),
    "Minority Interest": ("instant", "USD", ["MinorityInterest"]),
    "Current Assets": ("instant", "USD", ["AssetsCurrent"]),
    "Current Liabilities": ("instant", "USD", ["LiabilitiesCurrent"]),
    "Ordinary Shares Number": ("instant", "shares", ["CommonStockSharesOutstanding"]),
    "Operating Cash Flow": ("flow", "USD", ["NetCashProvidedByUsedInOperatingActivities",
                                            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"]),
    "Capital Expenditure": ("flow", "USD", ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"]),
    "Purchase Of Intangibles": ("flow", "USD", ["PaymentsToAcquireIntangibleAssets", "PaymentsForSoftware"]),
    "Cash Dividends Paid": ("flow", "USD", ["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"]),
    "Repurchase Of Capital Stock": ("flow", "USD", ["PaymentsForRepurchaseOfCommonStock"]),
    "Stock Based Compensation": ("flow", "USD", ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"]),
}
# Lines built from several concepts (summed per year; missing parts count as 0 if at least one part exists)
PARTS = {
    "cash_eq": ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash"],
    "st_investments": ["ShortTermInvestments"],
    "marketable": ["MarketableSecuritiesCurrent"],
    "afs_current": ["AvailableForSaleSecuritiesDebtSecuritiesCurrent"],
    "cash_and_st": ["CashCashEquivalentsAndShortTermInvestments"],
    "debt_total": ["LongTermDebt", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities", "DebtInstrumentCarryingAmount"],
    "debt_noncurrent": ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"],
    "debt_current": ["LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"],
    "short_borrowings": ["ShortTermBorrowings", "CommercialPaper", "DebtCurrent"],
    "conv_nc": ["ConvertibleDebtNoncurrent", "ConvertibleNotesPayable", "ConvertibleLongTermNotesPayable"],
    "conv_c": ["ConvertibleDebtCurrent", "ConvertibleNotesPayableCurrent"],
    "notes_nc": ["SeniorNotes", "LongTermNotesPayable", "SeniorLongTermNotes", "UnsecuredLongTermDebt", "SecuredLongTermDebt"],
    "credit_lines": ["LongTermLineOfCredit", "LineOfCredit"],
    "op_lease": ["OperatingLeaseLiability"],
    "op_lease_nc": ["OperatingLeaseLiabilityNoncurrent"],
    "op_lease_c": ["OperatingLeaseLiabilityCurrent"],
    "fin_lease": ["FinanceLeaseLiability"],
    "goodwill": ["Goodwill"],
    "intangibles": ["IntangibleAssetsNetExcludingGoodwill", "FiniteLivedIntangibleAssetsNet"],
}
ANNUAL_FORMS = {"10-K", "10-K/A", "10-KT", "20-F", "20-F/A"}


def _concept_series(gaap: dict, concept: str, unit: str, kind: str) -> pd.Series:
    rows = gaap.get(concept, {}).get("units", {}).get(unit)
    if not rows:
        return pd.Series(dtype=float)
    df = pd.DataFrame(rows)
    df = df[df["form"].isin(ANNUAL_FORMS)].copy()
    if df.empty:
        return pd.Series(dtype=float)
    df["end"] = pd.to_datetime(df["end"])
    if kind == "flow":
        if "start" not in df:
            return pd.Series(dtype=float)
        df["start"] = pd.to_datetime(df["start"])
        df = df[(df["end"] - df["start"]).dt.days.between(350, 380)]
    else:
        # A 10-K also reports the prior year's balance; both are valid, the latest filing wins for each date.
        pass
    if df.empty:
        return pd.Series(dtype=float)
    df = df.sort_values("filed").drop_duplicates("end", keep="last")
    return df.set_index("end")["val"].astype(float).sort_index()


def _priority(gaap: dict, concepts: list, unit: str, kind: str) -> tuple[pd.Series, dict]:
    """Per date, the value of the first concept that has one. Also returns {date: concept} for provenance."""
    out, used = pd.Series(dtype=float), {}
    for c in concepts:
        s = _concept_series(gaap, c, unit, kind)
        new = s[~s.index.isin(out.index)]
        if len(new):
            out = pd.concat([out, new])
            used.update({d: c for d in new.index})
    return out.sort_index(), used


def _fiscal_year_ends(gaap: dict) -> list:
    """Fiscal year-end dates = end dates of 12-month revenue/net income/OCF facts in annual filings (fallback: assets)."""
    ends = set()
    for c in ("NetIncomeLoss", "ProfitLoss", "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
              "NetCashProvidedByUsedInOperatingActivities"):
        ends |= set(_concept_series(gaap, c, "USD", "flow").index)
    return sorted(ends)


def full_statements(facts: dict, max_years: int = 15) -> tuple[dict, list, dict]:
    """companyfacts JSON -> (normalised {'income','balance','cashflow'}, adjustment notes, info).
    info: {'years': (first, last), 'concepts': {line: concept used in the latest year}}."""
    from ..core.statements import normalise

    gaap = facts.get("facts", {}).get("us-gaap", {})
    if not gaap:
        raise DataSourceError("This filer reports in IFRS or has no US-GAAP data in EDGAR; using Yahoo instead.")
    years = _fiscal_year_ends(gaap)[-max_years:]
    if not years:
        raise DataSourceError("No annual (10-K/20-F) figures in EDGAR for this company.")
    cols = pd.DatetimeIndex(years)

    def align(s: pd.Series) -> pd.Series:
        # match each fiscal year-end to a fact dated within 7 days (52/53-week years end on different weekdays)
        out = pd.Series(index=cols, dtype=float)
        if s.empty:
            return out
        for d in cols:
            near = s[(s.index >= d - pd.Timedelta(days=7)) & (s.index <= d + pd.Timedelta(days=7))]
            if len(near):
                out[d] = near.iloc[-1]
        return out

    raw, latest_concept = {}, {}
    for label, (kind, unit, concepts) in FULL.items():
        s, used = _priority(gaap, concepts, unit, kind)
        a = align(s)
        if a.notna().any():
            raw[label] = a
            last_date = s.index[s.index <= cols[-1] + pd.Timedelta(days=7)] if len(s) else []
            if len(last_date):
                latest_concept[label] = used.get(last_date[-1])
    parts = {k: align(_priority(gaap, v, "USD", "instant")[0]) for k, v in PARTS.items()}

    def some(*keys):
        frame = pd.DataFrame({k: parts[k] for k in keys})
        return frame.sum(axis=1, min_count=1)

    # cash = cash & short-term investments (as Yahoo reports it)
    st_inv = some("st_investments", "marketable").combine_first(parts["afs_current"])
    raw["Cash Cash Equivalents And Short Term Investments"] = parts["cash_and_st"].combine_first(
        pd.concat([parts["cash_eq"], st_inv], axis=1).sum(axis=1, min_count=1))
    # Debt = borrowings + FINANCE leases. Under US GAAP, operating-lease payments are already deducted in operating cash
    # flow, so adding operating-lease liabilities to debt would count them twice in a DCF. (IFRS companies put all lease
    # payments in financing, which is why Yahoo-sourced IFRS debt includes all leases.)
    # aggregate debt tags first; component tags (convertibles, notes, credit lines) only where no aggregate exists,
    # so a component disclosed in the notes isn't added on top of the total
    borrowings = parts["debt_total"].combine_first(some("debt_noncurrent", "debt_current")).combine_first(
        some("conv_nc", "conv_c", "notes_nc", "credit_lines"))
    borrowings = pd.concat([borrowings, parts["short_borrowings"]], axis=1).sum(axis=1, min_count=1)
    leases = parts["fin_lease"]
    if borrowings.notna().any() or leases.notna().any():
        raw["Total Debt"] = pd.concat([borrowings, leases], axis=1).sum(axis=1, min_count=1)
    if leases.notna().any():
        raw["Capital Lease Obligations"] = leases
    op_leases = parts["op_lease"].combine_first(some("op_lease_nc", "op_lease_c"))
    gw = some("goodwill", "intangibles")
    if gw.notna().any():
        raw["Goodwill And Other Intangible Assets"] = gw
    # liabilities are missing for some filers: total assets - equity (incl. minorities)
    if "Total Liabilities Net Minority Interest" not in raw and {"Total Assets", "Stockholders Equity"} <= set(raw):
        raw["Total Liabilities Net Minority Interest"] = raw["Total Assets"] - raw["Stockholders Equity"] - raw.get(
            "Minority Interest", pd.Series(0.0, index=cols)).fillna(0)
    # outflows as negative numbers (Yahoo's convention)
    for label in ("Capital Expenditure", "Purchase Of Intangibles", "Cash Dividends Paid", "Repurchase Of Capital Stock"):
        if label in raw:
            raw[label] = -raw[label].abs()
    extra_notes = []
    # Some large filers (Chevron, J&J, Pfizer, Coca-Cola) don't report an operating-income line: approximate it as
    # pre-tax income + interest expense, only for years where it's missing.
    if "Pretax Income" in raw:
        approx = raw["Pretax Income"] + raw.get("Interest Expense", pd.Series(0.0, index=cols)).fillna(0)
        have = raw.get("Operating Income", pd.Series(index=cols, dtype=float))
        if have.isna().any() and approx[have.isna()].notna().any():
            raw["Operating Income"] = have.combine_first(approx)
            extra_notes.append("Operating income isn't reported as a line in this company's filings for some years: "
                               "approximated as pre-tax income + interest expense.")
    if op_leases.notna().any():
        extra_notes.append(f"Operating-lease liabilities ({op_leases.dropna().iloc[-1] / 1e9:,.1f}bn latest) are NOT in debt: "
                           "their payments are already deducted in operating cash flow (US GAAP).")

    table = pd.DataFrame(raw).T
    income = table.reindex([l for l in table.index if FULL.get(l, ("flow",))[0] == "flow" and l in INCOME_LABELS])
    balance = table.reindex([l for l in table.index if l in BALANCE_LABELS])
    cashflow = table.reindex([l for l in table.index if l in CASHFLOW_LABELS])
    stmts, notes = normalise(income, balance, cashflow)
    if "Total Debt" not in raw and not stmts["balance"].empty:
        stmts["balance"].loc["total_debt"] = float("nan")  # unknown, not zero: Yahoo fills it if it can
        if "net_debt" in stmts["balance"].index:
            stmts["balance"].loc["net_debt"] = float("nan")
    used_years = [c.year for c in stmts["income"].columns] if not stmts["income"].empty else [c.year for c in cols]
    notes = ["Statements from the company's SEC 10-K filings (XBRL), latest filed value for each year."] + extra_notes + [
        n for n in notes if "lease liabilities (IFRS 16" not in n]
    if leases.notna().any():
        notes.append("Total debt includes finance-lease liabilities.")
    return stmts, notes, {"years": (min(used_years), max(used_years)), "concepts": latest_concept}


INCOME_LABELS = {"Total Revenue", "Gross Profit", "Operating Income", "Reconciled Depreciation", "Interest Expense", "Pretax Income",
                 "Tax Provision", "Net Income Common Stockholders", "Diluted EPS", "Diluted Average Shares"}
BALANCE_LABELS = {"Total Assets", "Total Liabilities Net Minority Interest", "Stockholders Equity", "Minority Interest",
                  "Current Assets", "Current Liabilities", "Ordinary Shares Number", "Cash Cash Equivalents And Short Term Investments",
                  "Total Debt", "Capital Lease Obligations", "Goodwill And Other Intangible Assets"}
CASHFLOW_LABELS = {"Operating Cash Flow", "Capital Expenditure", "Purchase Of Intangibles", "Cash Dividends Paid",
                   "Repurchase Of Capital Stock", "Stock Based Compensation"}


def company_facts(ticker: str, user_agent: str) -> dict:
    key = f"edgar|facts|{ticker.upper()}"
    facts = cache.get(key, 86400)
    if facts is None:
        facts = _get_json(FACTS_URL.format(cik=cik_for(ticker, user_agent)), user_agent)
        cache.put(key, facts)
    return facts


def fill_gaps(primary: dict, secondary: dict) -> tuple[dict, int]:
    """Fill missing EDGAR values from Yahoo for the same fiscal year (year-ends within 20 days). Returns (stmts, cells filled)."""
    out, filled = {}, 0
    for k, p in primary.items():
        s = secondary.get(k, pd.DataFrame())
        if p.empty or s is None or s.empty:
            out[k] = p
            continue
        p = p.copy()
        for c in p.columns:
            near = [x for x in s.columns if abs((x - c).days) <= 20]
            if not near:
                continue
            col = s[near[0]]
            for line in col.index:
                if pd.notna(col[line]) and line != "net_debt":
                    if line not in p.index:
                        p.loc[line] = float("nan")
                    if pd.isna(p.at[line, c]):
                        p.at[line, c] = col[line]
                        filled += 1
        if k == "balance" and {"total_debt", "cash"} <= set(p.index):
            p.loc["net_debt"] = p.loc["total_debt"].fillna(0) - p.loc["cash"].fillna(0)
        out[k] = p
    return out, filled


def is_us_symbol(symbol: str) -> bool:
    """Plain US tickers (AAPL, BRK-B); not exchange-suffixed (SAP.DE), indices (^GSPC) or FX (EURUSD=X)."""
    s = symbol.upper()
    return bool(s) and not any(ch in s for ch in ".^=") and len(s) <= 6
