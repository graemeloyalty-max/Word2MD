import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from gterm import ui
from gterm.data import polymarket as pm
from gterm.data.base import DataSourceError

ui.page_setup("Prediction Markets", "🎲")
st.caption("Live odds from Polymarket (read-only). A price of 0.27 ≈ a 27% crowd-implied chance. These are market prices, not forecasts: "
           "check liquidity, since thin markets move on a few trades. This page does not trade.")

c1, c2 = st.columns([2, 3])
topic = c1.selectbox("Topic", list(pm.TOPICS) + ["All (busiest)"])
search = c2.text_input("Filter by words in the title", "", placeholder="e.g. Fed, recession, ECB, election, tariff")
try:
    evts = pm.events(pm.TOPICS.get(topic), limit=50)
except DataSourceError as exc:
    st.error(str(exc))
    st.stop()
if search.strip():
    words = search.lower().split()
    evts = [e for e in evts if all(w in (e.title + " " + " ".join(m.question for m in e.markets)).lower() for w in words)]
if not evts:
    st.info("No open markets match.")
    st.stop()

df = pm.to_frame(evts)
st.dataframe(df, use_container_width=True, hide_index=True,
             column_config={"Probability": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1),
                            "24h volume ($)": st.column_config.NumberColumn(format="%.0f"),
                            "Liquidity ($)": st.column_config.NumberColumn(format="%.0f"),
                            "Link": st.column_config.LinkColumn(display_text="open")})
st.caption(f"Source: **Polymarket** (gamma-api) · {len(evts)} open events sorted by 24h volume · retrieved {pd.Timestamp.utcnow():%Y-%m-%d %H:%M} UTC")

st.subheader("Event detail")
pick = st.selectbox("Event", range(len(evts)), format_func=lambda i: evts[i].title)
e = evts[pick]
g1, g2 = st.columns([2, 3])
with g1:
    if len(e.markets) > 1:  # several mutually exclusive outcomes, one market each
        labels = [m.label for m in e.markets]
        probs = [m.prices[0] if m.prices else 0 for m in e.markets]
    else:
        labels, probs = e.markets[0].outcomes, e.markets[0].prices
    fig = go.Figure(go.Bar(x=probs, y=labels, orientation="h", text=[f"{p:.1%}" for p in probs], textposition="auto"))
    fig.update_layout(height=60 + 34 * len(labels), xaxis=dict(range=[0, 1], tickformat=".0%"), yaxis=dict(autorange="reversed"),
                      margin=dict(l=0, r=0, t=10, b=0), title=None)
    st.plotly_chart(fig, use_container_width=True)
    st.caption(f"24h volume ${e.volume_24h:,.0f} · liquidity ${e.liquidity:,.0f} · ends {e.end_date[:10]} · [open on Polymarket]({e.url})")
with g2:
    span = st.radio("History", ["1w", "1m", "max"], index=1, horizontal=True)
    fid = {"1w": 60, "1m": 360, "max": 1440}[span]
    fig = go.Figure()
    shown = e.markets[:6]
    for m in shown:
        if not m.token_ids:
            continue
        try:
            h = pm.price_history(m.token_ids[0], span, fid)
        except DataSourceError as exc:
            st.caption(f"{m.label}: {exc}")
            continue
        if len(h):
            fig.add_scatter(x=h.index, y=h.values, name=(m.label if len(e.markets) > 1 else (m.outcomes[0] if m.outcomes else "Yes"))[:40])
    fig.update_layout(height=360, yaxis=dict(range=[0, 1], tickformat=".0%", title="implied probability"),
                      margin=dict(l=0, r=0, t=10, b=0), legend=dict(orientation="h"))
    st.plotly_chart(fig, use_container_width=True)
    if len(e.markets) > 6:
        st.caption(f"Showing the 6 most likely of {len(e.markets)} outcomes.")
    st.caption("Source: **Polymarket** (clob price history) · UTC")
with st.expander("How to read prediction markets"):
    st.markdown(pm.__doc__)
