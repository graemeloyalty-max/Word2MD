"""Investor lenses: a company seen the way Peter Lynch and Warren Buffett describe looking at one.

Plain English: both men published their tests. This module applies them to the terminal's normalised statements and the
current share price, and shows each number next to its threshold. The thresholds are the ones they wrote about (or the
common reading of them); they're rules of thumb, not laws, and every input is visible so you can disagree.

**Peter Lynch** (One Up on Wall Street, Beating the Street)
- Sort the company into one of six categories first, because each is judged differently: slow grower (earnings growth under
  5%), stalwart (5-12%), fast grower (15%+, the "tenbaggers"), cyclical (earnings swing with the economy), turnaround (back from
  losses), asset play (worth more in assets than the share price shows).
- PEG = P/E ÷ annual earnings growth (%): about 1 is fair, 0.5 is attractive, 2 is expensive.
- Dividend-adjusted: (growth % + dividend yield %) ÷ P/E: under 1 poor, 1.5 okay, 2 or more very good.
- Low debt (debt/equity), net cash per share compared with the price, and steady (not erratic) earnings growth.

**Warren Buffett** (Berkshire Hathaway letters)
- Return on equity of 15%+ most years, earned without heavy debt.
- Durable competitive advantage, seen as high and stable margins.
- Owner earnings = net income + depreciation & amortisation − capital expenditure: the cash an owner could take out.
- Debt the company could repay from about 3-4 years of earnings; comfortable interest cover.
- The "$1 test": each dollar of profit kept in the business should create at least a dollar of market value.
- Price: owner earnings as a yield on the market value should beat the government bond yield; a conservative intrinsic value
  (owner earnings grown modestly for 10 years, discounted at the bond yield plus a premium) should exceed the price by a margin
  of safety.

Research, not investment advice.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..core.statements import latest, series
from . import sanity

CYCLICAL_SECTORS = {"Basic Materials", "Energy", "Industrials", "Consumer Cyclical", "Real Estate"}
# Lynch's cyclicals are defined by the industry (autos, airlines, steel, chemicals…), whatever the recent earnings did
CYCLICAL_INDUSTRIES = {"Auto Manufacturers", "Auto Parts", "Airlines", "Steel", "Aluminum", "Chemicals", "Specialty Chemicals",
                       "Copper", "Other Industrial Metals & Mining", "Oil & Gas Integrated", "Oil & Gas E&P", "Oil & Gas Refining & Marketing",
                       "Oil & Gas Equipment & Services", "Paper & Paper Products", "Building Materials", "Farm & Heavy Construction Machinery",
                       "Marine Shipping", "Semiconductor Equipment & Materials", "Coking Coal", "Thermal Coal", "Lumber & Wood Production",
                       "Residential Construction", "Recreational Vehicles", "Trucking"}


@dataclass
class Check:
    name: str
    value: str
    threshold: str
    passed: bool | None  # None = not enough data
    why: str


@dataclass
class LensResult:
    metrics: dict
    lynch_category: str
    lynch_category_reason: str
    lynch: list = field(default_factory=list)
    buffett: list = field(default_factory=list)
    intrinsic: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    data_flags: list = field(default_factory=list)  # outliers that usually mean a data error (sanity.outlier_flags)

    def score(self, which: str) -> tuple[int, int]:
        checks = self.lynch if which == "lynch" else self.buffett
        known = [c for c in checks if c.passed is not None]
        return sum(1 for c in known if c.passed), len(known)


def _cagr(s: pd.Series) -> float:
    s = s.dropna()
    if len(s) < 2 or s.iloc[0] <= 0 or s.iloc[-1] <= 0:
        return float("nan")
    years = max((s.index[-1] - s.index[0]).days / 365.25, 1)
    return float((s.iloc[-1] / s.iloc[0]) ** (1 / years) - 1)


def _fmt(x, kind="pct"):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "n/a"
    return {"pct": f"{x:.1%}", "x": f"{x:.2f}", "x1": f"{x:.1f}x", "yrs": f"{x:.1f} years"}[kind]


def metrics(stmts: dict, price_fin: float, shares: float, sector: str = "", industry: str = "", symbol: str = "",
            dividend_yield: float = float("nan"), ttm_net_income: float = float("nan")) -> dict:
    """Everything both lenses need, in the statements' currency (price_fin = share price converted to that currency).
    dividend_yield: per-share yield from the data provider, preferred over cash dividends ÷ market cap (which also counts
    dividends paid to minority holders of subsidiaries and hybrid-bond coupons)."""
    inc, bal, cf = stmts["income"], stmts["balance"], stmts["cashflow"]
    ni, rev = series(inc, "net_income"), series(inc, "revenue")
    eq, debt, cash = series(bal, "total_equity"), latest(bal, "total_debt", 0.0), latest(bal, "cash", 0.0)
    debt = 0.0 if debt != debt else debt
    cash = 0.0 if cash != cash else cash
    assets = latest(bal, "total_assets")
    basis = sanity.debt_basis(sector, industry, symbol, debt / assets if assets and assets == assets and assets > 0 else None)
    r_debt, r_cash, debt_note = sanity.debt_for_ratios(basis, symbol, debt, cash)  # None = debt tests don't apply
    dep, capex = series(inc, "depreciation"), series(cf, "capex")
    eps = series(inc, "diluted_eps")
    mcap = price_fin * shares if price_fin and shares else float("nan")

    # earnings growth: EPS if there's enough of it, else net income (both annualised, first to last positive year)
    g_src = eps if len(eps.dropna()) >= 3 else ni
    growth = _cagr(g_src.tail(6))
    yoy = g_src.pct_change().dropna()
    ni_last = float(ni.iloc[-1]) if len(ni) else float("nan")
    pe = mcap / ni_last if ni_last and ni_last > 0 else float("nan")
    divs = abs(latest(cf, "dividends_paid", 0.0)) if latest(cf, "dividends_paid", 0.0) == latest(cf, "dividends_paid", 0.0) else 0.0
    if dividend_yield == dividend_yield and dividend_yield is not None:
        div_yield, div_basis = float(dividend_yield), "dividend per share ÷ price"
    else:
        div_yield, div_basis = (divs / mcap if mcap and mcap > 0 else float("nan")), "cash dividends paid ÷ market cap"

    roe = (ni / eq.reindex(ni.index)).dropna() if len(eq) else pd.Series(dtype=float)
    roe = roe[np.isfinite(roe)]
    op_margin = series(inc, "operating_margin")
    gross_margin = (series(inc, "gross_profit") / rev).dropna() if len(rev) else pd.Series(dtype=float)
    owner = (ni + dep.reindex(ni.index).fillna(0) + capex.reindex(ni.index).fillna(0)).dropna()  # capex is negative
    ocf = series(cf, "operating_cash_flow")
    ebit, interest = latest(inc, "operating_income"), latest(inc, "interest_expense")
    financial = basis == "financial"
    pb = mcap / float(eq.iloc[-1]) if len(eq) and eq.iloc[-1] > 0 and mcap == mcap else float("nan")
    # direction of earnings and margins (cyclicals: a low P/E on falling earnings is a warning, not a bargain)
    ni_change = float(ni.iloc[-1] / ni.iloc[-2] - 1) if len(ni) >= 2 and ni.iloc[-2] > 0 else float("nan")
    peak = float(ni.tail(6).max()) if len(ni) else float("nan")
    ni_vs_peak = ni_last / peak if peak and peak > 0 and ni_last == ni_last else float("nan")
    om = op_margin.dropna()
    margin_change = float(om.iloc[-1] - om.iloc[-4:-1].mean()) if len(om) >= 3 else float("nan")
    return {
        "market_cap": mcap, "net_income": ni_last, "revenue_growth": _cagr(rev.tail(6)), "earnings_growth": growth,
        "earnings_growth_basis": "EPS" if g_src is eps else "net income", "years": len(ni),
        "earnings_volatility": float(yoy.std()) if len(yoy) >= 2 else float("nan"),
        "loss_years": int((ni < 0).sum()), "latest_is_profit": bool(ni_last > 0) if ni_last == ni_last else False,
        "pe": pe, "div_yield": div_yield, "div_yield_basis": div_basis,
        "pe_ttm": mcap / ttm_net_income if ttm_net_income == ttm_net_income and ttm_net_income and ttm_net_income > 0 else float("nan"),
        "ttm_net_income": ttm_net_income,
        "debt_basis": basis, "debt_note": debt_note,
        "debt_equity": r_debt / float(eq.iloc[-1]) if r_debt is not None and len(eq) and eq.iloc[-1] > 0 else float("nan"),
        "net_cash_per_share": (r_cash - r_debt) / shares if r_debt is not None and shares else float("nan"), "price": price_fin,
        "pb": pb, "ni_change": ni_change, "ni_vs_peak": ni_vs_peak, "margin_change": margin_change,
        "op_margin_last": float(om.iloc[-1]) if len(om) else float("nan"),
        "roe_series": roe, "roe_avg": float(roe.mean()) if len(roe) else float("nan"),
        "roe_years_above_15": int((roe >= 0.15).sum()), "roe_years": len(roe),
        "op_margin_avg": float(op_margin.mean()) if len(op_margin) else float("nan"),
        "op_margin_std": float(op_margin.std()) if len(op_margin) >= 3 else float("nan"),
        "gross_margin_avg": float(gross_margin.mean()) if len(gross_margin) else float("nan"),
        "owner_earnings": float(owner.iloc[-1]) if len(owner) else float("nan"),
        "owner_earnings_avg3": float(owner.tail(3).mean()) if len(owner) else float("nan"),
        "cash_conversion": float(ocf.tail(3).sum() / ni.tail(3).sum()) if len(ocf) and ni.tail(3).sum() > 0 and not financial else float("nan"),
        "debt_years": r_debt / ni_last if r_debt is not None and ni_last and ni_last > 0 else float("nan"),
        "interest_cover": ebit / abs(interest) if not financial and interest and interest == interest and abs(interest) > 0 and ebit == ebit else float("nan"),
        "sector": sector, "industry": industry, "shares": shares,
        "data_flags": sanity.outlier_flags(pe, div_yield, pb),
    }


def lynch_category(m: dict) -> tuple[str, str]:
    g, vol = m["earnings_growth"], m["earnings_volatility"]
    if m.get("industry") in CYCLICAL_INDUSTRIES:
        return "Cyclical", f"{m['industry']}: profits rise and fall with the economic cycle (Lynch's classic cyclical industry)"
    if m["loss_years"] and m["latest_is_profit"] and m["years"] >= 3:
        return "Turnaround", f"losses in {m['loss_years']} of the last {m['years']} years, profitable now"
    if m["pb"] == m["pb"] and m["pb"] < 1.0:
        return "Asset play", f"P/B {m['pb']:.2f}: the market values it below its book assets"
    if m["sector"] in CYCLICAL_SECTORS and vol == vol and vol > 0.35:
        return "Cyclical", f"{m['sector']} sector with earnings swinging {vol:.0%} a year on average"
    if g != g:
        return "Unclassified", "not enough positive earnings history to measure growth"
    if g >= 0.15:
        return "Fast grower", f"earnings growing {g:.0%} a year"
    if g >= 0.05:
        return "Stalwart", f"earnings growing {g:.0%} a year"
    return "Slow grower", f"earnings growing {g:.0%} a year"


def lynch_checks(m: dict, category: str) -> list[Check]:
    g, pe, dy = m["earnings_growth"], m["pe"], m["div_yield"]
    peg = pe / (g * 100) if pe == pe and g == g and g > 0 else float("nan")
    adj = ((g * 100) + (dy * 100 if dy == dy else 0)) / pe if pe == pe and g == g and pe > 0 else float("nan")
    out = [
        Check("PEG ratio", _fmt(peg, "x"), "≤ 1.0 (0.5 = bargain)", None if peg != peg else peg <= 1.0,
              "P/E divided by the growth rate: Lynch's quick test of whether you're overpaying for growth."),
        Check("Dividend-adjusted growth ÷ P/E", _fmt(adj, "x"), "≥ 1.5 (2+ very good)", None if adj != adj else adj >= 1.5,
              "(earnings growth % + dividend yield %) ÷ P/E: rewards companies that pay you while you wait."),
        Check("Debt to equity", _fmt(m["debt_equity"], "x"), "≤ 0.5", None if m["debt_equity"] != m["debt_equity"] else m["debt_equity"] <= 0.5,
              "Lynch avoided companies that could be sunk by their debt in a bad year."),
        Check("Net cash per share vs price", _fmt(m["net_cash_per_share"] / m["price"] if m["price"] else float("nan")),
              "> 0 (more cash than debt)", None if m["net_cash_per_share"] != m["net_cash_per_share"] else m["net_cash_per_share"] > 0,
              "Cash above debt is a cushion; a large share of the price in net cash lowers the real price you pay."),
        Check("Earnings growth steadiness", _fmt(m["earnings_volatility"]), "year-to-year swings ≤ 25%",
              None if m["earnings_volatility"] != m["earnings_volatility"] else m["earnings_volatility"] <= 0.25,
              "Lynch preferred steady growers he could understand over erratic earnings."),
    ]
    if category == "Fast grower":
        out.append(Check("Growth not too hot", _fmt(g), "15-25% (above ~25% is hard to sustain)", None if g != g else g <= 0.25,
                         "Lynch's ideal fast grower grows 20-25%; faster growth tends to attract competition and disappoint."))
    if category == "Stalwart":
        out.append(Check("P/E for a stalwart", _fmt(pe, "x1"), "≤ 20x (buy on dips, sell after a 30-50% rise)", None if pe != pe else pe <= 20,
                         "Stalwarts give protection, not tenbaggers: only worth owning at a sensible P/E."))
    if category == "Slow grower":
        out.append(Check("Dividend for a slow grower", _fmt(dy), "≥ 3%", None if dy != dy else dy >= 0.03,
                         "Lynch owned slow growers only for their dividends."))
    if category == "Cyclical":
        chg, vs_peak, mch = m.get("ni_change", float("nan")), m.get("ni_vs_peak", float("nan")), m.get("margin_change", float("nan"))
        falling = chg == chg and chg < 0
        out.append(Check("Earnings direction", f"{_fmt(chg)} last year; {_fmt(vs_peak)} of the 5-year peak" if chg == chg else "n/a",
                         "recovering from a trough, not falling from a peak", None if chg != chg else chg > 0,
                         "Lynch bought cyclicals when earnings were depressed and starting to recover, and sold as they peaked."))
        out.append(Check("Margin direction", f"{_fmt(m.get('op_margin_last'))} vs {_fmt(m.get('op_margin_last', float('nan')) - mch)} "
                         "average of the 3 years before" if mch == mch else "n/a", "margins stable or widening",
                         None if mch != mch else mch >= 0, "Shrinking margins on a cyclical are the cycle turning down."))
        ttm = m.get("ttm_net_income", float("nan"))
        ttm_falling = ttm == ttm and m["net_income"] == m["net_income"] and ttm < m["net_income"] * 0.8
        trap = pe == pe and pe < 10 and (falling or ttm_falling)
        pe_txt = _fmt(pe, "x1") + (f" last full year; {_fmt(m['pe_ttm'], 'x1')} on the last 12 months" if m.get("pe_ttm") == m.get("pe_ttm")
                                   else " last full year; loss-making over the last 12 months" if ttm == ttm and ttm <= 0 else "")
        out.append(Check("Cyclical P/E", pe_txt, "a LOW P/E with falling earnings is a warning, not a bargain",
                         False if trap else None,
                         "For cyclicals Lynch warned the P/E is lowest at the top of the cycle, just before earnings fall: "
                         + ("that pattern fits here." if trap else "judge where the industry is in its cycle.")))
    return out


def owner_earnings_value(owner: float, shares: float, growth: float, discount: float, years: int = 10, terminal: float = 0.025) -> float:
    """Conservative intrinsic value per share: owner earnings grown at `growth` for `years`, then `terminal`, discounted."""
    if not (owner == owner and owner > 0 and shares and discount > terminal):
        return float("nan")
    pv, e = 0.0, owner
    for t in range(1, years + 1):
        e *= 1 + growth
        pv += e / (1 + discount) ** t
    tv = e * (1 + terminal) / (discount - terminal)
    return (pv + tv / (1 + discount) ** years) / shares


def buffett_checks(m: dict, bond_yield: float, retained_test: dict | None = None) -> list[Check]:
    oe_yield = m["owner_earnings_avg3"] / m["market_cap"] if m["market_cap"] and m["market_cap"] == m["market_cap"] else float("nan")
    out = [
        Check("Return on equity (average)", _fmt(m["roe_avg"]), "≥ 15%", None if m["roe_avg"] != m["roe_avg"] else m["roe_avg"] >= 0.15,
              "Buffett's first sign of a good business: high returns on shareholders' money."),
        Check("ROE ≥ 15% most years", f"{m['roe_years_above_15']} of {m['roe_years']} years", "most years",
              None if not m["roe_years"] else m["roe_years_above_15"] >= max(1, round(m["roe_years"] * 0.7)),
              "Consistency matters more than one good year."),
        Check("High ROE without heavy debt", _fmt(m["debt_equity"], "x"), "debt/equity ≤ 0.8",
              None if m["debt_equity"] != m["debt_equity"] else m["debt_equity"] <= 0.8,
              "Buffett discounted returns that were 'manufactured' by borrowing."),
        Check("Operating margin (average)", _fmt(m["op_margin_avg"]), "≥ 15% (sign of a moat)",
              None if m["op_margin_avg"] != m["op_margin_avg"] else m["op_margin_avg"] >= 0.15,
              "High margins suggest pricing power: a durable competitive advantage."),
        Check("Margin stability", _fmt(m["op_margin_std"]), "standard deviation ≤ 5 points",
              None if m["op_margin_std"] != m["op_margin_std"] else m["op_margin_std"] <= 0.05,
              "A real moat shows up as margins that hold through good and bad years."),
        Check("Cash conversion (3 years)", _fmt(m["cash_conversion"]), "operating cash ≥ 90% of profit",
              None if m["cash_conversion"] != m["cash_conversion"] else m["cash_conversion"] >= 0.9,
              "Profits that turn into cash are real; Buffett values cash an owner could take out."),
        Check("Debt repayable from earnings", _fmt(m["debt_years"], "yrs"), "≤ 4 years of net income",
              None if m["debt_years"] != m["debt_years"] else m["debt_years"] <= 4,
              "Buffett liked companies that could pay off all debt from a few years' earnings."),
        Check("Interest cover", _fmt(m["interest_cover"], "x1"), "EBIT ≥ 8x interest",
              None if m["interest_cover"] != m["interest_cover"] else m["interest_cover"] >= 8,
              "A wide safety margin on interest payments."),
        Check("Owner-earnings yield vs bond yield", f"{_fmt(oe_yield)} vs {_fmt(bond_yield)}", "owner-earnings yield > 10y government yield",
              None if oe_yield != oe_yield or bond_yield != bond_yield else oe_yield > bond_yield,
              "Buffett compares a business's earnings yield with the 'risk-free' bond yield it must beat."),
    ]
    if retained_test:
        r = retained_test.get("ratio", float("nan"))
        out.append(Check("$1 test (retained earnings → market value)", f"{_fmt(r, 'x')} per $1 retained ({retained_test.get('years')} years)",
                         "≥ 1.0", None if r != r else r >= 1.0,
                         "Each dollar kept in the business should create at least a dollar of market value."))
    return out


def retained_earnings_test(stmts: dict, price_now: float, price_then: float, shares: float, years: int) -> dict:
    """Buffett's $1 test, per share: change in share price over `years` ÷ earnings retained per share over the same years.
    Retained = net income − dividends (buybacks count as retained: they raise each remaining owner's stake). Per share, with
    today's share count, so buybacks don't distort the market-value change."""
    inc, cf = stmts["income"], stmts["cashflow"]
    ni = series(inc, "net_income").tail(years)
    dv = series(cf, "dividends_paid").reindex(ni.index).fillna(0)  # negative numbers
    retained = float((ni + dv).sum())
    if retained <= 0 or not shares or not (price_now == price_now and price_then == price_then):
        return {"ratio": float("nan"), "years": len(ni), "retained": retained}
    return {"ratio": (price_now - price_then) / (retained / shares), "years": len(ni), "retained": retained}


def evaluate(stmts: dict, price_fin: float, shares: float, sector: str, bond_yield: float, risk_premium: float = 0.03,
             growth_cap: float = 0.10, margin_of_safety: float = 0.25, price_then: float | None = None, years_then: int = 5,
             industry: str = "", symbol: str = "", dividend_yield: float = float("nan"),
             ttm_net_income: float = float("nan")) -> LensResult:
    m = metrics(stmts, price_fin, shares, sector, industry, symbol, dividend_yield, ttm_net_income)
    cat, why = lynch_category(m)
    rt = retained_earnings_test(stmts, price_fin, price_then, shares, years_then) if price_then else None
    res = LensResult(m, cat, why, lynch_checks(m, cat), buffett_checks(m, bond_yield, rt), data_flags=list(m["data_flags"]))
    if m["debt_note"]:
        res.notes.append(m["debt_note"])
    g = m["earnings_growth"]
    g_used = float(np.clip(g if g == g else 0.03, 0.0, growth_cap))
    disc = (bond_yield if bond_yield == bond_yield else 0.04) + risk_premium
    iv = owner_earnings_value(m["owner_earnings_avg3"], shares, g_used, disc)
    res.intrinsic = {"value_per_share": iv, "growth_used": g_used, "discount_rate": disc, "margin_of_safety": margin_of_safety,
                     "buy_below": iv * (1 - margin_of_safety) if iv == iv else float("nan"), "price": price_fin,
                     "upside": iv / price_fin - 1 if iv == iv and price_fin else float("nan")}
    if m["years"] < 5:
        res.notes.append(f"Only {m['years']} years of statements: Buffett looked at 10 years. US companies get ~15 years from SEC filings; "
                         "others can add older years from annual-report PDFs.")
    if m["debt_basis"] == "financial":
        res.notes.append("Banks and insurers: margins and owner earnings don't mean the same thing either; lean on ROE, P/B and the $1 test.")
    return res


def for_symbol(symbol: str, risk_premium: float = 0.03, growth_cap: float = 0.10, margin_of_safety: float = 0.25,
               years_then: int = 5) -> tuple[LensResult, object, dict]:
    """Run both lenses for a ticker with live data. Returns (result, fundamentals, context)."""
    from ..core import fx
    from ..data import registry
    from . import country as ctry

    f = registry.fundamentals(symbol)
    fin = f.financial_currency
    p2f = fx.latest_rate(f.price_currency, fin)[0]
    price_fin = f.price * p2f
    got = ctry.live_govt_yield(fin)
    bond, bond_src = (got if got else (ctry.risk_free_default(fin), ctry.RF_SOURCE + f" ({fin})"))
    # $1 test window = the years of statements available (max 5), with the share price that many years ago
    years = int(min(years_then, max(len(f.statements["income"].columns) - 0, 0)))
    price_then = None
    try:
        h = registry.prices(symbol, "10y" if years > 5 else "5y")
        close = h.frame["Close"].dropna()
        target = close.index[-1] - pd.Timedelta(days=int(365.25 * years))
        before = close[close.index <= target]
        if years >= 2 and len(before):
            price_then = float(before.iloc[-1]) * p2f  # at today's FX rate
    except Exception:
        pass
    res = evaluate(f.statements, price_fin, f.shares, f.sector, bond, risk_premium, growth_cap, margin_of_safety, price_then, years,
                   industry=f.industry, symbol=symbol, dividend_yield=getattr(f, "dividend_yield", float("nan")),
                   ttm_net_income=getattr(f, "ttm_net_income", float("nan")))
    if price_then:
        res.notes.append(f"$1 test: share price {years} years ago vs now, against earnings retained per share over the same {years} "
                         "years (today's share count, today's exchange rate).")
    ctx = {"currency": fin, "price_currency": f.price_currency, "p2f": p2f, "bond_yield": bond, "bond_source": bond_src,
           "statements_source": f.source + (f" {f.history_source}" if f.history_source else "")}
    return res, f, ctx
