"""Workspace export: one ZIP with everything you've made, for backup or moving to another machine.

Included: settings (no keys), watchlists and portfolios (workspace.sqlite + CSV copies), agent settings,
MCP server list, research reports, notes, spreadsheets, scripts, workflows, custom data sources and their
latest data, uploaded files (optional) and the audit log.
Never included: .env (API keys) or the market-data cache. Users (password hashes) only if you tick the option.
"""
from __future__ import annotations

import io
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime, timezone

import pandas as pd

from .core import config

FILES = ["settings.json", "agents.json", "mcp_servers.json", "custom_sources.json", "audit.log"]
FOLDERS = ["reports", "notes", "sheets", "scripts", "workflows", "custom"]


def build(include_files: bool = True, include_users: bool = False) -> tuple[bytes, list[str]]:
    d = config.DATA_DIR
    buf, names = io.BytesIO(), []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        def add(path, arc):
            z.write(path, arc)
            names.append(arc)

        for f in FILES + (["users.json"] if include_users else []):
            if (d / f).exists():
                add(d / f, f)
        for folder in FOLDERS + (["files"] if include_files else []):
            for p in sorted((d / folder).rglob("*")) if (d / folder).exists() else []:
                if p.is_file():
                    add(p, str(p.relative_to(d)))
        db = d / "workspace.sqlite"
        if db.exists():
            add(db, "workspace.sqlite")
            with closing(sqlite3.connect(db)) as con:
                for table, query in [("watchlists", "SELECT w.name AS watchlist, i.symbol FROM watchlist w JOIN watchlist_item i ON i.watchlist_id = w.id"),
                                     ("portfolios", "SELECT p.name AS portfolio, h.symbol, h.quantity, h.cost_price FROM portfolio p JOIN holding h ON h.portfolio_id = p.id"),
                                     ("alerts", "SELECT symbol, direction, level FROM alert")]:
                    try:
                        csv = pd.read_sql_query(query, con).to_csv(index=False)
                    except Exception:
                        continue
                    z.writestr(f"csv/{table}.csv", csv)
                    names.append(f"csv/{table}.csv")
        z.writestr("README.txt", f"Global Equity Terminal workspace export, {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}.\n"
                                 "To restore: copy these files into terminal/data/ on the other machine.\n"
                                 "API keys are NOT included: re-enter them in Settings.\n")
    return buf.getvalue(), names
