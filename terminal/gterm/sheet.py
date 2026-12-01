"""Spreadsheet engine: Excel-style formulas, including functions that pull live data from the terminal.

Plain English: a cell holds a number, text, or a formula starting with "=". Formulas can use
- cell references (A1, B12) and ranges (A1:A10), + - * / ^ and comparisons (=, <>, <, >, <=, >=);
- SUM, AVERAGE, MIN, MAX, COUNT, ABS, ROUND, IF, AND, OR;
- live data: PRICE, CHANGE, NAME, CCY, RETURN, VOL, FX, PE, EVEBITDA, PB, MCAP, DCF, UPSIDE, QUALITY, MACRO, RATE.

Formulas are checked against an allow-list before running, so a cell can't execute arbitrary code.
Errors show in the cell as "#ERR: ...", and circular references as "#CYCLE".
Sheets are saved in data/sheets/ as JSON.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import numpy as np

from .core import config

CELL = re.compile(r"\$?([A-Z]{1,2})\$?([1-9][0-9]{0,3})")
TOKEN = re.compile(r'"[^"]*"|\$?[A-Z]{1,2}\$?[1-9][0-9]{0,3}(?::\$?[A-Z]{1,2}\$?[1-9][0-9]{0,3})?|<>|<=|>=|[A-Za-z_][A-Za-z0-9_]*|.', re.S)


class SheetError(Exception):
    pass


def col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def col_letters(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def expand_range(a: str, b: str) -> list[str]:
    ma, mb = CELL.fullmatch(a), CELL.fullmatch(b)
    if not ma or not mb:
        raise SheetError(f"Bad range {a}:{b}")
    c1, c2 = sorted((col_index(ma.group(1)), col_index(mb.group(1))))
    r1, r2 = sorted((int(ma.group(2)), int(mb.group(2))))
    return [f"{col_letters(c)}{r}" for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]


def translate(formula: str) -> str:
    """Excel-style expression -> restricted Python expression (strings left untouched)."""
    out = []
    for tok in TOKEN.findall(formula):
        if tok.startswith('"'):
            out.append(repr(tok[1:-1]))
        elif ":" in tok and CELL.match(tok):
            a, b = tok.replace("$", "").split(":")
            out.append(f"_range({a!r},{b!r})")
        elif CELL.fullmatch(tok):
            out.append(f"_cell({tok.replace('$', '')!r})")
        elif tok == "<>":
            out.append("!=")
        elif tok == "^":
            out.append("**")
        elif tok == "=":
            out.append("==")
        elif tok == "&":
            out.append("+")  # Excel text join
        else:
            out.append(tok)
    return "".join(out)


ALLOWED_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Compare, ast.Call, ast.Name, ast.Load, ast.Constant,
                 ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.USub, ast.UAdd,
                 ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)


def check(expr: str, allowed_names: set) -> ast.AST:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise SheetError("formula syntax") from exc
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_NODES):
            raise SheetError(f"not allowed: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id not in allowed_names:
            raise SheetError(f"unknown name {node.id}")
        if isinstance(node, ast.Call) and not isinstance(node.func, ast.Name):
            raise SheetError("only plain function calls")
    return tree


def _flat(args):
    for a in args:
        if isinstance(a, (list, tuple)):
            yield from _flat(a)
        else:
            yield a


def _nums(args):
    return [float(x) for x in _flat(args) if isinstance(x, (int, float, np.floating)) and not isinstance(x, bool) and x == x]


BASIC = {
    "SUM": lambda *a: sum(_nums(a)),
    "AVERAGE": lambda *a: (sum(_nums(a)) / len(_nums(a))) if _nums(a) else SheetError("no numbers"),
    "MIN": lambda *a: min(_nums(a)),
    "MAX": lambda *a: max(_nums(a)),
    "COUNT": lambda *a: len(_nums(a)),
    "ABS": abs,
    "ROUND": lambda x, n=0: round(float(x), int(n)),
    "IF": lambda c, a=True, b=False: a if c else b,
    "AND": lambda *a: all(_flat(a)),
    "OR": lambda *a: any(_flat(a)),
    "TRUE": True,
    "FALSE": False,
}


def data_functions() -> dict:
    """Live-data functions. Imported lazily so the engine itself has no data dependencies."""
    from .ai import tools
    from .core import fx as fxm
    from .data import registry

    memo: dict = {}

    def cached(key, fn):
        if key not in memo:
            memo[key] = fn()
        return memo[key]

    def tool(name, **kw):
        out = cached((name, tuple(sorted(kw.items()))), lambda: tools.execute(name, kw))
        if "error" in out:
            raise SheetError(out["error"][:60])
        return out

    def ks(sym):
        return cached(("ks", sym), lambda: registry.key_stats(str(sym)))

    return {
        "PRICE": lambda s: tool("get_quote", symbol=str(s))["price"],
        "CHANGE": lambda s: tool("get_quote", symbol=str(s))["change_pct"] / 100,
        "NAME": lambda s: tool("get_quote", symbol=str(s))["name"],
        "CCY": lambda s: tool("get_quote", symbol=str(s))["currency"],
        "RETURN": lambda s, p="1y": tool("get_price_performance", symbol=str(s), period=str(p))["total_return"],
        "VOL": lambda s, p="1y": tool("get_price_performance", symbol=str(s), period=str(p))["annualised_volatility"],
        "FX": lambda a, b: cached(("fx", a, b), lambda: fxm.latest_rate(str(a), str(b))[0]),
        "PE": lambda s: ks(s).pe,
        "EVEBITDA": lambda s: ks(s).ev_ebitda,
        "PB": lambda s: ks(s).pb,
        "MCAP": lambda s: ks(s).market_cap,
        "DCF": lambda s: tool("run_dcf", symbol=str(s))["value_per_share"],
        "UPSIDE": lambda s: tool("run_dcf", symbol=str(s))["upside"],
        "QUALITY": lambda s: tool("get_quality_score", symbol=str(s))["overall_0_100"],
        "MACRO": lambda ind, c, src="World Bank": list(tool("get_macro_indicator", indicator=str(ind), country=str(c), source=str(src))["values"].values())[-1],
        "RATE": lambda bank: tool("get_policy_rate", bank=str(bank))["level_pct"],
    }


def literal(raw: str):
    s = str(raw).strip()
    if s == "":
        return None
    try:
        return float(s.replace(",", "")) if not s.startswith("0x") else s
    except ValueError:
        return s


def evaluate(grid: dict[str, str], functions: dict | None = None) -> dict[str, object]:
    """grid: {"A1": "AAPL", "B1": "=PRICE(A1)"} -> computed values (errors as '#ERR: …' / '#CYCLE')."""
    funcs = {**BASIC, **(functions or {})}
    values: dict[str, object] = {}
    visiting: set[str] = set()
    names = set(funcs) | {"_cell", "_range"}

    def get(ref: str):
        ref = ref.upper()
        if ref in values:
            return values[ref]
        raw = grid.get(ref, "")
        if not str(raw).startswith("="):
            values[ref] = literal(raw)
            return values[ref]
        if ref in visiting:
            raise SheetError("#CYCLE")
        visiting.add(ref)
        try:
            expr = translate(str(raw)[1:])
            tree = check(expr, names)
            result = eval(compile(tree, "<cell>", "eval"), {"__builtins__": {}},
                          {**funcs, "_cell": cell_value, "_range": lambda a, b: [cell_value(r) for r in expand_range(a, b)]})
            if isinstance(result, SheetError):
                raise result
            if isinstance(result, str) and result.startswith("#"):
                raise SheetError(result)
            values[ref] = result
        except SheetError as exc:
            msg = str(exc)
            values[ref] = msg if msg.startswith("#") else f"#ERR: {msg}"
        except ZeroDivisionError:
            values[ref] = "#ERR: divide by zero"
        except Exception as exc:  # bad arguments, missing data…
            values[ref] = f"#ERR: {type(exc).__name__}: {str(exc)[:50]}"
        finally:
            visiting.discard(ref)
        return values[ref]

    def cell_value(ref):
        v = get(ref)
        if isinstance(v, str) and v.startswith("#"):
            raise SheetError(v if v == "#CYCLE" else f"depends on {ref} ({v})")
        return v if v is not None else 0.0

    for ref in grid:
        if grid[ref] not in (None, ""):
            get(ref)
    return values


# ---------------------------------------------------------------- grids <-> tables, storage

def to_grid(rows: list[list]) -> dict[str, str]:
    grid = {}
    for r, row in enumerate(rows, 1):
        for c, v in enumerate(row, 1):
            if v is not None and str(v) != "" and str(v) != "nan" and str(v) != "None":
                grid[f"{col_letters(c)}{r}"] = str(v)
    return grid


def from_grid(grid: dict, n_rows: int, n_cols: int) -> list[list]:
    return [[grid.get(f"{col_letters(c)}{r}", "") for c in range(1, n_cols + 1)] for r in range(1, n_rows + 1)]


def _dir() -> Path:
    d = config.DATA_DIR / "sheets"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_sheets() -> dict:
    out = {"Example: valuation screen": EXAMPLE}
    for p in sorted(_dir().glob("*.json")):
        try:
            out[p.stem] = json.loads(p.read_text())
        except json.JSONDecodeError:
            pass
    return out


def save_sheet(name: str, grid: dict) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip()).strip("_")[:60] or "sheet"
    p = _dir() / f"{safe}.json"
    p.write_text(json.dumps(grid, indent=1))
    return p


def delete_sheet(name: str) -> None:
    (_dir() / f"{name}.json").unlink(missing_ok=True)


EXAMPLE = to_grid([
    ["Ticker", "Name", "Price", "Ccy", "Day %", "P/E", "DCF value", "Upside", "Quality", "Verdict"],
    *[[t, f"=NAME(A{r})", f"=PRICE(A{r})", f"=CCY(A{r})", f"=CHANGE(A{r})", f"=PE(A{r})", f"=DCF(A{r})", f"=UPSIDE(A{r})",
       f"=QUALITY(A{r})", f'=IF(AND(H{r}>0.1,I{r}>=70),"look closer","")']
      for r, t in enumerate(["AAPL", "MSFT", "SAP.DE", "ASML.AS", "SHEL.L"], 2)],
    [],
    ["Average upside", "", "", "", "", "", "", "=AVERAGE(H2:H6)", "=AVERAGE(I2:I6)"],
    ["EUR/ZAR", "=FX(\"EUR\",\"ZAR\")"],
])
