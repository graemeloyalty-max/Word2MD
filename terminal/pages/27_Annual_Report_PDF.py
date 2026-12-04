import pandas as pd
import streamlit as st

from gterm import pdf_statements as ps
from gterm import ui, workspace
from gterm.ai.providers import PROVIDERS
from gterm.core import audit, config

ui.page_setup("Annual Report → Statements", "📄")
st.caption("For companies with no free data feed (JSE small caps, Nigeria, Kenya…): the AI reads the financial statements from an "
           "annual-report PDF, the terminal checks every number against the PDF, and you approve before anything is used.")

# ---------------------------------------------------------------- 1. the PDF
st.markdown("#### 1. Choose the annual report")
c1, c2 = st.columns([2, 1])
pdfs = [f["name"] for f in workspace.list_files() if f["name"].lower().endswith(".pdf")]
up = c2.file_uploader("…or upload a PDF", type=["pdf"])
if up is not None and st.session_state.get("ar_uploaded") != up.name:
    saved = workspace.save_file(up.name, up.getvalue())
    st.session_state["ar_uploaded"] = up.name
    st.session_state["ar_file"] = saved.name
    st.rerun()
if not pdfs:
    st.info("No PDFs in your files yet: upload one on the right (it's also saved on the Notes & Files page).")
    st.stop()
default = pdfs.index(st.session_state["ar_file"]) if st.session_state.get("ar_file") in pdfs else 0
fname = c1.selectbox("PDF in your files", pdfs, index=default)
symbol = ui.symbol_input("Attach the figures to (company name or ticker, e.g. MBL.JO, DANGCEM.LG)", "", key="ar_symbol", container=c1,
                         from_query=False)


@st.cache_data(show_spinner="Reading the PDF text…")
def texts_for(name, mtime):
    return ps.page_texts(workspace.file_path(name).read_bytes())


try:
    p = workspace.file_path(fname)
    texts = texts_for(fname, p.stat().st_mtime)
except ps.PdfStatementsError as exc:
    st.error(str(exc))
    st.stop()

# ---------------------------------------------------------------- 2. pages
st.markdown("#### 2. Statement pages")
try:
    auto = [i + 1 for i in ps.pick_pages(texts)]
except ps.PdfStatementsError as exc:
    st.warning(str(exc))
    auto = []
pages = st.multiselect(f"Pages sent to the AI ({len(texts)} pages in the PDF; found automatically, add notes pages e.g. for depreciation)",
                       list(range(1, len(texts) + 1)), default=auto, key=f"ar_pages_{fname}")
with st.expander("Preview a page's text"):
    pv = st.number_input("Page", 1, len(texts), pages[0] if pages else 1)
    st.text(texts[int(pv) - 1][:4000] or "(no text on this page)")

# ---------------------------------------------------------------- 3. extract
st.markdown("#### 3. Extract with AI")
s = config.load_settings()
prov = s.get("ai_provider") or next(iter(PROVIDERS))
model = (s.get("ai_models") or {}).get(prov) or PROVIDERS[prov].preferred[0]
st.caption(f"Uses your AI provider from the AI Research page: **{prov} · {model}**. One request; large reports use more of the free quota.")
if st.button("Extract figures", type="primary", disabled=not pages):
    with st.spinner("The AI is reading the statements (about 30–60 s)…"):
        try:
            data = ps.extract_with_ai(texts, [x - 1 for x in pages], prov, model)
            st.session_state["ar_ex"] = ps.to_extraction(data, texts, [x - 1 for x in pages])
            st.session_state["ar_ex_file"] = fname
            audit.log("pdf.extract", f"{fname} pages {pages}")
        except ps.PdfStatementsError as exc:
            st.error(str(exc))

ex: ps.Extraction | None = st.session_state.get("ar_ex") if st.session_state.get("ar_ex_file") == fname else None
if ex is not None:
    # ---------------------------------------------------------------- 4. review
    st.markdown("#### 4. Review")
    m1, m2, m3 = st.columns(3)
    ex.company = m1.text_input("Company", ex.company)
    ex.currency = m2.text_input("Currency (ISO code)", ex.currency, max_chars=3).upper()
    ex.unit = m3.selectbox("Unit the figures are printed in", list(ps.UNITS), index=list(ps.UNITS).index(ex.unit))
    for ok, msg in ex.checks:
        (st.success if ok else st.warning)(msg, icon="✅" if ok else "⚠️")
    if ex.notes:
        st.info(f"AI's notes: {ex.notes}")
    shown = ex.table.copy()
    shown.columns = [c.strftime("%Y-%m-%d") for c in shown.columns]
    st.caption(f"Values as printed (in {ex.unit}; EPS and share counts are not scaled). Edit any cell; blank = not shown in the report.")
    edited = st.data_editor(shown, use_container_width=True, key=f"ar_edit_{fname}")
    where = ex.found.copy()
    where.columns = shown.columns
    st.caption("Where each value was found in the PDF text (page number), or ⚠ if it wasn't: check those on the page preview above.")
    st.dataframe(where.map(lambda v: f"p.{int(v)}" if pd.notna(v) else "⚠"), use_container_width=True)
    # re-run the checks on the edited table
    ex.table = edited.copy()
    ex.table.columns = pd.to_datetime(ex.table.columns)
    ex.table = ex.table.apply(pd.to_numeric, errors="coerce")
    ex.checks = ps.run_checks(ex)

    # ---------------------------------------------------------------- 5. approve
    st.markdown("#### 5. Approve")
    if not symbol:
        st.warning("Enter the ticker to attach these figures to (step 1).")
    bad = [m for ok, m in ex.checks if not ok]
    confirm = st.checkbox("I've checked the flagged values against the PDF" if bad else "I've reviewed the figures",
                          key=f"ar_confirm_{fname}")
    if st.button("Approve and use for this ticker", disabled=not (symbol and confirm and ex.currency)):
        ps.approve(symbol, ex, fname)
        audit.log("pdf.approve", f"{symbol} from {fname}")
        st.success(f"Saved. Equity Research for **{symbol}** now uses these figures (labelled as from this annual report).")

# ---------------------------------------------------------------- approved data
st.markdown("#### Approved annual-report figures")
rows = ps.list_approved()
if not rows:
    st.caption("None yet.")
else:
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    d1, d2 = st.columns([1, 3])
    rm = d1.selectbox("Remove", ["–", *[r["symbol"] for r in rows]])
    if rm != "–" and d2.button(f"Remove {rm}'s PDF figures"):
        ps.delete_approved(rm)
        audit.log("pdf.remove", rm)
        st.rerun()
with st.expander("How this works and its limits"):
    st.markdown(ps.__doc__)
