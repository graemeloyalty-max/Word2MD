import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from gterm import ui
from gterm.core import audit, config
from gterm.data import alpaca as al
from gterm.data import registry
from gterm.data.base import DataSourceError
from gterm.quant import strategies

ui.page_setup("Paper Trading", "📒")
st.info("**Paper trading only**: simulated money on Alpaca's practice account, real market prices. This page never connects to a "
        "live brokerage account, and every order needs your confirmation.", icon="🧪")

try:
    acct = al.account()
except al.AlpacaError as exc:
    st.error(str(exc))
    st.markdown("**Set-up:** create a free account at alpaca.markets, switch to **Paper Trading**, generate an API key, then add "
                "`ALPACA_API_KEY` (key ID) and `ALPACA_SECRET_KEY` in Settings, or as a network secret in a cloud environment.")
    st.stop()

equity = float(acct.get("equity", 0))
m = st.columns(5)
m[0].metric("Equity (USD)", f"{equity:,.2f}", f"{equity - float(acct.get('last_equity', equity)):+,.2f} today")
m[1].metric("Cash", f"{float(acct.get('cash', 0)):,.2f}")
m[2].metric("Buying power", f"{float(acct.get('buying_power', 0)):,.2f}")
m[3].metric("Status", acct.get("status", "?"))
m[4].metric("Pattern day trader", "yes" if acct.get("pattern_day_trader") else "no")
st.caption(f"Source: **Alpaca paper account** {acct.get('account_number', '')} · retrieved {pd.Timestamp.utcnow():%Y-%m-%d %H:%M} UTC")

t_pos, t_ticket, t_strat, t_orders, t_book = st.tabs(["📊 Positions", "🧾 Order ticket", "🤖 Run a strategy", "📜 Orders & chart", "📖 Top of book"])

with t_pos:
    pos = al.positions()
    if pos.empty:
        st.info("No positions yet. Place an order or run a strategy.")
    else:
        st.dataframe(pos.style.format({"qty": "{:,.4g}", "avg_entry_price": "{:,.2f}", "current_price": "{:,.2f}", "market_value": "{:,.2f}",
                                       "unrealized_pl": "{:+,.2f}", "unrealized_plpc": "{:+.2%}"}), use_container_width=True, hide_index=True)
        st.caption(f"Unrealised P&L: {pos['unrealized_pl'].sum():+,.2f} USD")


def preview_and_confirm(orders_, key):
    if not orders_:
        st.success("Nothing to do: already on target.")
        return
    st.dataframe(pd.DataFrame([o.body() for o in orders_]), use_container_width=True, hide_index=True)
    if not ui.is_admin():
        st.caption("🔒 Sending orders needs an admin account.")
        return
    if st.button(f"✅ Confirm and send {len(orders_)} order(s) to the paper account", type="primary", key=key):
        sent, failed = 0, []
        for o in orders_:
            try:
                al.submit(o)
                audit.log("order.submit", json.dumps(o.body()))
                sent += 1
            except al.AlpacaError as exc:
                failed.append(f"{o.symbol}: {exc}")
        st.success(f"Sent {sent} order(s).")
        for f in failed:
            st.error(f)


with t_ticket:
    c = st.columns([2, 1, 1, 1, 1])
    sym = c[0].text_input("Symbol (US stocks/ETFs)", "SPY").strip().upper()
    side = c[1].radio("Side", ["buy", "sell"])
    how = c[2].radio("Size by", ["shares", "dollars"])
    size = c[3].number_input("Amount", 0.0, 1e7, 1.0)
    otype = c[4].radio("Type", ["market", "limit"])
    limit = st.number_input("Limit price", 0.0, 1e7, 0.0) if otype == "limit" else None
    try:
        q = al.latest_quote(sym)
        st.caption(f"Bid {q['bid']} × {q['bid_size']} · Ask {q['ask']} × {q['ask_size']} [{q['source']}, {q['time']}]")
    except al.AlpacaError as exc:
        st.caption(f"Quote unavailable: {exc}")
    if size > 0:
        try:
            order = al.OrderRequest(sym, side, qty=size if how == "shares" else None, notional=size if how == "dollars" else None,
                                    type=otype, limit_price=limit)
            order.body()
            preview_and_confirm([order], "ticket")
        except al.AlpacaError as exc:
            st.warning(str(exc))

with t_strat:
    st.markdown("Compute today's target weights with a Quant Lab strategy, then move the paper portfolio there.")
    c = st.columns([3, 2, 1])
    uni = [s.strip().upper() for s in c[0].text_input("Universe (US-listed)", "AAPL, MSFT, NVDA, GOOGL, AMZN, META, JPM, XOM, JNJ, PG, KO, WMT").split(",") if s.strip()]
    strat = c[1].selectbox("Strategy", ["Momentum rotation", "Equal weight, monthly rebalance", "Inverse volatility"])
    budget = c[2].slider("Use % of equity", 10, 100, 90, 5) / 100
    params = {}
    if strat == "Momentum rotation":
        a, b = st.columns(2)
        params = {"lookback": a.slider("Lookback (months)", 1, 12, 6), "top_n": b.slider("Hold top N", 1, len(uni), min(4, len(uni)))}
    try:
        px = pd.DataFrame({s: registry.prices(s, "2y").frame["Close"] for s in uni}).ffill().dropna()
    except DataSourceError as exc:
        st.error(str(exc))
        st.stop()
    dec = strategies.STRATEGIES[strat](px, **params)
    if dec.empty:
        st.warning("Not enough history for this strategy.")
    else:
        w = dec.iloc[-1]
        w = (w[w > 0] * budget).to_dict()
        st.write("Target weights (as of " + f"{dec.index[-1]:%Y-%m-%d}): " + ", ".join(f"**{k}** {v:.1%}" for k, v in sorted(w.items(), key=lambda kv: -kv[1])))
        st.caption(f"Prices: {registry.active_source_name()} · positions not in the targets will be sold.")
        orders_ = al.rebalance_orders(w, al.positions(), equity, {s: float(px[s].iloc[-1]) for s in px})
        preview_and_confirm(orders_, "strategy")

with t_orders:
    od = al.orders("all", 200)
    if od.empty:
        st.info("No orders yet.")
    else:
        st.dataframe(od.drop(columns=["id"]), use_container_width=True, hide_index=True)
        open_ = od[od["status"].isin(["new", "accepted", "partially_filled", "pending_new"])]
        if not open_.empty:
            cid = st.selectbox("Cancel an open order", open_["id"], format_func=lambda i: f"{open_.set_index('id').loc[i, 'symbol']} {open_.set_index('id').loc[i, 'side']}")
            if st.button("Cancel order", disabled=not ui.is_admin()):
                al.cancel(cid)
                audit.log("order.cancel", cid)
                st.rerun()
        filled = od[od["status"] == "filled"]
        if not filled.empty:
            s = st.selectbox("Trade chart for", sorted(filled["symbol"].unique()))
            try:
                h = registry.prices(s, "6mo").frame
                f = filled[filled["symbol"] == s]
                fig = go.Figure(go.Scatter(x=h.index, y=h["Close"], name=s, line=dict(color="#6b7280")))
                for sd, color, sym_ in (("buy", "#16a34a", "triangle-up"), ("sell", "#dc2626", "triangle-down")):
                    g = f[f["side"] == sd]
                    fig.add_scatter(x=g["filled_at"].dt.tz_localize(None), y=g["filled_avg_price"], mode="markers", name=sd,
                                    marker=dict(color=color, size=13, symbol=sym_), text=g["filled_qty"], hovertemplate="%{y:.2f} × %{text}")
                fig.update_layout(height=380, margin=dict(l=0, r=0, t=10, b=0), legend=dict(orientation="h"))
                st.plotly_chart(fig, use_container_width=True)
            except DataSourceError as exc:
                st.caption(str(exc))

with t_book:
    s = st.text_input("Symbol", "AAPL", key="book_sym").strip().upper()
    try:
        q = al.latest_quote(s)
        c = st.columns(4)
        c[0].metric("Bid", q["bid"])
        c[1].metric("Bid size", q["bid_size"])
        c[2].metric("Ask", q["ask"])
        c[3].metric("Ask size", q["ask_size"])
        if q["bid"] and q["ask"]:
            st.caption(f"Spread {q['ask'] - q['bid']:.4f} ({(q['ask'] - q['bid']) / q['ask']:.3%}) · [{q['source']}, {q['time']}]")
    except al.AlpacaError as exc:
        st.error(str(exc))
    st.caption("Outside market hours the spread can look very wide. This is top of book from the IEX exchange only. A full depth-of-book (level 2) view needs a paid market-data feed or a "
               "connected broker that supplies it, so it isn't built on the free plan.")
