"""Relative valuation: the company's multiples against regional sector peers.

Plain English: if similar companies trade at 20x earnings and this one trades at 15x,
it looks cheap on that measure, or the market expects less from it. We compare four
multiples and work out the share price each one implies at the peer median.

- P/E = market cap / net income             (equity multiple)
- P/B = market cap / book equity            (equity multiple)
- EV/EBITDA = enterprise value / EBITDA     (firm multiple)
- EV/Sales = enterprise value / revenue     (firm multiple)

Implied price from an equity multiple: price x (peer median / company multiple).
Implied price from a firm multiple: implied EV = EV x (peer median / company multiple),
then implied market cap = implied EV - (EV - market cap), so net debt is held constant.
Using medians, not averages, stops one extreme peer distorting the result.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..data.base import KeyStats

MULTIPLES = {"pe": "P/E", "ev_ebitda": "EV/EBITDA", "pb": "P/B", "ev_sales": "EV/Sales"}
EQUITY_MULTIPLES = {"pe", "pb"}

# Default peer groups by sector and region. Editable on the page.
DEFAULT_PEERS = {
    "Technology": {"US": ["AAPL", "MSFT", "NVDA", "ORCL", "CSCO", "ADBE", "CRM", "AVGO"],
                   "Europe": ["SAP.DE", "ASML.AS", "IFX.DE", "CAP.PA", "STMPA.PA", "ADYEN.AS", "DSY.PA", "NOKIA.HE"]},
    "Communication Services": {"US": ["GOOGL", "META", "NFLX", "DIS", "VZ", "T", "TMUS"],
                               "Europe": ["DTE.DE", "ORA.PA", "VOD.L", "TEF.MC", "UMG.AS", "PUB.PA"]},
    "Consumer Cyclical": {"US": ["AMZN", "TSLA", "HD", "MCD", "NKE", "SBUX", "LOW"],
                          "Europe": ["MC.PA", "RMS.PA", "KER.PA", "ITX.MC", "ADS.DE", "BMW.DE", "MBG.DE", "CFR.SW"]},
    "Consumer Defensive": {"US": ["PG", "KO", "PEP", "WMT", "COST", "MDLZ", "CL"],
                           "Europe": ["NESN.SW", "ULVR.L", "OR.PA", "BN.PA", "DGE.L", "ABI.BR", "HEIA.AS"]},
    "Healthcare": {"US": ["JNJ", "LLY", "UNH", "PFE", "MRK", "ABBV", "TMO"],
                   "Europe": ["NOVO-B.CO", "NOVN.SW", "AZN.L", "SAN.PA", "GSK.L", "BAYN.DE"]},
    "Financial Services": {"US": ["JPM", "BAC", "WFC", "C", "GS", "MS", "BLK"],
                           "Europe": ["HSBA.L", "BNP.PA", "SAN.MC", "ALV.DE", "INGA.AS", "UBSG.SW", "ZURN.SW"]},
    "Industrials": {"US": ["GE", "CAT", "HON", "UNP", "RTX", "DE", "LMT"],
                    "Europe": ["SIE.DE", "AIR.PA", "SU.PA", "ABBN.SW", "RR.L", "SAF.PA", "VOLV-B.ST"]},
    "Energy": {"US": ["XOM", "CVX", "COP", "EOG", "SLB", "PSX"],
               "Europe": ["SHEL.L", "TTE.PA", "BP.L", "ENI.MI", "EQNR.OL", "REP.MC"]},
    "Basic Materials": {"US": ["LIN", "SHW", "APD", "FCX", "NEM", "DOW"],
                        "Europe": ["AI.PA", "BAS.DE", "RIO.L", "GLEN.L", "SIKA.SW", "AAL.L"]},
    "Utilities": {"US": ["NEE", "DUK", "SO", "D", "AEP", "EXC"],
                  "Europe": ["IBE.MC", "ENEL.MI", "EOAN.DE", "ENGI.PA", "NG.L", "RWE.DE"]},
    "Real Estate": {"US": ["PLD", "AMT", "EQIX", "SPG", "O", "PSA"],
                    "Europe": ["VNA.DE", "URW.PA", "SEGRO.L", "LAND.L", "BLND.L"]},
}
EUROPE = {"Germany", "France", "Netherlands", "Switzerland", "United Kingdom", "Spain", "Italy", "Sweden", "Denmark",
          "Norway", "Finland", "Belgium", "Ireland", "Austria", "Portugal", "Luxembourg"}

# Emerging-market peers (checked against Yahoo's sector labels, Dec 2026). "South Africa" = JSE listings; "Emerging" = large
# caps from Brazil, India, China, Taiwan, Korea, Mexico and Turkey. JSE sectors with few listed names are topped up from it.
EM_PEERS = {
    "Technology": {"South Africa": ["DTC.JO", "AEL.JO", "PRX.JO"],
                   "Emerging": ["2330.TW", "005930.KS", "INFY.NS", "TCS.NS", "HCLTECH.NS", "2317.TW", "WIPRO.NS"]},
    "Communication Services": {"South Africa": ["MTN.JO", "VOD.JO", "TKG.JO"],
                               "Emerging": ["0700.HK", "BHARTIARTL.NS", "AMXB.MX", "VIVT3.SA", "TIMS3.SA"]},
    "Consumer Cyclical": {"South Africa": ["NPN.JO", "PRX.JO", "SHP.JO", "PPH.JO", "MRP.JO", "PIK.JO", "TRU.JO", "TFG.JO"],
                          "Emerging": ["9988.HK", "3690.HK", "1211.HK", "MARUTI.NS", "TITAN.NS", "LREN3.SA"]},
    "Consumer Defensive": {"South Africa": ["BID.JO", "TBS.JO", "WHL.JO", "AVI.JO", "SPP.JO"],
                           "Emerging": ["WALMEX.MX", "FEMSAUBD.MX", "HINDUNILVR.NS", "ITC.NS", "ABEV3.SA", "600519.SS"]},
    "Healthcare": {"South Africa": ["APN.JO", "CLS.JO", "NTC.JO", "LHC.JO"],
                   "Emerging": ["SUNPHARMA.NS", "DRREDDY.NS", "CIPLA.NS", "RDOR3.SA"]},
    "Financial Services": {"South Africa": ["FSR.JO", "SBK.JO", "CPI.JO", "DSY.JO", "ABG.JO", "SLM.JO", "NED.JO", "OMU.JO"],
                           "Emerging": ["HDFCBANK.NS", "ICICIBANK.NS", "ITUB4.SA", "BBDC4.SA", "1398.HK", "0939.HK", "2318.HK"]},
    "Industrials": {"South Africa": ["BVT.JO", "GND.JO", "RLO.JO", "KAP.JO", "SPG.JO"],
                    "Emerging": ["LT.NS", "SIEMENS.NS", "WEGE3.SA"]},
    "Energy": {"South Africa": ["EXX.JO"],
               "Emerging": ["PETR4.SA", "RELIANCE.NS", "ONGC.NS", "TUPRS.IS", "0857.HK"]},
    "Basic Materials": {"South Africa": ["AGL.JO", "GFI.JO", "ANG.JO", "S32.JO", "IMP.JO", "HAR.JO", "SOL.JO", "SSW.JO",
                                         "NPH.JO", "KIO.JO"],
                        "Emerging": ["VALE3.SA", "GMEXICOB.MX", "HINDALCO.NS", "TATASTEEL.NS", "GGBR4.SA", "CEMEXCPO.MX"]},
    "Utilities": {"South Africa": [], "Emerging": ["NTPC.NS", "POWERGRID.NS", "SBSP3.SA", "CMIG4.SA"]},
    "Real Estate": {"South Africa": ["GRT.JO", "NRP.JO", "VKE.JO", "RDF.JO", "FFB.JO", "RES.JO", "HYP.JO"],
                    "Emerging": ["DLF.NS", "FUNO11.MX", "MULT3.SA"]},
}
for _sector, _regions in EM_PEERS.items():
    DEFAULT_PEERS.setdefault(_sector, {}).update(_regions)
REGIONS = ("US", "Europe", "South Africa", "Emerging")
MIN_PEERS = 4


# industries whose economics differ too much from the rest of their sector to share its peers (a car maker isn't a luxury brand)
INDUSTRY_PEERS = {
    "Auto Manufacturers": {"US": ["GM", "F", "TSLA", "TM", "HMC", "STLA"],
                           "Europe": ["VOW3.DE", "BMW.DE", "MBG.DE", "P911.DE", "STLAM.MI", "RNO.PA", "VOLCAR-B.ST"],
                           "Emerging": ["1211.HK", "MARUTI.NS", "M&M.NS", "TATAMOTORS.NS", "005380.KS", "000270.KS", "2333.HK"]},
    "Auto Parts": {"US": ["APTV", "BWA", "LEA", "MGA", "GT"],
                   "Europe": ["CON.DE", "ML.PA", "FRVIA.PA", "AUTO.L", "SHA0.DE"]},
    "Farm & Heavy Construction Machinery": {"US": ["DE", "CAT", "CNH", "AGCO", "PCAR", "OSK"],
                                            "Europe": ["DTG.DE", "8TRA.DE", "VOLV-B.ST", "SAND.ST", "KGX.DE", "EPI-A.ST"]},
}


def region_of(country: str, symbol: str = "") -> str:
    """JSE listings count as South Africa even when the company is domiciled elsewhere (Anglo American, BHP-style dual listings)."""
    from .country import is_emerging

    if symbol.upper().endswith(".JO") or country == "South Africa":
        return "South Africa"
    if is_emerging(country):
        return "Emerging"
    return "Europe" if country in EUROPE else "US"


def default_peers(symbol: str, sector: str, country: str, n: int = 7, industry: str = "") -> list[str]:
    region = region_of(country, symbol)
    groups = DEFAULT_PEERS.get(sector, {})
    peers = list(INDUSTRY_PEERS.get(industry, {}).get(region if region != "South Africa" else "Emerging", [])) or list(groups.get(region, []))
    if region == "South Africa" and len([p for p in peers if p.upper() != symbol.upper()]) < MIN_PEERS:
        peers += groups.get("Emerging", [])  # thin JSE sector: add emerging-market peers
    seen, out = set(), []
    for p in peers:
        if p.upper() != symbol.upper() and p not in seen:
            seen.add(p)
            out.append(p)
    return out[:n]


def peer_table(target: KeyStats, peers: list[KeyStats]) -> pd.DataFrame:
    rows = []
    for k in [target, *peers]:
        rows.append({"Symbol": k.symbol, "Name": k.name, "Country": k.country, "Ccy": k.currency,
                     "Mkt cap": k.market_cap, **{MULTIPLES[m]: getattr(k, m) for m in MULTIPLES}})
    return pd.DataFrame(rows)


def implied_prices(target: KeyStats, peers: list[KeyStats], price: float, skip_ev: bool = False) -> pd.DataFrame:
    """skip_ev: leave out EV multiples (companies with a finance arm: their EV includes the loan book's debt)."""
    rows = []
    for m, label in MULTIPLES.items():
        if skip_ev and m not in EQUITY_MULTIPLES:
            rows.append({"Multiple": label, "Company": getattr(target, m), "Peer median": np.nan, "Peers used": 0,
                         "Premium / (discount) to peers": np.nan, "Implied price": np.nan,
                         "Note": "not used: EV includes the finance arm's debt"})
            continue
        vals = [getattr(p, m) for p in peers if getattr(p, m)]
        med = float(np.median(vals)) if vals else np.nan
        own = getattr(target, m)
        implied = np.nan
        if own and not np.isnan(med):
            if m in EQUITY_MULTIPLES:
                implied = price * med / own
            elif target.enterprise_value and target.market_cap:
                ev, mcap = target.enterprise_value, target.market_cap
                implied_mcap = ev * med / own - (ev - mcap)
                implied = price * implied_mcap / mcap if implied_mcap > 0 else np.nan
        rows.append({"Multiple": label, "Company": own, "Peer median": med, "Peers used": len(vals),
                     "Premium / (discount) to peers": (own / med - 1) if own and med else np.nan,
                     "Implied price": implied})
    return pd.DataFrame(rows)
