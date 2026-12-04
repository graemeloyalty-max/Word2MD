"""Data checks and debt rules that stop a wrong number from looking like a bargain.

Plain English:
- **Outlier flags.** A P/E below 3, a dividend yield above 15% or a price-to-book below 0.1 is almost never real; it's usually
  a data problem: one share class counted instead of all of them (VW), figures in the wrong currency or unit, parent-only
  accounts instead of the group's, or a one-off gain inflating profit. Any of these triggers a "check the data" warning.
- **Banks and insurers.** Debt and deposits are their raw material, not financing, so debt/equity, net cash, "years to repay
  debt", interest cover and cash conversion say nothing about them: those tests are left out (n/a).
- **Car makers and machinery makers with a finance arm** (VW Financial Services, BMW Bank, Mercedes Mobility, Toyota
  Financial, Ford Credit, John Deere Financial, Cat Financial…). Their group balance sheet includes the finance arm's
  borrowing, which funds customer car loans and leases (VW: most of its ~€196bn group debt). Read as ordinary debt it makes
  a cash-rich car maker look dangerously indebted. Debt tests use the *industrial* (automotive) net cash or net debt the
  company reports in its annual report ("Automotive Division net liquidity" at VW, "Industrial net financial position" at
  Stellantis), which you enter once per company; until then they're shown as n/a rather than wrong.
"""
from __future__ import annotations

from datetime import date

from ..core import config

FINANCIAL_SECTORS = {"Financial Services"}
FINANCIAL_INDUSTRIES = {"Banks - Diversified", "Banks - Regional", "Insurance - Diversified", "Insurance - Life",
                        "Insurance - Property & Casualty", "Insurance - Reinsurance", "Insurance - Specialty",
                        "Insurance Brokers", "Mortgage Finance", "Credit Services", "Capital Markets"}
CAPTIVE_INDUSTRIES = {"Auto Manufacturers", "Farm & Heavy Construction Machinery", "Recreational Vehicles"}
# companies whose finance arm is big enough to matter though Yahoo files them elsewhere
CAPTIVE_SYMBOLS = {"CNHI", "CNH", "DE", "CAT", "PCAR", "HOG", "AGCO", "DTG.DE", "8TRA.DE", "VOLV-B.ST", "VOLV-A.ST"}

LIMITS = {"pe_min": 3.0, "div_yield_max": 0.15, "pb_min": 0.1}


def outlier_flags(pe: float | None = None, div_yield: float | None = None, pb: float | None = None) -> list[str]:
    """Plain-English warnings for numbers that are usually data errors (empty list = nothing odd)."""
    ok = lambda x: x is not None and x == x  # noqa: E731  (not None, not NaN)
    out = []
    if ok(pe) and 0 < pe < LIMITS["pe_min"]:
        out.append(f"P/E {pe:.1f} is below 3")
    if ok(div_yield) and div_yield > LIMITS["div_yield_max"]:
        out.append(f"dividend yield {div_yield:.1%} is above 15%")
    if ok(pb) and 0 < pb < LIMITS["pb_min"]:
        out.append(f"P/B {pb:.2f} is below 0.1")
    return out


def outlier_message(flags: list[str]) -> str:
    return ("Check the data: " + "; ".join(flags) + ". Numbers like these are usually a data error, not a bargain: only one "
            "share class counted, figures in the wrong currency or unit (pence vs pounds, thousands vs millions), parent-only "
            "accounts instead of the group's, or a one-off gain inflating profit. Compare with the annual report before relying on it.")


CAPTIVE_MIN_DEBT_TO_ASSETS = 0.25


def debt_basis(sector: str, industry: str, symbol: str = "", debt_to_assets: float | None = None) -> str:
    """'financial' (bank/insurer: no debt ratios), 'captive' (industrial with a finance arm) or 'normal'.
    A car or machinery maker counts as 'captive' when its group debt is at least 25% of total assets (a finance arm's loan
    book does that: VW 30%, Ford 55%); a lightly indebted one (Tesla, Porsche SE the holding company) keeps normal debt tests."""
    if sector in FINANCIAL_SECTORS or industry in FINANCIAL_INDUSTRIES:
        return "financial"
    if symbol.upper() in CAPTIVE_SYMBOLS:
        return "captive"
    if industry in CAPTIVE_INDUSTRIES:
        if debt_to_assets is None or debt_to_assets != debt_to_assets or debt_to_assets >= CAPTIVE_MIN_DEBT_TO_ASSETS:
            return "captive"
    return "normal"


DEBT_NOTE = {
    "financial": "Bank/insurer: debt and deposits are its raw material, so debt ratios, net cash and interest cover are left out.",
    "captive": "This company has a finance arm (car loans and leases funded by borrowing). Its group debt mostly belongs to that "
               "arm, so debt tests use the industrial net cash/debt from the annual report. Enter it below to include them.",
}


# ---------------------------------------------------------------- industrial net cash, entered by you
def industrial_net_cash(symbol: str) -> dict | None:
    """{'value': net cash (+) or net debt (−) in the statement currency, 'as_of', 'note'} or None."""
    return (config.load_settings().get("industrial_net_cash") or {}).get(symbol.upper())


def set_industrial_net_cash(symbol: str, value: float | None, as_of: str = "", note: str = "") -> None:
    s = config.load_settings()
    d = dict(s.get("industrial_net_cash") or {})
    if value is None:
        d.pop(symbol.upper(), None)
    else:
        d[symbol.upper()] = {"value": float(value), "as_of": as_of or date.today().isoformat(), "note": note}
    config.save_settings({"industrial_net_cash": d})


def debt_for_ratios(basis: str, symbol: str, total_debt: float, cash: float) -> tuple[float | None, float | None, str]:
    """(debt, cash) to use in debt tests, or (None, None) when they shouldn't be computed; plus a note."""
    if basis == "financial":
        return None, None, DEBT_NOTE["financial"]
    if basis == "captive":
        rec = industrial_net_cash(symbol)
        if not rec:
            return None, None, DEBT_NOTE["captive"]
        v = rec["value"]
        return max(-v, 0.0), max(v, 0.0), (f"Debt tests use the industrial net {'cash' if v >= 0 else 'debt'} you entered "
                                            f"({abs(v) / 1e9:,.1f}bn, {rec['as_of']}), not the group debt that includes the finance arm.")
    return total_debt, cash, ""
