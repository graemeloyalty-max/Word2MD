"""European company filings (ESEF) from filings.xbrl.org: official annual-report figures, free, no key.

Plain English: since 2021, EU-listed companies (and UK-listed ones, under the UK's version) must publish their annual report
in a machine-readable format (ESEF, "inline XBRL"). filings.xbrl.org collects them. Each report tags every figure in the
financial statements with a standard IFRS label, plus the prior year for comparison, so three reports give ~6 years.

How the terminal uses it: Yahoo's statements stay the base (they're tidier). ESEF adds years Yahoo doesn't have (Yahoo keeps
~4) and fills gaps in the years both have. For European companies Yahoo has no statements for, ESEF supplies them alone.

Group accounts only: the consolidated (group) statements are used, never the parent company's own ("separate") accounts
that some countries' reports also contain (Italy, Spain): facts tagged as separate are skipped.

Limits: Germany isn't covered (German reports go to the Bundesanzeiger, which filings.xbrl.org doesn't collect); Switzerland
and Norway aren't in the EU scheme; companies often use their own labels for revenue, so some lines stay blank; the company is
found by matching its name to its LEI (legal entity identifier), which can occasionally pick the wrong entity: the LEI used is
shown and can be overridden.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
import urllib.parse
import urllib.request

import pandas as pd

from ..core import cache, config
from .base import DataSourceError

BASE = "https://filings.xbrl.org"
UA = "GlobalEquityTerminal/1.0 (personal research tool)"
COVERED = {"France", "Netherlands", "Italy", "Spain", "United Kingdom", "Sweden", "Denmark", "Finland", "Belgium", "Ireland",
           "Austria", "Portugal", "Luxembourg", "Greece", "Poland", "Czech Republic", "Hungary", "Estonia", "Latvia",
           "Lithuania", "Cyprus", "Malta", "Slovenia", "Slovakia", "Croatia", "Romania", "Bulgaria"}
PLAIN = {"concept", "entity", "period", "unit", "language"}
SCOPE_AXIS = "ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis"

# Yahoo-style label -> (kind, [ifrs-full concepts in priority order], sign)  sign "-" = store as a negative outflow
IFRS = {
    "Total Revenue": ("flow", ["Revenue", "RevenueFromContractsWithCustomers", "RevenueFromSaleOfGoods"], ""),
    "Gross Profit": ("flow", ["GrossProfit"], ""),
    "Operating Income": ("flow", ["ProfitLossFromOperatingActivities"], ""),
    "Reconciled Depreciation": ("flow", ["DepreciationAndAmortisationExpense",
                                         "DepreciationAmortisationAndImpairmentLossReversalOfImpairmentLossRecognisedInProfitOrLoss"], ""),
    "Interest Expense": ("flow", ["InterestExpense", "FinanceCosts"], ""),
    "Pretax Income": ("flow", ["ProfitLossBeforeTax"], ""),
    "Tax Provision": ("flow", ["IncomeTaxExpenseContinuingOperations"], ""),
    "Net Income Common Stockholders": ("flow", ["ProfitLossAttributableToOwnersOfParent",
                                                "ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntity", "ProfitLoss"], ""),
    "Diluted EPS": ("flow", ["DilutedEarningsLossPerShare"], ""),
    "Total Assets": ("instant", ["Assets"], ""),
    "Total Liabilities Net Minority Interest": ("instant", ["Liabilities"], ""),
    "Stockholders Equity": ("instant", ["EquityAttributableToOwnersOfParent", "Equity"], ""),
    "Minority Interest": ("instant", ["NoncontrollingInterests"], ""),
    "Current Assets": ("instant", ["CurrentAssets"], ""),
    "Current Liabilities": ("instant", ["CurrentLiabilities"], ""),
    "Cash And Cash Equivalents": ("instant", ["CashAndCashEquivalents"], ""),
    "Capital Lease Obligations": ("instant", ["LeaseLiabilities"], ""),
    "Goodwill And Other Intangible Assets": ("instant", ["IntangibleAssetsAndGoodwill"], ""),
    "Operating Cash Flow": ("flow", ["CashFlowsFromUsedInOperatingActivities"], ""),
    "Capital Expenditure": ("flow", ["PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
                                     "PurchaseOfPropertyPlantAndEquipment",
                                     "PurchaseOfPropertyPlantAndEquipmentIntangibleAssetsOtherThanGoodwillInvestmentPropertyAndOtherNoncurrentAssets"], "-"),
    "Purchase Of Intangibles": ("flow", ["PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities"], "-"),
    "Interest Paid Cff": ("flow", ["InterestPaidClassifiedAsFinancingActivities"], "-"),
    "Interest Received Cfi": ("flow", ["InterestReceivedClassifiedAsInvestingActivities"], "+"),
    "Cash Dividends Paid": ("flow", ["DividendsPaidClassifiedAsFinancingActivities", "DividendsPaidToEquityHoldersOfParentClassifiedAsFinancingActivities"], "-"),
    "Repurchase Of Capital Stock": ("flow", ["PaymentsToAcquireOrRedeemEntitysShares"], "-"),
    "Stock Based Compensation": ("flow", ["AdjustmentsForSharebasedPayments"], ""),
}
PARTS = {  # summed per year
    "borrowings": ["Borrowings"],
    "borrowings_nc": ["NoncurrentPortionOfNoncurrentBorrowings", "LongtermBorrowings"],
    "borrowings_c": ["CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings", "ShorttermBorrowings"],
    "lease": ["LeaseLiabilities"],
    "lease_nc": ["NoncurrentLeaseLiabilities"],
    "lease_c": ["CurrentLeaseLiabilities"],
    "goodwill": ["Goodwill"],
    "intangibles": ["IntangibleAssetsOtherThanGoodwill"],
}
INCOME = {"Total Revenue", "Gross Profit", "Operating Income", "Reconciled Depreciation", "Interest Expense", "Pretax Income",
          "Tax Provision", "Net Income Common Stockholders", "Diluted EPS"}
CASHFLOW = {"Operating Cash Flow", "Capital Expenditure", "Purchase Of Intangibles", "Interest Paid Cff", "Interest Received Cfi",
            "Cash Dividends Paid", "Repurchase Of Capital Stock", "Stock Based Compensation"}


def _get(url: str, ttl: float, raw: bool = False):
    key = f"esef|{url}"
    if not raw and (hit := cache.get(key, ttl)) is not None:
        return hit
    data = None
    for attempt in range(3):  # the server occasionally resets connections: retry briefly
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as r:
                data = r.read()
            break
        except Exception as exc:
            if "Tunnel connection failed" in str(exc):
                raise DataSourceError("The network blocked filings.xbrl.org: add it to the allowed domains.") from exc
            if attempt == 2:
                raise DataSourceError(f"filings.xbrl.org request failed: {exc}") from exc
            time.sleep(1.5 * (attempt + 1))
    if raw:
        return data
    obj = json.loads(data)
    cache.put(key, obj)
    return obj


# ---------------------------------------------------------------- finding the company (name -> LEI)

LEGAL = {"se", "sa", "ag", "nv", "plc", "spa", "ab", "publ", "asa", "oyj", "as", "a/s", "ltd", "limited", "group", "the", "co",
         "company", "sas", "bv", "holding", "holdings", "corporation", "corp", "inc", "societe", "anonyme", "aktiebolag",
         "aktiengesellschaft", "aktiebolaget", "europeenne", "european", "public", "kgaa", "sca", "sicaf", "de", "et", "and", "&", "oy", "hf", "sgps", "ord", "class", "b", "a"}


def _tokens(name: str) -> set[str]:
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()  # Moët -> Moet
    words = re.sub(r"[^a-z0-9& ]", " ", name.lower().replace("s.p.a.", "spa").replace("n.v.", "nv").replace("s.a.", "sa")).split()
    return {w for w in words if w not in LEGAL and len(w) > 1}


def _overrides() -> dict:
    p = config.DATA_DIR / "esef_lei.json"
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except json.JSONDecodeError:
        return {}


def set_override(symbol: str, lei: str) -> None:
    d = _overrides()
    if lei:
        d[symbol.upper()] = lei.strip().upper()
    else:
        d.pop(symbol.upper(), None)
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (config.DATA_DIR / "esef_lei.json").write_text(json.dumps(d, indent=1))


def search_entities(text: str) -> list[dict]:
    f = json.dumps([{"name": "name", "op": "ilike", "val": f"%{text}%"}])
    d = _get(f"{BASE}/api/entities?filter={urllib.parse.quote(f)}&page[size]=50", 30 * 86400)
    return [{"lei": e["attributes"]["identifier"], "name": e["attributes"]["name"]} for e in d.get("data", [])]


def find_lei(symbol: str, company_name: str) -> tuple[str, str, float]:
    """(LEI, matched entity name, match score 0-1). Raises DataSourceError if nothing plausible."""
    if (lei := _overrides().get(symbol.upper())):
        return lei, "(your override)", 1.0
    want = _tokens(company_name)
    if not want:
        raise DataSourceError(f"Can't search filings.xbrl.org for '{company_name}'.")
    best, best_score = None, 0.0
    for word in sorted(want, key=len, reverse=True)[:2]:  # the most distinctive words
        for e in search_entities(word):
            got = _tokens(e["name"])
            score = len(want & got) / len(want | got) if got else 0.0
            if score > best_score:
                best, best_score = e, score
        if best_score >= 0.99:
            break
    if not best or best_score < 0.6:  # 0.5 would accept "Volvo Car AB" for AB Volvo
        raise DataSourceError(f"No ESEF filer matches '{company_name}' on filings.xbrl.org (you can set its LEI manually).")
    return best["lei"], best["name"], best_score


# ---------------------------------------------------------------- filings and facts

def filings(lei: str) -> list[dict]:
    d = _get(f"{BASE}/api/entities/{lei}/filings?page[size]=100", 7 * 86400)
    out = [f["attributes"] for f in d.get("data", [])]
    return sorted(out, key=lambda a: (a["period_end"], -(a.get("error_count") or 0)))


def annual_month_day(fl: list[dict]) -> str:
    """The company's fiscal year-end ('12-31'). Some companies also file quarterly reports (Novo Nordisk): pick the month-day
    filed in the most different years, preferring 12-31 on a tie."""
    years: dict[str, set] = {}
    for a in fl:
        years.setdefault(a["period_end"][5:], set()).add(a["period_end"][:4])
    if not years:
        return "12-31"
    return max(years, key=lambda md: (len(years[md]), md == "12-31"))


def pick_reports(fl: list[dict], max_reports: int = 3) -> list[dict]:
    """One report per year-end (fewest validation errors), newest first, skipping alternate years: each report also
    holds the prior year, so 3 reports cover ~6 years with half the downloads."""
    fy = annual_month_day(fl)
    by_end = {}
    for a in fl:
        if not a.get("json_url") or a["period_end"][5:] != fy:
            continue
        cur = by_end.get(a["period_end"])
        if cur is None or (a.get("error_count") or 0) < (cur.get("error_count") or 0):
            by_end[a["period_end"]] = a
    ends = sorted(by_end, reverse=True)
    chosen, skip_next = [], False
    for e in ends:
        if skip_next:
            skip_next = False
            continue
        chosen.append(by_end[e])
        skip_next = True
        if len(chosen) >= max_reports:
            break
    return chosen


def _period(p: str) -> tuple[str, pd.Timestamp, pd.Timestamp | None]:
    """'2025-01-01T00:00:00/2026-01-01T00:00:00' -> ('flow', end 2025-12-31, start); '2026-01-01T00:00:00' -> ('instant', 2025-12-31)."""
    if "/" in p:
        s, e = p.split("/")
        return "flow", pd.Timestamp(e[:10]) - pd.Timedelta(days=1), pd.Timestamp(s[:10])
    return "instant", pd.Timestamp(p[:10]) - pd.Timedelta(days=1), None


def parse_report(doc: dict) -> tuple[dict[tuple[str, pd.Timestamp], float], set]:
    """xBRL-JSON -> {(ifrs concept, period end): value} for undimensioned annual facts, plus the currencies seen."""
    out, ccys, tagged = {}, set(), {}
    for f in doc.get("facts", {}).values():
        dims = f.get("dimensions", {})
        concept = dims.get("concept", "")
        extra = set(dims) - PLAIN
        if not concept.startswith("ifrs-full:") or "period" not in dims:
            continue
        # group (consolidated) figures only: untagged facts are the group's in a group report; a fact explicitly tagged
        # "consolidated" wins over an untagged one, and parent-only ("separate") statements are skipped
        explicit = extra == {SCOPE_AXIS} and dims[SCOPE_AXIS].endswith("ConsolidatedMember")
        if extra and not explicit:
            continue
        kind, end, start = _period(dims["period"])
        if kind == "flow" and not (350 <= (end - start).days <= 380):
            continue
        try:
            val = float(f["value"])
        except (TypeError, ValueError):
            continue
        unit = dims.get("unit", "")
        if unit.startswith("iso4217:") and "/" not in unit:
            ccys.add(unit.split(":")[1])
        k = (concept.split(":")[1], end)
        if explicit:
            tagged[k] = val
        else:
            out[k] = val
    out.update(tagged)
    return out, ccys


def facts_to_statements(facts: dict, what: str = "ESEF reports") -> tuple[dict, list, pd.DatetimeIndex]:
    """{(ifrs-full concept, period end): value} -> normalised statements (Yahoo-style lines), notes, year-ends.
    Shared by ESEF (filings.xbrl.org), SEC 20-F IFRS filings and uploaded iXBRL reports."""
    from ..core.statements import normalise

    ends = sorted({e for (c, e) in facts if c in ("Assets", "ProfitLoss", "Revenue", "CashFlowsFromUsedInOperatingActivities")})
    if not ends:
        raise DataSourceError(f"The {what} have no standard IFRS totals.")
    cols = pd.DatetimeIndex(ends)

    def line(concepts):
        s = pd.Series(index=cols, dtype=float)
        for c in reversed(concepts):  # first concept has priority: write it last
            for d in cols:
                if (c, d) in facts:
                    s[d] = facts[(c, d)]
        return s

    raw = {}
    for label, (kind, concepts, sign) in IFRS.items():
        s = line(concepts)
        if s.notna().any():
            raw[label] = -s.abs() if sign == "-" else (s.abs() if sign == "+" else s)
    p = {k: line(v) for k, v in PARTS.items()}

    def total(*keys):
        return pd.concat([p[k] for k in keys], axis=1).sum(axis=1, min_count=1)

    borrowings = p["borrowings"].combine_first(total("borrowings_nc", "borrowings_c"))
    leases = p["lease"].combine_first(total("lease_nc", "lease_c"))
    debt = pd.concat([borrowings, leases], axis=1).sum(axis=1, min_count=1)
    if debt.notna().any():
        raw["Total Debt"] = debt
    if leases.notna().any():
        raw["Capital Lease Obligations"] = leases
    if "Goodwill And Other Intangible Assets" not in raw:
        gw = total("goodwill", "intangibles")
        if gw.notna().any():
            raw["Goodwill And Other Intangible Assets"] = gw
    table = pd.DataFrame(raw).T
    stmts, notes = normalise(table.reindex([l for l in table.index if l in INCOME]),
                             table.reindex([l for l in table.index if l not in INCOME and l not in CASHFLOW]),
                             table.reindex([l for l in table.index if l in CASHFLOW]))
    return stmts, notes, cols


def statements(lei: str, max_reports: int = 3) -> tuple[dict, list, dict]:
    """Normalised statements from up to `max_reports` ESEF reports. Returns (stmts, notes, info)."""
    key = f"esef|stmts4|{lei}|{max_reports}"  # v4: more revenue / profit / capex concepts; no capex = blank
    if (hit := cache.get(key, 30 * 86400)) is not None:
        return hit
    reports = pick_reports(filings(lei), max_reports)
    if not reports:
        raise DataSourceError("No ESEF annual reports on filings.xbrl.org for this company.")
    facts, ccys, used = {}, set(), []
    for rep in reversed(reports):  # oldest first, so newer reports overwrite restated figures
        doc = json.loads(_get(BASE + rep["json_url"], 0, raw=True))
        f, c = parse_report(doc)
        facts.update(f)
        ccys |= c
        used.append(rep["period_end"])
    if len(ccys) > 1:
        raise DataSourceError(f"ESEF reports use several currencies ({', '.join(sorted(ccys))}); not combined.")
    stmts, notes, cols = facts_to_statements(facts)
    info = {"years": (cols.min().year, cols.max().year), "reports": used, "currency": next(iter(ccys), "")}
    res = (stmts, notes, info)
    cache.put(key, res)
    return res


SIZE_LINES = {"revenue", "gross_profit", "total_assets", "total_liabilities", "total_equity", "current_assets",
              "current_liabilities", "depreciation"}


def merge(base: dict, esef: dict, tolerance: float = 0.10) -> tuple[dict, list[int], int, list[str]]:
    """Yahoo statements + ESEF: add older years and fill blanks in shared years (year-ends within 20 days).
    A line's older years are only added if ESEF agrees with Yahoo (within 10%) in a year both have: companies sometimes
    change what they tag (Adyen's 'Revenue' was gross volume-based before 2022), and splicing that on would fake a trend.
    Returns (stmts, years added, cells filled, lines held back)."""
    from .edgar_source import fill_gaps

    # 1. which ESEF lines agree with Yahoo's ORIGINAL values in shared years (before any filling)
    held, esef_ok = [], {}
    for k, e in esef.items():
        b = base.get(k, pd.DataFrame())
        if e is None or e.empty or b is None or b.empty:
            esef_ok[k] = e
            continue
        keep = []
        for line in e.index:
            pairs = [(b.at[line, c], e.at[line, x]) for c in b.columns for x in e.columns
                     if abs((c - x).days) <= 20 and line in b.index and pd.notna(b.at[line, c]) and pd.notna(e.at[line, x])
                     and b.at[line, c] != 0]
            if not pairs or all(abs(ev / yv - 1) <= tolerance for yv, ev in pairs):
                keep.append(line)
            else:
                held.append(line)
        esef_ok[k] = e.loc[keep]
    # 2. fill blanks and add older years using only the agreeing lines
    filled_stmts, filled = fill_gaps(base, esef_ok)
    out, added = {}, set()
    for k, df in filled_stmts.items():
        e = esef_ok.get(k, pd.DataFrame())
        if e is None or e.empty:
            out[k] = df
            continue
        if df.empty:
            out[k] = e
            added |= {c.year for c in e.columns}
            continue
        first = df.columns.min()
        older = [c for c in e.columns if c < first - pd.Timedelta(days=20)]
        if older:
            ext = e[older]
            # continuity: a size line can't jump >2.5x at the join (Adyen's filings switch revenue basis between years)
            for line in SIZE_LINES & set(ext.index) & set(df.index):
                before = ext.loc[line].dropna()
                after = df.loc[line].dropna()
                if len(before) and len(after) and after.iloc[0] and not 0.4 <= before.iloc[-1] / after.iloc[0] <= 2.5:
                    ext = ext.drop(index=line)
                    held.append(line)
            idx = df.index.union(ext.index)
            df = pd.concat([ext.reindex(idx), df.reindex(idx)], axis=1)
            df = df.reindex(sorted(df.columns), axis=1).dropna(how="all")
            added |= {c.year for c in older}
        out[k] = df
    return out, sorted(added), filled, held
