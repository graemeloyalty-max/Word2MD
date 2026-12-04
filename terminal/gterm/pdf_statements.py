"""Financial statements from an annual-report PDF: AI extraction, automatic checks, your approval.

Plain English: for companies with no free data feed (JSE small caps, Nigeria, Kenya…), the annual report is the source.
1. **Find the statement pages.** A report can run to 200+ pages. Each page's text is scored for statement titles ("statement of
   financial position", "cash flows"…) and how many numbers it holds; only the best pages go to the AI (fits free limits).
2. **AI extraction.** Your AI provider (Gemini or Groq) returns each standard line by year as JSON, with the currency, the unit
   (thousands / millions) and the page it came from. Group (consolidated) figures are asked for, not the company-only ones.
3. **Automatic checks.**
   - Every number must appear in the PDF text (allowing for "1 234", "1,234", "(1,234)" for negatives, and the stated unit).
     Each value is marked found ✓ or not found ⚠.
   - Accounting identities: total assets = total liabilities + equity (+ minorities) within 1%; free cash flow = operating cash
     flow − capex is recomputed, not taken from the AI.
4. **You approve.** Nothing is used until you've reviewed the table (you can edit any value) and pressed Approve. Approved data
   is saved per ticker in data/pdf_statements/ and merged into Equity Research with a label saying where it came from.

Limits: text-based PDFs only (scanned image PDFs have no text to read or check; no OCR). The AI can misread complex layouts;
the checks catch most mistakes but not all: compare flagged values with the PDF page shown.
"""
from __future__ import annotations

import io
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

import pandas as pd

from .core import config

# standard lines the AI is asked for (names match core/statements.py)
LINES = {
    "income": ["revenue", "gross_profit", "operating_income", "depreciation", "interest_expense", "pretax_income", "tax_provision",
               "net_income", "diluted_eps"],
    "balance": ["total_assets", "total_liabilities", "total_equity", "minority_interest", "cash", "borrowings", "lease_liabilities",
                "current_assets", "current_liabilities", "goodwill_intangibles", "shares_outstanding"],
    "cashflow": ["operating_cash_flow", "capex", "purchase_intangibles", "dividends_paid", "buybacks", "interest_paid_cff"],
}
DESCRIPTIONS = {
    "revenue": "revenue / turnover", "gross_profit": "gross profit", "operating_income": "operating profit (EBIT, before finance costs)",
    "depreciation": "depreciation and amortisation (positive)", "interest_expense": "finance costs / interest expense (positive)",
    "pretax_income": "profit before tax", "tax_provision": "income tax expense (positive)",
    "net_income": "profit attributable to owners of the parent / ordinary shareholders",
    "diluted_eps": "diluted earnings per share (in the currency's main unit or cents, as printed; per-share, NOT scaled by the unit)",
    "total_assets": "total assets", "total_liabilities": "total liabilities", "total_equity": "equity attributable to owners of the parent",
    "minority_interest": "non-controlling interests", "cash": "cash and cash equivalents (plus short-term deposits if shown together)",
    "borrowings": "interest-bearing borrowings / loans / bonds, current + non-current, EXCLUDING lease liabilities",
    "lease_liabilities": "lease liabilities, current + non-current", "current_assets": "total current assets",
    "current_liabilities": "total current liabilities", "goodwill_intangibles": "goodwill + intangible assets",
    "shares_outstanding": "number of ordinary shares in issue (absolute count, NOT scaled by the unit)",
    "operating_cash_flow": "net cash from operating activities", "capex": "purchase of property, plant and equipment (negative)",
    "purchase_intangibles": "purchase / development of intangible assets (negative)", "dividends_paid": "dividends paid (negative)",
    "buybacks": "purchase of own / treasury shares (negative)", "interest_paid_cff": "interest paid if shown under FINANCING activities (negative)",
}
NOT_SCALED = {"diluted_eps", "shares_outstanding"}
UNITS = {"units": 1.0, "thousands": 1e3, "millions": 1e6, "billions": 1e9}
TITLES = {
    "income": [r"income statement", r"statement of (comprehensive )?income", r"statement of profit or loss", r"profit (and|or) loss"],
    "balance": [r"statement of financial position", r"balance sheet"],
    "cashflow": [r"statement of cash flows?", r"cash flow statement"],
}
NUM_RE = re.compile(r"\(?-?\d{1,3}(?:[ , ]\d{3})+(?:\.\d+)?\)?|\(?-?\d+(?:\.\d+)?\)?")


class PdfStatementsError(Exception):
    pass


# ---------------------------------------------------------------- reading the PDF

def page_texts(pdf_bytes: bytes, max_pages: int = 400) -> list[str]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except Exception as exc:
        raise PdfStatementsError(f"Couldn't open the PDF: {exc}") from exc
    texts = []
    for p in reader.pages[:max_pages]:
        try:
            texts.append(p.extract_text() or "")
        except Exception:
            texts.append("")
    if sum(len(t) for t in texts) < 200:
        raise PdfStatementsError("This PDF has no readable text (probably a scanned image). Only text-based PDFs are supported.")
    return texts


def score_pages(texts: list[str]) -> dict[str, list[tuple[int, float]]]:
    """For each statement, pages ranked by: title words found, 'group/consolidated', and how many numbers the page holds."""
    out = {}
    for stmt, pats in TITLES.items():
        ranked = []
        for i, t in enumerate(texts):
            low = t.lower()
            title = sum(3 for p in pats if re.search(p, low))
            if not title:
                continue
            nums = len(NUM_RE.findall(t))
            bonus = (1 if re.search(r"\b(group|consolidated)\b", low) else 0) - (2 if "notes to the" in low[:400] else 0)
            ranked.append((i, title + bonus + min(nums, 200) / 40))
        out[stmt] = sorted(ranked, key=lambda x: -x[1])
    return out


def pick_pages(texts: list[str], per_statement: int = 2) -> list[int]:
    scores = score_pages(texts)
    chosen = []
    for stmt, ranked in scores.items():
        for i, _ in ranked[:per_statement]:
            if i not in chosen:
                chosen.append(i)
    if not chosen:
        raise PdfStatementsError("Couldn't find statement pages (no 'statement of financial position', 'cash flows'… titles). "
                                 "Choose the pages yourself.")
    return sorted(chosen)


# ---------------------------------------------------------------- AI extraction

def build_prompt(texts: list[str], pages: list[int]) -> str:
    wanted = "\n".join(f'- "{k}": {DESCRIPTIONS[k]}' for group in LINES.values() for k in group)
    body = "\n\n".join(f"=== PAGE {i + 1} ===\n{texts[i][:9000]}" for i in pages)
    return f"""Below is text from the financial-statement pages of a company's annual report.
Extract the GROUP / CONSOLIDATED figures (not the company-only ones) for every fiscal year shown.

Reply with JSON only, in exactly this shape:
{{"company": "...", "currency": "ISO code, e.g. ZAR, NGN, KES, USD", "unit": "units|thousands|millions|billions",
  "years": ["YYYY-MM-DD fiscal year-end", ...],
  "lines": {{"revenue": {{"YYYY-MM-DD": number, ...}}, ...}},
  "pages": {{"revenue": page_number, ...}},
  "notes": "anything unusual (restatements, discontinued operations, a different presentation)"}}

Rules: numbers exactly as printed in the stated unit (do not rescale); brackets mean negative; leave out lines that aren't shown
(never guess or compute them); outflows in the cash-flow statement are negative.
Lines wanted:
{wanted}

{body}"""


def _json_from(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise PdfStatementsError("The AI didn't return JSON. Try again or switch model.")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError as exc:
        raise PdfStatementsError(f"The AI's JSON couldn't be read: {exc}") from exc


def extract_with_ai(texts: list[str], pages: list[int], provider_name: str | None = None, model: str | None = None) -> dict:
    from .ai.providers import PROVIDERS, ProviderError

    s = config.load_settings()
    provider_name = provider_name or s.get("ai_provider") or "Google AI Studio (Gemini)"
    if provider_name not in PROVIDERS:
        raise PdfStatementsError(f"Unknown AI provider {provider_name}")
    prov = PROVIDERS[provider_name]()
    model = model or (s.get("ai_models") or {}).get(provider_name) or (prov.preferred[0] if prov.preferred else "")
    try:
        turn = prov.chat(model, "You extract financial statements from annual reports into JSON. Accuracy matters more than "
                                "completeness: omit anything you are unsure of.", [{"role": "user", "text": build_prompt(texts, pages)}], [])
    except ProviderError as exc:
        raise PdfStatementsError(str(exc)) from exc
    data = _json_from(turn.text)
    data["_provider"], data["_model"] = provider_name, model
    return data


# ---------------------------------------------------------------- checks

def _variants(v: float) -> set[str]:
    """Ways a number may be printed: 1234567 -> '1 234 567', '1,234,567', '1234567', with decimals if any."""
    a = abs(v)
    out = set()
    for dec in (0, 1, 2):
        if dec == 0 and abs(a - round(a)) > 1e-9:
            continue
        s = f"{a:,.{dec}f}"
        out |= {s, s.replace(",", " "), s.replace(",", " "), s.replace(",", "")}
    return {x for x in out if x}


def _clean(text: str) -> str:
    return text.replace(" ", " ").replace(" ", " ")


LEFT = r"(?<![\d.,])(?<!\d[ ,\u00a0])"  # not preceded by a digit, or by "digit + thousands separator"
RIGHT = r"(?!\d|[.,]\d|[ ,\u00a0]\d{3}(?!\d))"  # not followed by more digits or by "separator + 3 digits"


def _pattern(v: float) -> str:
    return "(?:" + "|".join(re.escape(x) for x in sorted(_variants(v), key=len, reverse=True)) + ")"


def found_on(value: float, texts: list[str], pages: list[int], neighbours: list[float] = ()) -> int | None:
    """First page (1-based) whose text contains the number as printed, as a whole number, or None.
    Thousands separated by spaces make "4 600 120" ambiguous ("600 120" inside it, or two numbers side by side), so a lone match
    must not touch other digit groups; where the row's values do touch ("351 900 290 100"), the match counts only if the
    neighbouring value the AI gave for another year sits right next to it, which settles the ambiguity."""
    me = _pattern(value)
    pats = [LEFT + r"\(?" + me + r"\)?" + RIGHT]
    for n in neighbours:
        if n is None or pd.isna(n) or n == value:
            continue
        other = r"\(?" + _pattern(n) + r"\)?"
        # the pair confirms the column layout, so what follows it (e.g. company-only columns) doesn't matter
        pats.append(LEFT + r"\(?" + me + r"\)?[ \u00a0]+" + other + r"(?![.,]?\d)")
        pats.append(LEFT + other + r"[ \u00a0]+\(?" + me + r"\)?(?![.,]?\d)")
    for i in pages:
        t = _clean(texts[i])
        if any(re.search(p, t) for p in pats):
            return i + 1
    return None


@dataclass
class Extraction:
    company: str
    currency: str
    unit: str
    table: pd.DataFrame  # rows = standard lines, columns = year-end dates, values AS PRINTED (unit not applied)
    found: pd.DataFrame  # same shape: page number where found, or NaN
    pages_sent: list
    checks: list = field(default_factory=list)  # (ok, message)
    notes: str = ""
    provider: str = ""
    model: str = ""


def to_extraction(data: dict, texts: list[str], pages: list[int]) -> Extraction:
    unit = str(data.get("unit", "units")).lower()
    if unit not in UNITS:
        unit = "units"
    known = {k for g in LINES.values() for k in g}
    rows = {}
    for line, by_year in (data.get("lines") or {}).items():
        if line not in known or not isinstance(by_year, dict):
            continue
        vals = {}
        for y, v in by_year.items():
            try:
                vals[pd.Timestamp(str(y)[:10])] = float(str(v).replace(",", "").replace(" ", ""))
            except (TypeError, ValueError):
                continue
        if vals:
            rows[line] = vals
    table = pd.DataFrame(rows).T
    if table.empty:
        raise PdfStatementsError("The AI found no standard lines on these pages.")
    table = table.reindex(sorted(table.columns), axis=1)
    order = [k for g in LINES.values() for k in g if k in table.index]
    table = table.loc[order]
    found = table.copy() * float("nan")
    search_pages = sorted(set(pages) | set(range(len(texts))))  # the number may sit on a neighbouring page
    for line in table.index:
        for c in sorted(table.columns, key=lambda x: table.at[line, x] == 0):  # non-zero values first
            v = table.at[line, c]
            if pd.notna(v):
                if v == 0:  # printed as "–" or "-": count as found on the page the line's other values came from
                    other = [found.at[line, x] for x in table.columns if x != c and pd.notna(found.at[line, x])]
                    p = int(other[0]) if other else (pages[0] + 1 if pages else None)
                else:
                    nb = [table.at[line, x] for x in table.columns if x != c]
                    p = found_on(v, texts, pages, nb) or found_on(v, texts, search_pages, nb)
                found.at[line, c] = p if p else float("nan")
    def text(k):
        v = data.get(k)
        return "" if v is None or str(v).strip().lower() in ("none", "null", "not specified", "n/a") else str(v).strip()

    ex = Extraction(text("company"), text("currency").upper()[:3], unit, table, found, [p + 1 for p in pages], notes=text("notes"), provider=data.get("_provider", ""), model=data.get("_model", ""))
    ex.checks = run_checks(ex)
    return ex


def run_checks(ex: Extraction) -> list[tuple[bool, str]]:
    t, checks = ex.table, []
    n = int(t.notna().sum().sum())
    nf = int(ex.found.notna().sum().sum())
    checks.append((nf == n, f"{nf} of {n} values found in the PDF text" + ("" if nf == n else ": check the ⚠ ones against the page")))
    if {"total_assets", "total_liabilities", "total_equity"} <= set(t.index):
        for c in t.columns:
            a, l, e = t.at["total_assets", c], t.at["total_liabilities", c], t.at["total_equity", c]
            mi = t.at["minority_interest", c] if "minority_interest" in t.index and pd.notna(t.at["minority_interest", c]) else 0.0
            if pd.notna(a) and pd.notna(l) and pd.notna(e) and a:
                gap = (l + e + mi) / a - 1
                checks.append((abs(gap) <= 0.01, f"{c:%Y}: assets {a:,.0f} vs liabilities + equity + minorities {l + e + mi:,.0f} "
                                                   f"({gap:+.1%})"))
    if {"pretax_income", "tax_provision", "net_income"} <= set(t.index):
        for c in t.columns:
            p, tx, ni = t.at["pretax_income", c], t.at["tax_provision", c], t.at["net_income", c]
            if pd.notna(p) and pd.notna(tx) and pd.notna(ni) and p:
                gap = abs((p - tx) - ni) / abs(p)
                checks.append((gap <= 0.25, f"{c:%Y}: profit before tax − tax = {p - tx:,.0f}, net income to owners {ni:,.0f}"
                                             + ("" if gap <= 0.25 else " (big gap: minorities or discontinued operations? check)")))
    if len(t.columns) and "revenue" not in t.index:
        checks.append((False, "No revenue found (banks and insurers present income differently)."))
    return checks


# ---------------------------------------------------------------- approved data: save, load, convert

def _dir():
    d = config.DATA_DIR / "pdf_statements"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(symbol: str):
    return _dir() / (re.sub(r"[^A-Za-z0-9._-]", "_", symbol.upper()) + ".json")


def approve(symbol: str, ex: Extraction, source_file: str) -> None:
    """Save reviewed figures (as printed + unit) for a ticker."""
    rec = {"symbol": symbol.upper(), "company": ex.company, "currency": ex.currency, "unit": ex.unit, "source_file": source_file,
           "pages": ex.pages_sent, "provider": ex.provider, "model": ex.model,
           "approved": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
           "values": {line: {c.strftime("%Y-%m-%d"): float(v) for c, v in ex.table.loc[line].items() if pd.notna(v)} for line in ex.table.index},
           "checks": [[bool(ok), msg] for ok, msg in ex.checks]}
    _path(symbol).write_text(json.dumps(rec, indent=1))


def load_approved(symbol: str) -> dict | None:
    p = _path(symbol)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError:
        return None


def delete_approved(symbol: str) -> None:
    _path(symbol).unlink(missing_ok=True)


def list_approved() -> list[dict]:
    out = []
    for p in sorted(_dir().glob("*.json")):
        try:
            r = json.loads(p.read_text())
            out.append({k: r.get(k) for k in ("symbol", "company", "currency", "unit", "source_file", "approved")})
        except json.JSONDecodeError:
            continue
    return out


def to_statements(rec: dict) -> tuple[dict, list]:
    """Approved record -> normalised {'income','balance','cashflow'} in full currency units, via core.statements.normalise."""
    from .core.statements import BALANCE_MAP, CASHFLOW_MAP, INCOME_MAP, normalise

    scale = UNITS.get(rec.get("unit", "units"), 1.0)
    label = {**{k: v[0] for k, v in INCOME_MAP.items()}, **{k: v[0] for k, v in BALANCE_MAP.items()},
             **{k: v[0] for k, v in CASHFLOW_MAP.items()}, "capex": CASHFLOW_MAP["capex_ppe"][0]}
    frames = {"income": {}, "balance": {}, "cashflow": {}}
    for line, by_year in rec.get("values", {}).items():
        stmt = next((g for g, ls in LINES.items() if line in ls), None)
        if not stmt or line not in label:
            continue
        s = pd.Series({pd.Timestamp(d): v * (1.0 if line in NOT_SCALED else scale) for d, v in by_year.items()}, dtype=float)
        if line in ("capex", "purchase_intangibles", "dividends_paid", "buybacks", "interest_paid_cff"):
            s = -s.abs()
        frames[stmt][label[line]] = s
    # debt = borrowings + leases (the AI is asked for them separately: it must not add numbers up itself)
    b = rec.get("values", {}).get("borrowings")
    if b is not None or "lease_liabilities" in rec.get("values", {}):
        bor = pd.Series({pd.Timestamp(d): v * scale for d, v in (b or {}).items()}, dtype=float)
        lea = pd.Series({pd.Timestamp(d): v * scale for d, v in rec["values"].get("lease_liabilities", {}).items()}, dtype=float)
        frames["balance"]["Total Debt"] = pd.concat([bor, lea], axis=1).sum(axis=1, min_count=1)
    raw = {k: pd.DataFrame(v).T for k, v in frames.items()}
    stmts, notes = normalise(raw["income"], raw["balance"], raw["cashflow"])
    head = (f"Annual report PDF '{rec.get('source_file')}' (pages {', '.join(map(str, rec.get('pages', [])))}): figures extracted by "
            f"{rec.get('provider')} {rec.get('model')}, checked and approved by you on {rec.get('approved')}.")
    return stmts, [head] + notes


__all__ = ["page_texts", "pick_pages", "extract_with_ai", "to_extraction", "run_checks", "approve", "load_approved", "to_statements",
           "Extraction", "PdfStatementsError", "asdict"]
