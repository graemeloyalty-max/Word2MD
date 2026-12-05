"""European (and other non-US) companies' annual reports filed with the SEC: Form 20-F, in IFRS, free, ~9-10 years.

Plain English: many large European companies also list in New York (as ADRs) and so file their full annual accounts with the
US regulator every year, tagged in IFRS: SAP, Novartis, Unilever, Shell, BP, AstraZeneca, GSK, Novo Nordisk, Sanofi, Philips,
ING, Deutsche Bank, Barclays, HSBC, Lloyds, National Grid, Rio Tinto, Stellantis, Alcon and others. SEC EDGAR serves every
figure from those filings (2017 onwards, plus prior-year comparatives), which is far longer than Yahoo's ~4 years.

How the terminal uses it: the company is matched to its SEC filer by name (SAP SE = "SAP SE"), the IFRS figures from its
20-F filings are turned into the standard statement lines (the same mapping as the EU's ESEF filings), and they're added to
Yahoo's statements as older years and to fill blanks, with the same safeguards (a line is only extended back if it agrees with
Yahoo within 10% in a year both have). The statements must be in the same currency as Yahoo's (Shell and BP report in dollars).

Needs the SEC contact (name and email) in Settings, as for US companies. Companies that file in US GAAP instead (ASML, ABB) and
those that left the US market (Siemens, Bayer, Nestlé, Roche) aren't covered here: use ESEF filings, an uploaded report, or the
annual-report PDF page.
"""
from __future__ import annotations

from ..core import cache
from . import edgar_source, esef_source
from .base import DataSourceError

ANNUAL_FORMS = ("20-F", "40-F", "10-K")
NAME_TTL = 7 * 86400


def filers(user_agent: str) -> list[dict]:
    """Every SEC filer with a ticker: [{"ticker", "cik", "title"}] (cached 7 days)."""
    hit = cache.get("secf|filers", NAME_TTL)
    if hit is not None:
        return hit
    raw = edgar_source._get_json(edgar_source.TICKERS_URL, user_agent)
    out = [{"ticker": v["ticker"].upper(), "cik": int(v["cik_str"]), "title": v["title"]} for v in raw.values()]
    cache.put("secf|filers", out)
    return out


def find_filer(company_name: str, user_agent: str, min_score: float = 0.75) -> tuple[int, str, str, float]:
    """(CIK, SEC ticker, SEC name, match score) for a company name. Raises DataSourceError if nothing close enough."""
    want = esef_source._tokens(company_name)
    if not want:
        raise DataSourceError(f"Can't match '{company_name}' to an SEC filer.")
    best, best_score = None, 0.0
    for f in filers(user_agent):
        got = esef_source._tokens(f["title"])
        if not got or not (want & got):
            continue
        score = len(want & got) / len(want | got)
        if score > best_score or (score == best_score and best and len(f["ticker"]) < len(best["ticker"])):
            best, best_score = f, score
    if not best or best_score < min_score:
        raise DataSourceError(f"'{company_name}' doesn't file annual reports with the SEC.")
    return best["cik"], best["ticker"], best["title"], best_score


def _all_concepts() -> set[str]:
    out = {c for _, (_, cs, _) in esef_source.IFRS.items() for c in cs}
    out |= {c for cs in esef_source.PARTS.values() for c in cs}
    return out | {"Assets", "ProfitLoss", "Revenue", "CashFlowsFromUsedInOperatingActivities"}


def ifrs_facts(companyfacts: dict) -> tuple[dict, str]:
    """SEC companyfacts -> ({(ifrs concept, period end): value} from annual filings, currency). Later filings win (restated)."""
    import pandas as pd

    ifrs = (companyfacts.get("facts") or {}).get("ifrs-full") or {}
    if not ifrs:
        raise DataSourceError("This SEC filer doesn't report in IFRS (it may use US GAAP).")
    # the reporting currency: the unit most used by the headline totals
    counts: dict[str, int] = {}
    for c in ("Revenue", "ProfitLoss", "Assets", "RevenueFromContractsWithCustomers"):
        for unit, rows in (ifrs.get(c, {}).get("units") or {}).items():
            if "/" not in unit:
                counts[unit] = counts.get(unit, 0) + sum(1 for r in rows if str(r.get("form", "")).startswith(ANNUAL_FORMS))
    if not counts:
        raise DataSourceError("No IFRS totals in this company's SEC filings.")
    ccy = max(counts, key=counts.get)
    facts, filed = {}, {}
    for concept in _all_concepts():
        for unit, rows in (ifrs.get(concept, {}).get("units") or {}).items():
            if unit not in (ccy, f"{ccy}/shares"):
                continue
            for r in rows:
                if not str(r.get("form", "")).startswith(ANNUAL_FORMS) or "end" not in r:
                    continue
                end = pd.Timestamp(r["end"])
                if "start" in r and not (350 <= (end - pd.Timestamp(r["start"])).days <= 380):
                    continue  # quarters and half-years
                k = (concept, end)
                if k not in filed or str(r.get("filed", "")) >= filed[k]:
                    facts[k], filed[k] = float(r["val"]), str(r.get("filed", ""))
    # keep fiscal year-ends only (drop odd interim instants: the month-day most used by Assets)
    year_ends = [e for (c, e) in facts if c == "Assets"]
    if year_ends:
        md = max({(e.month, e.day) for e in year_ends}, key=lambda x: sum(1 for e in year_ends if (e.month, e.day) == x))
        facts = {k: v for k, v in facts.items() if abs((k[1] - k[1].replace(month=md[0], day=min(md[1], 28))).days) <= 20}
    return facts, ccy


def statements(company_name: str, user_agent: str) -> tuple[dict, list, dict]:
    """Normalised statements from a company's SEC 20-F filings. Returns (stmts, notes, info)."""
    cik, ticker, title, score = find_filer(company_name, user_agent)
    key = f"secf|stmts1|{cik}"
    if (hit := cache.get(key, 7 * 86400)) is not None:
        return hit
    cf = cache.get(f"secf|facts|{cik}", 86400)
    if cf is None:
        cf = edgar_source._get_json(edgar_source.FACTS_URL.format(cik=cik), user_agent)
        cache.put(f"secf|facts|{cik}", cf)
    facts, ccy = ifrs_facts(cf)
    stmts, notes, cols = esef_source.facts_to_statements(facts, "SEC 20-F filings")
    info = {"cik": cik, "ticker": ticker, "name": title, "currency": ccy, "years": (cols.min().year, cols.max().year)}
    res = (stmts, notes, info)
    cache.put(key, res)
    return res
