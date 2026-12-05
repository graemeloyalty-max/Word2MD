import pandas as pd
import streamlit as st

from gterm import ui
from gterm.core import audit, config
from gterm.data import esef_source, ixbrl_report, registry
from gterm.data.base import DataSourceError

ui.page_setup("European Filings", "🏛️")
st.caption("Which official filings the terminal uses for a company, how many years each adds, and a place to upload the official "
           "annual-report files (ESEF) for companies the free feeds miss, such as German ones.")

symbol = ui.symbol_input("Company name or ticker", "SAP.DE", key="ef_sym",
                         help="Any European ticker (SAP.DE, SHEL.L, NESN.SW, ASML.AS, MC.PA) or a company name.")
if not symbol:
    st.stop()

try:
    f = registry.fundamentals(symbol)
except DataSourceError as exc:
    f = None
    st.warning(f"No statements loaded yet: {exc}")

# ---------------------------------------------------------------- what's used now
if f is not None:
    cols = f.statements["income"].columns
    st.subheader(f"{f.name} · {symbol}")
    st.caption(f"{f.country} · statements in {f.financial_currency} · **{len(cols)} years**"
               + (f" ({cols.min().year}–{cols.max().year})" if len(cols) else "") + f" · {f.source} {f.history_source}")
    s = config.load_settings()
    has_ua = "@" in (s.get("sec_user_agent") or "")

    def status(keyword):
        hits = [a for a in f.adjustments if keyword in a]
        return hits[0] if hits else ""

    sec_note = status("SEC 20-F")
    esef_note = status("ESEF annual reports") or status("ESEF filings")
    up_note = status("you uploaded")
    pdf_note = status("annual-report PDF") or status("annual report PDF")
    rows = [
        {"Source": "Yahoo Finance", "Used": "✅", "What it gives": "~4 years, every listed company", "Detail": f.source},
        {"Source": "SEC 20-F (US-listed European companies)",
         "Used": "✅" if sec_note and "not combined" not in sec_note and "not checked" not in sec_note else ("⚠" if sec_note else "–"),
         "What it gives": "~11 years, IFRS, official (SAP, Shell, Unilever, Novartis, AstraZeneca, GSK, Philips…)",
         "Detail": sec_note or ("This company doesn't file with the SEC." if has_ua else "Add your SEC contact in Settings to check.")},
        {"Source": "ESEF via filings.xbrl.org",
         "Used": "✅" if esef_note and "not used" not in esef_note and "not combined" not in esef_note else ("⚠" if esef_note else "–"),
         "What it gives": "~6 years, official, EU and UK (not Germany, Switzerland, Norway)",
         "Detail": esef_note or ("Not covered for this country." if f.country not in esef_source.COVERED else "No filings found.")},
        {"Source": "Official reports you uploaded (below)", "Used": "✅" if up_note else "–",
         "What it gives": "2 years per report, exact, any EU-listed company (Germany included)", "Detail": up_note or "None yet."},
        {"Source": "Annual report PDF (AI-read, you approve)", "Used": "✅" if pdf_note else "–",
         "What it gives": "Any company with a PDF report (Switzerland, small caps)", "Detail": pdf_note or "None yet (Annual Report PDF page)."},
    ]
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True,
                 column_config={"Detail": st.column_config.TextColumn(width="large")})
    if len(cols) <= 4:
        if f.country in ("Germany", "Austria") or f.country not in esef_source.COVERED:
            st.info(f"Only {len(cols)} years so far. Upload {f.name}'s official ESEF reports below (each adds 2 years), or use the "
                    "Annual Report PDF page" + (" (Swiss companies don't publish ESEF files)." if f.country == "Switzerland" else "."))

# ---------------------------------------------------------------- upload
st.markdown("#### Upload an official annual report (ESEF / inline XBRL)")
st.markdown("Download the company's **ESEF report** (a `.zip` reporting package or the `.xhtml` file) from its investor-relations "
            "page. Search *\"<company> ESEF\"*, or for German companies look in the Unternehmensregister / Bundesanzeiger. Each report "
            "holds two years, so upload three (e.g. 2025, 2023, 2021) for about six years. The figures are read exactly from the "
            "tags, with no AI involved; group figures only.")
up = st.file_uploader("ESEF report (.zip, .xhtml or .html)", type=["zip", "xhtml", "html", "htm"], key=f"ef_up_{symbol}")
if up is not None:
    try:
        pages = ixbrl_report.html_from_upload(up.name, up.getvalue())
        facts, ccys = {}, set()
        info = {"entity": "", "years": []}
        for name, data in pages:
            fx, cx, ix = ixbrl_report.parse(data)
            facts.update(fx)
            ccys |= cx
            info["entity"] = info["entity"] or ix["entity"]
            info["years"] = sorted(set(info["years"]) | set(ix["years"]))
        if len(ccys) > 1:
            raise DataSourceError(f"The report uses several currencies ({', '.join(sorted(ccys))}).")
        stmts, notes, cols_up = esef_source.facts_to_statements(facts, "report")
        ccy = next(iter(ccys), "")
        st.success(f"Read **{len(facts)}** tagged figures · years {', '.join(map(str, info['years']))} · {ccy}"
                   + (f" · entity: {info['entity']}" if info["entity"] else ""))
        if f is not None and info["entity"] and not (esef_source._tokens(info["entity"]) & esef_source._tokens(f.name)):
            st.warning(f"The report names **{info['entity']}**, which doesn't look like {f.name}. Check it's the right company.")
        if f is not None and ccy and ccy != f.financial_currency and len(f.statements["income"].columns):
            st.warning(f"This report is in {ccy}; the terminal's statements for {symbol} are in {f.financial_currency}, so it won't be combined.")
        key_lines = ["revenue", "operating_income", "net_income", "diluted_eps", "total_assets", "total_equity", "total_debt", "cash",
                     "operating_cash_flow", "capex", "dividends_paid"]
        preview = pd.concat([stmts[k] for k in ("income", "balance", "cashflow")])
        preview = preview.reindex([k for k in key_lines if k in preview.index])
        preview.columns = [c.strftime("%Y-%m-%d") for c in preview.columns]
        st.dataframe(preview.map(lambda v: "–" if pd.isna(v) else (f"{v:,.2f}" if abs(v) < 1000 else f"{v / 1e6:,.0f}m")),
                     use_container_width=True)
        if st.button(f"Save for {symbol}", type="primary"):
            ixbrl_report.save(symbol, up.name, facts, ccy, info)
            audit.log("ixbrl.save", f"{symbol} {up.name}")
            st.success(f"Saved. Equity Research, Investor Lens and the AI tools now use these figures for {symbol}.")
            st.rerun()
    except DataSourceError as exc:
        st.error(str(exc))

# ---------------------------------------------------------------- saved
st.markdown("#### Reports you've uploaded")
saved = ixbrl_report.list_saved()
if not saved:
    st.caption("None yet.")
else:
    st.dataframe(pd.DataFrame(saved), hide_index=True, use_container_width=True)
    d1, d2 = st.columns([2, 1])
    opts = [f"{r['symbol']} · {r['report year']}" for r in saved]
    rm = d1.selectbox("Remove", ["–", *opts])
    if rm != "–" and d2.button("Remove report"):
        sym, yr = rm.split(" · ")
        ixbrl_report.delete(sym, yr)
        audit.log("ixbrl.remove", rm)
        st.rerun()

with st.expander("Where each country's official filings come from"):
    st.markdown("""
| Country | Free automatic source | Otherwise |
|---|---|---|
| UK, France, Netherlands, Italy, Spain, Nordics, Belgium, Ireland, Austria, Portugal | ESEF via filings.xbrl.org (~6 years) | Upload ESEF files |
| Germany | none automatic (reports go to the Bundesanzeiger) | **Upload ESEF files** from the company's IR page or unternehmensregister.de |
| Switzerland, Norway | none (not in the EU's ESEF scheme) | Annual Report PDF page |
| Any company listed in New York (SAP, Novartis, Shell, Unilever, AstraZeneca…) | **SEC 20-F filings (~11 years)** | — |
""")
    st.markdown(ixbrl_report.__doc__)
