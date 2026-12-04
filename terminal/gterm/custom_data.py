"""Your own data sources: map a CSV file or a CSV/JSON web address into a dated series.

Plain English: you tell the terminal where the data is (an uploaded CSV, or a URL returning CSV or JSON),
which column holds the date and which column(s) hold values, and how often to refresh it. The data is
then available in the Code Editor (`custom("name")`), to the AI (`get_custom_series`), and on the page.

Refreshing: a URL source is re-downloaded when it's used and older than its refresh interval, or when you
press "Refresh due sources". To refresh on a timetable without opening the app, schedule this command
(cron on Linux/Chromebook, Task Scheduler on Windows):

    cd terminal && python -m gterm.custom_data --refresh

Sources are saved in data/custom_sources.json; the latest data in data/custom/<name>.csv.
"""
from __future__ import annotations

import io
import json
import re
import sys
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

import pandas as pd

from .core import config

MAX_BYTES = 20 * 1024 * 1024
USER_AGENT = "GlobalEquityTerminal/1.0 (personal research tool)"


class CustomDataError(Exception):
    pass


@dataclass
class CustomSource:
    name: str
    kind: str  # "csv_file" | "csv_url" | "json_url"
    location: str  # stored file name (csv_file) or URL
    date_col: str
    value_cols: list = field(default_factory=list)
    json_path: str = ""  # dot path to the list of records inside a JSON response, e.g. "data.observations"
    refresh_hours: float = 24.0
    last_refreshed: str = ""
    notes: str = ""


def _dir():
    d = config.DATA_DIR / "custom"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _store():
    return config.DATA_DIR / "custom_sources.json"


def slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip()).strip("_")[:50]
    if not s:
        raise CustomDataError("Give the source a name.")
    return s


def list_sources() -> list[CustomSource]:
    if not _store().exists():
        return []
    try:
        return [CustomSource(**d) for d in json.loads(_store().read_text())]
    except (json.JSONDecodeError, TypeError):
        return []


def save_sources(sources: list[CustomSource]) -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    _store().write_text(json.dumps([asdict(s) for s in sources], indent=1))


def get_source(name: str) -> CustomSource:
    for s in list_sources():
        if s.name == name:
            return s
    raise CustomDataError(f"No custom source called {name!r}.")


# ---------------------------------------------------------------- reading raw data

def fetch_url(url: str) -> bytes:
    if not url.lower().startswith(("http://", "https://")):
        raise CustomDataError("Only http(s) web addresses are allowed.")
    data, last = None, None
    for ua in (None, USER_AGENT):  # sites differ on which client name they accept (see data/macro.py)
        headers = {"User-Agent": ua} if ua else {}
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                data = r.read(MAX_BYTES + 1)
            break
        except Exception as exc:
            last = exc
            if "Tunnel connection failed" in str(exc):
                break
    if data is None:
        if "Tunnel connection failed" in str(last):
            hint = " The network blocked this host: add it to the allowed domains."
        elif "403" in str(last) or "401" in str(last):
            hint = " The website refused the request."
        else:
            hint = ""
        raise CustomDataError(f"Download failed: {last}.{hint}") from last
    if len(data) > MAX_BYTES:
        raise CustomDataError("Response is larger than 20 MB.")
    return data


def to_table(data: bytes, kind: str, json_path: str = "") -> pd.DataFrame:
    """Raw bytes -> table, before mapping. Used for previews so you can pick the columns."""
    if kind in ("csv_file", "csv_url"):
        try:
            return pd.read_csv(io.BytesIO(data), sep=None, engine="python")  # sniff , ; or tab
        except Exception as exc:
            raise CustomDataError(f"Couldn't read the CSV: {exc}") from exc
    try:
        obj = json.loads(data)
    except json.JSONDecodeError as exc:
        raise CustomDataError("The response isn't valid JSON.") from exc
    for part in [p for p in json_path.split(".") if p]:
        if isinstance(obj, dict) and part in obj:
            obj = obj[part]
        elif isinstance(obj, list) and part.isdigit():
            obj = obj[int(part)]
        else:
            raise CustomDataError(f"JSON path '{json_path}' not found (stopped at '{part}').")
    if isinstance(obj, dict):  # {"2024-01-01": 1.2, ...} style
        obj = [{"date": k, "value": v} for k, v in obj.items()]
    if not isinstance(obj, list):
        raise CustomDataError("The JSON path must point to a list of records.")
    return pd.json_normalize(obj)


def apply_mapping(table: pd.DataFrame, date_col: str, value_cols: list) -> pd.DataFrame:
    if date_col not in table.columns:
        raise CustomDataError(f"Date column '{date_col}' not found. Columns: {', '.join(map(str, table.columns))}")
    missing = [c for c in value_cols if c not in table.columns]
    if missing or not value_cols:
        raise CustomDataError(f"Value column(s) not found: {', '.join(missing) or '(none chosen)'}")
    dates = pd.to_datetime(table[date_col], errors="coerce", utc=True).dt.tz_localize(None)
    out = pd.DataFrame({c: pd.to_numeric(table[c].astype(str).str.replace(",", "").str.replace("%", ""), errors="coerce")
                        for c in value_cols})
    out.index = dates
    out = out[out.index.notna()].sort_index()
    out = out[~out.index.duplicated(keep="last")].dropna(how="all")
    if out.empty:
        raise CustomDataError("No rows with a valid date and numeric values after mapping.")
    out.index.name = "date"
    return out


# ---------------------------------------------------------------- loading with refresh

def _raw(src: CustomSource) -> bytes:
    if src.kind == "csv_file":
        from .workspace import file_path

        return file_path(src.location).read_bytes()
    return fetch_url(src.location)


def is_due(src: CustomSource) -> bool:
    if src.kind == "csv_file":
        return not (_dir() / f"{slug(src.name)}.csv").exists()
    if not src.last_refreshed:
        return True
    age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(src.last_refreshed)).total_seconds() / 3600
    return age_h >= src.refresh_hours


def refresh(src: CustomSource) -> pd.DataFrame:
    df = apply_mapping(to_table(_raw(src), src.kind, src.json_path), src.date_col, src.value_cols)
    df.to_csv(_dir() / f"{slug(src.name)}.csv")
    sources = list_sources()
    for s in sources:
        if s.name == src.name:
            s.last_refreshed = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save_sources(sources)
    return df


def load(name: str, force: bool = False) -> pd.DataFrame:
    src = get_source(name)
    cache = _dir() / f"{slug(src.name)}.csv"
    if force or is_due(src):
        try:
            return refresh(src)
        except CustomDataError:
            if not cache.exists():
                raise  # nothing older to fall back to
    return pd.read_csv(cache, index_col=0, parse_dates=True)


def refresh_due() -> list[tuple[str, str]]:
    """Refresh every source that is due. Returns [(name, "ok: N rows" | "error: …")]."""
    out = []
    for s in list_sources():
        if not is_due(s):
            out.append((s.name, "up to date"))
            continue
        try:
            out.append((s.name, f"ok: {len(refresh(s))} rows"))
        except CustomDataError as exc:
            out.append((s.name, f"error: {exc}"))
    return out


# ---------------------------------------------------------------- broker import

def holdings_from_alpaca(positions: pd.DataFrame) -> list[dict]:
    """Alpaca positions -> portfolio holdings (quantity, average cost)."""
    if positions is None or positions.empty:
        return []
    return [{"symbol": r.symbol, "quantity": float(r.qty), "cost_price": float(r.avg_entry_price)} for r in positions.itertuples()]


if __name__ == "__main__":
    if "--refresh" in sys.argv:
        for name, status in refresh_due():
            print(f"{name}: {status}")
    else:
        print(__doc__)
