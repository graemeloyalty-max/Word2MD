import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from gterm import ui
from gterm.analysis import country as ctry
from gterm.analysis import emerging as em
from gterm.core import config, fx
from gterm.data import registry
from gterm.data.base import DataSourceError

ui.page_setup("Emerging Markets", "🌍")
st.caption("Emerging-market stock markets, currencies, bond yields and country risk side by side, plus a screener for JSE and "
           "emerging-market large caps. Free data: Yahoo (prices, FX, multiples), SARB/ECB/FRED (yields), BIS (policy rates, "
           "inflation), IMF (growth).")
base = config.load_settings().get("base_currency", "USD")
t_dash, t_scr, t_fx, t_risk = st.tabs(["📊 Countries", "🔎 Screener", "💱 Currencies", "⚖️ Country risk"])
PCT = "{:+.1%}"


@st.cache_data(ttl=6 * 3600, show_spinner="Loading markets, currencies and IMF estimates…")
def dashboard(countries):
    return em.country_dashboard(list(countries))


@st.cache_data(ttl=6 * 3600, show_spinner="Screening (one request per company, cached for 6 hours)…")
def screen(market, base_ccy):
    return em.screen(market, base_ccy)


with t_dash:
    pick = st.multiselect("Markets", list(em.MARKETS), default=em.DEFAULT_COUNTRIES)
    if pick:
        d = dashboard(tuple(pick))
        cols = ["Country", "Index", "Index 1y (local)", "Index 1y (USD)", "Currency", "Currency vs USD 1y", "Policy rate",
                "Inflation (latest)", "Real policy rate", "10y yield", "CRP", "GDP growth (IMF est.)"]
        show = d[[c for c in cols if c in d]]
        st.dataframe(show.style.format({"Index 1y (local)": PCT, "Index 1y (USD)": PCT, "Currency vs USD 1y": PCT, "10y yield": "{:.2%}",
                                        "CRP": "{:.1%}", "GDP growth (IMF est.)": "{:.1%}", "Policy rate": "{:.2%}",
                                        "Inflation (latest)": "{:.1%}", "Real policy rate": "{:+.1%}"}, na_rep="–")
                     .map(lambda v: "color:#16a34a" if isinstance(v, float) and v > 0 else "color:#dc2626" if isinstance(v, float) and v < 0 else "",
                          subset=["Index 1y (local)", "Index 1y (USD)", "Currency vs USD 1y"]),
                     use_container_width=True, hide_index=True)
        fig = go.Figure()
        fig.add_bar(name="Local currency", x=d["Country"], y=d["Index 1y (local)"])
        fig.add_bar(name="In US dollars", x=d["Country"], y=d["Index 1y (USD)"])
        fig.update_layout(barmode="group", height=360, yaxis_tickformat="+.0%", title="Stock market, 1-year return",
                          margin=dict(l=0, r=0, t=40, b=0), legend=dict(orientation="h"))
        st.plotly_chart(fig, use_container_width=True)
        st.caption("The gap between the two bars is the currency move: a local gain shrinks in dollars when the currency weakens. "
                   "'Currency vs USD' is positive when the currency strengthened.")
        st.caption(f"Sources: index and FX from Yahoo (yfinance), data to {d['Index date'].dropna().max()}; 10-year yields: "
                   + "; ".join(f"{c}: {s}" for c, s in zip(d["Country"], d["10y source"]) if s != "no free live source")
                   + "; others have no free live yield. CRP: " + ctry.CRP_SOURCE + ". Policy rates and inflation (% y/y): BIS"
                   + (f", latest month {pd.Timestamp(d['Policy rate date'].dropna().max()):%b %Y}."
                      if "Policy rate date" in d and d["Policy rate date"].notna().any() else "."))
        st.caption("Real policy rate = policy rate − latest inflation: positive means money is tight. Growth: IMF World Economic Outlook "
                   f"estimate for this year. Retrieved {em.as_of()}.")
        gaps = d[d["notes"] != ""]
        if not gaps.empty:
            with st.expander(f"Data gaps ({len(gaps)})"):
                for c, n in zip(gaps["Country"], gaps["notes"]):
                    st.write(f"**{c}:** {n}")
        idx_names = {c: f"{em.MARKETS[c][1]} ({em.MARKETS[c][0]})" for c in pick}
        st.caption("Indices: " + "; ".join(f"{c}: {n}" for c, n in idx_names.items()))

with t_scr:
    c1, c2, c3 = st.columns([1, 1, 2])
    market = c1.radio("Universe", ["South Africa", "Emerging"], format_func=lambda m: "JSE large caps" if m == "South Africa" else "EM large caps")
    ccy = c2.selectbox("Report in", ["ZAR", "USD", "EUR"], index=["ZAR", "USD", "EUR"].index(base) if base in ("ZAR", "USD", "EUR") else 0)
    try:
        df = screen(market, ccy)
    except DataSourceError as exc:
        st.error(str(exc))
        st.stop()
    sectors = sorted(df["Sector"].unique())
    chosen = c3.multiselect("Sectors", sectors, default=sectors)
    view = df[df["Sector"].isin(chosen)].drop(columns=[c for c in ("error",) if c in df])
    ret_col = f"1y ({ccy})"
    cols = [c for c in ["Symbol", "Name", "Sector", "Country", "Mkt cap (base, bn)", "P/E", "EV/EBITDA", "P/B", "EV/Sales", "1y (local)", ret_col] if c in view]
    st.dataframe(view[cols].rename(columns={"Mkt cap (base, bn)": f"Mkt cap ({ccy} bn)"})
                 .style.format({f"Mkt cap ({ccy} bn)": "{:,.1f}", "P/E": "{:.1f}", "EV/EBITDA": "{:.1f}", "P/B": "{:.2f}", "EV/Sales": "{:.2f}",
                                "1y (local)": PCT, ret_col: PCT}, na_rep="–"),
                 use_container_width=True, hide_index=True, height=480)
    st.caption(f"{len(view)} companies · source: Yahoo (yfinance) key stats and prices · retrieved {em.as_of()} (cached 6 h). "
               "EV multiples are left blank for banks and insurers, where they are not meaningful. For JSE companies that report in dollars or "
               "pounds, EV multiples are recomputed at today's FX rate (Yahoo mixes currencies). Click a column to sort.")
    st.markdown("**Sector medians**")
    st.dataframe(em.sector_medians(view), use_container_width=True)
    if "error" in df and df["error"].notna().any():
        with st.expander("Companies with missing data"):
            st.dataframe(df[df["error"].notna()][["Symbol", "error"]], hide_index=True)
    st.caption("Open any of these on **Equity Research** for statements, DCF (local risk-free rate and country risk premium "
               "already applied), peer multiples and the quality score.")

with t_fx:
    ccys = sorted({ctry.COUNTRIES[c][1] for c in em.MARKETS if c in ctry.COUNTRIES} - {"USD"})
    sel = st.multiselect("Currencies (value of 1 unit in US dollars, rebased to 100)", ccys, default=["ZAR", "BRL", "INR", "TRY", "MXN", "CNY"])
    period = st.radio("Period", ["1y", "2y", "5y"], horizontal=True, index=1)
    fig = go.Figure()
    rows = []
    for c in sel:
        try:
            h = registry.prices(fx.pair_symbol("USD", c), period)
        except DataSourceError as exc:
            st.warning(f"{c}: {exc}")
            continue
        usd_per = 1 / h.frame["Close"]
        fig.add_scatter(x=usd_per.index, y=usd_per / usd_per.iloc[0] * 100, name=c)
        daily = usd_per.pct_change().dropna()
        rows.append({"Currency": c, f"Change vs USD ({period})": usd_per.iloc[-1] / usd_per.iloc[0] - 1,
                     "Volatility (annualised)": daily.std() * 252 ** 0.5, "Latest USD/" + c: h.last_close, "Date": h.last_date.date()})
    fig.update_layout(height=400, yaxis_title="100 = start", margin=dict(l=0, r=0, t=10, b=0), legend=dict(orientation="h"))
    st.plotly_chart(fig, use_container_width=True)
    if rows:
        st.dataframe(pd.DataFrame(rows).style.format({f"Change vs USD ({period})": PCT, "Volatility (annualised)": "{:.1%}"}, precision=4),
                     use_container_width=True, hide_index=True)
    st.caption("Source: Yahoo FX rates (USDxxx=X). Below 100 = the currency lost value against the dollar.")

with t_risk:
    st.markdown("**How the terminal values emerging-market companies** (all editable on Equity Research):")
    st.markdown(
        "- **Risk-free rate** in the currency of the cash flows: the 10-year government bond yield **minus the sovereign default "
        "spread** (≈ country risk premium ÷ 1.5). A local bond yield already includes the government's default risk; the CRP adds "
        "country risk to the cost of equity, so without this step it would be counted twice.\n"
        "- **Cost of equity** = risk-free + beta × mature-market ERP + exposure λ × CRP.\n"
        "- **Terminal growth** = 0.5% real growth + the currency's long-run inflation (e.g. 4.0% for rand, 2.5% for dollars), capped at "
        "the risk-free rate.\n"
        "- **Peers**: JSE listings are compared with JSE peers (topped up with EM peers where the JSE has few), other EM companies with EM large caps."
    )
    ccy_pick = st.selectbox("Example currency", ["ZAR", "BRL", "INR", "MXN", "TRY", "CNY", "USD", "EUR", "GBP"])
    rf, label = ctry.risk_free(ccy_pick)
    m1, m2, m3 = st.columns(3)
    m1.metric("Risk-free used", f"{rf:.2%}")
    m2.metric("Default spread removed", f"{ctry.default_spread(ccy_pick):.2%}")
    m3.metric("Default terminal growth cap", f"{ctry.terminal_growth_cap(ccy_pick):.1%}")
    st.caption(label)
    table = pd.DataFrame([{"Country": c, "CRP": v[0], "Default spread": round(v[0] / ctry.EQUITY_BOND_VOL_RATIO, 4), "Currency": v[1],
                           "Emerging": ctry.is_emerging(c)} for c, v in ctry.COUNTRIES.items()]).sort_values("CRP", ascending=False)
    st.dataframe(table.style.format({"CRP": "{:.2%}", "Default spread": "{:.2%}"}), use_container_width=True, hide_index=True, height=360)
    st.caption(ctry.CRP_SOURCE + ". Damodaran updates his country risk table each January and July "
               "(pages.stern.nyu.edu/~adamodar); compare and edit `gterm/analysis/country.py` or the inputs on Equity Research.")
with st.expander("About this page"):
    st.markdown(em.__doc__)
