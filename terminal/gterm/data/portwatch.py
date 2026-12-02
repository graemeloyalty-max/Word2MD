"""IMF PortWatch: port and chokepoint ship traffic estimated from satellite AIS signals (free, no key).

Plain English: ships broadcast their position (AIS). The IMF turns those signals into daily counts of
ships passing 28 chokepoints (Suez, Panama, Hormuz, Bab el-Mandeb, Malacca, Cape of Good Hope…) and
of port calls plus estimated import/export tonnage for ~2,000 ports. Data runs a few days behind real
time, and daily figures are noisy, so the page uses 7-day averages and compares with the past year.

- n_total / portcalls: number of ships; capacity: their combined deadweight tonnage (carrying capacity).
- import / export: estimated metric tonnes loaded or unloaded at a port.
- Disruptions: natural-hazard events (cyclones, earthquakes, floods, fires) flagged as affecting ports.

Data: services9.arcgis.com (the IMF's ArcGIS host for PortWatch). Live ship positions are not included.
"""
from __future__ import annotations

import json
import urllib.parse
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from .base import DataSourceError
from .macro import _get

BASE = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services"
DAILY_TTL = 6 * 3600
REF_TTL = 7 * 86400
VESSEL_TYPES = {"All ships": "n_total", "Tankers": "n_tanker", "Container": "n_container", "Dry bulk": "n_dry_bulk",
                "General cargo": "n_general_cargo", "Ro-Ro": "n_roro"}


def _query(service: str, where: str = "1=1", fields: str = "*", order: str = "", ttl: float = DAILY_TTL,
           page: int = 1000, limit: int = 50_000) -> pd.DataFrame:
    """ArcGIS feature-service query with paging (services cap rows per request)."""
    rows, offset = [], 0
    while offset < limit:
        q = {"where": where, "outFields": fields, "returnGeometry": "false", "f": "json",
             "resultOffset": offset, "resultRecordCount": page}
        if order:
            q["orderByFields"] = order
        raw = _get(f"{BASE}/{service}/FeatureServer/0/query?{urllib.parse.urlencode(q)}", ttl)
        try:
            d = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DataSourceError("PortWatch returned an unexpected response") from exc
        if "error" in d:
            raise DataSourceError(f"PortWatch query failed: {d['error'].get('message') or d['error'].get('details')}")
        feats = [f["attributes"] for f in d.get("features", [])]
        rows += feats
        if not d.get("exceededTransferLimit") or not feats:
            break
        offset += len(feats)
    return pd.DataFrame(rows)


def _since(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


def _sql_list(ids) -> str:
    return ",".join("'" + str(i).replace("'", "''") + "'" for i in ids)


# ---------------------------------------------------------------- reference lists

def chokepoints() -> pd.DataFrame:
    df = _query("PortWatch_chokepoints_database", fields="portid,portname,lat,lon,vessel_count_total,industry_top1", ttl=REF_TTL)
    return df.sort_values("vessel_count_total", ascending=False).reset_index(drop=True)


def ports(country: str | None = None) -> pd.DataFrame:
    where = "1=1" if not country else f"country = '{country.replace(chr(39), chr(39) * 2)}' OR countrynoaccents = '{country.replace(chr(39), chr(39) * 2)}'"
    df = _query("PortWatch_ports_database", where, "portid,portname,country,ISO3,lat,lon,vessel_count_total,industry_top1,"
                "share_country_maritime_import,share_country_maritime_export", ttl=REF_TTL)
    return df.sort_values("vessel_count_total", ascending=False).reset_index(drop=True) if not df.empty else df


def countries() -> list[str]:
    df = _query("PortWatch_ports_database", fields="country", ttl=REF_TTL, limit=5000)
    return sorted(df["country"].dropna().unique()) if not df.empty else []


# ---------------------------------------------------------------- daily data

def _dates(df: pd.DataFrame) -> pd.DataFrame:
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"])
    return df


def chokepoint_daily(portids: list[str] | None = None, days: int = 400) -> pd.DataFrame:
    where = f"date >= DATE '{_since(days)}'"
    if portids:
        where += f" AND portid IN ({_sql_list(portids)})"
    df = _query("Daily_Chokepoints_Data", where, "date,portid,portname," + ",".join(VESSEL_TYPES.values()) + ",capacity",
                order="date", page=10000)
    return _dates(df)


def port_daily(portids: list[str], days: int = 400) -> pd.DataFrame:
    """One request per port: the port table is huge, and combining ports forces slow paging (measured: 4 ports in one
    query took ~125 s; one port at a time ~0.5 s each)."""
    frames = []
    for pid in portids:
        where = f"portid = '{str(pid).replace(chr(39), chr(39) * 2)}' AND date >= DATE '{_since(min(days, 950))}'"
        frames.append(_query("Daily_Ports_Data", where, "date,portid,portname,country,portcalls,portcalls_tanker,portcalls_container,"
                             "portcalls_dry_bulk,import,export", page=1000))
    frames = [f for f in frames if not f.empty]
    return _dates(pd.concat(frames, ignore_index=True).sort_values("date")) if frames else pd.DataFrame()


def disruptions(since_days: int = 365) -> pd.DataFrame:
    year = (date.today() - timedelta(days=since_days)).year
    df = _query("portwatch_disruptions_database", f"year >= {year}",
                "eventname,eventtype,alertlevel,country,fromdate,todate,affectedports,n_affectedports,lat,long",
                order="fromdate DESC", limit=2000)
    if df.empty:
        return df
    for c in ("fromdate", "todate"):
        df[c] = pd.to_datetime(pd.to_numeric(df[c], errors="coerce"), unit="ms", utc=True).dt.tz_localize(None)
    cutoff = pd.Timestamp(date.today() - timedelta(days=since_days))
    df["eventtype"] = df["eventtype"].map({"TC": "Tropical cyclone", "EQ": "Earthquake", "FL": "Flood", "WF": "Wildfire",
                                           "VO": "Volcano", "DR": "Drought"}).fillna(df["eventtype"])
    return df[df["fromdate"] >= cutoff].reset_index(drop=True)


# ---------------------------------------------------------------- analysis

def summarise(daily: pd.DataFrame, key: str, value: str) -> pd.DataFrame:
    """Per location: latest date, last-7-day average, average over the previous year, and the change.
    'vs 1y avg' compares the latest 7 days with the average day over the 365 days before them."""
    rows = []
    for name, g in daily.groupby(key):
        s = g.set_index("date")[value].astype(float).sort_index()
        s = s.asfreq("D").fillna(0) if len(s) else s
        if len(s) < 14:
            continue
        last7 = s.iloc[-7:].mean()
        prior = s.iloc[-372:-7]
        base = prior.mean() if len(prior) else float("nan")
        same_week_ly = s[(s.index > s.index[-1] - pd.Timedelta(days=372)) & (s.index <= s.index[-1] - pd.Timedelta(days=365))]
        rows.append({key: name, "latest date": s.index[-1].date(), "last 7d avg": last7, "1y avg": base,
                     "vs 1y avg": (last7 / base - 1) if base else float("nan"),
                     "vs same week last year": (last7 / same_week_ly.mean() - 1) if len(same_week_ly) and same_week_ly.mean() else float("nan")})
    return pd.DataFrame(rows)


def flag(change: float) -> str:
    if change != change:
        return ""
    if change <= -0.5:
        return "severe drop"
    if change <= -0.2:
        return "below normal"
    if change >= 0.2:
        return "above normal"
    return "normal"


def as_of() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
