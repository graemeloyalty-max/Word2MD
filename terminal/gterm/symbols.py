"""Find a ticker from a company name.

Plain English: type a ticker (KO, SAP.DE, NPN.JO) and it's used as is; type a name (coca cola, shoprite, novo nordisk) and the
terminal looks it up: first in its own list of ~950 European index members (instant, offline), then Yahoo's search (every
exchange). Matches are ordered so the main listing comes first and secondary copies (Frankfurt/Munich/Stuttgart quotes, US
over-the-counter ADRs) come last.
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from .core import cache

TICKER_RE = re.compile(r"^[\^]?[A-Z0-9][A-Z0-9.\-=&]{0,14}$")
SECONDARY = (".F", ".MU", ".SG", ".HA", ".DU", ".BE", ".HM", ".XC", ".NE", ".VA")  # German regional & other secondary quotes
HOME = {"": 0, ".L": 1, ".DE": 1, ".PA": 1, ".AS": 1, ".SW": 1, ".MI": 1, ".MC": 1, ".ST": 1, ".CO": 1, ".HE": 1, ".OL": 1,
        ".BR": 1, ".VI": 1, ".LS": 1, ".IR": 1, ".JO": 1, ".SA": 1, ".NS": 1, ".BO": 2, ".HK": 1, ".SS": 1, ".SZ": 1, ".TW": 1,
        ".KS": 1, ".T": 1, ".AX": 1, ".TO": 1, ".MX": 1, ".IS": 1, ".SR": 1, ".WA": 1, ".AT": 1, ".CA": 1}
LOCAL_LISTS = [Path(__file__).resolve().parents[1] / "coverage" / "eu_screener_snapshot.csv"]


def looks_like_ticker(text: str) -> bool:
    """'KO', 'SAP.DE', 'BRK-B', '^GSPC', 'EURUSD=X' -> True; 'coca cola', 'Shoprite', 'apple' -> False."""
    t = text.strip()
    if not t or " " in t:
        return False
    if any(c in t for c in ".^=-") or any(ch.isdigit() for ch in t):
        return bool(TICKER_RE.match(t.upper()))
    return t.isupper() and len(t) <= 6  # plain letters count as a ticker only when typed in capitals (KO, AAPL)


def _suffix(sym: str) -> str:
    m = re.search(r"(\.[A-Z]{1,3})$", sym.upper())
    return m.group(1) if m else ""


def rank(sym: str, exchange: str = "", quote_type: str = "EQUITY") -> int:
    sfx = _suffix(sym)
    score = HOME.get(sfx, 3)
    if sfx in SECONDARY:
        score = 8
    ex = exchange.upper()
    if ex in ("PNK", "OID", "OQX", "OQB") or "OTC" in ex:
        score = 7  # US over-the-counter copies of foreign shares (SRGHY, NSRGY)
    if quote_type and quote_type.upper() not in ("EQUITY", ""):
        score += 5
    return score


def local_matches(query: str) -> list[dict]:
    q = query.strip().lower()
    out = []
    for p in LOCAL_LISTS:
        if not p.exists():
            continue
        try:
            df = pd.read_csv(p, usecols=["symbol", "company", "country"])
        except (ValueError, OSError):
            continue
        hit = df[df["company"].str.lower().str.contains(re.escape(q), na=False)]
        out += [{"symbol": r.symbol, "name": r.company, "exchange": r.country, "type": "EQUITY", "from": "terminal list"}
                for r in hit.itertuples()]
    return out


def search(query: str, limit: int = 8, yahoo=None) -> list[dict]:
    """Matches for a company name: local list first, then Yahoo; best listing first; de-duplicated by symbol."""
    q = query.strip()
    if len(q) < 2:
        return []
    key = f"symsearch|{q.lower()}"
    if yahoo is None and (hit := cache.get(key, 7 * 86400)) is not None:
        return hit
    res = local_matches(q)
    try:
        if yahoo is None:
            from .data import registry

            yahoo = registry.search
        res += [{**r, "from": "Yahoo"} for r in yahoo(q)]
    except Exception:
        pass
    res = [r for r in res if str(r.get("type", "EQUITY")).upper() not in ("FUTURE", "OPTION")]
    seen, out = set(), []
    # the terminal's own European list gives the home listing (NOVO-B.CO, SAP.DE), so it beats US copies (NVO, SAP on the NYSE)
    for r in sorted(res, key=lambda r: (r.get("from") != "terminal list", rank(r["symbol"], r.get("exchange", ""), r.get("type", "EQUITY")))):
        s = str(r["symbol"]).upper()
        if s and s not in seen:
            seen.add(s)
            out.append({**r, "symbol": s})
    out = out[:limit]
    cache.put(key, out)
    return out


def label(r: dict) -> str:
    extra = " · ".join(x for x in [r.get("exchange", ""), r.get("type", "") if r.get("type") not in ("EQUITY", "") else ""] if x)
    return f"{r.get('name') or r['symbol']} — {r['symbol']}" + (f" ({extra})" if extra else "")
