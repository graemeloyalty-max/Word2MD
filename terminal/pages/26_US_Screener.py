import plotly.express as px
import streamlit as st

from gterm import ui
from gterm.core import config
from gterm.data import edgar_frames as ef
from gterm.data import registry
from gterm.data.base import DataSourceError

ui.page_setup("US Screener (SEC EDGAR)", "🔎")
st.caption("Every US-listed company, small caps included, screened on the figures they filed with the SEC. "
           "Fundamentals: SEC EDGAR (free, official). Prices and market caps: Yahoo, added for your shortlist.")
ua = config.load_settings().get("sec_user_agent", "")
if "@" not in ua:
    st.warning("The SEC asks every user to identify themselves. Add your name and email under **Settings → SEC EDGAR contact** "
               "(it's sent only to sec.gov), then come back.")
    st.stop()


@st.cache_data(ttl=6 * 3600, show_spinner="Downloading SEC frames (about 18 requests, cached for 7 days)…")
def load(year):
    return ef.universe(ua, year)


y0 = ef.latest_full_year()
c1, c2, c3 = st.columns([1, 1, 2])
year = c1.selectbox("Fiscal year (calendar-aligned)", [y0, y0 - 1, y0 - 2])
exchanges = c2.multiselect("Exchanges", ["Nasdaq", "NYSE", "CBOE", "TXSE", "OTC"], default=["Nasdaq", "NYSE"])
try:
    u = load(year)
except DataSourceError as exc:
    st.error(str(exc))
    st.stop()
c3.metric("Companies in the SEC data", f"{len(u):,}", help="US filers with revenue or net income for that year and a listed ticker")

st.markdown("**Filters** (fundamentals, from SEC filings)")
f1, f2, f3, f4 = st.columns(4)
rev_lo, rev_hi = f1.select_slider("Revenue ($m)", options=[0, 10, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 50000, 1e9],
                                  value=(50, 2500), format_func=lambda v: "no limit" if v >= 1e9 else f"{v:,.0f}")
min_growth = f2.number_input("Min revenue growth (%)", -100.0, 500.0, 0.0, 5.0) / 100
min_margin = f3.number_input("Min operating margin (%)", -200.0, 100.0, 5.0, 1.0) / 100
pos_fcf = f4.checkbox("Positive free cash flow", True)
pos_ni = f4.checkbox("Profitable (net income > 0)", False)

v = u[u["exchange"].isin(exchanges)]
v = v[(v["revenue"] >= rev_lo * 1e6) & ((rev_hi >= 1e9) | (v["revenue"] <= rev_hi * 1e6))]
v = v[(v["revenue_growth"] >= min_growth) & (v["operating_margin"] >= min_margin)]
if pos_fcf:
    v = v[v["fcf"] > 0]
if pos_ni:
    v = v[v["net_income"] > 0]
sort_by = st.selectbox("Rank by", ["revenue_growth", "operating_margin", "fcf_margin", "roe", "revenue"],
                       format_func=lambda c: c.replace("_", " ").replace("fcf", "FCF").replace("roe", "ROE").capitalize())
v = v.sort_values(sort_by, ascending=False)
st.write(f"**{len(v):,} companies** pass the filters.")

FMT = {"Revenue ($m)": "{:,.0f}", "Growth": "{:+.0%}", "Op margin": "{:.1%}", "Net margin": "{:.1%}", "FCF ($m)": "{:,.0f}",
       "FCF margin": "{:.1%}", "ROE": "{:.1%}", "Mkt cap ($m)": "{:,.0f}", "P/E": "{:.1f}", "P/S": "{:.2f}", "P/B": "{:.2f}",
       "FCF yield": "{:.1%}", "EV/EBIT": "{:.1f}", "Price": "{:,.2f}"}
RENAME = {"ticker": "Ticker", "name": "Company", "exchange": "Exchange", "revenue_growth": "Growth", "operating_margin": "Op margin",
          "net_margin": "Net margin", "fcf_margin": "FCF margin", "roe": "ROE", "pe": "P/E", "ps": "P/S", "pb": "P/B",
          "fcf_yield": "FCF yield", "ev_ebit": "EV/EBIT", "price": "Price", "period_end": "Year end"}


def table(df, market=False):
    out = df.assign(**{"Revenue ($m)": df["revenue"] / 1e6, "FCF ($m)": df["fcf"] / 1e6})
    cols = ["ticker", "name", "exchange", "period_end", "Revenue ($m)", "revenue_growth", "operating_margin", "net_margin", "FCF ($m)",
            "fcf_margin", "roe"]
    if market:
        out["Mkt cap ($m)"] = out["market_cap"] / 1e6
        cols = cols[:3] + ["price", "Mkt cap ($m)", "pe", "ps", "pb", "fcf_yield", "ev_ebit"] + cols[3:]
    return out[cols].rename(columns=RENAME).style.format(FMT, na_rep="–")


st.dataframe(table(v.head(500)), use_container_width=True, hide_index=True, height=420)
st.caption(f"Showing the top {min(500, len(v))} by your ranking. Growth needs prior-year revenue of at least $5m. Source: SEC EDGAR XBRL frames for CY{year} (fiscal years assigned to the "
           f"nearest calendar year); balance sheet at year end; retrieved {ef.as_of()} (cached 7 days). Growth = vs CY{year - 1}.")

st.markdown("#### Add market data")
m1, m2 = st.columns([1, 2])
n = m1.slider("Shortlist size (top N above)", 10, 300, 100, 10)
band = m2.multiselect("Market-cap bands to keep", list(ef.SIZE_BANDS), default=list(ef.SIZE_BANDS))
if st.button("Get prices from Yahoo and compute valuation ratios", type="primary"):
    short = v.head(n)
    with st.spinner(f"Fetching {len(short)} prices from Yahoo in batches…"):
        try:
            prices = registry.last_prices(list(short["ticker"]))
        except DataSourceError as exc:
            st.error(str(exc))
            st.stop()
    st.session_state["edgar_short"] = ef.add_market_data(short, prices)
if "edgar_short" in st.session_state:
    m = st.session_state["edgar_short"]
    keep = m["market_cap"].between(0, 0)  # all False
    for b in band:
        lo, hi = ef.SIZE_BANDS[b]
        keep |= m["market_cap"].between(lo, hi, inclusive="left")
    m = m[keep]
    st.write(f"**{len(m)}** with a price in the chosen size bands ({m['price'].notna().sum()} priced).")
    st.dataframe(table(m, market=True), use_container_width=True, hide_index=True, height=420)
    st.caption("Market cap = latest price (Yahoo) × shares outstanding from the latest SEC cover page. P/E, P/S, P/B, FCF yield and "
               "EV/EBIT use the SEC figures above. EV = market cap + long-term debt − cash.")
    if len(m) > 2:
        pts = m.dropna(subset=["ev_ebit", "revenue_growth"])
        pts = pts.assign(growth_shown=pts["revenue_growth"].clip(-0.5, 2.0))
        fig = px.scatter(pts, x="growth_shown", y="ev_ebit", size=pts["market_cap"].clip(lower=1e7),
                         hover_name="ticker", hover_data={"name": True}, log_y=True,
                         labels={"growth_shown": "Revenue growth (capped at −50% / +200%)", "ev_ebit": "EV / EBIT (log)"})
        fig.update_layout(height=420, xaxis_tickformat="+.0%", margin=dict(l=0, r=0, t=10, b=0))
        st.plotly_chart(fig, use_container_width=True)
        st.caption("Growth against valuation: lower right = faster growth for a lower multiple.")
    st.download_button("Download shortlist (CSV)", m.to_csv(index=False).encode(), f"edgar_screen_CY{year}.csv", "text/csv")
st.info("Open any ticker on **Equity Research** for 15 years of SEC statements, the DCF and the quality score.", icon="💡")
with st.expander("About this data"):
    st.markdown(ef.__doc__)
