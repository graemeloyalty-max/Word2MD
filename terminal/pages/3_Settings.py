import streamlit as st

from gterm import ui
from gterm.core import audit, cache, config
from gterm.data import registry

ui.page_setup("Settings", "⚙️", admin_only=True)
settings = config.load_settings()

st.subheader("Preferences")
c1, c2 = st.columns(2)
base = c1.selectbox(
    "Base currency", config.BASE_CURRENCIES, index=config.BASE_CURRENCIES.index(settings["base_currency"])
)
source_options = ["auto", "yfinance", "demo"]
source = c2.selectbox(
    "Market data source",
    source_options,
    index=source_options.index(settings["data_source"]),
    help="auto = yfinance when reachable, otherwise the offline demo source.",
)
c3, c4 = st.columns(2)
sec_ua = c3.text_input(
    "SEC EDGAR contact (User-Agent)",
    settings.get("sec_user_agent", ""),
    placeholder="Your Name your.email@example.com",
    help="The SEC requires every request to name you and give a contact email. Stored only in data/settings.json on this machine, "
         "and sent only to sec.gov. Without it, US statements come from Yahoo.",
)
us_opts = ["auto", *registry.US_SOURCES]
us_mode = c4.selectbox(
    "US financial statements", us_opts, index=us_opts.index(settings.get("us_statements", "auto")),
    format_func=lambda k: "Auto: SEC EDGAR when a contact is set, else Yahoo" if k == "auto" else registry.US_SOURCES[k],
    help="SEC EDGAR = the official 10-K filings: about 15 years and every US small cap. Yahoo = about 4 years. "
         "If EDGAR fails for a company, the terminal falls back to Yahoo and says so.",
)
eu = st.toggle("European companies: add official ESEF annual reports (filings.xbrl.org)", settings.get("eu_filings", True),
               help="Adds older years and fills gaps in Yahoo's statements for EU/UK-listed companies (not Germany, Switzerland "
                    "or Norway). First load of a company downloads 2-3 reports (~5 s), then it's cached for 30 days.")
secf = st.toggle("Non-US companies listed in New York: add their SEC 20-F annual reports (IFRS, ~11 years)",
                 settings.get("sec_foreign", True),
                 help="SAP, Novartis, Unilever, Shell, BP, AstraZeneca, GSK, Novo Nordisk, Philips, ING, HSBC… file full IFRS accounts "
                      "with the SEC every year: 2015 onwards instead of Yahoo's ~4 years. Needs the SEC contact above.")
br = st.toggle("Brazilian companies: add official CVM statements (dados.cvm.gov.br)", settings.get("br_filings", True),
               help="10 years of audited statements in reais for .SA tickers. The first Brazilian company downloads 5 yearly files "
                    "(~60 MB, about a minute); after that every Brazilian company loads instantly (cached 30 days).")
if st.button("Save preferences", type="primary"):
    config.save_settings({"base_currency": base, "data_source": source, "sec_user_agent": sec_ua.strip(), "us_statements": us_mode,
                          "eu_filings": eu, "br_filings": br, "sec_foreign": secf})
    registry._yfinance_reachable.cache_clear()
    audit.log("settings.save", f"base={base}, source={source}")
    st.success("Saved.")
    st.rerun()
st.caption(f"Active source right now: **{registry.active_source_name()}** · US statements: **{registry.US_SOURCES[registry.us_statement_mode()]}**"
           + ("" if "@" in settings.get("sec_user_agent", "") else " (add an SEC contact to use EDGAR)"))

st.subheader("10-year government bond yields")
st.caption("Used as the risk-free rate in DCFs (minus the default spread for riskier countries). Live where a free source exists; "
           "set your own value for any currency to override it, e.g. from a broker screen or news. Overrides stay until cleared.")
from datetime import date as _date  # noqa: E402

from gterm.analysis import country as _ctry  # noqa: E402

_rows = []
for _c in ["ZAR", "BRL", "TRY", "INR", "MXN", "CNY", "IDR", "USD", "EUR", "GBP"]:
    _g = _ctry.live_govt_yield(_c)
    if _g:
        _src = _g[1]
    elif _c == "TRY" and not config.get_key("EVDS_API_KEY"):
        _src = f"placeholder {_ctry.risk_free_default(_c):.2%}: add your free EVDS_API_KEY under API keys below to make it live"
    elif _c == "TRY":
        _src = f"placeholder {_ctry.risk_free_default(_c):.2%}: the EVDS key is set but today's fetch failed (check the key)"
    else:
        _src = f"placeholder {_ctry.risk_free_default(_c):.2%}: no free live source yet; set your own value below"
    _rows.append({"Currency": _c, "10y yield": f"{_g[0]:.2%}" if _g else "–", "Source": _src})
st.dataframe(_rows, hide_index=True, use_container_width=True)
_o1, _o2, _o3 = st.columns([1, 1, 2])
_ccy = _o1.selectbox("Currency", sorted(_ctry.RISK_FREE_DEFAULTS))
_val = _o2.number_input("Your 10y yield (%)", 0.0, 100.0, round(_ctry.risk_free_default(_ccy) * 100, 2), 0.05)
_ov = dict(settings.get("yield_overrides") or {})
if _o3.button("Save override", key="ov_save"):
    _ov[_ccy] = {"value": _val, "set": _date.today().isoformat()}
    config.save_settings({"yield_overrides": _ov})
    audit.log("settings.yield_override", f"{_ccy}={_val}")
    st.rerun()
if _ov:
    st.caption("Your overrides: " + ", ".join(f"{k} {v['value']:.2f}% (set {v['set']})" for k, v in _ov.items()))
    _clr = st.selectbox("Clear an override", ["–", *_ov], key="ov_clear_pick")
    if _clr != "–" and st.button("Clear", key="ov_clear"):
        _ov.pop(_clr)
        config.save_settings({"yield_overrides": _ov})
        st.rerun()

st.subheader("API keys")
st.markdown(
    f"Keys are stored in `{config.ENV_FILE.name}` next to the app, never in code. "
    "Phase 1 needs **no keys**: yfinance is free. Modules that need a key will show "
    "\"add your key in Settings\" until you add it here."
)
status = config.key_status()
with st.form("api_keys", clear_on_submit=True):  # one save, then the boxes empty (keys are never shown again)
    entered = {}
    for name, (purpose, phase) in config.API_KEYS.items():
        c1, c2, c3 = st.columns([2, 3, 1])
        c1.markdown(f"`{name}`  \n<small>{purpose} · {phase}</small>", unsafe_allow_html=True)
        entered[name] = c2.text_input(name, type="password", label_visibility="collapsed", placeholder="set" if status[name] else "not set")
        c3.markdown("✅ set" if status[name] else "— not set")
    if st.form_submit_button("Save keys"):
        saved = [n for n, v in entered.items() if v.strip()]
        for n in saved:
            config.set_api_key(n, entered[n])
            audit.log("apikey.set", n)  # the name only, never the value
        st.success(f"Saved {', '.join(saved)}." if saved else "Nothing entered.")

st.subheader("Local cache")
s = cache.stats()
st.write(f"{s['entries']} cached responses · {s['size_kb']} KB · prices kept 6 h, quotes 5 min")
if st.button("Clear cache"):
    n = cache.clear()
    audit.log("cache.clear", f"{n} entries")
    st.success(f"Removed {n} entries.")
