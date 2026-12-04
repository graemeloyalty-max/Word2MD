"""Macro data adapters: FRED, World Bank, IMF, ECB and SARB. All free.

Each source has a small `parse_*` function (pure, tested on sample responses) and a
fetch function that downloads, parses and caches. Every result is a `MacroSeries`
carrying its source, the exact URL and the retrieval time.

| Source | What | Key? |
|---|---|---|
| FRED (St Louis Fed) | US series: rates, yields, inflation, plus some OECD series for other countries | optional (keyless CSV used otherwise) |
| World Bank | annual GDP growth, inflation, unemployment, trade for every country | no |
| IMF DataMapper | World Economic Outlook series, including forecasts | no |
| ECB Data Portal | euro-area policy rates, HICP inflation, euro yield curve | no |
| SARB | South African policy and market rates (current values) | no |
"""
from __future__ import annotations

import io
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timezone

import pandas as pd

from ..core import cache, config
from .base import DataSourceError

TTL_S = 12 * 3600
USER_AGENT = "GlobalEquityTerminal/1.0 (personal research tool)"


@dataclass
class MacroSeries:
    id: str
    title: str
    units: str
    series: pd.Series  # DatetimeIndex -> float
    source: str
    url: str
    as_of: datetime
    forecast_from: pd.Timestamp | None = None  # first date that is a forecast (IMF), if any

    @property
    def last(self) -> tuple[pd.Timestamp, float]:
        s = self.series.dropna()
        return s.index[-1], float(s.iloc[-1])


# Websites disagree about which client name (User-Agent) they accept. Tested from a GitHub Codespace (Dec 2026):
# the IMF (403) and FRED (dropped connection) refuse a custom name but accept Python's standard one, while
# Polymarket's price server (Cloudflare) refuses the standard name and accepts the custom one. So: try the standard
# name first, fall back to the custom one, and remember per host which worked.
_UA_CHOICE: dict[str, str | None] = {}


def _is_proxy_refusal(exc) -> bool:
    """The Claude sandbox's network refused the host (not the website itself)."""
    return "Tunnel connection failed" in str(exc) or "agent proxy" in str(exc)


def _open(url: str, ua: str | None) -> bytes:
    headers = {"Accept": "*/*"}
    if ua:
        headers["User-Agent"] = ua
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=45) as r:
        return r.read()


def _get(url: str, ttl_s: float = TTL_S) -> bytes:
    """Download with caching. Tries the standard and the custom client name (see above), retries once on a
    timeout, and gives a message that says who refused: the website, a rate limit, or the sandbox network."""
    key = f"macro|{url}"
    if (hit := cache.get(key, ttl_s)) is not None:
        return hit
    host = urllib.parse.urlparse(url).hostname or ""
    known = _UA_CHOICE.get(host, "?")
    order = [known] if known != "?" else [None, USER_AGENT]
    order += [u for u in (None, USER_AGENT) if u not in order]
    last_exc = None
    for ua in order:
        for attempt in range(2):
            try:
                body = _open(url, ua)
                _UA_CHOICE[host] = ua
                cache.put(key, body)
                return body
            except urllib.error.HTTPError as exc:
                last_exc = exc
                break  # a definite answer from the site: try the other client name, don't repeat this one
            except Exception as exc:  # timeouts, resets, dropped connections
                last_exc = exc
                if _is_proxy_refusal(exc):
                    break
        if last_exc is not None and _is_proxy_refusal(last_exc):
            break  # the network refuses the host whatever name we send
        if isinstance(last_exc, urllib.error.HTTPError) and last_exc.code == 429:
            break  # rate limit: another name won't help
    msg = str(last_exc)
    if _is_proxy_refusal(last_exc):
        hint = " The network blocked this host: add it to the allowed domains."
    elif isinstance(last_exc, urllib.error.HTTPError) and last_exc.code == 429:
        hint = " The service is rate-limiting requests: try again in a few minutes."
    elif isinstance(last_exc, urllib.error.HTTPError) and last_exc.code in (401, 403):
        hint = " The website refused the request (it may block automated access from cloud servers)."
    else:
        hint = ""
    raise DataSourceError(f"{host} request failed: {msg}.{hint}") from last_exc


def _now():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- FRED

def parse_fred_csv(text: str) -> pd.Series:
    df = pd.read_csv(io.StringIO(text))
    date_col = df.columns[0]  # "DATE" or "observation_date"
    s = pd.to_numeric(df.iloc[:, 1], errors="coerce")  # FRED uses "." for missing
    s.index = pd.to_datetime(df[date_col])
    return s.dropna()


def parse_fred_json(payload: dict) -> pd.Series:
    obs = payload.get("observations", [])
    s = pd.Series({pd.Timestamp(o["date"]): o["value"] for o in obs})
    return pd.to_numeric(s, errors="coerce").dropna()


def fred(series_id: str, title: str = "", units: str = "") -> MacroSeries:
    key = config.get_key("FRED_API_KEY")
    if key:
        url = ("https://api.stlouisfed.org/fred/series/observations?"
               + urllib.parse.urlencode({"series_id": series_id, "api_key": key, "file_type": "json"}))
        s = parse_fred_json(json.loads(_get(url)))
        shown_url = url.replace(key, "***")
    else:
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={urllib.parse.quote(series_id)}"
        s = parse_fred_csv(_get(url).decode())
        shown_url = url
    if s.empty:
        raise DataSourceError(f"FRED returned no data for {series_id}")
    return MacroSeries(series_id, title or series_id, units, s, "FRED", shown_url, _now())


# ---------------------------------------------------------------- BIS (central bank policy rates, consumer prices)

BIS_URL = "https://stats.bis.org/api/v2/data/dataflow/BIS/{flow}/1.0/{key}?startPeriod={start}&format=csv"
ISO2 = {"South Africa": "ZA", "Brazil": "BR", "India": "IN", "China": "CN", "Taiwan": "TW", "South Korea": "KR",
        "Mexico": "MX", "Indonesia": "ID", "Malaysia": "MY", "Thailand": "TH", "Turkey": "TR", "Saudi Arabia": "SA",
        "Poland": "PL", "Egypt": "EG", "Colombia": "CO", "Chile": "CL", "Peru": "PE", "Philippines": "PH", "Hungary": "HU",
        "Czech Republic": "CZ", "Israel": "IL", "United States": "US", "Euro area": "XM", "United Kingdom": "GB", "Japan": "JP",
        "Switzerland": "CH", "Sweden": "SE", "Norway": "NO", "Canada": "CA", "Australia": "AU", "Argentina": "AR",
        "Germany": "DE", "France": "FR", "Italy": "IT", "Spain": "ES", "Netherlands": "NL"}


def parse_bis_csv(text: str) -> dict[str, pd.Series]:
    """BIS SDMX CSV -> {country code: monthly series}."""
    df = pd.read_csv(io.StringIO(text))
    if df.empty or "REF_AREA" not in df:
        return {}
    df["date"] = pd.to_datetime(df["TIME_PERIOD"].astype(str).str[:7]) + pd.offsets.MonthEnd(0)
    df["OBS_VALUE"] = pd.to_numeric(df["OBS_VALUE"], errors="coerce")
    return {a: g.set_index("date")["OBS_VALUE"].dropna().sort_index() for a, g in df.groupby("REF_AREA")}


def bis(flow: str, countries: list[str], suffix: str = "", years: int = 6) -> dict[str, MacroSeries]:
    """Monthly BIS series for several countries in one request. flow WS_CBPOL = policy rates; WS_LONG_CPI (+ suffix '.771')
    = consumer prices, % change on a year earlier."""
    codes = [ISO2[c] for c in countries if c in ISO2]
    if not codes:
        return {}
    start = f"{_now().year - years}-01"
    url = BIS_URL.format(flow=flow, key=f"M.{'+'.join(codes)}{suffix}", start=start)
    by_code = parse_bis_csv(_get(url, 12 * 3600).decode())
    names = {v: k for k, v in ISO2.items()}
    title = {"WS_CBPOL": "Central bank policy rate", "WS_LONG_CPI": "Consumer price inflation, % y/y"}.get(flow, flow)
    return {names[c]: MacroSeries(f"{flow}.{c}", f"{title}: {names[c]}", "%", s, "BIS", url, _now()) for c, s in by_code.items()}


# ---------------------------------------------------------------- Brazil Treasury (Tesouro Direto daily rates)

TESOURO_URL = ("https://www.tesourotransparente.gov.br/ckan/dataset/df56aa42-484a-4a59-8184-7676580c81e3/resource/"
               "796d2059-14e9-44e3-80c9-2d9e30b405c1/download/PrecoTaxaTesouroDireto.csv")


def parse_tesouro(raw: bytes, target_years: float = 10.0) -> tuple[float, str, pd.Timestamp]:
    """Daily Tesouro Direto file -> yield (%) of the fixed-rate bond with coupons (NTN-F, 'Tesouro Prefixado com Juros
    Semestrais') whose maturity is closest to `target_years`, on the latest date. Returns (yield %, bond, date)."""
    d = pd.read_csv(io.BytesIO(raw), sep=";", decimal=",", encoding="latin1")
    d = d[d["Tipo Titulo"] == "Tesouro Prefixado com Juros Semestrais"].copy()
    if d.empty:
        raise DataSourceError("Tesouro file has no fixed-rate (NTN-F) bonds")
    d["base"] = pd.to_datetime(d["Data Base"], dayfirst=True)
    d["mat"] = pd.to_datetime(d["Data Vencimento"], dayfirst=True)
    d = d[(d["base"] == d["base"].max()) & (d["Taxa Compra Manha"] > 0)]
    if d.empty:
        raise DataSourceError("No NTN-F yields on the latest Tesouro date")
    d["gap"] = ((d["mat"] - d["base"]).dt.days / 365.25 - target_years).abs()
    r = d.sort_values("gap").iloc[0]
    return float(r["Taxa Compra Manha"]), f"NTN-F {r['mat']:%b %Y}", r["base"]


def tesouro_10y() -> tuple[float, str, pd.Timestamp]:
    return parse_tesouro(_get(TESOURO_URL, 20 * 3600))


# ---------------------------------------------------------------- Turkey (central bank EVDS, free key)

EVDS = "https://evds3.tcmb.gov.tr/igmevdsms-dis"


def _evds(path: str, ttl: float) -> object:
    key = config.get_key("EVDS_API_KEY")
    if not key:
        raise DataSourceError("Turkey's bond yield needs a free EVDS API key from the central bank (evds3.tcmb.gov.tr): "
                              "add EVDS_API_KEY in Settings → API keys.")
    cache_key = f"evds|{path}"
    if (hit := cache.get(cache_key, ttl)) is not None:
        return hit
    req = urllib.request.Request(f"{EVDS}/{path}", headers={"key": key, "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            obj = json.loads(r.read())
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise DataSourceError("EVDS refused the API key: check EVDS_API_KEY in Settings.") from exc
        raise DataSourceError(f"EVDS request failed: {exc}") from exc
    except Exception as exc:
        raise DataSourceError(f"EVDS request failed: {exc}") from exc
    cache.put(cache_key, obj)
    return obj


def pick_turkey_strip(series_list: list, today: date, target_years: float = 10.0) -> dict | None:
    """From EVDS's government bond list, the PRINCIPAL strip ('A') of a nominal fixed-coupon 10-year bond (group code like
    121T2A050935; 'DA' groups are inflation-linked) whose maturity is closest to `target_years` from today."""
    best = None
    for g in series_list:
        name, code = g.get("SERIE_NAME_ENG", ""), g.get("SERIE_CODE", "")
        m = re.search(r"\(\s*\d\d\.\d\d\.\d{4}\s+(\d\d)\.(\d\d)\.(\d{4})\s*\)\s*Value \((\d+)T2A\d{6}\)", name)
        if not m or code.endswith(".ORAN"):
            continue
        mat = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        years = (mat - today).days / 365.25
        if years < 3:
            continue
        gap = abs(years - target_years)
        if best is None or gap < best["gap"]:
            best = {"code": code, "maturity": mat, "gap": gap, "isin": name.split()[0]}
    return best


def turkey_10y() -> tuple[float, str, pd.Timestamp]:
    """Yield (%) of the principal strip of Turkey's ~10-year fixed-coupon lira bond: a zero-coupon instrument, so
    yield = (100 / price)^(1 / years) - 1, with no day-count or coupon conventions to guess."""
    today = _now().date()
    lst = _evds("serieList/type=json&code=bie_pydibs", 86400)
    pick = pick_turkey_strip(lst, today)
    if not pick:
        raise DataSourceError("No 10-year principal strip in the EVDS bond list.")
    start = (today - pd.Timedelta(days=14)).strftime("%d-%m-%Y")
    d = _evds(f"series={pick['code']}&startDate={start}&endDate={today:%d-%m-%Y}&type=json", 6 * 3600)
    col = pick["code"].replace(".", "_")
    obs = [(it["Tarih"], it.get(col)) for it in d.get("items", []) if it.get(col)]
    if not obs:
        raise DataSourceError("EVDS returned no recent price for the Turkish bond strip.")
    when, price = obs[-1]
    when = pd.Timestamp(datetime.strptime(when, "%d-%m-%Y"))
    years = (pd.Timestamp(pick["maturity"]) - when).days / 365.0
    y = ((100.0 / float(price)) ** (1 / years) - 1) * 100
    return y, f"{pick['isin']} principal strip, matures {pick['maturity']:%b %Y}", when


# ---------------------------------------------------------------- China (CFETS / ChinaMoney; Ministry of Finance curve as backup)

CHINAMONEY_URL = ("https://www.chinamoney.com.cn/ags/ms/cm-u-bk-currency/ClsYldCurvHis?lang=EN&reference=1&bondType=CYCC000"
                  "&startDate={start}&endDate={end}&termId=10&pageNum=1&pageSize=15")
MOF_CURVE_URL = "https://yield.chinabond.com.cn/cbweb-czb-web/czb/moreInfo?locale=en_US&nameType=1"


def parse_chinamoney(payload: dict) -> tuple[float, pd.Timestamp]:
    """CFETS government bond yield curve JSON -> (10-year yield %, date)."""
    for r in payload.get("records", []):
        if r.get("yearTermStr") in ("10.0", "10") and r.get("maturityYieldStr") not in (None, "", "---"):
            return float(r["maturityYieldStr"]), pd.Timestamp(r["newDateValueCN"])
    raise DataSourceError("ChinaMoney curve has no 10-year point")


def parse_mof_curve(html: str) -> tuple[float, pd.Timestamp]:
    """Ministry of Finance (ChinaBond) curve page -> (10-year yield %, date). Reads the table text: '2026-12-02 3Mo 1.18 … 10Yr 1.55'."""
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    m = re.search(r"(\d{4}-\d{2}-\d{2}) 3Mo .*? 10Yr (\d+\.\d+)", text)
    if not m:
        raise DataSourceError("Couldn't read the 10-year yield from the Ministry of Finance curve page")
    return float(m.group(2)), pd.Timestamp(m.group(1))


def china_10y() -> tuple[float, str, pd.Timestamp]:
    end = _now().date()
    try:
        url = CHINAMONEY_URL.format(start=(end - pd.Timedelta(days=10)).isoformat(), end=end.isoformat())
        y, d = parse_chinamoney(json.loads(_get(url, 6 * 3600)))
        return y, "CFETS government bond curve (ChinaMoney)", d
    except (DataSourceError, ValueError, KeyError) as first:
        try:
            y, d = parse_mof_curve(_get(MOF_CURVE_URL, 6 * 3600).decode("utf-8", "ignore"))
            return y, "Ministry of Finance / ChinaBond curve", d
        except DataSourceError as second:
            raise DataSourceError(f"China yield: ChinaMoney failed ({first}); MoF page failed ({second})") from second


# ---------------------------------------------------------------- World Bank

def parse_worldbank(payload: list) -> tuple[pd.Series, str]:
    if not isinstance(payload, list) or len(payload) < 2 or not payload[1]:
        msg = payload[0].get("message", [{}])[0].get("value", "no data") if isinstance(payload, list) and payload else "no data"
        raise DataSourceError(f"World Bank: {msg}")
    rows = payload[1]
    s = pd.Series({pd.Timestamp(f"{r['date']}-12-31"): r["value"] for r in rows if r.get("value") is not None}, dtype=float)
    return s.sort_index(), rows[0]["indicator"]["value"]


def worldbank(country_iso3: str, indicator: str) -> MacroSeries:
    url = f"https://api.worldbank.org/v2/country/{country_iso3}/indicator/{indicator}?format=json&per_page=200"
    s, title = parse_worldbank(json.loads(_get(url)))
    return MacroSeries(indicator, title, "", s, "World Bank", url, _now())


# ---------------------------------------------------------------- IMF DataMapper (WEO, includes forecasts)

def parse_imf(payload: dict, indicator: str, country_iso3: str) -> pd.Series:
    vals = payload.get("values", {}).get(indicator, {}).get(country_iso3, {})
    if not vals:
        raise DataSourceError(f"IMF has no {indicator} for {country_iso3}")
    return pd.Series({pd.Timestamp(f"{y}-12-31"): float(v) for y, v in vals.items() if v is not None}).sort_index()


def imf(indicator: str, country_iso3: str, title: str = "", units: str = "") -> MacroSeries:
    url = f"https://www.imf.org/external/datamapper/api/v1/{indicator}/{country_iso3}"
    s = parse_imf(json.loads(_get(url)), indicator, country_iso3)
    this_year = pd.Timestamp(f"{_now().year - 1}-12-31")  # WEO: last full year is mostly actuals; later years forecast
    return MacroSeries(indicator, title or indicator, units, s, "IMF World Economic Outlook", url, _now(),
                       forecast_from=this_year + pd.offsets.YearEnd(1))


# ---------------------------------------------------------------- ECB Data Portal

def _ecb_date(p: str) -> pd.Timestamp:
    """ECB periods: '2024-06-12' (daily), '2024-05' (monthly), '2024-Q1' (quarterly), '2024' (annual).
    Periods are dated at their last day."""
    if len(p) == 10:
        return pd.Timestamp(p)
    if "Q" in p:
        return pd.Period(p.replace("-", ""), "Q").end_time.normalize()
    if len(p) == 7:
        return pd.Period(p, "M").end_time.normalize()
    return pd.Period(p, "Y").end_time.normalize()


def parse_ecb_csv(text: str) -> pd.Series:
    df = pd.read_csv(io.StringIO(text))
    if "TIME_PERIOD" not in df.columns:
        raise DataSourceError("ECB: unexpected response format")
    idx = pd.DatetimeIndex([_ecb_date(p) for p in df["TIME_PERIOD"].astype(str)])
    return pd.Series(pd.to_numeric(df["OBS_VALUE"], errors="coerce").values, index=idx).dropna().sort_index()


def ecb(flow_key: str, title: str = "", units: str = "", last_n: int | None = None) -> MacroSeries:
    flow, key = flow_key.split(".", 1)
    q = "format=csvdata" + (f"&lastNObservations={last_n}" if last_n else "")
    url = f"https://data-api.ecb.europa.eu/service/data/{flow}/{key}?{q}"
    return MacroSeries(flow_key, title or flow_key, units, parse_ecb_csv(_get(url).decode()), "ECB Data Portal", url, _now())


# ---------------------------------------------------------------- SARB (current rates)

def parse_sarb_rates(payload) -> pd.DataFrame:
    """SARB's web-indicator endpoint returns a list of rate records. Field names have varied, so
    match them case-insensitively."""
    if not isinstance(payload, list):
        raise DataSourceError("SARB: unexpected response format")
    rows = []
    for r in payload:
        low = {k.lower(): v for k, v in r.items()}
        name = low.get("name") or low.get("description") or low.get("title")
        value = low.get("value")
        date = low.get("date") or low.get("period")
        if name is None or value is None:
            continue
        rows.append({"Indicator": str(name).strip(), "Value": pd.to_numeric(value, errors="coerce"),
                     "Date": pd.to_datetime(date, errors="coerce")})
    if not rows:
        raise DataSourceError("SARB: no rates in response")
    return pd.DataFrame(rows)


def sarb_rates() -> tuple[pd.DataFrame, str]:
    url = "https://custom.resbank.co.za/SarbWebApi/WebIndicators/HomePageRates"
    return parse_sarb_rates(json.loads(_get(url))), url


# ---------------------------------------------------------------- catalogues

COUNTRIES = {  # name -> ISO3
    "United States": "USA", "Euro area": "EMU", "Germany": "DEU", "France": "FRA", "Italy": "ITA", "Spain": "ESP",
    "Netherlands": "NLD", "United Kingdom": "GBR", "Switzerland": "CHE", "Sweden": "SWE", "Japan": "JPN",
    "China": "CHN", "India": "IND", "Brazil": "BRA", "South Africa": "ZAF",
    "Mexico": "MEX", "Indonesia": "IDN", "Turkey": "TUR", "Saudi Arabia": "SAU", "Poland": "POL", "South Korea": "KOR",
    "Malaysia": "MYS", "Thailand": "THA", "Egypt": "EGY", "Nigeria": "NGA", "Kenya": "KEN", "Chile": "CHL",
    "Colombia": "COL", "Argentina": "ARG", "Philippines": "PHL", "Vietnam": "VNM",
}
IMF_ONLY = {"Taiwan": "TWN"}  # not in the World Bank's database
IMF_EURO_AREA = "EURO"  # the IMF code for the euro area differs from the World Bank's

INDICATORS = {  # label -> (World Bank code, IMF WEO code, units)
    "Real GDP growth": ("NY.GDP.MKTP.KD.ZG", "NGDP_RPCH", "% a year"),
    "Inflation (CPI)": ("FP.CPI.TOTL.ZG", "PCPIPCH", "% a year"),
    "Unemployment": ("SL.UEM.TOTL.ZS", "LUR", "% of labour force"),
    "Current account balance": ("BN.CAB.XOKA.GD.ZS", "BCA_NGDPD", "% of GDP"),
    "Trade (exports + imports)": ("NE.TRD.GNFS.ZS", None, "% of GDP"),
    "Government debt": ("GC.DOD.TOTL.GD.ZS", "GGXWDG_NGDP", "% of GDP"),
}

POLICY_RATES = {  # label -> (fetcher, args)
    "US Fed funds (effective)": ("fred", "DFF"),
    "ECB deposit facility": ("ecb", "FM.B.U2.EUR.4F.KR.DFR.LEV"),
    "ECB main refinancing": ("ecb", "FM.B.U2.EUR.4F.KR.MRR_FR.LEV"),
    "UK short-term rate (OECD via FRED)": ("fred", "IRSTCI01GBM156N"),
    "South Africa (short-term rate, OECD via FRED)": ("fred", "IR3TIB01ZAM156N"),
    **{f"{c} policy rate (BIS)": ("bis", c) for c in ["South Africa", "Brazil", "India", "China", "Mexico", "Indonesia", "Turkey",
                                                     "South Korea", "Poland", "Chile", "Colombia", "Saudi Arabia", "Malaysia",
                                                     "Thailand", "Philippines", "Hungary", "Japan", "United Kingdom"]},
}

US_CURVE = {"1M": "DGS1MO", "3M": "DGS3MO", "6M": "DGS6MO", "1Y": "DGS1", "2Y": "DGS2", "3Y": "DGS3", "5Y": "DGS5",
            "7Y": "DGS7", "10Y": "DGS10", "20Y": "DGS20", "30Y": "DGS30"}
EURO_CURVE = {m: f"YC.B.U2.EUR.4F.G_N_A.SV_C_YM.SR_{m}" for m in ["3M", "6M", "1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "20Y", "30Y"]}
TENOR_YEARS = {"1M": 1 / 12, "3M": 0.25, "6M": 0.5, "1Y": 1, "2Y": 2, "3Y": 3, "5Y": 5, "7Y": 7, "10Y": 10, "20Y": 20, "30Y": 30}


def policy_rate(label: str) -> MacroSeries:
    kind, sid = POLICY_RATES[label]
    if kind == "bis":
        got = bis("WS_CBPOL", [sid]).get(sid)
        if got is None:
            raise DataSourceError(f"BIS has no policy rate for {sid}")
        got.title = label
        return got
    return fred(sid, label, "%") if kind == "fred" else ecb(sid, label, "%")


def country_indicator(label: str, country: str, source: str = "World Bank") -> MacroSeries:
    wb_code, imf_code, units = INDICATORS[label]
    iso = COUNTRIES[country]
    if source == "IMF" and imf_code:
        ms = imf(imf_code, IMF_EURO_AREA if iso == "EMU" else iso, label, units)
    else:
        ms = worldbank(iso, wb_code)
        ms.units = units
    ms.title = f"{label}: {country}"
    return ms


def yield_curve(which: str, on: pd.Timestamp | None = None) -> tuple[pd.Series, str, pd.Timestamp]:
    """Curve (tenor in years -> yield %) on the latest date, or on/just before `on`."""
    tenors = US_CURVE if which == "US Treasury" else EURO_CURVE
    pts, src, dates = {}, "", []
    for tenor, sid in tenors.items():
        ms = fred(sid) if which == "US Treasury" else ecb(sid)
        s = ms.series if on is None else ms.series[ms.series.index <= on]
        if s.empty:
            continue
        pts[TENOR_YEARS[tenor]] = float(s.iloc[-1])
        dates.append(s.index[-1])
        src = ms.source
    if not pts:
        raise DataSourceError(f"No {which} curve data")
    return pd.Series(pts).sort_index(), src, max(dates)
