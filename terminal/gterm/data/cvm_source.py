"""Brazilian company statements from the CVM (Brazil's securities regulator): official, free, no key.

Plain English: every Brazilian listed company files audited annual statements (DFP) with the CVM, which publishes them for
all companies in one file per year at dados.cvm.gov.br, back to 2010. Brazil uses a standard chart of accounts, so the same
code means the same line for every company: 3.01 revenue, 3.05 operating profit (EBIT), 6.01 operating cash flow, etc.
Each annual file also repeats the prior year, so five files give ten years.

How the terminal uses it: for Brazilian tickers (.SA), CVM adds older years and fills gaps in Yahoo's statements (same
safeguards as the European filings). Where Yahoo's statements are in a different currency (Petrobras and Vale: dollars from
their US filings), CVM's statements in reais are used instead, so they match the share price currency.

The trading code (PETR4) is linked to the company through the CVM's own register (FCA), not by name. Consolidated statements
are used, or the company's own if it has none. Figures are in reais.
"""
from __future__ import annotations

import io
import re
import urllib.request
import zipfile
from datetime import date

import pandas as pd

from ..core import cache
from .base import DataSourceError

DFP = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/dfp_cia_aberta_{y}.zip"
FCA = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FCA/DADOS/fca_cia_aberta_{y}.zip"
UA = "GlobalEquityTerminal/1.0 (personal research tool)"
TTL = 30 * 86400
KEEP = {  # statement file -> regex of account codes kept (everything else is dropped while parsing)
    "DRE": r"^3\.\d\d(\.\d\d)?$",
    "BPA": r"^1(\.01|\.01\.01|\.01\.02|\.02\.04)?$",
    "BPP": r"^2\.\d\d(\.\d\d)?$|^2\.(01\.04\.03|02\.01\.03|01\.05\.02\.\d+|02\.02\.02\.\d+)$",
    "DFC_MI": r"^6\.(01|01\.01\.\d+|02\.\d+|03\.\d+)$",
}


def _download(url: str) -> bytes:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=120) as r:
            return r.read()
    except Exception as exc:
        if "Tunnel connection failed" in str(exc):
            raise DataSourceError("The network blocked dados.cvm.gov.br: add it to the allowed domains.") from exc
        raise DataSourceError(f"CVM download failed ({url.rsplit('/', 1)[-1]}): {exc}") from exc


def latest_year() -> int:
    t = date.today()
    return t.year - 1 if t.month >= 5 else t.year - 2  # annual statements are due by end of March


def tickers() -> dict[str, str]:
    """Trading code (PETR4) -> CNPJ (company tax id), from the CVM register."""
    hit = cache.get("cvm|tickers", 7 * 86400)
    if hit is not None:
        return hit
    for y in (date.today().year, date.today().year - 1):
        try:
            z = zipfile.ZipFile(io.BytesIO(_download(FCA.format(y=y))))
        except DataSourceError:
            continue
        name = next(n for n in z.namelist() if "valor_mobiliario" in n)
        v = pd.read_csv(z.open(name), sep=";", encoding="latin1", usecols=["CNPJ_Companhia", "Codigo_Negociacao"], dtype=str)
        out = {str(t).strip().upper(): c for t, c in zip(v["Codigo_Negociacao"], v["CNPJ_Companhia"]) if isinstance(t, str)}
        cache.put("cvm|tickers", out)
        return out
    raise DataSourceError("Couldn't load the CVM ticker register.")


def year_table(year: int) -> pd.DataFrame:
    """All companies' kept accounts for one DFP year: CNPJ, end date, code, description, value (in reais)."""
    key = f"cvm|dfp3|{year}"
    if (hit := cache.get(key, TTL if year < latest_year() + 1 else 7 * 86400)) is not None:
        return hit
    z = zipfile.ZipFile(io.BytesIO(_download(DFP.format(y=year))))
    frames = []
    for stmt, pattern in KEEP.items():
        for scope in ("con", "ind"):
            name = f"dfp_cia_aberta_{stmt}_{scope}_{year}.csv"
            if name not in z.namelist():
                continue
            df = pd.read_csv(z.open(name), sep=";", encoding="latin1", dtype={"CD_CONTA": str},
                             usecols=["CNPJ_CIA", "VERSAO", "ESCALA_MOEDA", "DT_FIM_EXERC", "CD_CONTA", "DS_CONTA", "VL_CONTA"])
            df = df[df["CD_CONTA"].str.match(pattern)]
            df = df[df["VERSAO"] == df.groupby("CNPJ_CIA")["VERSAO"].transform("max")]  # latest restatement
            df["VL"] = df["VL_CONTA"] * df["ESCALA_MOEDA"].map({"MIL": 1000.0}).fillna(1.0)
            df["scope"], df["stmt"] = scope, stmt
            frames.append(df[["CNPJ_CIA", "DT_FIM_EXERC", "CD_CONTA", "DS_CONTA", "VL", "scope", "stmt"]])
    cap = f"dfp_cia_aberta_composicao_capital_{year}.csv"
    if cap in z.namelist():  # share counts: all classes (ordinary + preferred) minus treasury shares
        c = pd.read_csv(z.open(cap), sep=";", encoding="latin1")
        c = c[c["VERSAO"] == c.groupby("CNPJ_CIA")["VERSAO"].transform("max")]
        shares = (c["QT_ACAO_TOTAL_CAP_INTEGR"] - c["QT_ACAO_TOTAL_TESOURO"].fillna(0))
        cache.put(f"cvm|shares|{year}", dict(zip(c["CNPJ_CIA"], zip(c["DT_REFER"], shares.astype(float)))))
    out = pd.concat(frames, ignore_index=True)
    # consolidated where the company files it, otherwise its individual statements
    has_con = set(out.loc[out["scope"] == "con", "CNPJ_CIA"])
    out = out[(out["scope"] == "con") | ~out["CNPJ_CIA"].isin(has_con)].drop(columns="scope")
    out["DT_FIM_EXERC"] = pd.to_datetime(out["DT_FIM_EXERC"])
    cache.put(key, out)
    return out


def _rows_to_raw(rows: pd.DataFrame) -> pd.DataFrame:
    """One company's accounts -> Yahoo-labelled raw table (columns = year-ends), ready for core.statements.normalise."""
    def code(c):
        s = rows[rows["CD_CONTA"] == c].groupby("DT_FIM_EXERC")["VL"].last()
        return s

    def matching(prefix, words, exclude=None, sign=None):
        r = rows[rows["CD_CONTA"].str.startswith(prefix) & rows["DS_CONTA"].str.lower().str.contains(words, regex=True, na=False)]
        if exclude:
            r = r[~r["DS_CONTA"].str.lower().str.contains(exclude, regex=True, na=False)]
        if sign == "neg":
            r = r[r["VL"] < 0]
        return r.groupby("DT_FIM_EXERC")["VL"].sum(min_count=1)

    def by_desc(level_re, words, exclude=None):
        r = rows[rows["CD_CONTA"].str.match(level_re) & rows["DS_CONTA"].str.lower().str.contains(words, regex=True, na=False)]
        if exclude:
            r = r[~r["DS_CONTA"].str.lower().str.contains(exclude, regex=True, na=False)]
        return r

    # Equity and profit sit at different codes for banks and insurers (e.g. equity 2.08 instead of 2.03), so find them by name.
    eq_rows = by_desc(r"^2\.\d\d$", r"^patrim[ôo]nio l[íi]quido").sort_values("CD_CONTA")
    eq_rows = eq_rows.drop_duplicates("DT_FIM_EXERC", keep="first")  # the code can change between years (Banco do Brasil)
    equity = eq_rows.set_index("DT_FIM_EXERC")["VL"]
    mi = []
    for d, c in zip(eq_rows["DT_FIM_EXERC"], eq_rows["CD_CONTA"]):
        r = by_desc(rf"^{re.escape(c)}\.\d\d$", r"n[ãa]o controlador")
        r = r[r["DT_FIM_EXERC"] == d]
        if len(r):
            mi.append((d, r["VL"].iloc[-1]))
    minority = pd.Series(dict(mi), dtype=float)

    def net_income():
        ni_rows = by_desc(r"^3\.\d\d$", r"lucro.*(?:per[íi]odo|exerc[íi]cio)|resultado l[íi]quido", exclude=r"antes|operaç")
        out = {}
        for d, g in ni_rows.groupby("DT_FIM_EXERC"):
            c = g["CD_CONTA"].max()  # the last result line of that year's income statement
            parent = rows[(rows["DT_FIM_EXERC"] == d) & rows["CD_CONTA"].str.match(rf"^{re.escape(c)}\.\d\d$")
                          & rows["DS_CONTA"].str.lower().str.contains("controladora", na=False)]
            out[d] = parent["VL"].iloc[-1] if len(parent) else g[g["CD_CONTA"] == c]["VL"].iloc[-1]
        return pd.Series(out, dtype=float)

    raw = {
        "Total Revenue": code("3.01"), "Gross Profit": code("3.03"), "Operating Income": code("3.05"),
        "Interest Expense": -code("3.06.02"), "Pretax Income": code("3.07"), "Tax Provision": -code("3.08"),
        "Net Income Common Stockholders": net_income(),
        "Total Assets": code("1"), "Current Assets": code("1.01"), "Current Liabilities": code("2.01"),
        "Total Liabilities Net Minority Interest": code("2.01").add(code("2.02"), fill_value=0),
        "Minority Interest": minority,
        "Cash Cash Equivalents And Short Term Investments": code("1.01.01").add(code("1.01.02"), fill_value=0),
        "Goodwill And Other Intangible Assets": code("1.02.04"),
        "Operating Cash Flow": code("6.01"),
        "Reconciled Depreciation": matching("6.01.01.", r"deprecia|amortiza|exaust"),
        "Capital Expenditure": matching("6.02.", r"imobilizad|intang", sign="neg"),
        "Cash Dividends Paid": matching("6.03.", r"dividend|capital pr[óo]prio|jcp", sign="neg"),
        "Repurchase Of Capital Stock": matching("6.03.", r"tesouraria|recompra", sign="neg"),
        "Interest Paid Cff": matching("6.03.", r"juros", exclude=r"capital pr[óo]prio|jcp", sign="neg"),
    }
    raw["Stockholders Equity"] = equity.sub(minority, fill_value=0) if len(equity) else equity
    other_leases = rows[rows["CD_CONTA"].str.match(r"^2\.0(1\.05\.02|2\.02\.02)\.\d+$")
                        & rows["DS_CONTA"].str.lower().str.contains("arrendamento", na=False)].groupby("DT_FIM_EXERC")["VL"].sum(min_count=1)
    leases = code("2.01.04.03").add(code("2.02.01.03"), fill_value=0).add(other_leases, fill_value=0)
    raw["Total Debt"] = code("2.01.04").add(code("2.02.01"), fill_value=0).add(other_leases, fill_value=0)
    if leases.notna().any() and (leases != 0).any():
        raw["Capital Lease Obligations"] = leases
    table = pd.DataFrame({k: v for k, v in raw.items() if len(v)}).T
    return table


def statements(ticker: str, n_reports: int = 5) -> tuple[dict, list, dict]:
    """Normalised statements for a B3 ticker (PETR4 or PETR4.SA) from `n_reports` alternate DFP years (~2 x n years)."""
    from ..core.statements import normalise

    code_ = ticker.upper().removesuffix(".SA")
    key = f"cvm|stmts3|{code_}|{n_reports}"
    if (hit := cache.get(key, TTL)) is not None:
        return hit
    cnpj = tickers().get(code_)
    if not cnpj:
        raise DataSourceError(f"{code_} isn't in the CVM register (BDRs, ETFs and funds aren't covered).")
    rows = []
    for y in range(latest_year(), latest_year() - 2 * n_reports, -2):
        try:
            t = year_table(y)
        except DataSourceError:
            continue
        rows.append(t[t["CNPJ_CIA"] == cnpj])
    rows = [r for r in rows if not r.empty]
    if not rows:
        raise DataSourceError(f"No CVM annual statements found for {code_}.")
    # newer files last, so their (restated) figures win for overlapping years
    allr = pd.concat(rows[::-1]).drop_duplicates(["DT_FIM_EXERC", "CD_CONTA", "DS_CONTA"], keep="last")
    table = _rows_to_raw(allr)
    inc_l = {"Total Revenue", "Gross Profit", "Operating Income", "Interest Expense", "Pretax Income", "Tax Provision",
             "Net Income Common Stockholders", "Reconciled Depreciation"}
    cf_l = {"Operating Cash Flow", "Capital Expenditure", "Cash Dividends Paid", "Repurchase Of Capital Stock", "Interest Paid Cff"}
    stmts, notes = normalise(table.reindex([l for l in table.index if l in inc_l]),
                             table.reindex([l for l in table.index if l not in inc_l and l not in cf_l]),
                             table.reindex([l for l in table.index if l in cf_l]))
    yrs = [c.year for c in stmts["income"].columns] or [c.year for c in table.columns]
    sh = None
    for y in range(latest_year(), latest_year() - 2 * n_reports, -2):
        got = (cache.get(f"cvm|shares|{y}", 10 * 365 * 86400) or {}).get(cnpj)
        if got and got[1] > 0:
            sh = got
            break
    res = (stmts, notes, {"years": (min(yrs), max(yrs)), "cnpj": cnpj, "shares": sh})
    cache.put(key, res)
    return res
