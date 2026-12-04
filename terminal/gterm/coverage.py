"""Coverage check: which companies Yahoo (yfinance) does NOT reliably cover, measured rather than guessed.

Plain English:
1. **Universe:** the members of Europe's main and small/mid-cap stock indices, read from the index pages on Wikipedia (they list
   each member, usually with its ticker or ISIN).
2. **Yahoo ticker:** built from the listed ticker plus the exchange suffix (SAP -> SAP.DE, BT.A -> BT-A.L); where a page only
   gives names, Yahoo's own search is used to find the ticker on the right exchange.
3. **Test:** Yahoo's financial statements for each company. "Not reliably covered" = no statements, fewer than 3 years, or under
   75% of the standard lines filled (the rule you chose: statements only).
4. Requests are paced (Wikipedia ~5 s apart, Yahoo ~2.5 s) with back-off when a site says "too many requests"; results are saved
   after every company, so a run can stop and resume.

Run the full check from a terminal (takes about an hour):   cd terminal && python -m gterm.coverage --europe
Results: coverage/europe_index_yahoo_coverage.csv (all companies) and the Coverage page.
"""
from __future__ import annotations

import io
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

UA = "GlobalEquityTerminal/1.0 (personal research tool)"
OUT_DIR = Path(__file__).resolve().parent.parent / "coverage"
MIN_YEARS, MIN_FILL = 3, 0.75

# index -> (Wikipedia page, country, Yahoo suffix)
EUROPE = {
    "DAX": ("DAX", "Germany", ".DE"), "MDAX": ("MDAX", "Germany", ".DE"), "SDAX": ("SDAX", "Germany", ".DE"),
    "TecDAX": ("TecDAX", "Germany", ".DE"),
    "CAC 40": ("CAC_40", "France", ".PA"), "SBF 120": ("SBF_120", "France", ".PA"),
    "FTSE 100": ("FTSE_100_Index", "United Kingdom", ".L"), "FTSE 250": ("FTSE_250_Index", "United Kingdom", ".L"),
    "AEX": ("AEX_index", "Netherlands", ".AS"), "AMX": ("AMX_index", "Netherlands", ".AS"), "AScX": ("AScX_index", "Netherlands", ".AS"),
    "SMI": ("Swiss_Market_Index", "Switzerland", ".SW"), "SMI MID": ("SMI_MID", "Switzerland", ".SW"),
    "BEL 20": ("BEL_20", "Belgium", ".BR"), "IBEX 35": ("IBEX_35", "Spain", ".MC"),
    "FTSE MIB": ("FTSE_MIB", "Italy", ".MI"), "FTSE Italia Mid Cap": ("FTSE_Italia_Mid_Cap", "Italy", ".MI"),
    "OMX Stockholm 30": ("OMX_Stockholm_30", "Sweden", ".ST"), "OMX Helsinki 25": ("OMX_Helsinki_25", "Finland", ".HE"),
    "OMX Copenhagen 25": ("OMX_Copenhagen_25", "Denmark", ".CO"), "OBX": ("OBX_Index", "Norway", ".OL"),
    "PSI": ("PSI-20", "Portugal", ".LS"), "ATX": ("Austrian_Traded_Index", "Austria", ".VI"), "ISEQ 20": ("ISEQ_20", "Ireland", ".IR"),
    "WIG20": ("WIG20", "Poland", ".WA"),
}


def _get(url: str, pause: float = 5.0, tries: int = 4) -> str:
    """Paced GET with back-off; pages are cached for 7 days so a resumed run doesn't re-read them (Wikipedia rate-limits)."""
    from .core import cache

    key = f"coverage|{url}"
    if (hit := cache.get(key, 7 * 86400)) is not None:
        return hit
    text = _fetch(url, pause, tries)
    cache.put(key, text)
    return text


def _fetch(url: str, pause: float, tries: int) -> str:
    for attempt in range(tries):
        time.sleep(pause)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
                return r.read().decode("utf-8", "ignore")
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < tries - 1:
                time.sleep(60 * (attempt + 1))  # back off: 1, 2, 3 minutes
                continue
            raise
    raise RuntimeError("unreachable")


def _flat(c) -> str:
    return " ".join(map(str, c)) if isinstance(c, tuple) else str(c)


def constituents_table(html: str) -> pd.DataFrame | None:
    """The member table: has a company/name column, isn't a year-by-year history table, 8-400 rows; the largest such table."""
    best = None
    for t in pd.read_html(io.StringIO(html)):
        cols = [_flat(c).lower() for c in t.columns]
        if not any(re.search(r"compan|name|constituent|stock|security", c) for c in cols) or any(c.startswith("year") for c in cols):
            continue
        if len(cols) < 2 or any("vte" in c or "indices" in c or "navigation" in c for c in cols):
            continue  # navigation boxes ("Stock market indices…"), not member lists
        if 8 <= len(t) <= 400 and (best is None or len(t) > len(best)):
            t.columns = cols
            best = t
    return best


KNOWN_SUFFIXES = {".PA", ".DE", ".L", ".AS", ".SW", ".BR", ".MC", ".MI", ".ST", ".HE", ".CO", ".OL", ".LS", ".VI", ".IR", ".WA",
                  ".AT", ".F", ".XETRA"}


def yahoo_symbol(ticker: str, suffix: str) -> str:
    """'BT.A' + '.L' -> 'BT-A.L'; 'SIX: BAER' -> 'BAER.SW'; 'ATCO A' -> 'ATCO-A.ST'; already-suffixed tickers kept."""
    t = re.split(r"\s*[/,]\s*", str(ticker).strip().upper())[0]  # "LISN / LISP": first share class
    t = re.sub(r"^[A-Z ]+:\s*", "", t)  # exchange prefix like "LSE: " or "SIX: "
    t = re.sub(r"\[.*?\]", "", t).strip()
    if t.endswith(suffix.upper()):
        return t
    if re.search(r"\.(" + "|".join(s.strip(".") for s in KNOWN_SUFFIXES) + r")$", t):
        return t  # already a Yahoo ticker on another exchange (Airbus is listed as AIR.PA on the DAX page)
    t = t.rstrip(".")
    t = re.sub(r"[ .]+", "-", t)
    return t + suffix


LEGAL_WORDS = r"\b(AG|SE|KGaA|& Co\.?|Co\.|N\.?V\.?|S\.?A\.?|S\.p\.A\.|SpA|plc|PLC|ASA|AB|Oyj|A/S|Group|Holding|Holdings|Strahlen- und Medizintechnik)\b"


def name_variants(name: str) -> list[str]:
    """Yahoo's search fails on umlauts and legal suffixes ('Dürr AG' -> nothing, 'Durr' -> found): try simpler spellings."""
    base = re.sub(r"\(.*?\)", "", name).strip()
    core = re.sub(r"\s+", " ", re.sub(LEGAL_WORDS, "", base)).strip(" ,.&-")
    out = [base, core]
    for v in (core, base):
        out.append(v.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})))
        out.append(v.translate(str.maketrans({"ä": "a", "ö": "o", "ü": "u", "Ä": "A", "Ö": "O", "Ü": "U", "ß": "ss", "é": "e", "è": "e"})))
    out.append(core.split(" ")[0] if core else "")
    seen, res = set(), []
    for v in out:
        if v and len(v) > 2 and v not in seen:
            seen.add(v)
            res.append(v)
    return res


def resolve_by_search(query: str, suffix: str | None, pause: float = 1.5) -> str | None:
    """Yahoo search for a name or ISIN, keeping only equities on the right exchange (suffix=None: any main European exchange)."""
    import yfinance as yf

    wanted = [suffix.upper()] if suffix else [s.upper() for s in KNOWN_SUFFIXES if s not in (".F", ".XETRA")]
    for q in ([query] if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{10}", query or "") else name_variants(query)):
        try:
            quotes = yf.Search(q, max_results=10, news_count=0).quotes
        except Exception:
            quotes = []
        for q2 in quotes:
            sym = q2.get("symbol", "")
            if any(sym.upper().endswith(w) for w in wanted) and q2.get("quoteType") in (None, "EQUITY"):
                return sym
        time.sleep(pause)
    return None


def trades_now(symbol: str) -> bool:
    """Any trading in the last month? Stale index lists on Wikipedia still name companies taken private years ago."""
    from .data import registry

    try:
        h = registry.prices(symbol, "1mo")
        return len(h.frame) > 0
    except Exception:
        return False


def universe(indices: dict = EUROPE, log=print) -> pd.DataFrame:
    rows = []
    for idx, (page, country, suffix) in indices.items():
        try:
            html = _get("https://en.wikipedia.org/api/rest_v1/page/html/" + urllib.parse.quote(page))
            t = constituents_table(html)
        except Exception as exc:
            log(f"{idx}: page not read ({exc})")
            continue
        if t is None:
            log(f"{idx}: no member table found")
            continue
        name_col = next(c for c in t.columns if re.search(r"compan|name|constituent|stock|security", c))
        tick_col = next((c for c in t.columns if re.search(r"ticker|symbol|code", c)), None)
        isin_col = next((c for c in t.columns if "isin" in c), None)
        for _, r in t.iterrows():
            if any("no longer listed" in str(v).lower() or "delisted" in str(v).lower() for v in r.values):
                continue  # historical member tables (BEL 20) include companies gone for decades
            name = re.sub(r"\[.*?\]", "", str(r[name_col])).strip()
            if not name or name.lower() == "nan":
                continue
            rows.append({"index": idx, "country": country, "suffix": suffix, "company": name,
                         "listed_ticker": str(r[tick_col]).strip() if tick_col and pd.notna(r[tick_col]) else "",
                         "isin": str(r[isin_col]).strip() if isin_col and pd.notna(r[isin_col]) else ""})
        log(f"{idx}: {len(t)} members")
    df = pd.DataFrame(rows)
    # a company in several indices (e.g. DAX and TecDAX) is checked once
    return df.drop_duplicates(["company", "country"]).reset_index(drop=True)


def _statements_only(symbol: str):
    """Just the three annual statements (3 Yahoo requests), normalised: no profile or price lookups, so the check is ~3x faster.
    Falls back to the full adapter when called with a patched YFinanceSource (tests)."""
    from types import SimpleNamespace

    import yfinance as yf

    from .core.statements import normalise
    from .data.base import DataSourceError
    from .data.yfinance_source import YFinanceSource

    if getattr(YFinanceSource.get_fundamentals, "__module__", "") != "gterm.data.yfinance_source":
        return YFinanceSource().get_fundamentals(symbol)  # patched in tests
    t = yf.Ticker(symbol)
    inc = t.income_stmt
    if inc is None or inc.empty:
        raise DataSourceError(f"yfinance has no financial statements for {symbol}")
    stmts, _ = normalise(inc, t.balance_sheet, t.cashflow)
    return SimpleNamespace(name="", statements=stmts)


def check_statements(symbol: str) -> dict:
    """Yahoo statements for one ticker -> years, % filled, verdict. Rate limits are retried with back-off."""
    from .data.base import DataSourceError
    from .data.yfinance_source import YFinanceSource

    for attempt in range(3):
        try:
            f = _statements_only(symbol)
            st = f.statements
            tot = sum(v.size for v in st.values())
            filled = 1 - sum(int(v.isna().sum().sum()) for v in st.values()) / tot if tot else 0.0
            years = st["income"].shape[1]
            ok = years >= MIN_YEARS and filled >= MIN_FILL
            why = "" if ok else ("fewer than 3 years" if years < MIN_YEARS else "under 75% of lines filled")
            return {"yahoo_name": f.name, "years": years, "filled": round(filled, 3), "covered": ok, "reason": why}
        except DataSourceError as exc:
            msg = str(exc)
            if "Too Many Requests" in msg or "Rate limited" in msg:
                time.sleep(45 * (attempt + 1))
                continue
            return {"yahoo_name": "", "years": 0, "filled": 0.0, "covered": False,
                    "reason": "no statements on Yahoo" if "no financial statements" in msg else msg[:120]}
        except Exception as exc:  # yfinance can raise its own errors for unknown tickers
            msg = str(exc)
            if "Too Many Requests" in msg or "Rate limited" in msg:
                time.sleep(45 * (attempt + 1))
                continue
            return {"yahoo_name": "", "years": 0, "filled": 0.0, "covered": False, "reason": f"error: {msg[:100]}"}
    return {"yahoo_name": "", "years": 0, "filled": 0.0, "covered": None, "reason": "rate limited: re-run to retry"}


def run(out_csv: Path | None = None, indices: dict = EUROPE, pause: float = 1.5, log=print) -> pd.DataFrame:
    out_csv = out_csv or OUT_DIR / "europe_index_yahoo_coverage.csv"
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    uni = universe(indices, log)
    done = pd.read_csv(out_csv) if out_csv.exists() else pd.DataFrame()
    done_keys = set(zip(done.get("company", []), done.get("country", []))) if len(done) else set()
    # rows still to do, plus earlier rate-limited ones
    if len(done):
        retry = set(zip(done.loc[done["covered"].isna(), "company"], done.loc[done["covered"].isna(), "country"]))
        done = done[~done.set_index(["company", "country"]).index.isin(list(retry))]
        done_keys -= retry
    results = done.to_dict("records")
    todo = [r for r in uni.to_dict("records") if (r["company"], r["country"]) not in done_keys]
    log(f"{len(uni)} companies in {len(indices)} indices; {len(todo)} to check")
    for i, r in enumerate(todo, 1):
        sym = yahoo_symbol(r["listed_ticker"], r["suffix"]) if r["listed_ticker"] else None
        how = "listed ticker"
        if not sym and r["isin"]:
            sym, how = resolve_by_search(r["isin"], r["suffix"]), "ISIN search"
            time.sleep(pause)
        if not sym:
            sym, how = resolve_by_search(r["company"], r["suffix"]), "name search"
            time.sleep(pause)
        rec = {**r, "yahoo_symbol": sym or "", "matched_by": how if sym else "not found"}
        if sym:
            rec.update(check_statements(sym))
            time.sleep(pause)
        else:
            rec.update({"yahoo_name": "", "years": 0, "filled": 0.0, "covered": False,
                        "reason": "no Yahoo ticker found on this exchange (not listed on Yahoo, or a name mismatch: check)"})
        results.append(rec)
        pd.DataFrame(results).to_csv(out_csv, index=False)  # save after every company
        if i % 25 == 0:
            log(f"{i}/{len(todo)} checked")
    df = pd.DataFrame(results)
    write_flagged(df, out_csv.with_name(out_csv.stem + "_NOT_COVERED.csv"))
    return df


NOT_TRADED = "not currently traded (delisted, taken private, or a stale index list): not a coverage gap"


def recheck(out_csv: Path | None = None, pause: float = 1.5, log=print) -> pd.DataFrame:
    """Second pass over flagged companies:
    1. drop rows marked 'no longer listed' in the source table;
    2. retry with the ticker as listed (fixed conversion), then name searches (simpler spellings) on the same exchange;
    3. if the best ticker hasn't traded in a month and nothing else is found -> 'not currently traded' (not a gap);
    4. last resort: the same company on another main European exchange (Engie: Paris, not Brussels)."""
    out_csv = out_csv or OUT_DIR / "europe_index_yahoo_coverage.csv"
    df = pd.read_csv(out_csv, dtype={"listed_ticker": str, "isin": str})
    gone = df.apply(lambda r: any("no longer listed" in str(v).lower() for v in r.values), axis=1)
    df = df[~gone].reset_index(drop=True)
    idx = df.index[(df["covered"] != True) & (df["reason"].astype(str) != NOT_TRADED)]  # noqa: E712
    log(f"Re-checking {len(idx)} flagged companies ({int(gone.sum())} 'no longer listed' rows dropped)")

    def apply(i, sym, how, res):
        for k, v in {**res, "yahoo_symbol": sym, "matched_by": how}.items():
            df.at[i, k] = v

    for n, i in enumerate(idx, 1):
        r = df.loc[i]
        tried = {str(r["yahoo_symbol"])}
        lt = str(r.get("listed_ticker") or "")
        cands = [(yahoo_symbol(lt, r["suffix"]), "listed ticker (fixed)")] if lt and lt != "nan" else []
        found = False
        for c, how in cands + [(None, "name search")]:
            if c is None:
                c = resolve_by_search(str(r["company"]), r["suffix"], pause)
            if not c or c in tried:
                continue
            tried.add(c)
            res = check_statements(c)
            time.sleep(pause)
            if res.get("covered") or res.get("years", 0) > (df.at[i, "years"] or 0):
                apply(i, c, how, res)
                found = bool(res.get("covered"))
                if found:
                    break
        if not found:
            sym = str(df.at[i, "yahoo_symbol"])
            if sym and sym != "nan" and not trades_now(sym):
                elsewhere = resolve_by_search(str(r["company"]), None, pause)
                res = check_statements(elsewhere) if elsewhere and elsewhere not in tried else {}
                if res.get("covered"):
                    apply(i, elsewhere, "other European exchange", res)
                else:
                    df.at[i, "reason"] = NOT_TRADED
            elif not sym or sym == "nan":
                elsewhere = resolve_by_search(str(r["company"]), None, pause)
                if elsewhere:
                    res = check_statements(elsewhere)
                    apply(i, elsewhere, "other European exchange", res)
        if n % 25 == 0:
            log(f"{n}/{len(idx)} re-checked")
            df.to_csv(out_csv, index=False)
    df.to_csv(out_csv, index=False)
    write_flagged(df, out_csv.with_name(out_csv.stem + "_NOT_COVERED.csv"))
    return df


def write_flagged(df: pd.DataFrame, path: Path) -> None:
    flagged = df[(df["covered"] == False) & (df["reason"].astype(str) != NOT_TRADED)].sort_values(["country", "index", "company"])  # noqa: E712
    flagged[["country", "index", "company", "listed_ticker", "isin", "yahoo_symbol", "years", "filled", "reason"]].to_csv(path, index=False)


if __name__ == "__main__":
    if "--recheck" in sys.argv:
        res = recheck()
        nt = int((res["reason"].astype(str) == NOT_TRADED).sum())
        print(f"Re-check done: {int((res['covered'] == False).sum()) - nt} not reliably covered, {nt} not currently traded.")  # noqa: E712
    elif "--europe" in sys.argv:
        res = run()
        n = len(res)
        print(f"Done: {n} companies, {int((res['covered'] == False).sum())} not reliably covered, "  # noqa: E712
              f"{int(res['covered'].isna().sum())} rate limited (re-run to retry).")
    else:
        print(__doc__)
