"""Audit log: who did what, when. One JSON line per event in data/audit.log.

Logged: sign-ins (success and failure) and sign-outs, settings and API-key changes (key names only, never
values), user management, paper orders sent or cancelled, code runs, MCP server changes, and deletions.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from . import config


def _path():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    return config.DATA_DIR / "audit.log"


def current_user() -> str:
    try:
        import streamlit as st

        return st.session_state.get("auth_user") or "local"
    except Exception:
        return "system"


def log(action: str, detail: str = "", user: str | None = None) -> None:
    entry = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"), "user": user or current_user(),
             "action": action, "detail": str(detail)[:300]}
    with open(_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def read(limit: int = 500) -> list[dict]:
    p = _path()
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8").splitlines()[-limit:]
    out = []
    for ln in reversed(lines):
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return out
