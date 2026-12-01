import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from gterm import backup, custom_data as cd, ui, workspace as ws
from gterm.core import audit, watchlists
from gterm.data import alpaca

ui.page_setup("Data & Export", "🔄")
t_src, t_broker, t_export = st.tabs(["🧩 My data sources", "🏦 Broker import", "📦 Export & backup"])

with t_src:
    st.markdown("Bring in your own data: an uploaded CSV, or a web address returning CSV or JSON. Map the date and value columns, "
                "choose how often to refresh, and use it in the Code Editor (`custom(\"name\")`) or ask the AI about it.")
    sources = cd.list_sources()
    if sources:
        rows = [{"Name": s.name, "Type": s.kind, "Location": s.location, "Columns": ", ".join(s.value_cols), "Refresh (h)": s.refresh_hours,
                 "Last refreshed": s.last_refreshed or "never", "Due": cd.is_due(s)} for s in sources]
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        c1, c2, c3 = st.columns([2, 1, 1])
        pick = c1.selectbox("View", [s.name for s in sources])
        if c2.button("🔄 Refresh due sources", use_container_width=True):
            for name, status in cd.refresh_due():
                (st.error if status.startswith("error") else st.caption)(f"{name}: {status}")
        if c3.button("🗑 Remove source", use_container_width=True, disabled=not ui.is_admin()):
            save = [s for s in sources if s.name != pick]
            cd.save_sources(save)
            audit.log("customdata.remove", pick)
            st.rerun()
        try:
            df = cd.load(pick)
            fig = go.Figure([go.Scatter(x=df.index, y=df[c], name=c) for c in df.columns])
            fig.update_layout(height=320, margin=dict(l=0, r=0, t=10, b=0), legend=dict(orientation="h"))
            st.plotly_chart(fig, use_container_width=True)
            src = cd.get_source(pick)
            st.caption(f"Source: **{src.kind}** {src.location} · {len(df)} rows · last refreshed {src.last_refreshed or '–'}")
        except cd.CustomDataError as exc:
            st.error(str(exc))
    st.markdown("#### Add a source")
    kind = st.radio("Type", ["CSV file", "CSV web address", "JSON web address"], horizontal=True)
    raw, location = None, ""
    try:
        if kind == "CSV file":
            up = st.file_uploader("CSV file", type=["csv", "txt"])
            if up:
                raw, location = up.getvalue(), up.name
        else:
            location = st.text_input("Web address", placeholder="https://example.com/data.csv")
            if location and st.button("Preview"):
                st.session_state["cd_raw"] = (location, cd.fetch_url(location))
            if st.session_state.get("cd_raw", ("", b""))[0] == location:
                raw = st.session_state["cd_raw"][1]
        json_path = st.text_input("JSON path to the records (e.g. data.observations)", "") if kind == "JSON web address" else ""
        if raw:
            k = {"CSV file": "csv_file", "CSV web address": "csv_url", "JSON web address": "json_url"}[kind]
            table = cd.to_table(raw, k, json_path)
            st.dataframe(table.head(8), use_container_width=True, hide_index=True)
            cols = [str(c) for c in table.columns]
            with st.form("map"):
                a, b = st.columns(2)
                name = a.text_input("Name", placeholder="e.g. sa_house_prices")
                date_col = b.selectbox("Date column", cols)
                values = st.multiselect("Value column(s)", [c for c in cols if c != date_col])
                hours = st.number_input("Refresh every (hours)", 1.0, 24 * 30.0, 24.0, disabled=k == "csv_file")
                notes = st.text_input("Notes (units, where it comes from)")
                if st.form_submit_button("Save source", type="primary"):
                    preview = cd.apply_mapping(table, date_col, values)  # validates the mapping
                    if k == "csv_file":
                        location = ws.save_file(location, raw).name  # keep the file in the file store
                    src = cd.CustomSource(cd.slug(name), k, location, date_col, values, json_path, hours, notes=notes)
                    cd.save_sources([s for s in cd.list_sources() if s.name != src.name] + [src])
                    cd.refresh(src)
                    audit.log("customdata.add", f"{src.name} ({k})")
                    st.success(f"Saved {src.name}: {len(preview)} rows.")
                    st.session_state.pop("cd_raw", None)
                    st.rerun()
    except cd.CustomDataError as exc:
        st.error(str(exc))
    with st.expander("Refreshing on a timetable"):
        st.markdown(cd.__doc__)

with t_broker:
    st.markdown("Import positions from your **Alpaca paper account** into a portfolio, so the Portfolio page can analyse them.")
    try:
        pos = alpaca.positions()
        if pos.empty:
            st.info("Your Alpaca paper account has no positions yet.")
        else:
            st.dataframe(pos, use_container_width=True, hide_index=True)
            name = st.text_input("Portfolio name", "Alpaca paper")
            if st.button(f"Import {len(pos)} position(s) into '{name}'", type="primary"):
                watchlists.save_portfolio(name, cd.holdings_from_alpaca(pos))
                audit.log("portfolio.import", f"{name} from Alpaca ({len(pos)} positions)")
                st.success(f"Imported. Open the Portfolio page and choose '{name}'.")
    except alpaca.AlpacaError as exc:
        st.warning(str(exc))

with t_export:
    st.markdown("Every chart has a camera button (top right of the chart) that saves a PNG with no watermark, and tables have CSV "
                "downloads. Below: one ZIP of your whole workspace, for backup or moving to another machine.")
    a, b = st.columns(2)
    inc_files = a.checkbox("Include uploaded files", True)
    inc_users = b.checkbox("Include user accounts (password hashes)", False, disabled=not ui.is_admin())
    if st.button("Build workspace ZIP"):
        data, names = backup.build(inc_files, inc_users)
        audit.log("workspace.export", f"{len(names)} files")
        st.download_button(f"⬇ Download ({len(data) / 1024:,.0f} KB, {len(names)} files)", data, "terminal_workspace.zip", "application/zip",
                           type="primary")
        with st.expander("Contents"):
            st.code("\n".join(names))
    st.caption(backup.__doc__.splitlines()[0] + " API keys (.env) are never included.")
