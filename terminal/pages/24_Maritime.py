import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from gterm import ui
from gterm.data import portwatch as pw
from gterm.data.base import DataSourceError

ui.page_setup("Maritime & Shipping", "🚢")
st.caption("Ship traffic through the world's chokepoints and ports, estimated by the IMF from satellite AIS signals (PortWatch). "
           "Daily data, a few days behind real time; figures use 7-day averages because single days are noisy.")
SRC = "Source: **IMF PortWatch** (services9.arcgis.com)"
t_choke, t_ports, t_dis = st.tabs(["⚓ Chokepoints", "🏗️ Ports", "🌪️ Disruptions"])


@st.cache_data(ttl=6 * 3600, show_spinner="Loading chokepoint traffic…")
def choke_data(days):
    return pw.chokepoints(), pw.chokepoint_daily(days=days)


@st.cache_data(ttl=6 * 3600, show_spinner="Loading port traffic…")
def port_data(country, n):
    ref = pw.ports(country)
    return ref, pw.port_daily(list(ref["portid"].head(n)), 400)


def trend_chart(df, key, value, names, title, ytitle):
    fig = go.Figure()
    for n in names:
        s = df[df[key] == n].set_index("date")[value].astype(float).asfreq("D").fillna(0)
        fig.add_scatter(x=s.index, y=s.rolling(7, min_periods=3).mean(), name=n)
    fig.update_layout(height=380, title=title, yaxis_title=ytitle, margin=dict(l=0, r=0, t=40, b=0), legend=dict(orientation="h"))
    return fig


with t_choke:
    try:
        ref, daily = choke_data(400)
    except DataSourceError as exc:
        st.error(str(exc))
        st.stop()
    vt = st.radio("Vessels", list(pw.VESSEL_TYPES), horizontal=True)
    col = pw.VESSEL_TYPES[vt]
    summ = pw.summarise(daily, "portname", col)
    summ["status"] = summ["vs 1y avg"].map(pw.flag)
    summ = summ.merge(ref[["portname", "lat", "lon"]], on="portname", how="left").sort_values("last 7d avg", ascending=False)
    severe = summ[summ["status"] == "severe drop"]
    if not severe.empty:
        st.warning("**Severe drop (7-day average more than 50% below the past year):** "
                   + "; ".join(f"{name} {chg:+.0%}" for name, chg in zip(severe["portname"], severe["vs 1y avg"])), icon="⚠️")
    fig = px.scatter_geo(summ, lat="lat", lon="lon", size=summ["last 7d avg"].clip(lower=0.5), color="vs 1y avg",
                         hover_name="portname", color_continuous_scale="RdYlGn", range_color=[-0.6, 0.6], projection="natural earth",
                         hover_data={"last 7d avg": ":.1f", "1y avg": ":.1f", "vs 1y avg": ":+.0%", "lat": False, "lon": False})
    fig.update_geos(showcountries=True, countrycolor="#bbb", showland=True, landcolor="#f1f1ee")
    fig.update_layout(height=420, margin=dict(l=0, r=0, t=10, b=0), coloraxis_colorbar=dict(title="vs 1y", tickformat="+.0%"))
    st.plotly_chart(fig, use_container_width=True)
    st.dataframe(summ.drop(columns=["lat", "lon"]).rename(columns={"portname": "Chokepoint"})
                 .style.format({"last 7d avg": "{:.1f}", "1y avg": "{:.1f}", "vs 1y avg": "{:+.0%}", "vs same week last year": "{:+.0%}"}, na_rep="–")
                 .map(lambda v: "color:#dc2626;font-weight:600" if v == "severe drop" else "color:#d97706" if v == "below normal" else "",
                      subset=["status"]),
                 use_container_width=True, hide_index=True)
    st.caption(f"{SRC} · {vt.lower()} per day · data to {daily['date'].max():%Y-%m-%d} · retrieved {pw.as_of()} · '1y avg' = average day over "
               "the 365 days before the latest week (it includes any disruption already under way; see 'vs same week last year' too)")
    pick = st.multiselect("Trend for", list(summ["portname"]), default=list(summ.sort_values("vs 1y avg")["portname"].head(3)))
    if pick:
        st.plotly_chart(trend_chart(daily, "portname", col, pick, f"{vt}: transits per day (7-day average)", "ships / day"),
                        use_container_width=True)

with t_ports:
    c1, c2 = st.columns([2, 1])
    try:
        all_c = pw.countries()
    except DataSourceError as exc:
        st.error(str(exc))
        st.stop()
    country = c1.selectbox("Country", all_c, index=all_c.index("South Africa") if "South Africa" in all_c else 0)
    n = c2.slider("Largest ports", 1, 12, 6)
    try:
        pref, pdaily = port_data(country, n)
    except DataSourceError as exc:
        st.error(str(exc))
        st.stop()
    if pdaily.empty:
        st.info("No daily port data for this country.")
    else:
        ps = pw.summarise(pdaily, "portname", "portcalls")
        ps["status"] = ps["vs 1y avg"].map(pw.flag)
        tonnage = {}
        for name, g in pdaily.groupby("portname"):
            g = g.set_index("date").sort_index()
            tonnage[name] = {"imports t/day (7d)": g["import"].iloc[-7:].mean(), "exports t/day (7d)": g["export"].iloc[-7:].mean()}
        ps = ps.merge(pd.DataFrame(tonnage).T, left_on="portname", right_index=True, how="left")
        ps = ps.merge(pref[["portname", "industry_top1", "share_country_maritime_import", "share_country_maritime_export"]], on="portname", how="left")
        ps["industry_top1"] = ps["industry_top1"].fillna("–")
        st.dataframe(ps.rename(columns={"portname": "Port", "last 7d avg": "calls/day (7d)", "1y avg": "calls/day (1y)", "industry_top1": "main industry",
                                        "share_country_maritime_import": "share of country imports", "share_country_maritime_export": "share of country exports"})
                     .style.format({"calls/day (7d)": "{:.1f}", "calls/day (1y)": "{:.1f}", "vs 1y avg": "{:+.0%}", "vs same week last year": "{:+.0%}",
                                    "imports t/day (7d)": "{:,.0f}", "exports t/day (7d)": "{:,.0f}", "share of country imports": "{:.0%}",
                                    "share of country exports": "{:.0%}"}, na_rep="–"),
                     use_container_width=True, hide_index=True)
        metric = st.radio("Chart", ["Port calls", "Imports (tonnes)", "Exports (tonnes)"], horizontal=True)
        col = {"Port calls": "portcalls", "Imports (tonnes)": "import", "Exports (tonnes)": "export"}[metric]
        st.plotly_chart(trend_chart(pdaily, "portname", col, list(ps["portname"]), f"{metric} per day (7-day average): {country}", metric.lower()),
                        use_container_width=True)
        st.caption(f"{SRC} · data to {pdaily['date'].max():%Y-%m-%d} · tonnage = IMF estimate from ship type and draught")

with t_dis:
    try:
        dis = pw.disruptions(365)
    except DataSourceError as exc:
        st.error(str(exc))
        st.stop()
    if dis.empty:
        st.info("No port-disruption events in the past year.")
    else:
        fig = px.scatter_geo(dis, lat="lat", lon="long", color="alertlevel", hover_name="eventname", symbol="eventtype",
                             color_discrete_map={"RED": "#dc2626", "ORANGE": "#f59e0b", "GREEN": "#16a34a"}, projection="natural earth",
                             hover_data={"country": True, "fromdate": True, "lat": False, "long": False})
        fig.update_layout(height=380, margin=dict(l=0, r=0, t=10, b=0))
        st.plotly_chart(fig, use_container_width=True)
        st.dataframe(dis.drop(columns=["lat", "long"]), use_container_width=True, hide_index=True)
    st.caption(f"{SRC} · natural-hazard events affecting ports over the past year. Conflict-related disruptions (e.g. shipping lanes) "
               "show up in the chokepoint traffic instead.")
with st.expander("About this data"):
    st.markdown(pw.__doc__)
