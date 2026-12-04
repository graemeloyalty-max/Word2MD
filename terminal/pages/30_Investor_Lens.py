import pandas as pd
import streamlit as st

from gterm import ui
from gterm.analysis import lenses as L
from gterm.analysis import sanity
from gterm.data.base import DataSourceError

ui.page_setup("Investor Lens: Lynch & Buffett", "🔍")
st.caption("A company seen the way Peter Lynch and Warren Buffett describe evaluating one: each published test, the company's "
           "number next to the threshold, and why it matters. Rules of thumb, not laws. Research, not investment advice.")

c1, c2, c3, c4, c5 = st.columns([2, 1, 1, 1, 1])
symbol = ui.symbol_input("Company name or ticker", "KO", key="lens_sym", container=c1,
                         help="A ticker (KO, SAP.DE, SHP.JO, PETR4.SA) or a company name (coca cola, shoprite, nestle).")
premium = c2.number_input("Discount = bond yield + (%)", 0.0, 10.0, 3.0, 0.5,
                          help="Buffett discounts at the government bond rate; a premium on top builds in caution.") / 100
gcap = c3.number_input("Max growth used (%)", 0.0, 30.0, 10.0, 1.0, help="Caps past growth when projecting owner earnings.") / 100
mos = c4.number_input("Margin of safety (%)", 0.0, 60.0, 25.0, 5.0, help="Buy only this far below intrinsic value (Graham/Buffett).") / 100
yrs = c5.number_input("$1 test years", 2, 10, 5, 1, help="Limited by the years of statements available.")
if not symbol:
    st.stop()


@st.cache_data(ttl=3600, show_spinner="Applying both lenses…")
def run(sym, premium, gcap, mos, yrs):
    return L.for_symbol(sym, premium, gcap, mos, int(yrs))


try:
    res, f, ctx = run(symbol, premium, gcap, mos, yrs)
except (DataSourceError, ValueError, KeyError) as exc:
    st.error(f"Couldn't evaluate {symbol}: {exc}")
    st.stop()

m, ccy = res.metrics, ctx["currency"]
st.subheader(f"{f.name} · {symbol}")
st.caption(f"{f.sector} · {f.industry} · {f.country} · statements: {ctx['statements_source']} · figures in {ccy} · "
           f"bond yield: {ctx['bond_source']}")

if res.data_flags:
    st.error(sanity.outlier_message(res.data_flags), icon="🚩")
share_notes = [n for n in f.adjustments if "share class" in n]
if share_notes:
    st.caption("ℹ️ " + share_notes[0])

lw, lt = res.score("lynch")
bw, bt = res.score("buffett")
iv = res.intrinsic
k1, k2, k3, k4 = st.columns(4)
k1.metric("Lynch category", res.lynch_category, help=res.lynch_category_reason)
k1.caption(res.lynch_category_reason)
k2.metric("Lynch tests passed", f"{lw} / {lt}")
k3.metric("Buffett tests passed", f"{bw} / {bt}")
k4.metric(f"Owner-earnings value ({ccy})", f"{iv['value_per_share']:,.2f}" if iv["value_per_share"] == iv["value_per_share"] else "n/a",
          f"{iv['upside']:+.0%} vs price {iv['price']:,.2f}" if iv["upside"] == iv["upside"] else None)


def table(checks):
    rows = [{"": "✅" if c.passed else ("❌" if c.passed is False else "–"), "Test": c.name, "Company": c.value, "Threshold": c.threshold,
             "Why it matters": c.why} for c in checks]
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True,
                 column_config={"": st.column_config.TextColumn(width="small"), "Why it matters": st.column_config.TextColumn(width="large")})


t_l, t_b, t_v, t_m = st.tabs(["📈 Lynch", "🏰 Buffett", "💵 Value & margin of safety", "🔢 The numbers"])
with t_l:
    st.markdown(f"**Category: {res.lynch_category}** ({res.lynch_category_reason}). Lynch judged each category differently: "
                "slow growers for dividends, stalwarts for protection at a fair P/E, fast growers for tenbagger potential, cyclicals by "
                "where the cycle is, turnarounds by survival, asset plays by hidden value.")
    table(res.lynch)
    st.caption(f"Earnings growth basis: {m['earnings_growth_basis']} over up to 5 years ({m['earnings_growth']:.1%} a year)."
               if m["earnings_growth"] == m["earnings_growth"] else "Earnings growth: not measurable (losses or too few years).")
with t_b:
    st.markdown("Buffett looks for **a wonderful business at a fair price**: high, consistent returns on equity without heavy debt, "
                "a moat visible in stable margins, earnings that turn into cash, and a price that leaves a margin of safety.")
    table(res.buffett)
with t_v:
    st.markdown("**Owner earnings** = net income + depreciation & amortisation − capital expenditure (3-year average used). "
                "Projected for 10 years at the company's growth (capped), then 2.5% a year, discounted at the government bond yield "
                "plus your premium.")
    v1, v2, v3, v4 = st.columns(4)
    v1.metric(f"Owner earnings (3y avg, {ccy})", f"{m['owner_earnings_avg3'] / 1e6:,.0f}m" if m["owner_earnings_avg3"] == m["owner_earnings_avg3"] else "n/a")
    v2.metric("Growth used / discount rate", f"{iv['growth_used']:.1%} / {iv['discount_rate']:.1%}")
    v3.metric("Intrinsic value per share", f"{iv['value_per_share']:,.2f}" if iv["value_per_share"] == iv["value_per_share"] else "n/a")
    v4.metric(f"Buy below ({iv['margin_of_safety']:.0%} margin)", f"{iv['buy_below']:,.2f}" if iv["buy_below"] == iv["buy_below"] else "n/a",
              f"price {iv['price']:,.2f}", delta_color="off")
    if iv["buy_below"] == iv["buy_below"]:
        (st.success if iv["price"] <= iv["buy_below"] else st.info)(
            f"Price {iv['price']:,.2f} {ccy} is {'below' if iv['price'] <= iv['buy_below'] else 'above'} the margin-of-safety price "
            f"{iv['buy_below']:,.2f}. Change the assumptions above to see how sensitive this is.")
    st.caption("For the full DCF with WACC, country risk and sensitivity tables, see Equity Research.")
with t_m:
    nums = {"Market cap (all share classes)": m["market_cap"], "P/E (last full year)": m["pe"], "P/E (last 12 months)": m["pe_ttm"], "P/B": m["pb"], "Dividend yield": m["div_yield"],
            "Earnings growth (a year)": m["earnings_growth"], "Revenue growth (a year)": m["revenue_growth"],
            "ROE average": m["roe_avg"], "Operating margin average": m["op_margin_avg"], "Gross margin average": m["gross_margin_avg"],
            "Debt / equity": m["debt_equity"], "Debt ÷ net income (years)": m["debt_years"], "Interest cover": m["interest_cover"],
            "Cash conversion (3y)": m["cash_conversion"], "Years of statements": m["years"]}
    pct = {"Dividend yield", "Earnings growth (a year)", "Revenue growth (a year)", "ROE average", "Operating margin average",
           "Gross margin average", "Cash conversion (3y)"}

    def fmt(k, v):
        if not isinstance(v, (int, float)) or v != v:
            return "n/a"
        if k in pct:
            return f"{v:.1%}"
        return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:,.2f}"

    st.dataframe(pd.DataFrame({"Measure": list(nums), "Value": [fmt(k, v) for k, v in nums.items()]}),
                 hide_index=True, use_container_width=True)
    if len(m["roe_series"]):
        st.bar_chart(m["roe_series"].rename(index=lambda d: d.year), height=220)
        st.caption("Return on equity by year.")
    st.caption(f"Dividend yield basis: {m['div_yield_basis']}.")
for n in res.notes:
    st.caption("ℹ️ " + n)
if m["debt_basis"] == "captive":
    with st.expander("🚗 Industrial net cash (finance-arm companies)", expanded=sanity.industrial_net_cash(symbol) is None):
        st.markdown("Car makers and machinery makers with a finance arm report their **industrial** net cash or net debt separately "
                    "in the annual report (VW: *Automotive Division net liquidity*; BMW: *net financial assets, Automotive segment*; "
                    "Mercedes: *net liquidity industrial business*; Stellantis: *industrial net financial position*). "
                    f"Enter it in {ccy} billions: positive = net cash, negative = net debt. The debt tests then use it.")
        rec = sanity.industrial_net_cash(symbol)
        i1, i2, i3 = st.columns([1, 1, 1])
        val = i1.number_input(f"Industrial net cash ({ccy} bn)", -1e4, 1e4, (rec["value"] / 1e9) if rec else 0.0, 0.1, key=f"inc_{symbol}")
        when = i2.text_input("As of (e.g. 2025-12-31)", rec["as_of"] if rec else "", key=f"inc_d_{symbol}")
        if i3.button("Save", key=f"inc_s_{symbol}"):
            sanity.set_industrial_net_cash(symbol, val * 1e9, when)
            run.clear()
            st.rerun()
        if rec and i3.button("Remove", key=f"inc_r_{symbol}"):
            sanity.set_industrial_net_cash(symbol, None)
            run.clear()
            st.rerun()
with st.expander("The two approaches, in plain English"):
    st.markdown(L.__doc__)
