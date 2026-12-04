import io

import pandas as pd
import streamlit as st

from gterm import sheet as sh
from gterm import ui
from gterm.data import registry

ui.page_setup("Spreadsheet", "📗")
N_ROWS, N_COLS = 30, 12
COLS = [sh.col_letters(c) for c in range(1, N_COLS + 1)]

lib = sh.list_sheets()
c1, c2 = st.columns([3, 1])
choice = c1.selectbox("Sheet", ["(new sheet)"] + list(lib), index=1)
grid = {} if choice == "(new sheet)" else lib[choice]

raw = pd.DataFrame(sh.from_grid(grid, N_ROWS, N_COLS), columns=COLS, index=range(1, N_ROWS + 1))
st.caption("Edit cells below: numbers, text, or formulas starting with = (e.g. =PRICE(A2), =SUM(C2:C6), =IF(H2>0.1,\"cheap\",\"\")). "
           "Press **Calculate** to see results.")
edited = st.data_editor(raw, use_container_width=True, height=320, key=f"sheet_{choice}",
                        column_config={c: st.column_config.TextColumn(c, width="small") for c in COLS})
new_grid = sh.to_grid(edited.values.tolist())

b1, b2, b3, b4 = st.columns([1, 2, 1, 1])
calc = b1.button("▶ Calculate", type="primary", use_container_width=True)
name = b2.text_input("Save as", "" if choice.startswith(("(", "Example")) else choice, placeholder="sheet name", label_visibility="collapsed")
if b3.button("💾 Save", use_container_width=True):
    if name.strip():
        sh.save_sheet(name, new_grid)
        st.toast("Saved")
        st.rerun()
    else:
        st.warning("Enter a name to save.")
if b4.button("🗑 Delete", use_container_width=True, disabled=choice.startswith(("(", "Example"))):
    sh.delete_sheet(choice)
    st.rerun()

if calc or st.session_state.get("sheet_last") == (choice, tuple(sorted(new_grid.items()))):
    with st.spinner("Calculating (live data is fetched once per symbol)…"):
        vals = sh.evaluate(new_grid, sh.data_functions())
    st.session_state["sheet_last"] = (choice, tuple(sorted(new_grid.items())))
    used_rows = max([int(k[len(k.rstrip("0123456789")):]) for k in new_grid] or [1])
    used_cols = max([sh.col_index(k.rstrip("0123456789")) for k in new_grid] or [1])
    out = pd.DataFrame([[vals.get(f"{sh.col_letters(c)}{r}") for c in range(1, used_cols + 1)] for r in range(1, used_rows + 1)],
                       columns=COLS[:used_cols], index=range(1, used_rows + 1))

    def fmt(v):
        if v is None or (isinstance(v, float) and v != v):  # empty cells (pandas turns them into NaN)
            return ""
        if isinstance(v, bool):
            return "TRUE" if v else "FALSE"
        if isinstance(v, float):
            return f"{v:,.4g}" if abs(v) < 1e6 else f"{v:,.0f}"
        return str(v)

    shown = out.map(fmt)
    st.dataframe(shown.style.map(lambda s: "color:#dc2626" if isinstance(s, str) and s.startswith("#") else ""),
                 use_container_width=True, height=min(38 * (used_rows + 1), 600))
    errs = sum(1 for v in vals.values() if isinstance(v, str) and v.startswith("#"))
    st.caption(f"Live data source: **{registry.active_source_name()}** · {len(vals)} cells, {errs} error(s) · values as of now")
    e1, e2 = st.columns(2)
    e1.download_button("⬇ Values as CSV", out.to_csv().encode(), f"{name or 'sheet'}.csv", "text/csv", use_container_width=True)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        out.to_excel(xw, sheet_name="values")
        pd.DataFrame(sh.from_grid(new_grid, used_rows, used_cols), columns=COLS[:used_cols], index=range(1, used_rows + 1)).to_excel(xw, sheet_name="formulas")
    e2.download_button("⬇ Excel (values + formulas)", buf.getvalue(), f"{name or 'sheet'}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)

with st.expander("Formula reference"):
    st.markdown(sh.__doc__)
    st.markdown("""
| Function | Returns |
|---|---|
| `PRICE(sym)`, `CHANGE(sym)`, `NAME(sym)`, `CCY(sym)` | latest price, day change (fraction), name, currency |
| `RETURN(sym, "1y")`, `VOL(sym, "1y")` | total return, annualised volatility over 1mo…5y |
| `FX("EUR","ZAR")` | latest exchange rate |
| `PE(sym)`, `EVEBITDA(sym)`, `PB(sym)`, `MCAP(sym)` | trailing multiples and market cap |
| `DCF(sym)`, `UPSIDE(sym)`, `QUALITY(sym)` | DCF value per share and upside (default assumptions), quality score |
| `MACRO("Inflation (CPI)", "South Africa")` | latest annual value (World Bank) |
| `RATE("ECB deposit facility")` | latest policy rate |
""")
