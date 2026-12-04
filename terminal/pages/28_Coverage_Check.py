import time

import pandas as pd
import streamlit as st

from gterm import coverage as cov
from gterm import ui

ui.page_setup("Coverage Check", "🧭")
st.caption("Which companies Yahoo doesn't reliably cover with financial statements, measured company by company. Those are the "
           "ones to fill from official filings or the Annual Report PDF page.")
csv = cov.OUT_DIR / "europe_index_yahoo_coverage.csv"

t_eu, t_own = st.tabs(["🇪🇺 European indices", "🔎 Check your own tickers"])
with t_eu:
    if not csv.exists():
        st.info("No results yet. Run the check from a terminal (about an hour; it resumes if stopped):  \n"
                "`cd terminal && python -m gterm.coverage --europe`")
    else:
        df = pd.read_csv(csv)
        flagged = df[df["covered"] == False]  # noqa: E712
        pending = df["covered"].isna().sum()
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Companies checked", len(df))
        m2.metric("Covered (≥3 years, ≥75% filled)", int((df["covered"] == True).sum()))  # noqa: E712
        m3.metric("Not reliably covered", len(flagged))
        m4.metric("Rate-limited (re-run)", int(pending))
        by = (df.assign(flag=df["covered"] == False).groupby("country")  # noqa: E712
              .agg(companies=("company", "count"), not_covered=("flag", "sum")).sort_values("not_covered", ascending=False))
        by["share"] = by["not_covered"] / by["companies"]
        st.dataframe(by.style.format({"share": "{:.0%}"}), use_container_width=True)
        countries = st.multiselect("Country", sorted(df["country"].unique()))
        show = flagged if not countries else flagged[flagged["country"].isin(countries)]
        st.markdown(f"**Not reliably covered: {len(show)}**")
        st.dataframe(show[["country", "index", "company", "listed_ticker", "yahoo_symbol", "years", "filled", "reason"]]
                     .style.format({"filled": "{:.0%}"}), use_container_width=True, hide_index=True)
        st.download_button("Download the not-covered list (CSV)", show.to_csv(index=False).encode(), "not_covered_by_yahoo.csv")
        with st.expander("All companies checked"):
            st.dataframe(df, use_container_width=True, hide_index=True)
        st.caption(f"Universe: members of {len(cov.EUROPE)} European indices from Wikipedia. Rule: covered = Yahoo has ≥{cov.MIN_YEARS} "
                   f"years of statements with ≥{cov.MIN_FILL:.0%} of standard lines filled. 'No Yahoo ticker found' can also be a "
                   "name mismatch on Wikipedia: check those by hand. Remember: EU/UK companies also get official filings (ESEF) and "
                   "any company can be filled from its annual report PDF.")

with t_own:
    st.markdown("Paste tickers (Yahoo style, one per line or comma-separated). Checked at a safe pace (~3 s each).")
    raw = st.text_area("Tickers", "HUL.JO\nOPAP.AT\nJFC.PS", height=120)
    if st.button("Check", type="primary"):
        syms = [s.strip().upper() for s in raw.replace(",", "\n").splitlines() if s.strip()][:60]
        rows, bar = [], st.progress(0.0)
        for i, s in enumerate(syms, 1):
            rows.append({"ticker": s, **cov.check_statements(s)})
            bar.progress(i / len(syms))
            time.sleep(2.0)
        out = pd.DataFrame(rows)
        st.dataframe(out.style.format({"filled": "{:.0%}"}), use_container_width=True, hide_index=True)
        st.caption("covered = False → use official filings where available, or the Annual Report PDF page.")
with st.expander("How this works"):
    st.markdown(cov.__doc__)
