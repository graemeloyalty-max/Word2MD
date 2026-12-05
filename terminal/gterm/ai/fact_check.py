"""Number check: is every figure in an AI answer actually in the data the terminal's tools returned?

Plain English: an instruction like "never invent numbers" usually holds, but nothing forces it. This check doesn't rely on the
AI behaving. It collects every number from the tool results behind the answer (quotes, statements, DCF, screeners…), then reads
every figure in the answer and looks for it there, allowing for the ways people write numbers:
- rounding to the decimals shown (32.14bn written as 32.1bn),
- units: bn / m / k / tn (32.1bn matches 32,140,000,000), % (8.0% matches 0.0796 or 7.96), x (4.8x matches 4.8167).

Each figure ends up as one of:
- ✅ found in your data;
- 📰 from a headline: only found in news results, which are news, not data;
- 🧮 calculated: not in the data, but the AI showed its working "(calculated: …)" as it's told to;
- 📚 background: labelled "(background, not from your data)" by the AI;
- ⚠ not in your data: unlabelled, so it may be from the AI's memory or made up. These are marked ⚠ in the answer.

The inputs inside Claude's "(calculated: …)" working are checked too, so a calculation can't launder an invented number.

Not checked (too ambiguous to be useful): years and dates, plain counts up to 12 ("3 tests", list numbers), periods
("10-year", "52-week"), and numbers already in your question.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

SCALE = {"tn": 1e12, "trillion": 1e12, "bn": 1e9, "billion": 1e9, "b": 1e9, "m": 1e6, "mn": 1e6, "mln": 1e6, "million": 1e6,
         "k": 1e3, "thousand": 1e3}
UNITS = r"%|x|×|bn|billion|tn|trillion|mn|mln|million|thousand|pp|bps|bp|b|m|k"
NUM = re.compile(rf"(?<![\w.])([-−–]?)(\d{{1,3}}(?:,\d{{3}})+|\d+)(\.\d+)?(\s?(?:{UNITS}))?(?![A-Za-z0-9])", re.I)
PERIOD_AFTER = re.compile(r"^[-\s]?(?:year|yr|month|week|day|quarter|y\b|yrs\b|years\b|months\b|weeks\b|days\b)", re.I)
DATE = re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b")
CITATION = re.compile(r"\[[^\]\n]{0,80}\]")  # [yfinance, 2026-12-04]
CALC = re.compile(r"\(calculated[:\s]", re.I)
BACKGROUND = re.compile(r"\(background", re.I)


@dataclass
class Figure:
    text: str
    start: int
    end: int
    status: str  # found | news | calculated | background | missing
    context: str = ""
    tool: str = ""  # where it was found


@dataclass
class CheckResult:
    figures: list = field(default_factory=list)
    tool_calls: int = 0

    def count(self, status: str) -> int:
        return sum(1 for f in self.figures if f.status == status)

    @property
    def missing(self) -> list:
        return [f for f in self.figures if f.status == "missing"]

    def summary(self) -> str:
        n = len(self.figures)
        if not n:
            return "No figures to check."
        if not self.tool_calls:
            return f"⚠ Claude called none of the terminal's tools: none of the {n} figures come from your data."
        parts = [f"✅ {self.count('found')} of {n} figures match the terminal's tool results"]
        if self.count("news"):
            parts.append(f"📰 {self.count('news')} only in news headlines")
        if self.count("calculated"):
            parts.append(f"🧮 {self.count('calculated')} calculated by Claude (working shown)")
        if self.count("background"):
            parts.append(f"📚 {self.count('background')} labelled as background")
        if self.missing:
            parts.append(f"⚠ {len(self.missing)} not found in your data (marked ⚠ in the answer)")
        return " · ".join(parts) + "."

    def to_markdown(self) -> str:
        lines = ["## Number check", "", self.summary()]
        shown = [f for f in self.figures if f.status != "found"]
        if shown:
            label = {"missing": "⚠ not in your data", "news": "📰 headline only", "calculated": "🧮 calculated",
                     "background": "📚 background"}
            lines += ["", "| Figure | Where | Status |", "|---|---|---|"]
            lines += [f"| {f.text} | …{f.context.replace('|', '/')}… | {label[f.status]} |" for f in shown]
        lines += ["", "_Automatic check: every figure in the answer was looked up in the data the terminal's tools returned "
                      "(allowing for rounding and units). ⚠ figures may come from Claude's memory or be wrong: verify them._"]
        return "\n".join(lines)


# ---------------------------------------------------------------- numbers in the tool results
# text fields that describe a rule, not the company ("ROE ≥ 15%"): their numbers aren't data
NOT_DATA_KEYS = {"threshold", "why", "description", "help", "test", "source", "as_of", "risk_free_source", "notes", "note"}


def _walk(obj, out: list) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        if obj == obj:
            out.append(float(obj))
    elif isinstance(obj, str):
        obj = DATE.sub(" ", re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", " ", obj))  # dates and times aren't figures
        for m in NUM.finditer(obj):
            v = _value(m)
            if v is not None:
                out.append(v[0] * (SCALE.get(v[1], 1.0)))
                if v[1] in SCALE:
                    out.append(v[0])
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() not in NOT_DATA_KEYS:
                _walk(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _walk(v, out)


NEWS_TOOLS = {"search_news"}


def data_numbers(steps: list, news: bool = False) -> list[float]:
    """Numbers in the data tools' results (news=False) or in the news tool's results (news=True)."""
    out: list = []
    for s in steps:
        if (s.get("tool") in NEWS_TOOLS) != news:
            continue
        nums: list[float] = []
        _walk(s.get("result"), nums)
        _walk(s.get("args"), nums)  # numbers Claude passed in (a ticker's DCF growth rate) are its own choice, but visible
        out += [(v, s.get("tool") or "tool") for v in nums]
    return out


# ---------------------------------------------------------------- numbers in the answer
def _value(m: re.Match) -> tuple[float, str, int] | None:
    sign, whole, dec, unit = m.group(1), m.group(2), m.group(3) or "", (m.group(4) or "").strip().lower()
    try:
        v = float(whole.replace(",", "") + dec)
    except ValueError:
        return None
    return (-v if sign else v), unit, max(len(dec) - 1, 0)


def _matches(v: float, unit: str, decimals: int, data: list) -> str | None:
    """Name of the tool whose result holds this figure, or None."""
    tol = 0.5 * 10 ** -decimals
    if unit in ("%", "pp"):
        cands = lambda d: (d * 100, d)  # noqa: E731  fraction or already in percent
    elif unit in ("bp", "bps"):
        cands = lambda d: (d * 10000, d * 100, d)  # noqa: E731
    elif unit in SCALE:
        s = SCALE[unit]
        cands = lambda d: (d / s,)  # noqa: E731  raw value (text such as "€32.1bn" in a result is stored scaled too)
    elif unit in ("x", "×"):
        cands = lambda d: (d,)  # noqa: E731
    else:  # plain number: as is, or a raw value shown in thousands / millions / billions (tables with a unit header)
        cands = lambda d: (d, d / 1e3, d / 1e6, d / 1e9, d * 100)  # noqa: E731
    for d, tool in data:
        for c in cands(d):
            cc = abs(c)
            if abs(abs(v) - cc) <= tol * 1.0001 + cc * 1e-9:
                return tool
    return None


def _skip(text: str, m: re.Match, v: tuple, question_numbers: set) -> bool:
    val, unit, dec = v
    after = text[m.end():m.end() + 10]
    if PERIOD_AFTER.match(after):
        return True
    if not unit and dec == 0 and float(val).is_integer():
        if 1900 <= abs(val) <= 2100 or abs(val) <= 12:
            return True
    if text[max(m.start() - 1, 0):m.start()] in ("Q", "H", "#"):
        return True
    return round(abs(val), 6) in question_numbers


SENTENCE_END = re.compile(r"(?<!\d)[.!?](?=\s|$)|\n")


def _sentence_tail(text: str, pos: int) -> str:
    """From a figure to the end of its sentence, plus a label placed just after the full stop."""
    m = SENTENCE_END.search(text, pos)
    end = m.end() if m else len(text)
    return text[pos:end] + text[end:end + 40] if text[end:end + 40].lstrip().startswith("(") else text[pos:end]


def check(answer: str, steps: list, question: str = "") -> CheckResult:
    data, news = data_numbers(steps), data_numbers(steps, news=True)
    qnums = {round(abs(_value(m)[0]), 6) for m in NUM.finditer(question) if _value(m)}
    # blank out dates and citations (same length, so positions still line up with the answer)
    masked = answer
    for rx in (DATE, CITATION):
        masked = rx.sub(lambda mm: " " * len(mm.group(0)), masked)
    res = CheckResult(tool_calls=len(steps))
    for m in NUM.finditer(masked):
        v = _value(m)
        if v is None or _skip(masked, m, v, qnums):
            continue
        line_start = answer.rfind("\n", 0, m.start()) + 1
        line_end = answer.find("\n", m.end())
        tail = answer[m.end():line_end if line_end != -1 else len(answer)]
        tool = ""
        if BACKGROUND.search(_sentence_tail(answer, m.end())):
            status = "background"  # Claude's own label wins: it says this isn't from the data
        elif tool := (_matches(v[0], v[1], v[2], data) or ""):
            status = "found"
        elif news and (tool := (_matches(v[0], v[1], v[2], news) or "")):
            status = "news"
        elif CALC.search(tail[:160]):
            status = "calculated"
        else:
            status = "missing"
        ctx = answer[max(m.start() - 40, line_start):min(m.end() + 30, len(answer))].replace("\n", " ").strip()
        res.figures.append(Figure(m.group(0).strip(), m.start(), m.end(), status, ctx, tool))
    return res


def annotate(answer: str, result: CheckResult) -> str:
    """The answer with ⚠ after each figure not found in the data (and not labelled by Claude), 📰 after headline-only ones."""
    out = answer
    marks = {"missing": " ⚠", "news": " 📰"}
    for f in sorted([f for f in result.figures if f.status in marks], key=lambda f: f.start, reverse=True):
        out = out[:f.end] + marks[f.status] + out[f.end:]
    return out


def to_dict(result: CheckResult) -> dict:
    return {"summary": result.summary(), "tool_calls": result.tool_calls,
            "figures": [{"text": f.text, "status": f.status, "context": f.context, "tool": f.tool} for f in result.figures]}


def from_dict(d: dict) -> CheckResult:
    r = CheckResult(tool_calls=d.get("tool_calls", 0))
    r.figures = [Figure(x["text"], 0, 0, x["status"], x.get("context", ""), x.get("tool", "")) for x in d.get("figures", [])]
    return r


if __name__ == "__main__":  # quick manual test: python -m gterm.ai.fact_check
    demo = check("VW trades at 4.8x earnings with an 8.0% yield and a €32.1bn market cap; margins were 12% in 2019.",
                 [{"result": {"pe": 4.8167, "dividend_yield": 0.0796, "market_cap": 32.14e9}}])
    print(json.dumps(to_dict(demo), indent=1))
