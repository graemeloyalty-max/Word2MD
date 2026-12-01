"""Research notes and a simple file store (annual reports, models, exports).

Notes are Markdown files in data/notes/ with a small JSON header line (title, tickers, timestamps).
Files are stored in data/files/ under a cleaned name (no folders, no '..'), up to MAX_FILE_MB each.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .core import config

MAX_FILE_MB = 50
HEADER = "<!-- gterm-note "


def _dir(name: str) -> Path:
    d = config.DATA_DIR / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# ---------------------------------------------------------------- notes

@dataclass
class Note:
    id: str
    title: str
    body: str = ""
    tickers: list = field(default_factory=list)
    created: str = ""
    updated: str = ""


def _note_path(note_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", note_id):
        raise ValueError("bad note id")
    return _dir("notes") / f"{note_id}.md"


def save_note(note: Note) -> Note:
    if not note.id:
        note.id = time.strftime("%Y%m%d-%H%M%S") + "-" + (re.sub(r"[^a-z0-9]+", "-", note.title.lower()).strip("-")[:40] or "note")
        note.created = _now()
    note.updated = _now()
    note.tickers = sorted({t.strip().upper() for t in note.tickers if t and t.strip()})
    meta = {"title": note.title, "tickers": note.tickers, "created": note.created, "updated": note.updated}
    _note_path(note.id).write_text(f"{HEADER}{json.dumps(meta)} -->\n{note.body}")
    return note


def load_note(note_id: str) -> Note:
    text = _note_path(note_id).read_text()
    first, _, body = text.partition("\n")
    meta = {}
    if first.startswith(HEADER):
        try:
            meta = json.loads(first[len(HEADER):].rsplit("-->", 1)[0])
        except json.JSONDecodeError:
            body = text
    else:
        body = text
    return Note(note_id, meta.get("title", note_id), body, meta.get("tickers", []), meta.get("created", ""), meta.get("updated", ""))


def list_notes(query: str = "", ticker: str = "") -> list[Note]:
    notes = []
    for p in _dir("notes").glob("*.md"):
        try:
            n = load_note(p.stem)
        except (ValueError, OSError):
            continue
        if ticker and ticker.upper() not in n.tickers:
            continue
        if query and query.lower() not in (n.title + " " + n.body).lower():
            continue
        notes.append(n)
    return sorted(notes, key=lambda n: n.updated, reverse=True)


def delete_note(note_id: str) -> None:
    _note_path(note_id).unlink(missing_ok=True)


# ---------------------------------------------------------------- files

def safe_filename(name: str) -> str:
    base = Path(str(name).replace("\\", "/")).name  # drop any folders
    base = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" .")
    if not base or base in (".", ".."):
        raise ValueError("bad file name")
    return base[:120]


def save_file(name: str, data: bytes) -> Path:
    if len(data) > MAX_FILE_MB * 1024 * 1024:
        raise ValueError(f"File is larger than {MAX_FILE_MB} MB.")
    p = _dir("files") / safe_filename(name)
    if p.exists():  # keep both: add a number
        stem, suf, k = p.stem, p.suffix, 2
        while (p := _dir("files") / f"{stem} ({k}){suf}").exists():
            k += 1
    p.write_bytes(data)
    return p


def list_files() -> list[dict]:
    out = []
    for p in sorted(_dir("files").iterdir()):
        if p.is_file():
            st = p.stat()
            out.append({"name": p.name, "size_kb": round(st.st_size / 1024, 1),
                        "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M"), "path": p})
    return out


def file_path(name: str) -> Path:
    p = _dir("files") / safe_filename(name)
    if p.parent != _dir("files") or not p.exists():
        raise FileNotFoundError(name)
    return p


def delete_file(name: str) -> None:
    file_path(name).unlink(missing_ok=True)
