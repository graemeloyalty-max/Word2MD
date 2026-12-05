# Global Equity Terminal

A personal financial research terminal for global equity evaluation, written from scratch
in Python and Streamlit. No Fincept Terminal code is used.

**Status: Phases 1–6 complete, plus the emerging-markets phase on free data (EODHD optional).** See [BUILD_LOG.md](BUILD_LOG.md) for how it was built, step by step.

## Run it

```bash
cd terminal
pip install -r requirements.txt
streamlit run Home.py        # opens http://localhost:8501
python -m pytest -q          # 192 tests
```

You can also use GitHub Codespaces: open the repo in a Codespace and the app installs and starts by itself (`.devcontainer/`).
On a Chromebook, enable Linux (Settings → Developers) and run the commands above in the Linux terminal.

## Data sources

| Setting | What happens |
|---|---|
| `auto` (default) | Uses **yfinance** if Yahoo Finance is reachable, else the **demo** source |
| `yfinance` | Free real data: equities, ETFs, indices, FX, crypto worldwide |
| `demo (synthetic)` | Offline, made-up but realistic prices. The sidebar shows a warning whenever it is active |

Symbols follow Yahoo conventions: `AAPL`, `SAP.DE` (Xetra), `ASML.AS` (Amsterdam), `MC.PA` (Paris),
`SHEL.L` (London, priced in pence), `NESN.SW` (Swiss), `^GSPC` (index), `EURUSD=X` (FX), `BTC-USD`.

## Layout

```
terminal/
  Home.py                    customisable dashboard
  pages/                     one file per page (Streamlit multi-page)
    1_Quotes_and_Charts.py
    2_Watchlists.py
    3_Settings.py
    4_Equity_Research.py
    5_Portfolio.py
    6_Macro.py
    7_News_and_Events.py
    8_Quant_Lab.py
    9_Volatility_Surface.py
    10_AI_Research.py
    11_MCP_Connections.py
    12_Code_Editor.py
    13_Workflows.py
    14_Derivatives.py
    15_Mergers_and_Acquisitions.py
    16_Ownership.py
    17_Alternatives.py
    18_Prediction_Markets.py
    19_Paper_Trading.py
    20_Spreadsheet.py
    21_Notes_and_Files.py
    22_Access.py
    23_Data_and_Export.py
  gterm/
    data/base.py             the DataSource interface every source implements
    data/yfinance_source.py  yfinance adapter
    data/demo_source.py      offline synthetic adapter
    data/registry.py         picks the source and wraps it in the cache
    data/edgar_source.py     SEC EDGAR 10-K history for US filers
    data/macro.py            FRED, World Bank, IMF, ECB, SARB
    data/news.py             Yahoo news, Google News RSS, GDELT
    analysis/portfolio.py    returns, risk, correlation, attribution
    analysis/options.py      Black-Scholes, Greeks, implied vol, vol surface
    data/deribit.py          crypto option chains
    quant/backtest.py        backtesting engine and parameter sweeps
    quant/strategies.py      buy & hold, equal weight, momentum, trend, inverse vol, factor top group
    quant/factors.py         factor scores, point-in-time fundamentals, IC, quantile returns
    quant/metrics.py         CAGR, Sharpe, Sortino, drawdown, Calmar
    quant/universe.py        loads a universe in one currency
    ai/providers.py          Gemini (Google AI Studio) and Groq adapters
    ai/tools.py              the terminal's functions as AI tools (cited)
    ai/agent.py              ask → run tools → answer loop
    ai/team.py               planner → specialists → editor research team
    reports.py               save notes, export Word / PDF / Markdown with sources
    ai/mcp_client.py         use tools from outside MCP servers
    mcp_server.py            run the terminal as an MCP server (for Claude Code / Desktop)
    scripts.py               code editor back end (sandboxed subprocess)
    workflows.py             visual workflow runner
    analysis/strategies_opt.py  multi-leg option strategies
    analysis/ma.py           accretion/dilution, deal multiples
    analysis/ownership.py    insider activity, ownership networks
    analysis/alternatives.py crypto, commodities, REITs, bonds
    data/polymarket.py       prediction market odds (read-only)
    data/alpaca.py           paper trading (practice account only)
    sheet.py                 spreadsheet formula engine (allow-listed)
    workspace.py             research notes and file store
    custom_data.py           your own CSV/URL data sources
    backup.py                workspace ZIP export
    core/auth.py             local login, admin/viewer roles
    core/audit.py            audit log
    components/flow/         drag-and-drop canvas (bundled Drawflow, MIT)
    core/portfolio_loader.py prices + FX + profiles for a portfolio
    analysis/dcf.py          DCF, sensitivity grid, reverse DCF
    analysis/multiples.py    peer groups and implied prices
    analysis/quality.py      quality score
    analysis/country.py      country risk premiums, risk-free defaults
    core/statements.py       normalises statements across sources and accounting standards
    core/cache.py            SQLite cache (data/cache.sqlite)
    core/config.py           settings.json + .env API keys
    core/fx.py               historical-rate currency conversion
    core/indicators.py       SMA, EMA, RSI, MACD, Bollinger, volatility, drawdown
    core/watchlists.py       watchlists and alerts (data/workspace.sqlite)
    ui.py                    source/as-of captions, sidebar
  tests/                     pytest suite
```

## The models, in plain English

**Data adapter.** Pages never talk to yfinance directly. They ask the registry for prices or a quote.
The registry picks a source that implements the same few methods (`get_prices`, `get_quote`, later
`get_fundamentals`, `get_macro`). Adding EODHD for emerging markets later means writing one new
adapter file, with no changes to any page or model.

**Source and as-of date.** Every result carries the source name, the date of the last price and when it
was fetched. These show under every number. Cached data keeps its *original* fetch time and is labelled "(cached)".

**Cache.** Responses are saved in a local SQLite file: daily prices for 6 hours, quotes for 5 minutes.
This keeps the app fast and avoids hitting Yahoo's rate limits.

**Currency conversion.** To show a euro stock in dollars, each day's price is multiplied by *that
day's* EUR/USD close, not today's rate. If a day has no FX close (for example a holiday), the most recent
earlier rate is used, never a future one. London prices quoted in pence (GBp) are divided by 100 first.

**Indicators.**
- *SMA(n)*: the average of the last n closes. A price above its 200-day SMA is a common sign of an uptrend.
- *EMA(n)*: like the SMA, but recent days count more (weight 2/(n+1)), so it reacts faster.
- *RSI(14)*: compares average up-moves to average down-moves over 14 periods (Wilder's smoothing) on a 0–100 scale. Above 70 is often read as overbought, below 30 as oversold.
- *MACD*: the 12-day EMA minus the 26-day EMA (momentum). The signal line is a 9-day EMA of that, and the histogram is the gap between the two.
- *Bollinger bands*: the 20-day SMA ± 2 standard deviations. The bands widen when the price is volatile.
- *Annualised volatility*: the standard deviation of daily log returns × √252.
- *Max drawdown*: the worst fall from a previous peak during the period.

## Phase 2 models, in plain English

**Statement normalisation** (`core/statements.py`). Every company's statements are mapped onto the same
standard lines. Where IFRS lets a company classify something differently from US GAAP, it is moved so both look alike:
interest paid or received is put in operating cash flow; capitalised development costs (purchases of intangibles) count as capex;
lease liabilities are part of debt. The adjustments made for each company are listed on its Statements tab.

**DCF** (`analysis/dcf.py`). Start from the latest free cash flow (operating cash flow − capex). Grow it at your
chosen rate for 5 years, then fade the growth in a straight line down to the terminal rate. After the projection, assume
it grows at the terminal rate for ever (Gordon growth). Discount all of it at the WACC. Then subtract debt and minorities,
add cash, and divide by shares.
- Cost of equity = risk-free + beta × equity risk premium + λ × country risk premium.
- WACC weights equity at market value and debt at book value, and gives debt its tax shield.
- The **sensitivity grid** shows the value for WACC ±1% and terminal growth ±1%.
- The **reverse DCF** finds the growth rate the market price implies: if that number looks unrealistic, so does the price.
- Not used for banks and insurers, whose debt is an operating input, not financing.

**Peer multiples** (`analysis/multiples.py`). Compare P/E, EV/EBITDA, P/B and EV/Sales with a default group of
same-sector peers in the same region (US or Europe); edit the group freely. Each multiple implies a share price at the
peer *median*. Medians ignore one-off extremes. EV-based prices hold net debt constant. The headline figure is the
median of the four implied prices.

**Quality score** (`analysis/quality.py`). Four measures, each scored 0–100 on a straight line, then averaged:
ROIC (0% → 0, 20% → 100), margin variation (50% → 0, 5% → 100), net debt/EBITDA (4× → 0, net cash → 100) and
cash conversion, FCF/net income (30% → 0, 100% → 100).

**Country & currency overlay** (`analysis/country.py`). A country risk premium for the company's home country is added
to its cost of equity, scaled by λ (its exposure to that country). The defaults are approximate, rating-based figures and are
editable. The share's 1/3/5-year return is shown in its own currency and in your base currency, and the gap
between them is the currency effect.

**Inputs you must check before relying on a valuation.** Only the USD risk-free rate is live (^TNX). The EUR, GBP,
CHF and ZAR risk-free rates, the equity risk premium and the country risk premiums are labelled placeholders on the page.

## Phase 3, in plain English

**Portfolio** (`analysis/portfolio.py`). Your current holdings are priced over the period and converted to your
base currency (ZAR, USD or EUR) at each day's FX rate, so currency moves are part of the return. Shares on
different exchanges trade on different days; prices are carried forward over another market's holidays, never backward.
- *Volatility*: daily return standard deviation × √252.
- *Beta*: how much the portfolio moves when the benchmark moves 1%, measured in the same currency.
- *Max drawdown*: the worst fall from a peak.
- *Correlation*: −1 to +1; near +1 means two holdings add little diversification.
- *Attribution*: each holding's value change ÷ the starting portfolio value. These add up exactly to the total return,
  so they can be summed by sector or region.
- The period return uses today's quantities held constant ("how has what I own behaved?"), not your actual trading history.

**Macro** (`data/macro.py`). Annual country data from the World Bank (actuals) or the IMF World Economic Outlook
(including forecasts, drawn dashed); policy rates from FRED and the ECB; US Treasury and euro AAA yield curves
(today vs. a chosen earlier date); SARB's current rates; and any FRED, World Bank or ECB series by code.
FRED works without a key via its public CSV; add `FRED_API_KEY` to use the JSON API instead.

**News & events** (`data/news.py`). Company news from Yahoo Finance plus a Google News search; any topic or country through
Google News; geopolitical events from GDELT. The GDELT map counts articles by the publisher's country, and the timeline shows
the average tone of coverage (below 0 = negative).

**Dashboard** (`Home.py`). Choose and order widgets: market snapshot, portfolio, watchlist, key rates, headlines, build progress.

## Phase 4, in plain English

**Backtester** (`quant/backtest.py`). Give it decisions ("on this date, hold these weights"). It trades each decision
one day *after* it was made, so it never uses a price it could not have traded at. Weights drift with prices between
rebalances. Every trade pays a cost (default 10 bps of the value traded). Uninvested money earns 0%.

**Strategies** (`quant/strategies.py`): buy & hold; equal weight rebalanced monthly; **momentum rotation** (hold the
top N by 12-month return, skipping the last month); **trend following** (invested when the 50-day average is above
the 200-day); **inverse volatility** (calmer assets get more money); **factor top group** (hold the best-scoring 20%).

**Factor research** (`quant/factors.py`). Each month, rank the universe by a factor (momentum, low volatility, value =
earnings yield, quality = ROE) and check whether the ranking predicted next month's returns:
- the **information coefficient** (rank correlation; meaningful above about 0.03–0.05 with a t-stat above 2);
- **quantile returns** (do top-ranked stocks beat bottom-ranked ones?).

**Point-in-time rule**: annual results only count as known 90 days (editable) after the fiscal year end.

**Parameter sweep**: runs a strategy across a grid of settings and shows a heatmap. Prefer areas where neighbouring
settings also work, not the single best cell, which may just be luck (overfitting).

**Strategy arena**: several strategies side by side, with CAGR, volatility, Sharpe, Sortino, max drawdown, Calmar,
hit rate, turnover and costs.

**Volatility surface** (`analysis/options.py`). Implied volatility is computed from option mid prices (Black-Scholes,
solved by bisection) for out-of-the-money options, then shown as a 3D surface, a smile per expiry and an
at-the-money term structure. US options come from Yahoo; BTC/ETH from Deribit, using its mark IV when prices are unusable.

**Limits you must keep in mind:**
- **Survivorship bias**: the universe is today's companies, with no delisted firms, so results look better than reality.
- Fundamentals cover about 4 years, so value and quality tests are short.
- Market value uses today's share count throughout.

## AI research (Phase 5, part 1), in plain English

The AI never browses the web or touches the app directly. It can only *ask* for one of the terminal's tools (quote, fundamentals,
DCF, peers, quality, macro, policy rates, news); the app runs it and sends the result back, including its source and date. The
model must cite those. Providers are pluggable like data sources: **Google AI Studio (Gemini)** and **Groq** use free keys
(`GEMINI_API_KEY`, `GROQ_API_KEY` in Settings). Defaults are the models verified with the tools: `gemini-3.5-flash` and
`openai/gpt-oss-120b`. Free tiers have rate limits; busy errors are retried automatically. Treat the model's *reasoning* with
care: in testing, one model quoted correct numbers but drew the wrong conclusion from them.

**Research team** (AI Research page → Research team): a planner splits your question, four specialists (fundamentals,
valuation, macro, news) research their part with only their own tools, and an editor with no tools writes the note from
their notes and a fact sheet of raw tool results. It checks conclusions against the numbers and adds no new figures. Each
agent's provider, model, tools and instructions are set in the Agents tab. Tip: Groq's free tier allows ~8,000 tokens a
minute, so spread specialists across Gemini and Groq; short rate-limit waits are handled automatically. Every run is saved
in the Reports tab and exports to Word, PDF or Markdown with a sources appendix.

**MCP connections** (MCP Connections page). Register outside MCP servers (a local command or a URL); their tools appear to
the AI as `mcp__<server>__<tool>`. Results keep the underlying data source in their citation. The terminal can also *be* an MCP
server: `claude mcp add equity-terminal -- python -m gterm.mcp_server` lets Claude Code on a Claude Pro plan use its research
tools with no API key. Only add servers you trust: a local command runs with your permissions.

**Code editor** (Code Editor page). Python scripts run in a separate process with a time limit, with `prices()`, `quote()`,
`fundamentals()`, `to_ccy()`, the analysis and quant modules, pandas, numpy and plotly preloaded. `show()` puts tables, charts and
values on the page. Saved in `data/scripts/`; three examples included.

**Workflows** (Workflows page). Drag blocks onto a canvas and connect them: tickers, quotes, performance, fundamentals, macro, news,
DCF, quality, peers, filter, sort, merge, AI writer, save report. The runner executes blocks in dependency order, refuses loops,
skips blocks downstream of a failure, and saves reports with a full Sources appendix.

## Phase 6 batch A, in plain English

**Derivatives.** A Black-Scholes pricer with all five Greeks, and a strategy builder: ten presets (spreads, straddle, iron condor,
butterfly…) or your own legs. It shows payoff at expiry and today, breakevens, max profit/loss ("unlimited" when the line still
slopes at the edge) and net Greeks; premiums and IVs can be filled from the live US option chain.

**M&A.** Accretion/dilution: offer premium, % paid in shares, borrowing cost for the cash part, synergies, tax; pro forma EPS,
breakeven synergies, a premium × stock-mix grid, and offer multiples. It prefills from two tickers, converting the target into the
acquirer's currency. Precedent deals are entered by you (no free database exists). Fees and purchase-price accounting aren't modelled.

**Ownership.** Top institutional and fund holders (13F filings, up to ~45 days old), insider activity classed as buys, sales or other
(gifts, awards), a network map per company, and a common-ownership map showing which big holders several companies share.
Mostly US coverage.

**Alternatives.** Crypto, commodity futures, REITs (US/Europe/SA) and bond ETFs in your base currency, with returns, volatility, worst
fall and correlation with world equities (does it diversify?), plus US Treasury yields. Futures series jump at contract rolls.

**Prediction markets.** Polymarket odds by topic (Fed, economy, geopolitics, elections, crypto…), every outcome of a
multi-outcome question, and probability history. Read-only. Prices are crowd odds, not forecasts; check liquidity.

**Paper trading.** Alpaca's free practice account: positions, an order ticket, a strategy runner that rebalances to a Quant Lab
strategy's weights, and a trade chart. Paper endpoint only, and every order needs your confirmation. Needs `ALPACA_API_KEY` and
`ALPACA_SECRET_KEY` from the **paper** dashboard.

## Phase 6 batch C, in plain English

**Spreadsheet.** Excel-style cells and formulas (`=A1*B2`, `=SUM(C2:C6)`, `=IF(...)`) plus live-data functions:
`PRICE`, `CHANGE`, `PE`, `EVEBITDA`, `MCAP`, `DCF`, `UPSIDE`, `QUALITY`, `FX`, `MACRO`, `RATE`… Formulas are checked against an
allow-list, so a cell can't run arbitrary code. Circular references show `#CYCLE`. Export to CSV or Excel (values + formulas).

**Notes & files.** Markdown research notes tagged by ticker, with search; a file store for annual reports and models (PDFs open in
the page). File names are cleaned so uploads can't escape the store.

**Data & export.** Map your own CSV file or CSV/JSON web address into a dated series (choose date and value columns, refresh interval);
use it as `custom("name")` in the Code Editor or ask the AI (`get_custom_series`). Schedule `python -m gterm.custom_data --refresh`
to refresh without opening the app. Import Alpaca paper positions into a portfolio. One-click workspace ZIP backup (API keys never
included). Every chart's camera button saves a PNG without a watermark.

**Access & audit.** Login is **off until you create the first admin**. Then every page asks for a password. Passwords are stored as
salted scrypt hashes; 5 wrong attempts lock a username for 5 minutes. *Viewers* can browse and research but not change Settings or keys,
run code, manage MCP servers or users, or send paper orders. An audit log records sign-ins, settings and key changes (names only),
orders, code runs, MCP changes, user changes and deletions. Sessions live in the browser tab: a refresh asks you to sign in again.
Forgot the only admin password? Delete `data/users.json` on the machine to switch login off.

## Phase plan

1. **Foundation** ✅: shell, data layer, cache, Settings, quotes, charts, watchlists
2. **Equity research core** ✅: DCF, multiples, quality score, country/currency overlay (yfinance + SEC EDGAR)
3. **Portfolio, macro, news and dashboard** ✅
4. **Quant lab** ✅
5. **AI research** ✅: Gemini/Groq chat, research team, reports, MCP, code editor, workflows (free keys)
6. **Everything else** ✅ including **Maritime & Shipping** (IMF PortWatch chokepoint and port traffic)

## Maritime & Shipping, in plain English (page 24)
Ships broadcast their position by radio (AIS). The IMF's **PortWatch** turns those signals into daily counts of ships passing 28
chokepoints (Hormuz, Suez, Bab el-Mandeb, Panama, Malacca, Cape of Good Hope…) and of port calls and estimated cargo tonnage at
~2,000 ports. Free, no key, a few days behind real time.
- **Chokepoints tab:** map coloured by change vs the past year, a table of the last 7-day average vs the 1-year average and the same
  week last year, flags ("severe drop" = more than 50% below normal), and trend charts by vessel type (tankers, containers, bulk…).
- **Ports tab:** pick a country (default South Africa): port calls and import/export tonnes per day for its largest ports.
- **Disruptions tab:** cyclones, earthquakes, floods and fires that affected ports in the past year.
- **AI:** `get_shipping_traffic("Strait of Hormuz")` or `("Durban")`, also given to the research team's Macro specialist.
- Live ship positions (aisstream.io) aren't included: their sign-ups are closed.

## Emerging markets, in plain English (Phase 7)
**What free data covers.** Yahoo has 4 years of statements and valuation ratios for large companies in South Africa (JSE),
Brazil, India, China, Taiwan, Korea, Mexico, Turkey and Egypt (about 85–90% of line items filled). It has none for Nigeria or
Kenya. A paid source (EODHD) would add longer history and frontier markets; the terminal works without it.

**Valuing an EM company** (Equity Research, all inputs editable):
- *Risk-free rate*: the 10-year government bond yield in the currency of the cash flows, **minus the sovereign default spread**
  (≈ country risk premium ÷ 1.5). A rand bond yield already includes South Africa's default risk; the country risk premium adds
  it to the cost of equity, so without this step it would be counted twice. Live yields: USD, EUR (ECB AAA), ZAR (SARB R209 bond),
  and 16 more through FRED; others (BRL, INR, CNY…) are labelled placeholders.
- *Cost of equity* = risk-free + beta × mature ERP + λ × CRP. For Shoprite in rand: 6.12% + 1.0 × 4.5% + 3.9% = 14.5%.
- *Terminal growth* = 0.5% real growth + the currency's long-run inflation (rand 4.0%, dollar 2.5%), capped at the risk-free rate.
- *Peers*: JSE listings (even foreign-domiciled ones like Anglo American) are compared with JSE peers; thin JSE sectors (energy,
  utilities) are topped up with EM large caps. Other EM companies use an EM large-cap peer set.
- *Country table*: 33 emerging and frontier markets added, with approximate rating-based CRPs. Check them against Damodaran's
  January/July update.

**Two data fixes found on the way:**
- Yahoo's EV/EBITDA for JSE companies that report in dollars or pounds divides rand enterprise value by dollar EBITDA (Naspers
  showed 996×). Recomputed at today's FX rate (Naspers 57×, Anglo American 7.3×, BAT 9.1×).
- Yahoo labels Petrobras' and Vale's statements in reais, but they are in dollars (from their US filings). Detected by comparing
  trailing revenue with annual revenue; the statements are treated as USD and the page says so.

**Emerging Markets page (page 25):**
- *Countries*: stock index 1-year return in local currency and in dollars (the gap is the currency move), currency vs USD,
  10-year yield, CRP, IMF growth and inflation estimates for this year.
- *Screener*: ~50 JSE or ~50 EM large caps with market cap, P/E, EV/EBITDA, P/B, EV/Sales and 1-year return (local and in ZAR/USD/EUR),
  sector filter and sector medians. EV multiples are left blank for banks and insurers.
- *Currencies*: EM currencies against the dollar, rebased to 100, with volatility.
- *Country risk*: the method above, with a worked example per currency.
- **AI tools:** `get_country_snapshot("South Africa")` and `screen_stocks(market, sector, sort_by)`; the research team's Macro and
  Valuation agents use them.

## SEC EDGAR as the main US source, in plain English
**Why:** EDGAR holds the official 10-K figures companies file with the SEC: about 15 years of history and every US-listed
company, small caps included. Yahoo has about 4 years and makes occasional errors. Both are free.

**Turning it on:** Settings → *SEC EDGAR contact*: your name and email (the SEC requires it; it's sent only to sec.gov).
*US financial statements* then defaults to "Auto": EDGAR when a contact is set, Yahoo otherwise.

**How a US company is built:** statements from EDGAR (`gterm/data/edgar_source.py`), profile, price and beta from Yahoo, and any
EDGAR gap filled from Yahoo for the same fiscal year (the page says how many). If EDGAR fails (e.g. a company that only files in
IFRS, or Exxon's new 2026 SEC registration with no annual report yet), the page falls back to Yahoo and shows a warning.

**Choices worth knowing (defend them this way):**
- Companies change XBRL tags over time (e.g. revenue tag changed in 2018), so each year takes the first tag that has a value.
- **Debt = borrowings + finance leases, not operating leases.** Under US GAAP, operating-lease payments are already deducted in
  operating cash flow, so counting the liability as debt in a DCF would subtract them twice. Yahoo mostly includes operating leases
  and leaves out Microsoft's ~$50bn of data-centre finance leases, so EDGAR debt differs from Yahoo's on purpose.
- Where a company has no operating-income line (Chevron, J&J, Pfizer), it is approximated as pre-tax income + interest expense, with a note.
- Cross-check against Yahoo on 30 companies, overlapping years: net income and operating cash flow 116/116 within 3%; revenue 109/116;
  equity 106/116. Remaining gaps are definitional (depreciation scope, capex tags, banks).

**US Screener (page 26):** EDGAR's "frames" API gives one figure for every filer per request. About 18 requests (cached 7 days)
build ~5,300 listed companies. Filter by revenue range, growth, operating margin, positive FCF and profit, then add Yahoo prices
for a shortlist (batched) to get market cap, P/E, P/S, P/B, FCF yield and EV/EBIT, filter by size band, chart growth vs EV/EBIT,
and download a CSV. Growth needs prior-year revenue of at least $5m. **AI tool:** `screen_us_stocks(...)`.

## European filings (ESEF), Brazil (CVM) and BIS rates, in plain English
**European companies (ESEF via filings.xbrl.org).** Since 2021 EU-listed (and UK-listed) companies publish their annual report in a
machine-readable format with standard IFRS labels. The terminal finds the company by matching its name to its LEI (legal entity
identifier), downloads up to three reports (each also holds the prior year, so ~6 years) and:
- keeps Yahoo's statements as the base, adds the older years and fills blanks in shared years;
- **only splices a line onto older years if ESEF agrees with Yahoo within 10% in a year both have**, and never lets a size line
  (revenue, assets…) jump more than 2.5× at the join. Example: ASML reports under US GAAP but files IFRS in Europe (IFRS profit
  ~10% higher), so its ESEF profit isn't spliced onto Yahoo's US GAAP series;
- not covered: Germany (reports go to the Bundesanzeiger), Switzerland, Norway. If the matched company is wrong, paste the right
  LEI on Equity Research (statements expander). Settings has an on/off switch.

**Brazilian companies (CVM, dados.cvm.gov.br).** Every listed company's audited annual statements, one file per year for all
companies, standard chart of accounts (3.01 revenue, 3.05 EBIT, 6.01 operating cash flow…). Tickers are linked to companies via
the CVM register, not by name. Ten years for .SA tickers. Where Yahoo's statements aren't in reais (Petrobras and Vale come in
dollars), CVM's replace them. **Share counts:** Yahoo gives only one share class for dual-class companies (PETR4: 5.4bn of 13bn
shares), which overstated value per share ~2.4x; the terminal now uses CVM's all-class count less treasury shares. First Brazilian
company: ~60 MB download (~1 minute), then instant (cached 30 days).

**Central bank rates and inflation (BIS).** Policy rates for ~40 central banks and monthly consumer-price inflation (% on a year
earlier) for ~60 countries. On the Emerging Markets dashboard with the **real policy rate** (policy rate − inflation; positive =
tight money), in the Macro page's policy-rate list, and in the AI's `get_country_snapshot` and `get_policy_rate`.
India's 10-year yield is now live (OECD via FRED). Brazil, China, Indonesia and Turkey 10-year yields still use editable placeholders:
no clean free source found.

## Live 10-year yields for Brazil and Turkey, overrides, in plain English
- **Brazil:** the Treasury's daily Tesouro Direto file. The terminal takes the fixed-rate bond with coupons (NTN-F) maturing closest
  to 10 years (Jan 2037: 14.23% on 1 Dec 2026). No key.
- **Turkey:** the central bank's EVDS service (free key: register at evds3.tcmb.gov.tr, then add `EVDS_API_KEY` in Settings → API keys).
  EVDS publishes indicative bond *prices*, not yields, and splits each 10-year bond into coupon pieces and a principal piece. The
  principal piece pays 100 lira at maturity and nothing before, so its yield is exact: (100 ÷ price)^(1 ÷ years) − 1. Sep 2035
  strip at 7.837 → **33.71%** on 2 Dec 2026. (The whole coupon bond gives ~35%, but that depends on quoting conventions.)
- **Your own value:** Settings → 10-year government bond yields → pick a currency and save an override (e.g. from a broker screen).
  It wins over live data until you clear it; the label says "your override, set <date>".
- **If a fetch fails:** the last good value (up to 30 days old) is used and labelled "last good value", then the placeholder.
- **Fixed on the way:** saving the Settings form used to wipe settings saved elsewhere (dashboard widgets, AI model). Now only the
  fields you change are updated.
- **China:** the CFETS government bond yield curve from ChinaMoney (the interbank market operator), with the Ministry of Finance /
  ChinaBond curve page as a backup. Both gave 1.55% for 10 years on 2 Dec 2026. No key. Indonesia is still a placeholder (set your own).

## Annual report PDF → statements, in plain English (page 27)
For companies with no free data feed (JSE small caps, Nigeria, Kenya…):
1. **Choose the PDF** (upload or pick from Notes & Files) and the ticker to attach the figures to.
2. **Statement pages are found automatically** by scoring each page for statement titles and numbers; add or remove pages
   (e.g. a notes page for depreciation). Only these pages go to the AI, which keeps one request within free limits.
3. **The AI extracts** group (consolidated) figures for every year shown, with currency and unit, as JSON. It is told never to
   compute or guess: borrowings and leases come separately and the terminal adds them up itself.
4. **Checks:** every number must appear in the PDF text as a whole number. Space-separated thousands make "4 600 120" ambiguous,
   so a match touching other digits only counts if the AI's other-year value sits right next to it in the same order. This
   catches dropped digits and unit errors. The balance sheet must balance within 1%, and profit before tax − tax is compared
   with net income.
5. **You review** (edit any value; checks re-run) and **approve**. Approved figures are saved per ticker and merged into Equity
   Research with the same 10% agreement safeguard as the European filings, or used alone where no other statements exist.
Tested on a 11-page sample report (group + company columns, R'000, brackets): Gemini extracted 50 values, 50 found in the PDF,
balance sheet balanced. Text PDFs only (no OCR for scanned reports).

## Coverage Check, in plain English (page 28)
Which companies Yahoo does **not** reliably cover with financial statements, measured company by company:
- **Universe:** members of 25 European indices (DAX, MDAX, SDAX, TecDAX, CAC 40, FTSE 100/250, AEX/AMX/AScX, SMI/SMI MID, BEL 20,
  IBEX 35, FTSE MIB, FTSE Italia Mid Cap, OMX Stockholm/Helsinki/Copenhagen, OBX, PSI, ATX, ISEQ 20, WIG20) from Wikipedia.
- **Rule (your choice: statements only):** covered = ≥3 years of statements with ≥75% of standard lines filled.
- Paced requests with back-off; results saved after every company, so a run resumes where it stopped.
- Results: `coverage/europe_index_yahoo_coverage.csv` (all) and `…_NOT_COVERED.csv` (the list). A second tab checks any tickers you paste.
- Re-run any time: `cd terminal && python -m gterm.coverage --europe`.

## Desktop app on a Chromebook
`desktop/chromebook/`: `install.sh` (one-time: Python environment, packages, launcher icon, optional Chromium for an app window),
`start-terminal.sh` (starts the server on 127.0.0.1 if needed, installs new packages after a `git pull`, opens an app window),
`stop-terminal.sh`. Step-by-step guide: `desktop/chromebook/README.md`.

## Claude as a research tool (your Claude plan, no API key)
Claude Code (installed and signed in with your Claude subscription) has a headless mode, `claude -p "question"`. The terminal
uses it in two places:
- **AI Research → 🟠 Claude tab:** type a question; Claude researches it with the terminal's tools and returns a cited answer.
  Every answer is saved automatically to **AI Research → 📄 Reports** (marked 🟠 Claude), with a Sources table of each tool call
  (data source and date) and Word / PDF / Markdown downloads. Answers requested through `ask_claude` are saved there too.
- **MCP Connections → Add claude-research:** an MCP server with one tool, `ask_claude`, so your Gemini/Groq chat and agents can
  delegate hard questions to Claude (calls may take minutes, so this server gets a 10-minute time limit).

Safety: Claude gets **only** the terminal's read-only research tools (`--strict-mcp-config`, `--tools ""` = no file or shell
tools, `--permission-mode dontAsk` = anything else refused, never prompted). Any `ANTHROPIC_API_KEY` is removed for the call so
it uses your subscription, not an API bill. Usage counts against your plan's limits. Code: `gterm/ai/claude_code.py`,
`gterm/claude_mcp_server.py`.

## European Screener, in plain English (page 29)
About 950 European index members (from the Coverage Check list) screened on Yahoo's key figures: market cap in euros, P/E,
forward P/E, EV/EBITDA, EV/Sales, P/B, dividend yield, revenue growth (latest quarter, y/y), margins, ROE, debt/equity, 1-year return.
- **Currency fix:** where reporting and trading currencies differ (Shell: dollars vs pence), Yahoo's EV/EBITDA and EV/Sales mix
  them; they're recomputed at today's FX rate (Shell 3.8x -> 4.9x). P/E and P/B are Yahoo's (already consistent).
- **Snapshot:** "Build / refresh snapshot" checks every company at a safe pace (~15-20 min first time, resumable, each company
  cached 24 h) and saves data/eu_screener.csv, so the page then opens instantly. Or: `python -m gterm.data.eu_screener --build`.
- Filters: country, sector, size band, max P/E, max EV/EBITDA, min dividend yield, ROE, revenue growth, operating margin; rank;
  quality-vs-price chart; CSV download. **AI tool:** `screen_eu_stocks` (chat, research team's Valuation agent, and Claude via MCP).

## Investor Lens: Lynch & Buffett, in plain English (page 30)
Any company through the tests Peter Lynch and Warren Buffett published, each shown as the company's number next to the threshold,
pass/fail, and why it matters (`gterm/analysis/lenses.py`).
- **Lynch:** category first (slow grower <5% earnings growth, stalwart 5-12%, fast grower 15%+, cyclical, turnaround, asset play),
  then PEG (≤1), dividend-adjusted (growth + yield) ÷ P/E (≥1.5), debt/equity (≤0.5), net cash vs price, steady growth, plus a
  category-specific test (e.g. stalwart P/E ≤20, slow grower dividend ≥3%).
- **Buffett:** ROE ≥15% on average and most years, without heavy debt; operating margin ≥15% and stable (moat); cash conversion;
  debt repayable from ≤4 years of earnings; interest cover ≥8x; owner-earnings yield vs the 10-year government yield; the "$1 test"
  (share-price gain per unit of earnings retained per share).
- **Value:** owner earnings (net income + D&A − capex, 3-year average) grown at the company's growth (capped, default 10%) for
  10 years then 2.5%, discounted at the bond yield + a premium (default 3%), with a margin of safety (default 25%). All editable.
- **AI tool:** `investor_lens(symbol)` (chat, Fundamentals agent, Claude via MCP). Research, not investment advice.

## European filings: SEC 20-F, ESEF, uploaded reports (page 31)
More official statements for UK, German, Swiss, Dutch, French and other European companies, on top of Yahoo's ~4 years:
- **SEC 20-F filings** (`gterm/data/sec_foreign.py`): European companies listed in New York file full IFRS accounts with the SEC
  every year, giving 2015–2025 (11 years) for SAP, Shell, Unilever, Philips, GSK, TotalEnergies, HSBC, Novartis, AstraZeneca, BP,
  Novo Nordisk (2019+), Deutsche Bank, ING, Barclays, Lloyds, National Grid, Rio Tinto, Stellantis, Alcon and others. Matched by
  company name; added automatically (Settings toggle; needs the SEC contact). Not covered: US-GAAP filers (ASML, ABB) and
  companies that left the US market (Siemens, Bayer, Nestlé, Roche, LVMH).
- **ESEF via filings.xbrl.org** (already in use): EU and UK companies, ~6 years; not Germany, Switzerland or Norway.
- **Upload official ESEF reports** (`gterm/data/ixbrl_report.py`, page 31): download a company's ESEF `.zip` or `.xhtml` from its
  investor-relations page (Germany: also unternehmensregister.de) and upload it. Figures are read exactly from the IFRS tags (sign,
  scale, German/English number formats), group figures only (parent-only and segment figures skipped); 2 years per report.
- **Swiss and Norwegian companies** don't publish ESEF files: use the Annual Report PDF page (unless they file with the SEC, like
  Novartis and Alcon).
- All sources are spliced onto Yahoo with the same safeguards (same currency; a line is extended back only if it agrees within
  10% in a shared year). Page 31 shows, for any company, which sources are used and how many years each adds.

## Claude answers: number check, data-only switch, labelling
Three safeguards on the 🟠 Claude tab (and `ask_claude` over MCP), so you can see where every figure came from
(`gterm/ai/fact_check.py`, `gterm/ai/claude_code.py`):
1. **Automatic number check.** Every figure in Claude's answer is looked up in the data the terminal's tools returned, allowing
   for rounding and units (€32.1bn = 32,140,000,000; 8.0% = 0.0796; 4.8x = 4.8167). Results: ✅ in your data (with the tool it
   came from), 📰 only in news headlines, 🧮 calculated with the working shown, 📚 labelled background, ⚠ not in your data. ⚠ and
   📰 are marked in the answer itself, and a "Number check" section is added to the saved report (Word/PDF/Markdown). Inputs inside
   a calculation are checked too. Not checked: years, dates, counts up to 12, periods ("10-year"), numbers from your question.
   Rule text in tool results ("ROE ≥ 15%") doesn't count as data. Limit: ✅ means the number is in the data Claude received,
   not proof it's the right company or year (the "Found in" column and the Sources table show where).
2. **"Data tools only (no news headlines)" switch.** The news tool is refused for that question (a Claude Code deny rule, so
   Claude can't use it even if it tries); Claude answers from filings, statements, market data, screeners and macro tools.
3. **Stricter labelling.** Claude must write "(calculated: formula)" after any figure it derives and "(background, not from your
   data)" after anything from its own knowledge, and may never use a headline as the source of a financial figure.

## Data checks: share classes, group accounts, outliers, finance arms
Four safeguards so a data quirk can't masquerade as a bargain (`gterm/data/share_classes.py`, `gterm/analysis/sanity.py`):
1. **Every share class.** Market value = shares × price summed over every class: VW ordinary + preference, Roche bearer + non-voting,
   Henkel, Schindler, Lindt, Sartorius, Fuchs, Sixt, Drägerwerk, Petrobras, Itaú, Bradesco, Gerdau; unlisted classes (Porsche AG,
   Porsche SE ordinary shares) at the listed price. Others use Yahoo's all-class share count (Alphabet, Berkshire). Per-share
   figures everywhere (P/E, yield, DCF value, owner-earnings value) use the all-class count in units of the ticker you asked for.
   VW: 206m preference shares only → 502m shares, market cap €13bn → €32bn, P/E 2.0x → 4.8x.
2. **Group accounts only.** Yahoo, SEC and CVM statements are consolidated (CVM: individual only where a company has no
   subsidiaries); ESEF filings skip facts tagged as the parent's separate accounts; the PDF extractor asks for the group figures.
3. **Outlier flags.** P/E below 3, dividend yield above 15% or P/B below 0.1 triggers a "check the data" warning on Investor Lens
   and Equity Research, a 🚩 column (and a hide option) in the EU screener, and a `data_checks` field for the AI.
4. **Debt by business type.** Banks and insurers: no debt/equity, net cash, debt-years, interest cover or cash conversion.
   Car and machinery makers with a finance arm (group debt ≥25% of assets): debt tests and the DCF's debt bridge use the
   *industrial* net cash you enter from the annual report (Investor Lens page), otherwise n/a; EV multiples are left out of the
   peer comparison and car makers are compared with car makers. Dividend yield = dividend per share ÷ price (cash dividends ÷
   market cap also counts payouts to subsidiaries' minority holders).
- Lynch: car makers, steel, chemicals, airlines, mining, oil, shipping… are **cyclicals** by industry (checked before "asset play"),
  with tests for earnings direction, margin direction, and the trap: a low P/E with falling earnings. The P/E is shown on the
  last full year and the last 12 months (VW: 4.8x vs 29.9x after a Q3 2026 loss).

## Company names instead of tickers
Every single-company box (Quotes, Equity Research, Investor Lens, Ownership, News, Volatility, Watchlists, Annual Report PDF) accepts
a ticker **or a company name**. A name ("shoprite", "novo nordisk", "nestle") shows matches to pick from, main listing first:
the terminal's own European list (home listings such as NOVO-B.CO, SAP.DE) comes before Yahoo's results, and US over-the-counter
copies, Frankfurt/Munich quotes and futures come last or are dropped (`gterm/symbols.py`). The AI has the same lookup:
`find_ticker(name)`.
