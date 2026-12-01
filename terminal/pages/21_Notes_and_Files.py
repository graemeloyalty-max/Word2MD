import io

import pandas as pd
import streamlit as st

from gterm import ui, workspace as ws
from gterm.core import audit

ui.page_setup("Notes & Files", "🗂️")
t_notes, t_files = st.tabs(["📝 Research notes", "📁 Files"])

with t_notes:
    c1, c2, c3 = st.columns([2, 1, 1])
    q = c1.text_input("Search notes", "")
    tick = c2.text_input("Ticker filter", "").strip().upper()
    notes = ws.list_notes(q, tick)
    labels = ["(new note)"] + [f"{n.title} · {', '.join(n.tickers) or 'no tickers'} · {n.updated}" for n in notes]
    pick = c3.selectbox("Open", range(len(labels)), format_func=lambda i: labels[i])
    note = ws.Note("", "") if pick == 0 else notes[pick - 1]
    k = note.id or "new"
    a, b = st.columns([3, 2])
    title = a.text_input("Title", note.title, key=f"t_{k}")
    tickers = b.text_input("Tickers (comma-separated)", ", ".join(note.tickers), key=f"k_{k}")
    e1, e2 = st.columns(2)
    body = e1.text_area("Markdown", note.body, height=380, key=f"b_{k}",
                        placeholder="## Thesis\n- …\n\n## Risks\n- …\n\n## Valuation\nDCF €281 vs €190 [Equity Research, 2026-11-25]")
    with e2:
        st.caption("Preview")
        with st.container(border=True, height=380):
            st.markdown(body or "_Nothing yet._")
    s1, s2, s3 = st.columns([1, 1, 4])
    if s1.button("💾 Save note", type="primary", use_container_width=True):
        if not title.strip():
            st.warning("Give the note a title.")
        else:
            saved = ws.save_note(ws.Note(note.id, title.strip(), body, tickers.split(","), note.created))
            audit.log("note.save", saved.id)
            st.toast("Saved")
            st.rerun()
    if s2.button("🗑 Delete", use_container_width=True, disabled=pick == 0):
        ws.delete_note(note.id)
        audit.log("note.delete", note.id)
        st.rerun()
    if pick:
        s3.download_button("⬇ Markdown", f"# {note.title}\n\n{note.body}".encode(), f"{note.id}.md", "text/markdown")

with t_files:
    up = st.file_uploader(f"Upload files (up to {ws.MAX_FILE_MB} MB each): annual reports, models, data…", accept_multiple_files=True)
    if up and st.button(f"Save {len(up)} file(s)", type="primary"):
        for f in up:
            try:
                p = ws.save_file(f.name, f.getvalue())
                audit.log("file.upload", p.name)
            except ValueError as exc:
                st.error(f"{f.name}: {exc}")
        st.rerun()
    files = ws.list_files()
    if not files:
        st.info("No files yet.")
    else:
        st.dataframe(pd.DataFrame(files).drop(columns=["path"]), use_container_width=True, hide_index=True)
        name = st.selectbox("File", [f["name"] for f in files])
        p = ws.file_path(name)
        d1, d2 = st.columns([1, 5])
        d1.download_button("⬇ Download", p.read_bytes(), name, use_container_width=True)
        if d2.button("🗑 Delete file"):
            ws.delete_file(name)
            audit.log("file.delete", name)
            st.rerun()
        suf = p.suffix.lower()
        if suf == ".pdf":
            try:
                st.pdf(p.read_bytes(), height=800)
            except Exception:  # viewer extra missing (pip install "streamlit[pdf]"): show the text instead
                from pypdf import PdfReader

                reader = PdfReader(str(p))
                st.caption(f"PDF viewer not installed; showing the text of the first pages ({len(reader.pages)} pages in total).")
                st.text("\n\n".join((pg.extract_text() or "") for pg in reader.pages[:5])[:20000])
        elif suf in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
            st.image(p.read_bytes())
        elif suf == ".csv":
            st.dataframe(pd.read_csv(p, nrows=2000), use_container_width=True)
        elif suf in (".xlsx", ".xls"):
            st.dataframe(pd.read_excel(p, nrows=2000), use_container_width=True)
        elif suf in (".txt", ".md", ".json", ".py"):
            st.code(p.read_text(errors="replace")[:20000])
        else:
            st.caption("No preview for this file type; download it to open.")
