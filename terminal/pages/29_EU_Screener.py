import plotly.express as px
import streamlit as st

from gterm import ui
from gterm.core import audit
from gterm.data import eu_screener as eu

ui.page_setup("European Screener", "🇪🇺")
st.caption("About 950 European index members (UK, Germany, France, Italy, Netherlands, Switzerland, Spain, Nordics, Benelux, "
           "Austria, Portugal, Ireland) screened on valuation, quality and growth. Source: Yahoo (yfinance); EV multiples are "
           "currency-corrected where a company reports in a different currency from its share price.")

df = eu.load()
c1, c2 = st.columns([3, 1])
if df is None or df.empty:
    c1.info("No snapshot yet. Build it once (about 15–20 minutes; it resumes if interrupted), or from a terminal: "
            "`cd terminal && python -m gterm.data.eu_screener --build`.")
elif eu.source_of_snapshot() == "shipped":
    c1.warning(f"Using the **starting snapshot that came with the app** ({len(df)} companies, data as of {df['as_of'].max()}). "
               "Press **Build / refresh snapshot** for today's figures (about 15–20 minutes, once; then refresh whenever you like).")
else:
    c1.caption(f"Snapshot: **{len(df)} companies**, data as of {df['as_of'].max()}. Rebuild to refresh (companies are cached for 24 h).")
if c2.button("Build / refresh snapshot", type="primary" if df is None else "secondary"):
    bar = st.progress(0.0, text="Screening…")
    df = eu.build(progress=lambda i, n: bar.progress(i / n, text=f"Screening {i}/{n}…"))
    audit.log("eu_screener.build", f"{len(df)} companies")
    st.rerun()
if df is None or df.empty:
    st.stop()

st.markdown("**Filters**")
f1, f2, f3 = st.columns(3)
countries = f1.multiselect("Country", sorted(df["country"].dropna().unique()))
sectors = f2.multiselect("Sector", sorted(df["sector"].dropna().replace("", None).dropna().unique()))
bands = f3.multiselect("Size (market cap in €)", list(eu.SIZE_BANDS))
g1, g2, g3, g4, g5, g6 = st.columns(6)
max_pe = g1.number_input("Max P/E", 0.0, 500.0, 0.0, 1.0, help="0 = no limit")
max_eve = g2.number_input("Max EV/EBITDA", 0.0, 200.0, 0.0, 1.0, help="0 = no limit")
min_dy = g3.number_input("Min dividend yield %", 0.0, 20.0, 0.0, 0.5)
min_roe = g4.number_input("Min ROE %", -100.0, 200.0, -100.0, 1.0)
min_g = g5.number_input("Min revenue growth %", -100.0, 500.0, -100.0, 1.0)
min_om = g6.number_input("Min operating margin %", -200.0, 100.0, -200.0, 1.0)
hide_flagged = st.checkbox("Hide companies flagged for a data check (P/E < 3, dividend yield > 15% or P/B < 0.1: usually a data error)")
if hide_flagged:
    df = df[df["data_check"] == ""]
v = eu.screen(df, countries, sectors, bands, max_pe or None, max_eve or None, min_dy / 100 if min_dy else None,
              min_roe / 100 if min_roe > -100 else None, min_g / 100 if min_g > -100 else None, min_om / 100 if min_om > -200 else None)

RANK = {"Market cap": ("mcap_eur", False), "Lowest P/E": ("pe", True), "Lowest EV/EBITDA": ("ev_ebitda", True),
        "Highest dividend yield": ("div_yield", False), "Highest ROE": ("roe", False), "Fastest revenue growth": ("revenue_growth", False),
        "Best 1-year return": ("return_1y", False)}
rank = st.selectbox("Rank by", list(RANK))
col, asc = RANK[rank]
v = v.sort_values(col, ascending=asc, na_position="last")
st.write(f"**{len(v)} companies** pass the filters.")

show = v.assign(mcap_bn=v["mcap_eur"] / 1e9)[["symbol", "company", "country", "index", "sector", "mcap_bn", "pe", "forward_pe", "ev_ebitda",
                                             "ev_sales", "pb", "div_yield", "revenue_growth", "operating_margin", "roe", "debt_equity",
                                             "return_1y", "fx_fixed", "data_check"]]
show = show.rename(columns={"symbol": "Ticker", "company": "Company", "country": "Country", "index": "Index", "sector": "Sector",
                            "mcap_bn": "Mkt cap (€bn)", "pe": "P/E", "forward_pe": "Fwd P/E", "ev_ebitda": "EV/EBITDA", "ev_sales": "EV/Sales",
                            "pb": "P/B", "div_yield": "Div yield", "revenue_growth": "Rev growth", "operating_margin": "Op margin",
                            "roe": "ROE", "debt_equity": "Debt/Equity", "return_1y": "1y return", "fx_fixed": "FX-corrected",
                            "data_check": "🚩 Data check"})
PCT = "{:.1%}"
st.dataframe(show.style.format({"Mkt cap (€bn)": "{:,.1f}", "P/E": "{:.1f}", "Fwd P/E": "{:.1f}", "EV/EBITDA": "{:.1f}", "EV/Sales": "{:.2f}",
                                "P/B": "{:.2f}", "Div yield": PCT, "Rev growth": "{:+.1%}", "Op margin": PCT, "ROE": PCT,
                                "Debt/Equity": "{:.2f}", "1y return": "{:+.1%}"}, na_rep="–"),
             use_container_width=True, hide_index=True, height=480)
st.caption("Rev growth = latest quarter vs a year earlier (Yahoo). Debt/Equity as a ratio (1.0 = debt equals equity). 1y return in the "
           "share's own currency. EV multiples are blank for banks/insurers where Yahoo has no EBITDA; Debt/Equity is blank for banks, insurers and "
           "car/machinery makers (their debt is mostly a finance arm's loan book). 'FX-corrected' = reporting and "
           "trading currencies differ, EV multiples recomputed at today's rate. '🚩 Data check' = an outlier that is usually a "
           "data error (one share class counted, wrong unit or currency, parent-only accounts, one-off gain): verify it first.")
st.download_button("Download (CSV)", v.to_csv(index=False).encode(), "eu_screen.csv", "text/csv")

pts = v.dropna(subset=["ev_ebitda", "roe", "mcap_eur"])  # a bubble needs a size: companies without a market cap are left out
pts = pts[(pts["ev_ebitda"] < 60) & pts["roe"].between(-0.5, 1.0)]
if len(pts) > 2:
    fig = px.scatter(pts, x="roe", y="ev_ebitda", color="country", size=pts["mcap_eur"].clip(lower=1e8), hover_name="company",
                     hover_data={"symbol": True, "mcap_eur": False}, labels={"roe": "Return on equity", "ev_ebitda": "EV / EBITDA"})
    fig.update_layout(height=460, xaxis_tickformat=".0%", margin=dict(l=0, r=0, t=10, b=0))
    st.plotly_chart(fig, use_container_width=True)
    st.caption("Quality vs price: lower right = high returns on equity for a low multiple. Bubble size = market cap.")
st.info("Open any ticker on **Equity Research** for statements (plus official EU filings), the DCF and the quality score.", icon="💡")
with st.expander("About this data"):
    st.markdown(eu.__doc__)
