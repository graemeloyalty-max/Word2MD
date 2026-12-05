"""Official annual-report files (ESEF / inline XBRL) that you download from a company's website, read exactly.

Plain English: every company listed on an EU market must publish its annual report as an ESEF file: a web page (.xhtml) with
every figure in the financial statements tagged with a standard IFRS label, usually inside a .zip "reporting package". German
companies publish them on their investor-relations pages and in the Bundesanzeiger; UK companies on the FCA's National
Storage Mechanism. The free filings.xbrl.org collection the terminal uses misses Germany and some others, so this reads the file
directly instead:
- No AI and no guessing: the figures are read from the tags, with their sign, scale (thousands/millions) and number format
  (1,234.5 or 1.234,5) as the company declared them.
- Group figures only: facts tagged as the parent's separate accounts, or broken down by segment/region, are skipped.
- Each report holds two years (current + comparative); upload 3 reports for ~6 years. They're added to Yahoo's statements
  the same way as ESEF and SEC filings (older years, gaps, with the 10% agreement check).

Where to find them: search "<company> ESEF" or look on the investor-relations "annual report" page for a .zip or .xhtml file;
Germany: also unternehmensregister.de / bundesanzeiger.de. The PDF annual report won't work here (use the Annual Report PDF tab).
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timezone

import pandas as pd

from ..core import config
from .base import DataSourceError

IFRS_PREFIXES = ("ifrs-full:", "ifrs:")
SCOPE_AXIS_LOCAL = "ConsolidatedAndSeparateFinancialStatementsAxis"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag.split(":")[-1]


def _number(text: str, fmt: str) -> float | None:
    """A displayed figure -> number, using the declared ixt format (num-dot-decimal, num-comma-decimal, fixed-zero…)."""
    t = re.sub(r"\s", "", text or "")
    f = (fmt or "").split(":")[-1].lower()
    if "zero" in f or t in ("-", "–", "—", ""):
        return 0.0
    if "comma-decimal" in f or "numcommadecimal" in f:
        t = t.replace(".", "").replace(" ", "").replace(" ", "").replace(",", ".")
    else:  # dot decimal (default) or space/apostrophe thousands
        t = t.replace(",", "").replace("'", "").replace(" ", "")
    t = re.sub(r"[^0-9.]", "", t)
    try:
        return float(t) if t else None
    except ValueError:
        return None


def html_from_upload(name: str, data: bytes) -> list[tuple[str, bytes]]:
    """The report page(s) from an upload: an .xhtml/.html file, or the ones inside an ESEF .zip package."""
    if name.lower().endswith(".zip") or data[:2] == b"PK":
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise DataSourceError("That .zip file can't be opened.") from exc
        pages = [n for n in z.namelist() if n.lower().endswith((".xhtml", ".html", ".htm")) and "/reports/" in n.replace("\\", "/").lower()]
        pages = pages or [n for n in z.namelist() if n.lower().endswith((".xhtml", ".html", ".htm"))]
        if not pages:
            raise DataSourceError("No report page (.xhtml) inside that .zip: is it an ESEF reporting package?")
        return [(n, z.read(n)) for n in pages]
    return [(name, data)]


def parse(data: bytes) -> tuple[dict, set, dict]:
    """One inline-XBRL page -> ({(ifrs concept, period end): value}, currencies, info). Group, annual figures only."""
    from lxml import etree

    try:
        root = etree.fromstring(data, parser=etree.XMLParser(recover=True, huge_tree=True))
    except etree.XMLSyntaxError as exc:
        raise DataSourceError(f"The file isn't a readable XHTML report: {exc}") from exc
    if root is None:
        raise DataSourceError("The file is empty or not XHTML.")
    contexts, units = {}, {}
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        name = _local(el.tag)
        if name == "context":
            cid = el.get("id")
            start = end = instant = None
            dims = []
            for c in el.iter():
                if not isinstance(c.tag, str):
                    continue
                n = _local(c.tag)
                if n == "startDate":
                    start = (c.text or "").strip()
                elif n == "endDate":
                    end = (c.text or "").strip()
                elif n == "instant":
                    instant = (c.text or "").strip()
                elif n in ("explicitMember", "typedMember"):
                    dims.append((c.get("dimension") or "", (c.text or "").strip()))
            contexts[cid] = (start, end, instant, dims)
        elif name == "unit":
            measures = [(m.text or "").strip() for m in el.iter() if isinstance(m.tag, str) and _local(m.tag) == "measure"]
            units[el.get("id")] = measures
    facts, explicit, ccys, entity_names = {}, {}, set(), set()
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        name = _local(el.tag)
        if name == "nonNumeric" and (el.get("name") or "").endswith(("NameOfReportingEntityOrOtherMeansOfIdentification",)):
            entity_names.add(" ".join("".join(el.itertext()).split())[:120])
        if name != "nonFraction":
            continue
        concept = el.get("name") or ""
        if not concept.startswith(IFRS_PREFIXES):
            continue
        ctx = contexts.get(el.get("contextRef"))
        if not ctx:
            continue
        start, end, instant, dims = ctx
        consolidated = False
        if dims:
            if len(dims) == 1 and dims[0][0].endswith(SCOPE_AXIS_LOCAL) and dims[0][1].endswith("ConsolidatedMember"):
                consolidated = True
            else:
                continue  # separate (parent) accounts, segments, regions…
        if el.get("{http://www.w3.org/2001/XMLSchema-instance}nil") == "true":
            continue
        val = _number("".join(el.itertext()), el.get("format", ""))
        if val is None:
            continue
        val *= 10 ** int(el.get("scale") or 0)
        if el.get("sign") == "-":
            val = -val
        if start and end:
            s, e = pd.Timestamp(start), pd.Timestamp(end)
            if not (350 <= (e - s).days <= 380):
                continue
            # XBRL endDate is usually the day after the period ("2026-01-01" for 2025); normalise to the last day
            pe = e - pd.Timedelta(days=1) if e.day == 1 else e
        elif instant:
            i = pd.Timestamp(instant)
            pe = i - pd.Timedelta(days=1) if i.day == 1 else i
        else:
            continue
        m = units.get(el.get("unitRef"), [])
        if len(m) == 1 and m[0].lower().startswith("iso4217:"):
            ccys.add(m[0].split(":")[1].upper())
        key = (concept.split(":")[1], pe.normalize())
        (explicit if consolidated else facts)[key] = val
    facts.update(explicit)
    if not facts:
        raise DataSourceError("No IFRS-tagged figures found: this doesn't look like an ESEF/iXBRL annual report.")
    years = sorted({k[1] for k in facts if k[0] in ("Assets", "ProfitLoss", "Revenue")})
    return facts, ccys, {"entity": next(iter(entity_names), ""), "years": [d.year for d in years]}


# ---------------------------------------------------------------- your uploaded reports, per company
def _dir():
    d = config.DATA_DIR / "ixbrl"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save(symbol: str, filename: str, facts: dict, ccy: str, info: dict) -> None:
    d = _dir() / symbol.upper()
    d.mkdir(exist_ok=True)
    year = max(info.get("years") or [0])
    rec = {"file": filename, "currency": ccy, "entity": info.get("entity", ""), "years": info.get("years", []),
           "saved": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
           "facts": [[c, e.strftime("%Y-%m-%d"), v] for (c, e), v in facts.items()]}
    (d / f"{year}.json").write_text(json.dumps(rec))


def list_saved(symbol: str | None = None) -> list[dict]:
    out = []
    for sym_dir in sorted(_dir().iterdir()) if _dir().exists() else []:
        if symbol and sym_dir.name != symbol.upper():
            continue
        for f in sorted(sym_dir.glob("*.json")):
            r = json.loads(f.read_text())
            out.append({"symbol": sym_dir.name, "report year": f.stem, "years": ", ".join(map(str, r.get("years", []))),
                        "currency": r.get("currency"), "entity": r.get("entity"), "file": r.get("file"), "saved": r.get("saved")})
    return out


def delete(symbol: str, year: str) -> None:
    p = _dir() / symbol.upper() / f"{year}.json"
    if p.exists():
        p.unlink()


def statements_for(symbol: str) -> tuple[dict, list, dict] | None:
    """Statements from every report you uploaded for this ticker (newer reports overwrite restated years), or None."""
    from .esef_source import facts_to_statements

    d = _dir() / symbol.upper()
    files = sorted(d.glob("*.json")) if d.exists() else []
    if not files:
        return None
    facts, ccys, names = {}, set(), []
    for f in files:  # oldest first
        r = json.loads(f.read_text())
        ccys.add(r.get("currency") or "")
        names.append(r.get("file", f.name))
        facts.update({(c, pd.Timestamp(e)): float(v) for c, e, v in r["facts"]})
    ccys.discard("")
    if len(ccys) > 1:
        raise DataSourceError(f"Your uploaded reports for {symbol} use several currencies ({', '.join(sorted(ccys))}).")
    stmts, notes, cols = facts_to_statements(facts, "uploaded reports")
    return stmts, notes, {"currency": next(iter(ccys), ""), "files": names, "years": (cols.min().year, cols.max().year)}
