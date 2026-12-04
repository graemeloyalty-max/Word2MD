"""Country and currency overlay.

Country risk premium (CRP): extra return investors demand for a company's exposure to
a riskier country. Added to the cost of equity in the DCF (scaled by "lambda", the
company's exposure, 1 = fully exposed).

The defaults below are APPROXIMATE, rating-based estimates in the style of Aswath
Damodaran's annual country risk table (pages.stern.nyu.edu/~adamodar). Check them
against his latest update and edit them on the page; they are inputs, not facts.

Risk-free rates are live where a free source exists: USD (^TNX), EUR (ECB AAA curve),
ZAR (SARB, R209 2036 bond), BRL (Tesouro Direto NTN-F ~10y), TRY (central bank EVDS, ~10y
principal strip; free key), CNY (CFETS/ChinaMoney, MoF curve backup), INR and 16 more currencies through FRED's OECD series. Others
(e.g. IDR) use labelled placeholders. Any currency can be overridden in Settings; if a
live fetch fails, the last good value (up to 30 days old) is used and labelled.
For a riskier issuer the default spread (≈ CRP ÷ 1.5) is subtracted, so the CRP isn't
counted twice. Terminal growth defaults to 0.5% real growth plus the currency's
expected long-run inflation, capped at the risk-free rate.
"""
from __future__ import annotations

# country -> (approximate CRP, currency)
COUNTRIES = {
    # developed
    "United States": (0.000, "USD"), "Germany": (0.000, "EUR"), "Netherlands": (0.000, "EUR"),
    "Switzerland": (0.000, "CHF"), "Denmark": (0.000, "DKK"), "Sweden": (0.000, "SEK"), "Norway": (0.000, "NOK"),
    "Luxembourg": (0.000, "EUR"), "Canada": (0.000, "CAD"), "Australia": (0.000, "AUD"), "New Zealand": (0.000, "NZD"),
    "Singapore": (0.000, "SGD"), "United Kingdom": (0.007, "GBP"), "France": (0.008, "EUR"), "Belgium": (0.008, "EUR"),
    "Austria": (0.006, "EUR"), "Finland": (0.006, "EUR"), "Ireland": (0.007, "EUR"), "Japan": (0.008, "JPY"),
    "Hong Kong": (0.007, "HKD"), "Israel": (0.013, "ILS"), "Spain": (0.016, "EUR"), "Portugal": (0.019, "EUR"),
    "Italy": (0.025, "EUR"), "Greece": (0.026, "EUR"), "Cyprus": (0.026, "EUR"),
    # emerging and frontier (rating-based; Damodaran publishes these each January and July)
    "South Africa": (0.039, "ZAR"), "Brazil": (0.032, "BRL"), "India": (0.026, "INR"), "China": (0.009, "CNY"),
    "Taiwan": (0.007, "TWD"), "South Korea": (0.006, "KRW"), "Mexico": (0.022, "MXN"), "Indonesia": (0.022, "IDR"),
    "Malaysia": (0.013, "MYR"), "Thailand": (0.019, "THB"), "Philippines": (0.022, "PHP"), "Vietnam": (0.039, "VND"),
    "Saudi Arabia": (0.007, "SAR"), "United Arab Emirates": (0.006, "AED"), "Qatar": (0.006, "QAR"), "Kuwait": (0.009, "KWD"),
    "Poland": (0.011, "PLN"), "Czech Republic": (0.009, "CZK"), "Hungary": (0.022, "HUF"), "Turkey": (0.053, "TRY"),
    "Chile": (0.011, "CLP"), "Peru": (0.019, "PEN"), "Colombia": (0.026, "COP"), "Argentina": (0.120, "ARS"),
    "Egypt": (0.085, "EGP"), "Morocco": (0.032, "MAD"), "Nigeria": (0.070, "NGN"), "Kenya": (0.085, "KES"),
    "Ghana": (0.100, "GHS"), "Mauritius": (0.026, "MUR"), "Botswana": (0.019, "BWP"), "Namibia": (0.039, "NAD"),
    "Zambia": (0.100, "ZMW"),
}
CRP_SOURCE = "approximate rating-based default (Damodaran-style); verify and edit"
EMERGING = {c for c in COUNTRIES if list(COUNTRIES).index(c) >= list(COUNTRIES).index("South Africa")}

# currency -> placeholder 10-year GOVERNMENT bond yield, used only when no live yield is available (see live_govt_yield)
RISK_FREE_DEFAULTS = {"USD": 0.043, "EUR": 0.027, "GBP": 0.045, "CHF": 0.007, "SEK": 0.025, "DKK": 0.025,
                      "NOK": 0.039, "ZAR": 0.090, "JPY": 0.015, "CAD": 0.032, "AUD": 0.043, "NZD": 0.045, "SGD": 0.025,
                      "HKD": 0.035, "ILS": 0.042, "BRL": 0.135, "INR": 0.065, "CNY": 0.018, "TWD": 0.015, "KRW": 0.030,
                      "MXN": 0.090, "IDR": 0.065, "MYR": 0.036, "THB": 0.022, "PHP": 0.060, "VND": 0.030, "SAR": 0.050,
                      "AED": 0.045, "QAR": 0.045, "KWD": 0.045, "PLN": 0.058, "CZK": 0.042, "HUF": 0.065, "TRY": 0.300,
                      "CLP": 0.058, "PEN": 0.065, "COP": 0.110, "EGP": 0.200, "MAD": 0.035, "NGN": 0.170, "KES": 0.140,
                      "GHS": 0.200, "MUR": 0.055, "BWP": 0.075, "NAD": 0.105, "ZMW": 0.200}
RF_SOURCE = "placeholder default; set to today's 10-year government bond yield"

# Expected long-run inflation by currency: sets the default terminal growth (≈ 0.5% real + inflation), because a DCF in
# rand or reais grows faster in nominal terms than one in dollars. Central-bank targets or their midpoints; edit as needed.
LONG_RUN_INFLATION = {"ZAR": 0.035, "BRL": 0.035, "INR": 0.04, "CNY": 0.02, "MXN": 0.035, "IDR": 0.03, "TRY": 0.15,
                      "EGP": 0.10, "NGN": 0.12, "KES": 0.05, "GHS": 0.08, "ARS": 0.25, "ZMW": 0.08, "COP": 0.035, "PEN": 0.025,
                      "CLP": 0.03, "PHP": 0.03, "VND": 0.04, "HUF": 0.03, "PLN": 0.025, "MAD": 0.02, "MUR": 0.04,
                      "BWP": 0.05, "NAD": 0.045}
EQUITY_BOND_VOL_RATIO = 1.5  # CRP ≈ default spread × this ratio (Damodaran's method), so default spread ≈ CRP ÷ 1.5

# Live 10-year yields: FRED's monthly OECD series where they exist (checked Dec 2026; IN, BR, CN, CO are missing).
FRED_10Y = {"GBP": "GB", "JPY": "JP", "CAD": "CA", "AUD": "AU", "CHF": "CH", "SEK": "SE", "NOK": "NO", "DKK": "DK",
            "MXN": "MX", "KRW": "KR", "PLN": "PL", "HUF": "HU", "CZK": "CZ", "CLP": "CL", "ILS": "IL", "NZD": "NZ"}
CURRENCY_COUNTRY = {"USD": "United States", "EUR": "Germany"}
for _c, (_crp, _ccy) in COUNTRIES.items():
    CURRENCY_COUNTRY.setdefault(_ccy, _c)


def crp_for(country: str) -> float:
    return COUNTRIES.get(country, (0.0, None))[0]


def is_emerging(country: str) -> bool:
    return country in EMERGING


def risk_free_default(currency: str) -> float:
    return RISK_FREE_DEFAULTS.get(currency, 0.04)


def default_spread(currency: str) -> float:
    """Sovereign default spread for a currency's issuer, approximated as its CRP ÷ 1.5."""
    return round(crp_for(CURRENCY_COUNTRY.get(currency, "")) / EQUITY_BOND_VOL_RATIO, 4)


def terminal_growth_cap(currency: str) -> float:
    return round(0.005 + LONG_RUN_INFLATION.get(currency, 0.02), 4)


def yield_override(currency: str) -> tuple[float, str] | None:
    """Your own 10-year yield for a currency (Settings), as (decimal, label), or None."""
    from ..core import config

    o = (config.load_settings().get("yield_overrides") or {}).get(currency)
    if not o:
        return None
    return float(o["value"]) / 100, f"{currency} 10y yield {float(o['value']):.2f}% (your override, set {o.get('set', '?')})"


def live_govt_yield(currency: str) -> tuple[float, str] | None:
    """(10-year government yield as a decimal, label): your override, else a free live source, else the last value that
    source returned (kept 30 days, labelled with its date), else None."""
    from ..core import cache

    if (o := yield_override(currency)):
        return o
    try:
        got = _fetch_live_yield(currency)
    except Exception:
        got = None
    if got:
        cache.put(f"lastgood|yield|{currency}", got)
        return got
    last = cache.get(f"lastgood|yield|{currency}", 30 * 86400)
    if last:
        return last[0], last[1] + " (last good value; today's fetch failed)"
    return None


def _fetch_live_yield(currency: str) -> tuple[float, str] | None:
    from ..data import macro, registry
    from ..data.base import DataSourceError

    try:
        if currency == "CNY":
            y, src, d = macro.china_10y()
            return y / 100, f"China 10y government yield {y:.2f}% on {d:%Y-%m-%d} ({src})"
        if currency == "TRY":
            y, bond, d = macro.turkey_10y()
            return y / 100, f"Turkey {bond}: zero-coupon yield {y:.2f}% on {d:%Y-%m-%d} (central bank EVDS)"
        if currency == "BRL":
            y, bond, d = macro.tesouro_10y()
            return y / 100, f"Brazil {bond} fixed-rate bond {y:.2f}% on {d:%Y-%m-%d} (Tesouro Direto)"
        if currency == "USD":
            return registry.risk_free_usd()
        if currency == "EUR":
            ms = macro.ecb(macro.EURO_CURVE["10Y"])
            s = ms.series.dropna()
            return float(s.iloc[-1]) / 100, f"euro-area AAA 10y yield {s.iloc[-1]:.2f}% on {s.index[-1]:%Y-%m-%d} (ECB)"
        if currency == "ZAR":
            df, _ = macro.sarb_rates()
            row = df[df["Indicator"].str.contains("R209", na=False)]
            if not row.empty:
                r = row.iloc[0]
                return float(r["Value"]) / 100, f"SA government R209 (2036) yield {r['Value']:.2f}% on {r['Date']:%Y-%m-%d} (SARB)"
        if currency == "INR":  # India: OECD short-term-statistics series on FRED (the usual IRLTLT01 series doesn't exist)
            s = macro.fred("INDIRLTLT01STM").series.dropna()
            return float(s.iloc[-1]) / 100, f"India 10y government yield {s.iloc[-1]:.2f}% ({s.index[-1]:%b %Y}, OECD via FRED)"
        if currency in FRED_10Y:
            s = macro.fred(f"IRLTLT01{FRED_10Y[currency]}M156N").series.dropna()
            return float(s.iloc[-1]) / 100, f"{currency} 10y government yield {s.iloc[-1]:.2f}% ({s.index[-1]:%b %Y} avg, OECD via FRED)"
    except (DataSourceError, KeyError, IndexError, ValueError):
        return None
    return None


def risk_free(currency: str, live: bool = True) -> tuple[float, str]:
    """Default-free rate for a DCF in `currency`: the 10-year government yield (live where possible) minus the
    sovereign default spread, because a local bond yield already contains the country's default risk and the CRP adds it
    again in the cost of equity (Damodaran's local-currency approach)."""
    got = live_govt_yield(currency) if live else None
    y, label = got if got else (risk_free_default(currency), RF_SOURCE + f" ({currency})")
    spread = default_spread(currency)
    if spread > 0:
        return round(y - spread, 4), f"{label} minus default spread {spread:.2%} (≈ CRP ÷ {EQUITY_BOND_VOL_RATIO})"
    return y, label


MATURE_ERP = 0.045  # mature-market equity risk premium, editable on the page
ERP_SOURCE = "default mature-market ERP (Damodaran's implied ERP has ranged ~4-6%); edit"
