# Build log

A record of every essential step taken to build the terminal, newest phase last.

---

## Phase 1: Foundation (24 Nov 2026)

**Goal:** app shell, a data adapter layer with yfinance, local cache, Settings page, global quotes,
charts and watchlists. **Cost:** nothing beyond Claude Pro.

### Step 0: Environment check
- The repo (`Word2MD`) held an unrelated document converter. To leave it untouched, the terminal lives in its own folder, `terminal/`.
- Installed Python packages: streamlit, yfinance, plotly, pandas, numpy, python-dotenv, pytest.
- **Finding:** the cloud sandbox Claude Code was building in could not reach Yahoo Finance (its network blocks it).
  A request to allow the Yahoo hosts was declined, so the build went ahead offline.
- **Decision:** add a second data source, `demo (synthetic)`, which produces deterministic made-up prices.
  The app can then be built and tested with no internet. It also proves the adapter design works: two sources
  plug in behind one interface. On your own machine, `auto` mode picks yfinance.

### Step 1: Data adapter layer (`gterm/data/`)
- `base.py` defines the contract: a `DataSource` with `get_prices()` and `get_quote()`, returning
  `PriceHistory` / `Quote` objects that always carry `source` and `as_of`.
- `yfinance_source.py`: the real adapter. It normalises timestamps to dates, reads the trading
  currency, and falls back gracefully when Yahoo's `.info` is flaky.
- `demo_source.py`: the offline adapter, with 15 realistic symbols (US, Europe, indices, FX, crypto) and any other symbol on demand.
- `registry.py`: the only thing pages import. It picks the active source (auto/yfinance/demo) and wraps every call in the cache.

### Step 2: Core services (`gterm/core/`)
- `cache.py`: SQLite cache. Prices are kept 6 h and quotes 5 min. Cached data keeps its original retrieval time.
- `config.py`: preferences in `data/settings.json`, API keys in `.env` (git-ignored). Lists every key future
  modules will need, so paid modules can say "add your key in Settings" instead of crashing.
- `fx.py`: converts a price series at each day's historical FX rate, with no look-ahead. Handles pence (GBp).
- `indicators.py`: SMA, EMA, RSI (Wilder), MACD, Bollinger, annualised volatility, max drawdown.
- `watchlists.py`: watchlists and price alerts in `data/workspace.sqlite`, seeded with three starter lists.

### Step 3: Interface (Streamlit multi-page app)
- **Home**: market snapshot (S&P 500, EURO STOXX 50, EUR/USD, USD/ZAR, BTC) and a progress table.
- **Quotes & Charts**: any symbol; candlestick or line chart; SMA/EMA/Bollinger overlays; volume, RSI and MACD panels;
  return, volatility and drawdown metrics; a toggle to view prices in your base currency; symbol search; CSV download; add to watchlist.
- **Watchlists**: quote table with 3-month sparklines, source and time per row; add/remove symbols; price alerts;
  rebased comparison chart; optional 60 s auto-refresh.
- **Settings**: base currency (USD/EUR/ZAR), data source, API keys, cache stats and clearing.
- The sidebar always shows which data source is live, with a warning banner when demo data is in use.

### Step 4: Tests (18 passing)
- Indicators checked against hand calculations and known extremes (an always-rising series gives RSI 100).
- FX: uses each date's rate, never a future one; pence → pounds; pence → USD.
- Data layer: the adapter contract, determinism, weekly resampling, the cache flag preserving the retrieval time.
- Watchlist CRUD, alerts, and API keys written to `.env`.
- One bug caught: `df.hist` is a pandas built-in method, so the MACD histogram column must be read as `df["hist"]`. Fixed in the test and the chart page.

### Step 5: End-to-end check
- Launched the real app headless and loaded every page in a browser (Playwright): no exceptions on any page.
- Verified SAP.DE switched to USD shows "converted EUR->USD at daily EURUSD=X close" under the chart.

### Step 6: Packaging
- `requirements.txt`, `.gitignore` (keeps `.env` and `data/` out of git), `.env.example`.
- `.devcontainer/` so GitHub Codespaces installs and launches the app automatically.
- README with plain-English explanations of every model (ground rule 5).

**Live data:** verified in Step 7.

### Step 7: Live-data verification (after network access was granted)
- You added the six Yahoo Finance domains to the cloud environment's allowed list. `auto` mode then switched to yfinance by itself.
- Checked real quotes for AAPL, SAP.DE, ASML.AS, SHEL.L, NESN.SW, ^GSPC, USD/ZAR and BTC-USD; symbol search works ("siemens" → SIE.DE, ...).
- **Bug found by real data:** Yahoo prices London stocks in pence (`GBp`) and JSE stocks in cents (`ZAc`). The adapter
  upper-cased the currency code, turning `GBp` into `GBP`, so Shell's 3,552p was read as £3,552 and converted to $4,660 instead of $46.60.
  The fix keeps Yahoo's case for minor units. A regression test was added (19 tests now). Shell now converts to $46.60 and Naspers (NPN.JO) to $36.44.
- UI: the currency moved into the "Last (GBp)" label so long prices aren't cut off.
- All pages loaded in a browser on live data with no errors.
- Note: the watchlist comparison chart shows NVDA −14% three sessions ago, then a rebound. That is the data Yahoo returned, not a charting bug.

---

## Phase 2: Equity research core (24 Nov 2026)

**Goal:** an equity research page for any US or European ticker with five parts: normalised statements, an
editable DCF, peer multiples, a quality score and a country/currency overlay. SEC EDGAR provides longer US history.
**Cost:** nothing new.

### Step 1: Explore the data
- yfinance returns 4–5 fiscal years of income statement, balance sheet and cash flow for both US and European companies.
- The line names differ by accounting standard. SAP (IFRS) reports `Interest Paid Cfo`, `Interest Received Cfi` and
  `Purchase Of Intangibles`; Apple (US GAAP) has none of these.
- **SEC EDGAR is blocked** by the sandbox network (data.sec.gov, www.sec.gov), as Yahoo was.

### Step 2: Statement normaliser (`gterm/core/statements.py`)
- Maps every source's labels to ~30 standard lines (revenue, EBIT, FCF, net debt, ...), oldest year → newest.
- IFRS → US GAAP-style adjustments: interest paid/received moved into operating cash flow, capitalised development
  (intangibles) counted as capex, lease liabilities in debt. Each adjustment is recorded and shown on the page.

### Step 3: Data layer
- `Fundamentals` and `KeyStats` added to the adapter interface; implemented for yfinance and demo (demo statements use
  IFRS-style labels for European names so the normaliser is exercised offline).
- `edgar_source.py`: reads EDGAR company facts and keeps only full-year 10-K values. A restated figure replaces
  the original, quarters filed inside 10-Ks are dropped, and only years *older* than yfinance's are added.
- SEC requires a User-Agent with your name and email. It's a Settings field and is never hard-coded.
- Fundamentals and key stats are cached for 24 h.

### Step 4: Models (`gterm/analysis/`)
- `dcf.py`: FCFF DCF with a growth fade, CAPM + country-risk cost of equity, WACC, an equity bridge, a 5×5 sensitivity grid, and a reverse DCF (bisection).
- `multiples.py`: default sector × region peer lists (11 sectors, US/Europe) and implied prices at peer medians.
- `quality.py`: ROIC, margin variation, leverage and cash conversion, each scored 0–100.
- `country.py`: approximate CRPs and risk-free placeholders, all labelled as such on screen.

### Step 5: Page (`pages/4_Equity_Research.py`)
- A summary strip (price, DCF value, peer value, quality) above five tabs. Every assumption is an input with its default's source written underneath.
- Three currencies are handled at once: statement currency (Shell reports in USD), trading currency (GBp) and your base currency.

### Step 6: Bugs and edge cases found with live data
- **Shell's beta from yfinance is −0.25.** The input rejected it and the page crashed. It now accepts the value, but defaults to 1.0 when the reported beta is below 0.3, and says why.
- **JPMorgan's DCF came out at −$1,481 per share** (banks' "free cash flow" is meaningless). Banks/insurers now show
  "n/a" for DCF and quality, with an explanation, and a negative-FCF DCF never reaches the summary.
- The base-currency caption said "same currency" when it had converted GBp→USD. Fixed.
- Peer names had stray padding from Yahoo. Fixed.
- Layout: chart legends overlapped axis titles, and a metric label was truncated. Fixed.

### Step 7: Tests (40 passing, 21 new)
- DCF checked against closed-form answers: a zero-growth perpetuity = FCF/r; constant growth = Gordon formula; the equity bridge;
  WACC weights and tax shield; λ-scaled CRP; the growth fade; a reverse DCF round trip; sensitivity moves in the right direction.
- Normaliser: IFRS adjustments applied, US GAAP left alone. Quality on hand-built statements gives exactly 100.
- Multiples: implied prices for equity and EV multiples; the median ignores an outlier.
- EDGAR parsing on a fixture: quarters dropped, restatements win, 10-Qs ignored, only older years merged.
- FX: pence → USD at the latest rate.

### Step 8: End-to-end on live data
- SAP.DE, AAPL, SHEL.L and JPM: all five tabs load with no exceptions.
- Results at default assumptions (24 Nov 2026): SAP DCF €277 vs €190 price, peers €149, quality 87;
  Apple DCF $176 vs $353, peers $175, quality 99; Shell DCF 2,516p vs 3,552p, peers 4,012p; JPM DCF n/a (bank).
- **Note on SAP:** the high DCF value comes mostly from a low WACC (5.8%), which in turn comes from the 2.7% EUR
  risk-free *placeholder* and a 0.70 beta. Check the risk-free rate before trusting it.

**Not yet verified:** SEC EDGAR live (network blocked; parsing tested on a fixture). The toggle shows a clear message instead of failing.

### Step 9: Repository fix found while committing
- The `.gitignore` rule `data/` was meant for the local cache folder, but it also matched the code folder `gterm/data/`.
  **The data adapter layer had been missing from the Phase 1 commits**, so a fresh clone would not have run.
- Fixed by changing the rule to `/data/`. Verified by cloning the pushed branch into a clean folder and running all 40 tests there.

---

## Phase 3: Portfolio, macro, news and dashboard (24 Nov 2026)

**Goal:** portfolio tools, macro data (FRED, World Bank, IMF, ECB, SARB), news, GDELT events and a dashboard. **Cost:** nothing new.

### Step 1: Network check
- Every macro and news host was blocked (FRED, World Bank, IMF, ECB, SARB, GDELT, Google News). You were asked to allow them.
- Tracing a failure showed Yahoo *news* comes from a separate host, `nexus-finance-prod.media.yahoo.com`, which was added to the list.
- **Decision:** build the portfolio tools first (yfinance only, already allowed), and write each macro/news adapter as a pure
  parser plus a fetcher, so the parsers could be tested on sample responses while the hosts were blocked.

### Step 2: Portfolio tools
- `analysis/portfolio.py`: calendar alignment (forward-fill only), position values, volatility, beta, drawdown, Sharpe,
  correlation, contributions, and attribution by any grouping.
- `core/portfolio_loader.py`: prices each holding, converts it to the base currency at daily FX, and attaches sector/country/region.
- Holdings are stored in `data/workspace.sqlite` with an optional cost price. The page has an editable holdings grid, metrics against
  a benchmark (default URTH, the MSCI World ETF), growth and drawdown charts, allocation pies, attribution by sector and region,
  and a correlation heatmap.
- **Problem found live:** Yahoo's company-profile endpoint started refusing requests ("Invalid Crumb", HTTP 401, which is its rate
  limiting), so names and sectors disappeared. Fixes: (1) the last good profile is kept for 7 days and used when Yahoo refuses
  (never for prices); (2) the country is inferred from the exchange suffix (.SW → Switzerland, .JO → South Africa, ...).
- Verified on live data: sample portfolio in ZAR, +13.8% over 1 year; contributions sum exactly to the total.

### Step 3: Macro adapters and page
- `data/macro.py`: FRED (keyless CSV or JSON API with a key), World Bank, IMF DataMapper (with forecasts), ECB Data Portal
  (handles its daily/monthly/quarterly/annual date formats), SARB current rates. 12 h cache.
- `pages/6_Macro.py`: country comparison, policy rates, US and euro yield curves (today vs. earlier, with the 10y−2y spread),
  SARB, and a series explorer. Each fetch fails on its own with a message naming the blocked host; the page keeps working.

### Step 4: News and GDELT
- `data/news.py`: Yahoo Finance company news (old and new response formats), Google News RSS, GDELT article list and tone/volume timeline.
- `pages/7_News_and_Events.py`: company, country/topic and geopolitical tabs, with a coverage map and a tone chart.

### Step 5: Dashboard
- `Home.py` is now a dashboard of widgets you choose and order (saved in settings): market snapshot, portfolio, watchlist,
  key rates (US bill/5y/10y live from Yahoo; Fed and ECB from FRED/ECB), headlines, build progress.
- A stale-module error appeared after adding the new setting: Streamlit reloads page files, but not the `gterm` package. Restarting the
  app fixed it. **If you pull new code while the app is running, restart it.**

### Step 6: Tests (61 passing, 21 new)
- Portfolio: holiday alignment never backfills; contributions sum to the return; attribution weights; beta of a 2× levered copy = 2;
  drawdown; annualised return; region fallbacks; the holdings store; base-currency loading.
- Parsers on sample responses for FRED (both CSV header styles, "." for missing), World Bank (nulls, error message), IMF, ECB (daily
  and monthly), SARB (field-name case), RSS (publisher suffix stripped), Yahoo news (both formats), GDELT (articles, timeline);
  the yield curve picks the right date.

### Step 7: Live verification (after you allowed the macro/news domains)
- Every adapter was run against the real services:
  - **FRED:** US 10y 4.92%, Fed funds 3.88%, UK and South African OECD rates.
  - **ECB:** deposit rate 2.50%, refinancing rate 2.65%, HICP 1.9%.
  - **World Bank:** GDP growth for all 15 countries.
  - **IMF:** forecasts to 2031.
  - **Yield curves:** full US Treasury and euro AAA curves.
  - **SARB:** policy rate 7.25%, prime 10.75%, CPI 5.2%, bond yields, ZARONIA. The guessed field format matched.
  - **News:** Google News and Yahoo company news.
- **GDELT does not work from the cloud sandbox:** the host is allowed, but GDELT closes every connection before answering
  (even plain curl). This fits GDELT refusing cloud-server addresses; it should work from your own machine. Fallback added:
  when GDELT fails, the events tab shows Google News for the same theme (GDELT filters stripped), with a note that the map
  and tone chart need GDELT.
- **Fixes from the live run:**
  - World Bank occasionally takes >25 s: the timeout is now 45 s, with one retry on timeouts or dropped connections (never on a blocked host or rate limit).
  - Google News returned HTTP 429 after rapid reloads: it now shows a "rate-limited, try again in a few minutes" message.
  - News was using the 12 h macro cache: headlines now refresh every 15 minutes.
  - Yield-curve x-axis now labelled 3M, 1Y, 10Y... instead of raw log ticks.
- All Macro tabs (countries, policy rates, curves, SARB, explorer) and News tabs load in a browser with no exceptions.

**Phase 3 status:** complete. GDELT's map and tone chart are verified only on sample responses (blocked from the sandbox by GDELT itself).

---

## Phase 4: Quant lab (24 Nov 2026)

**Goal:** signal research, a backtesting engine, parameter sweeps, a strategy arena, point-in-time handling, and a
volatility surface on free options data. **Cost:** nothing new.

### Step 1: Data check
- yfinance option chains work (SPY: 29 expiries, bids/asks/IV).
- **Deribit (crypto options) is blocked**; you were asked to allow `www.deribit.com`. Crypto options are built and tested on a sample response.

### Step 2: Backtester (`quant/backtest.py`, `quant/metrics.py`, `quant/strategies.py`)
- A day-by-day simulation with drifting weights, an execution lag (default 1 day: decide at today's close, trade at tomorrow's),
  costs on turnover, and cash at 0%.
- Strategies: buy & hold, equal weight, momentum rotation, SMA trend following, inverse volatility, factor top group; 2-D parameter sweep.
- Tests prove the engine is honest:
  - a decision made on the day of a +100% jump does not capture it;
  - lag 0 vs lag 1 differ exactly as expected;
  - costs equal turnover × bps; weights drift correctly; cash earns 0;
  - momentum uses only past data; the SMA strategy exits in downtrends; inverse vol favours the calm asset.

### Step 3: Factor research with point-in-time data (`quant/factors.py`, `quant/universe.py`)
- Momentum (12-1), low volatility, value (earnings yield) and quality (ROE). Fundamentals are lagged 90 days past the fiscal year end.
- IC (Spearman), t-stat and quantile returns. All prices are converted to one currency at daily FX.
- Default universe: 39 US + European large caps. `ROG.SW` (Roche) was removed: Yahoo no longer returns data for it.
- Live results, 2021–2026, in USD:
  - momentum IC +0.015 (t 0.4, no signal);
  - low volatility IC −0.087 (t −2.1: the volatile stocks *won*, matching the tech-led market of those years);
  - value and quality: no significant signal over the ~44 months point-in-time data allows.

### Step 4: Volatility surface (`analysis/options.py`, `data/deribit.py`, `pages/9_Volatility_Surface.py`)
- Black-Scholes-Merton with dividends, all five Greeks, and an implied-vol solver (bisection, rejects prices outside no-arbitrage bounds).
  The normal distribution comes from `math.erf`, so no scipy is needed.
- Tests: Hull's textbook example (call 4.76 / put 0.81), put-call parity, IV round trips at 8%/25%/90% vol, Greeks vs. finite differences.
- Live SPY: 1,355 surface points; our IVs within a median 1.3 vol points of Yahoo's own figures; a clear put skew (55% IV on deep OTM puts vs 16% on calls).
- **Fixes from the live run:**
  - the first 12 expiries were all within a month, so expiries are now spread across the full range (term structure to 2029);
  - the risk-free default for options was the 10-year yield, now the 13-week T-bill (^IRX), which matches option maturities.

### Step 5: Quant Lab page (`pages/8_Quant_Lab.py`)
- Signal research, Backtest, Parameter sweep and Strategy arena tabs, with a survivorship-bias warning at the top.
- Arena at default settings (2021–26, USD, 10 bps):

  | Strategy | CAGR | Sharpe | Max drawdown | Annual turnover |
  |---|---|---|---|---|
  | Equal-weight buy & hold | 12.5% | 0.97 | −23.7% | – |
  | Momentum rotation | 17.2% | 0.89 | −26.0% | ~505% |
  | Trend following | 8.2% | 1.16 | −9.9% | ~200% |

- **Fix:** annual turnover counted the initial purchase (buy & hold showed 20%/yr); it now measures ongoing trading only.

### Step 6: Tests: 93 passing (31 new). All Quant Lab tabs and the surface page load in a browser on live data with no exceptions.

---

## Phase 5 (part 1): AI research with free providers (25 Nov 2026)

**Decision:** instead of a paid Anthropic API key, start with two free-tier providers you chose: **Google AI Studio
(Gemini)** and **Groq**. They sit behind one interface, so Claude (API key or Pro login) or a local model can be added later as more adapters.

### Step 1: Provider layer (`gterm/ai/providers.py`)
- One `Provider` interface: `list_models()` and `chat(model, system, messages, tools)`. The agent speaks a neutral message format.
- **Gemini adapter**: `generateContent` with function declarations. The model's own reply is echoed back unchanged on the next
  request (Gemini can attach "thought signatures" to tool calls and requires them back), and all tool results of one turn go in a single message.
- **Groq adapter**: OpenAI-compatible `chat/completions` with `tools`. Tool arguments arrive as a JSON *string*; malformed JSON is caught, not fatal.
- Both call the APIs directly over HTTPS, so no new packages. Rate-limit (429) and bad-key (401/403) errors get plain-English messages.
- The model list is fetched live from each provider, so it never goes stale; the chosen model is remembered per provider.

### Step 2: Tools the AI may call (`gterm/ai/tools.py`)
- quote, price performance, normalised fundamentals, DCF (same defaults as the Equity Research page), peer multiples, quality score,
  macro indicators (World Bank/IMF), policy rates, news search. Every result carries `source` and `as_of`. Output is kept compact to save free quota.

### Step 3: Agent loop (`gterm/ai/agent.py`) and page (`pages/10_AI_Research.py`)
- Ask → run requested tools → send results back → repeat, with a step limit (default 8) to protect quotas. Token counts are tracked per answer and per session.
- The system prompt requires a [source, date] citation for every number and no invented figures.
- The page: provider and model pickers, chat, a live list of tool calls, expandable raw tool results, token usage.

### Step 4: Tests: 102 passing (9 new)
- Gemini and Groq request/response translation on sample payloads (tool calls, thought-signature echo, grouped results, blocked prompts,
  bad JSON arguments), the agent loop with a scripted fake model (tool results sent back, token totals, step limit), and every tool on demo data.

### Step 5: Live test with your keys
- **Keys:** your two keys were saved as *network secrets* on the cloud environment (one per host:
  `generativelanguage.googleapis.com` with header `x-goog-api-key`; `api.groq.com` with `Authorization: Bearer`). The approval-card
  route failed again, so you added them in the environment settings yourself.
- **Gemini:** key valid, 49 models listed.
- **Groq:** the first call failed with **HTTP 403 "error code: 1010"**, which is Cloudflare (in front of Groq) blocking Python's default
  client name, not a key problem. Fixed by sending a proper `User-Agent`; Groq then listed 4 models. 1010 errors now get their own message.
- **Same research question on both** ("Value SAP.DE: DCF, peers, quality score"):
  - **Groq `openai/gpt-oss-120b`:** 11 s, 3 tool calls, no errors, ~6.1k tokens. The numbers matched the app (DCF €281.6 vs €190.1,
    quality 86.6), **but its conclusion misread the peer comparison** (called SAP undervalued vs peers when the multiples say it is
    more expensive). Correct numbers, wrong inference: a reason the page shows every tool result.
  - **Gemini `gemini-flash-latest`:** HTTP 503 "high demand" (Google-side). Added automatic retries (2 s, 5 s) for 500/502/503.
  - **Gemini `gemini-3.5-flash`:** 9 s, 4 tool calls, ~5.1k tokens, [yfinance, date] citations, peer comparison read correctly,
    key DCF assumptions stated.
- **Browser test:** the inflation example question on the AI Research page. Gemini called the World Bank and IMF tools for both regions
  and returned a fully cited table; no errors.
- **Fixes:**
  - error messages showed the network proxy's address instead of the provider host;
  - the model picker defaulted to the alphabetically first model (e.g. "allam-2-7b"); it now defaults to the verified models
    (`gemini-3.5-flash`, `openai/gpt-oss-120b`), falling back in order;
  - the page now says that commentary around the numbers is the model's own unsourced knowledge.
- Tests: 104 passing.

---

## Phase 5 (part 2): research team, agent settings, report builder (25 Nov 2026)

### Step 1: Multi-agent research (`gterm/ai/team.py`)
- **Planner** writes one sub-question per relevant specialist, as JSON (read even when wrapped in extra text; if unreadable,
  every specialist gets the full question).
- **Specialists** (Fundamentals, Valuation, Macro, News) each answer with only their own tools, on their own provider/model. A call
  to a tool outside an agent's list is refused and an error is sent back to that agent.
- **Editor** has no tools: it gets the specialists' notes plus a *fact sheet* of every raw tool result, must use only those figures,
  and must check each conclusion against the numbers (the Valuation role spells out that a multiple above the peer median is a premium).
- One agent failing doesn't stop the team; the note says which part is missing.

### Step 2: Agent settings
- Role/instructions, provider, model, allowed tools, step limit and on/off for each agent, editable on the page and saved in
  `data/agents.json`, with a reset to defaults. Defaults run everything on Gemini, so a single key is enough.

### Step 3: Report builder (`gterm/reports.py`)
- Every research run is saved (`data/reports/`) with its full tool trail; exports to **Word**, **PDF** and **Markdown**.
- Each export ends with a **Sources appendix**: every tool call, the agent that made it, its arguments, data source and retrieval time,
  plus the models and token counts used.
- PDFs use the DejaVu font where available so €, accents etc. print; otherwise they fall back to a Latin-1 font with safe substitutions.

### Step 4: Live runs (planner + editor on Gemini 3.5 Flash, specialists on Groq gpt-oss-120b)
- **Run 1 (46 s):** a full SAP note, peer comparison read correctly. Problems found:
  1. **Groq's free tier allows 8,000 tokens/minute**; Macro and News hit it. → On HTTP 429 the app now reads the wait Groq suggests
     ("try again in 10.98s") or the Retry-After header and retries automatically (waits up to 30 s).
  2. **The editor called FY2025 "projected"**: SAP's FY2025 (Dec 2025) is reported, but the model's own training cutoff made it
     think 2025 was the future. → Today's date is now in every agent's instructions, and the fundamentals tool labels its data
     "reported annual results (actuals)".
  3. A specialist that failed mid-way lost the tool results it had already fetched. → They're now kept for the editor's fact sheet.
- **Run 2 (browser, 135 s including rate-limit waits):** Macro now succeeded after waiting out the limit. **News failed: gpt-oss-120b
  tried to call a non-existent tool `open_file`** (a habit from its training), and Groq rejected it server-side with HTTP 400.
  → Groq requests that fail this way are retried once, with an explicit list of the allowed tools.
- Word and PDF downloads from the Reports tab checked visually. Fixes:
  - literal underscores around the italic date line (fpdf2 marks italics with `__`, not `_`);
  - tool names losing their underscores in the sources table (`get_macro_indicator` read as italic markup), so underscore italics now count only at word boundaries;
  - clipped titles now end with "…".
- Observed: the Valuation specialist also pulled peer multiples for US software names (Oracle, Salesforce, Microsoft) on its own
  initiative, and the editor described them loosely. The figures were sourced, but free models can over-reach; the raw tool results
  stay one click away.

### Step 5: Tests: 115 passing (11 new)
- Plan parsing; config save/load/reset; a scripted end-to-end team run (planner skips specialists, a blocked out-of-list tool, one
  agent failing, editor receives the fact sheet); Markdown/Word/PDF exports are valid files with the sources appendix; report library;
  rate-limit wait parsing and retry; the date in prompts; the Groq invented-tool retry; snake_case not italicised.

---

## Phase 5 (part 3): MCP connections, code editor, visual workflows (25 Nov 2026)

### Step 1: MCP (`gterm/ai/mcp_client.py`, `gterm/mcp_server.py`, `pages/11_MCP_Connections.py`)
- The installed MCP SDK was **v2.3**, a newer major version than expected. I inspected its API before writing code: `FastMCP` is now
  `MCPServer`, there's a high-level `Client`, and fields are snake_case (`input_schema`, `is_error`, `structured_content`). A throwaway
  server/client round trip confirmed listing, calling, and errors flagged rather than raised.
- **Client:** register stdio or HTTP servers; their tools join the AI's tool list as `mcp__<server>__<tool>`, with schemas cleaned to the
  subset every provider accepts (Gemini rejects `title`, `additionalProperties`, ...; `Optional[x]` collapsed to `x`).
- **Terminal as an MCP server:** `python -m gterm.mcp_server` exposes the research tools, e.g. to Claude Code on Pro with no API key.
- **Bug found live:** through MCP, Gemini reported Nestlé at CHF 90.00, which is the *demo* price. The SDK starts stdio servers with a minimal
  environment (no proxy settings), so the server couldn't reach Yahoo and "auto" silently fell back to demo data; and the wrapper relabelled
  the source as "MCP server 'terminal'", hiding the inner "demo (synthetic)" label. Fixes: proxy/certificate variables are passed through,
  and MCP results now cite "<real source> via MCP server '<name>'". Re-run: CHF 86.28 [yfinance], matching the app.
- Also: servers often return JSON as text, so it's now parsed into structure.

### Step 2: Code editor (`gterm/scripts.py`, `pages/12_Code_Editor.py`)
- Scripts run as a separate process with a time limit and the terminal's helpers preloaded; `show()` renders tables/charts/values;
  tracebacks point at "your_script.py" lines (runner frames removed). There's a saved-script library and three examples (DCF screen, rolling correlation in ZAR, momentum backtest).
- pandas 3 no longer accepts JSON strings in `read_json`; wrapped in `StringIO`.
- **Valuation flaw exposed by the DCF-screen example:** Nestlé DCF = CHF 3,206 vs 86 (+3,615%). The CHF risk-free placeholder (0.7%) and a low beta
  gave a 2.6% WACC against 2.5% terminal growth, a 0.1-point gap that the terminal value divides by. Fixes: default terminal growth = min(2.5%,
  risk-free) (Equity Research page and AI tool), and a warning whenever WACC − g < 2 points. Nestlé now CHF 172 *with* the warning. The remaining
  gap is the low franc rate; whether to use a minimum discount rate is left as your call.

### Step 3: Visual workflows (`gterm/components/flow/`, `gterm/workflows.py`, `pages/13_Workflows.py`)
- The CDNs (jsDelivr, unpkg) are blocked, so Drawflow (MIT) was downloaded from the npm registry and **bundled** into the repo with its licence;
  the canvas works offline.
- A custom Streamlit component (plain HTML/JS, no build step) speaks Streamlit's component messages directly. It sends the graph to Python on every
  change, and reloads from Python only when a different workflow is chosen, so edits survive reruns.
- 14 block types; the runner orders blocks topologically, refuses loops, skips blocks downstream of a failure (with the reason), records
  provenance for every data call, and the report block saves a report with a Sources appendix.
- `to_markdown` needs the optional `tabulate` package; a small built-in table formatter is used instead.
- Browser test: the example drew 7 blocks / 7 connections; clicking a palette block reached Python (7 → 8); reload restored it; **Run** finished
  7 blocks, 0 errors, live (yfinance data, Gemini summary, report saved). The example was re-laid out to fit the canvas, and Streamlit's usage
  statistics were switched off (`.streamlit/config.toml`).

### Step 4: Tests: 135 passing (20 new)
- MCP against real subprocess servers (a demo server with a failing tool, and the terminal's own MCP server on demo data), schema cleaning,
  unreachable servers, disabled servers, an agent using an MCP tool, proxy pass-through, inner-source labelling.
- Code editor: helpers + `show()`, tracebacks pointing at the user's code, timeouts, library, examples compile.
- Workflows: order, loops, a full DCF→quality→merge→filter→sort run, error skipping, an AI block with a fake model + report sources, examples, Markdown tables.
- DCF: terminal-growth cap and the thin-spread warning.

---

## Phase 6, batch A: derivatives, M&A, ownership, alternatives (25 Nov 2026)

### Step 0: Data check
- Yahoo has holders (institutions, funds), insider transactions and rosters, commodity futures, REIT/bond ETFs and crypto.
- **Batch B hosts are blocked** (Polymarket, Alpaca, aisstream); you were asked to allow them.

### Step 1: Derivatives (`gterm/analysis/strategies_opt.py`, `pages/14_Derivatives.py`)
- Reuses the Phase 4 Black-Scholes/Greeks/IV code. Adds legs (call/put/stock, long/short), payoff at expiry, value today, breakevens
  (interpolated zero crossings), max profit/loss with an "unlimited" check at the top of the price range, net Greeks, ten presets.
- **Bug found live:** "use live option prices" crashed: pandas 3 refused to write 29.6 days into a whole-number column. Leg columns are
  now decimal. Re-test: a SPY bull call spread from the 24 Dec chain: $1,503 debit, $2,497 max profit, breakeven $735.03.

### Step 2: M&A (`gterm/analysis/ma.py`, `pages/15_Mergers_and_Acquisitions.py`)
- Accretion/dilution with stock/cash mix and after-tax financing cost; breakeven synergies solved exactly; premium × stock-mix grid;
  offer P/E, EV/EBITDA, EV/Sales; implied price from precedent deals you enter.
- Live: Microsoft acquiring Salesforce at a 30% premium, half in stock: 0.6% dilutive, ~$1.1bn synergies to break even.
- The page was first named "15_M&A.py"; the "&" can break the page URL, so it was renamed.

### Step 3: Ownership (`Ownership` in the data adapter, `gterm/analysis/ownership.py`, `pages/16_Ownership.py`)
- New adapter method `get_ownership` (yfinance + synthetic demo), cached 24 h.
- **Bug found by tests:** when a source has no "Transaction" column, `df.get(col, "")` returned an empty *string*, so zipping over it
  produced nothing. Fixed with an empty column of the right length.
- Live: Apple 66.5% institutional, insiders net sellers of $241m over 12 months.
- **Visual fix:** holders owned by all five companies all landed on the same point (an unreadable label pile). Holders with the same set of
  companies are now spread around that point.

### Step 4: Alternatives (`gterm/analysis/alternatives.py`, `pages/17_Alternatives.py`)
- Returns, volatility, max drawdown and correlation with world equities in your base currency; weekday-only returns so crypto lines up with
  markets; a risk-vs-return chart, a correlation matrix and US Treasury yields.
- Live: oil and natural gas ~0 or negative correlation with MSCI World; high-yield bonds +0.77; Growthpoint (JSE) correctly converted
  from cents to USD. Wheat/corn futures returned no data this run (Yahoo is intermittent for them); listed as missing, no failure.

### Step 5: Tests: 161 passing (26 new)
- Option payoffs vs hand calculations (long/short call, spreads, straddle, covered call, iron condor defined risk), value-today convergence,
  net Greeks; accretion/dilution hand calculations, breakeven synergies giving exactly zero accretion; insider classification and netting;
  networks on demo data; no overlapping shared holders; alternatives correlation and weekday handling.

---

## Phase 6, batch B (part 1): prediction markets and paper trading (30 Nov 2026)

### Step 1: Connections
- You allowed the Polymarket domains and saved an Alpaca network secret (both paper hosts, headers `APCA-API-KEY-ID` and
  `APCA-API-SECRET-KEY`). The secret's configuration checks out, but **Alpaca still answers "unauthorized" several minutes later**, so the
  key values were the problem. After you regenerated the keys on the *paper* dashboard it worked (Step 4).

### Step 2: Prediction markets (`gterm/data/polymarket.py`, `pages/18_Prediction_Markets.py`)
- Read-only Polymarket APIs: events/markets (gamma-api) and probability history (clob). Lists that arrive as JSON strings are decoded;
  closed markets are skipped; multi-outcome events (e.g. the Fed decision) show every outcome.
- Default "busiest" events turned out to be esports betting, so the page filters by topic (Fed & rates, economy, geopolitics,
  elections, crypto, finance…) plus a title search.
- Live: "Fed Decision in December?" prices a 25 bp *increase* at 95.5% (up from ~70% early November), $4.4m liquidity.
- Display bug: the probability column showed "1.0%" for 0.955 (the format string assumed a percentage); fixed with Streamlit's percent format.

### Step 3: Paper trading (`gterm/data/alpaca.py`, `pages/19_Paper_Trading.py`)
- Paper endpoint only; the code refuses any non-paper Alpaca host. Account, positions, orders, an order ticket (shares or dollars,
  market or limit), cancel, a strategy runner that turns a Quant Lab strategy's latest weights into rebalancing orders (sells first,
  closes dropped names), a trade chart with buy/sell markers at fill prices, and top-of-book quotes.
- Every order is previewed and needs a confirm button.
- Market depth: the free IEX feed has top of book only, so a level-2 view isn't built; the page says so.

### Step 4: Alpaca live test (after you regenerated the paper keys)
- Account PA3DPN4TF active with $100,000 practice cash; positions, IEX quotes and 20 daily bars all returned.
- Order handling tested without changing the portfolio: a limit buy of 1 AAPL at $1 (can't fill) was **accepted**, listed as open,
  then **cancelled**; no open orders were left.
- Browser: the Paper Trading page showed the account; the strategy tab (momentum, 6-month lookback, top 4) proposed AAPL, MSFT, XOM and KO
  at 22.5% each and previewed 4 orders. The confirm button was deliberately not pressed.
- Note: outside market hours the free IEX quote can show a very wide bid/ask (e.g. $341 / $370 for Apple); during trading it narrows.

### Tests: 169 passing (8 new)
- Polymarket parsing (sorting outcomes, skipping closed markets, bad numbers), history parsing; Alpaca missing keys, refusal of the live
  host, order validation, position/order parsing, rebalancing order logic.

---

## Phase 6, batch C: workspace tools, access and audit (1 Dec 2026)

### Step 1: Spreadsheet (`gterm/sheet.py`, `pages/20_Spreadsheet.py`)
- Formula engine: Excel syntax (cell refs, ranges, `<>`, `^`, `&`) is translated to a Python expression, **parsed and checked against an
  allow-list of syntax and function names before running**, then evaluated with no built-ins. Recursive evaluation with memoisation;
  circular references give `#CYCLE`; errors propagate ("depends on B1").
- Live-data functions call the same tools as the AI (PRICE, CHANGE, PE, DCF, UPSIDE, QUALITY, FX, MACRO, RATE…), each fetched once per calculation.
- Tests include five code-injection attempts (`__import__`, `open`, attribute access, lambdas, lists): all refused.
- Live: the example valuation screen calculated 65 cells with 0 errors; its rule flagged SAP ("look closer": 46% DCF upside, quality 86.6).
- Fix: empty cells showed "nan" (pandas turns empty cells in numeric columns into NaN); now blank.

### Step 2: Notes and files (`gterm/workspace.py`, `pages/21_Notes_and_Files.py`)
- Markdown notes with a JSON header line (title, tickers, timestamps), search and ticker filter, live preview.
- File store with cleaned names (no folders or `..`), automatic "(2)" renaming, a 50 MB limit (Streamlit's upload limit set to match),
  and previews for PDF, images, CSV, Excel and text.
- **Bug found live:** `st.pdf` needs the optional `streamlit[pdf]` extra. Installed and added to requirements; if it's ever missing, the page
  falls back to showing the PDF's text (pypdf) instead of crashing.

### Step 3: Data mapping, broker import, export (`gterm/custom_data.py`, `gterm/backup.py`, `pages/23_Data_and_Export.py`)
- Custom sources from an uploaded CSV (separator sniffed), a CSV URL or a JSON URL (dot path to the records; date-keyed objects also
  accepted). The mapping validates columns and cleans "1,250.5" / "3.5%"; duplicate dates keep the latest; bad dates are dropped.
- Refresh: lazy (when used and older than its interval), a "refresh due" button, and a scheduler-friendly command
  `python -m gterm.custom_data --refresh`. If a refresh fails, the last good copy is used.
- Custom data is available to the Code Editor (`custom("name")`) and the AI (`get_custom_series` tool).
- Broker import: Alpaca paper positions become a portfolio (quantity + average cost).
- Workspace ZIP: settings, watchlists/portfolios (database + CSVs), agents, MCP list, reports, notes, sheets, scripts, workflows, custom data,
  files (optional), audit log. **Never `.env`**; users only if ticked. A test plants a fake key in `.env` and checks it's in no file in the ZIP.

### Step 4: Access and audit (`gterm/core/auth.py`, `gterm/core/audit.py`, `pages/22_Access.py`)
- Login is off until the first admin exists (the first account must be an admin). scrypt hashes with random salts, constant-time comparison,
  equal work for unknown usernames, 5-failure / 5-minute lockout, minimum 10 characters, and the last admin can't be demoted or deleted.
- `ui.page_setup` now runs a sign-in gate; Settings, Code Editor and MCP Connections are admin-only; viewers can't send or cancel paper orders.
- Settings' API-key boxes used to re-save on every refresh (which would have flooded the audit log); they're now a form with one Save button
  that clears afterwards.
- Audit log (JSON lines): sign-ins/outs and failures, settings, key names (never values), cache clears, users, orders, code runs, MCP changes,
  custom data, imports, exports, note/file changes.
- Browser test on a separate app with a throwaway data folder: created an admin, added a viewer, signed out; signed out → sign-in page; wrong
  password refused and logged; viewer signed in and was blocked from Settings ("needs an admin account"); no plaintext password in users.json.
- **Limitation found:** sign-in lasts for the browser tab session. Sidebar navigation keeps you signed in, but a refresh or a directly opened
  link asks again (Streamlit has no built-in cookie login). Documented on the Access page.

### Tests: 192 passing (23 new)

**Phase 6 status:** complete except maritime data, which waits on an aisstream.io key.

---

## Fixes from your first codespace question (2 Dec 2026)

You asked "what is the emerging market condition in South Africa currently like?" in your codespace. Issues found:
1. **The SARB repo rate wasn't available to the AI** (only on the Macro page). → New tool `get_sarb_rates`.
2. **No comparison with other emerging markets**, though the question asked for one. → New tool `compare_countries` (latest, previous
   and 5-year average for South Africa vs Brazil, India, China by default), plus a system-prompt line asking for peer comparisons
   and the SARB rate on South Africa questions. Both tools also go to the research team's Macro specialist.
3. **IMF and FRED calls failed in your codespace** (they work from the build sandbox, so it's something in the codespace's network;
   error text requested). → IMF requests now fall back to World Bank actuals automatically and say so.
4. **Live re-test found a crash:** `compare_countries` hit a country with no data (empty series) and the exception escaped, stopping the
   whole answer. → Empty series are reported per country, and **any unexpected tool error is now returned to the model as an error
   message**, never raised.
- Re-run of the same question: SARB repo 7.25% and prime 10.75%, October 2026 CPI 5.2% (SARB), growth 1.11% vs India 7.57% / China 4.96% /
  Brazil 2.29%, debt 82.8% of GDP vs Brazil 81.9%; zero failed tool calls.
- Tests: 195 passing.

### IMF/FRED failing in the codespace: root cause and fix
- In your codespace, curl reached both sites (200), but the terminal's own request to the IMF got **HTTP 403**. Your test of three client
  names (User-Agents) showed: the IMF refuses the terminal's custom name (403) and FRED silently drops it (000), while both accept Python's
  standard `Python-urllib` name. Checked from the build sandbox: every other data source also accepts the standard name, **except
  Polymarket's price server**, which (like Groq, via Cloudflare) refuses it and accepts the custom one.
- Fix (`gterm/data/macro.py`, `gterm/custom_data.py`): try the standard name first, fall back to the custom name, and remember per host which
  worked. The AI providers keep the custom name (Groq requires it).
- **Misleading message fixed:** every 403 used to say "The network blocked this host: add it to the allowed domains", which is wrong in a
  codespace (no allow-list). Now that hint appears only when the Claude sandbox's proxy refuses a host; a website's own refusal says
  "The website refused the request"; 429 says rate-limited.
- Verified from the sandbox: IMF (forecast to 2031), FRED, World Bank, ECB, SARB and Polymarket history all load. Tests: 196 passing.

---

## Maritime data: IMF PortWatch (2 Dec 2026)
- **Why PortWatch:** aisstream.io (live ship positions) has closed sign-ups. The IMF's PortWatch is free, needs no key and gives
  daily traffic counts, which suit an equity/macro terminal better than individual ship dots anyway.
- **Data layer** `gterm/data/portwatch.py`: queries the IMF's ArcGIS feature services with paging (`exceededTransferLimit`).
  Reference lists (chokepoints, ports, countries) cached 7 days, daily data 6 hours.
  - The disruptions "view" service stopped in 2023, so the module uses the disruptions database service.
  - **Speed fix:** asking for several ports in one query took ~125 s (the port table is huge); one request per port takes ~0.5–1 s.
- **Analysis:** `summarise()` fills missing days with 0 (no report = no ships), then compares the last 7-day average with the 365 days
  before it and with the same week last year; `flag()` labels severe drop (≤ −50%), below normal (≤ −20%), above normal (≥ +20%).
- **Page** `pages/24_Maritime.py`: Chokepoints (map, table, flags, trend chart by vessel type), Ports (country picker, default
  South Africa), Disruptions (map + table). Every view shows source, data-to date and retrieval time.
- **AI tool** `get_shipping_traffic(location)`: matches a chokepoint or port name; added to the Macro specialist.
- **Live check (data to 29 Nov 2026):** Strait of Hormuz 1.7 ships/day vs 21.2 a year (−92%; tankers −96%), Kerch −94%, Bering −65%,
  Suez +2%, Cape of Good Hope −20%. South Africa: Durban −16%, Richards Bay −12%, Port Elizabeth +9%, Cape Town +6%.
- **Note:** the map outlines load from cdn.plot.ly (blocked in the build sandbox, open in Codespaces), so the map was checked there only as blank;
  table, charts and other tabs verified in the browser with no errors.
- Tests: 200 passing (4 new: 7-day vs year maths, missing days, paging and error handling, SQL quoting).

---

## Phase 7: emerging markets on free data (2 Dec 2026)
- **Coverage check first:** 18 tickers tested. Yahoo gives 4 years of statements (85–90% filled) plus multiples for JSE, Brazil,
  India, China, Taiwan, Korea, Mexico, Turkey and Egypt; nothing for Nigeria (DANGCEM.LG) or Kenya (KCB.NR). So EODHD stays optional.
- **Bug 1, mixed currencies in EV multiples:** for JSE stocks reporting in USD/GBP, Yahoo's EV/EBITDA = rand EV ÷ dollar EBITDA
  (Naspers 996×, Anglo 126×, BAT 206×). `yfinance_source._ev_multiples_fx` recomputes at the latest FX rate (57×, 7.3×, 9.1×).
  If FX fails it returns no multiple rather than a wrong one. Cache key bumped so old values aren't reused.
- **Bug 2, mislabelled statement currency:** Petrobras' DCF came out at −93%. Its statements were in dollars (OCF $34bn) but labelled
  reais. Detection: if Yahoo's trailing revenue ÷ latest annual revenue is within 35% of the USD rate and far from 1, the statements
  are USD (Petrobras ratio 6.6 vs USD/BRL 5.3; Vale 5.6). Turkey's 1.5 (inflation) is correctly left alone. Note added to the page.
- **Country risk overlay** (`analysis/country.py`): 33 EM/frontier countries; `risk_free(ccy)` = live 10y yield − default spread
  (CRP ÷ 1.5, Damodaran's method). Live yields: ^TNX, ECB AAA 10y, SARB R209, FRED OECD monthly for 16 currencies (FRED has no
  India/Brazil/China series; requests for them hang ~60 s, so they're never asked for). `terminal_growth_cap(ccy)` = 0.5% +
  long-run inflation. The Equity Research page and the AI's `run_dcf` both use these. Effect: rand rf 6.12% (8.71% − 2.60%).
  European DCFs now use the live ECB AAA 10y (3.31%) instead of a 2.7% placeholder.
- **Peers** (`analysis/multiples.py`): regions US / Europe / South Africa / Emerging. 120+ candidate tickers checked against Yahoo;
  4 delisted ones dropped (MultiChoice, Barloworld, Embraer, Eletrobras) and sectors follow Yahoo's labels (e.g. Shoprite is
  "Consumer Cyclical", Clicks "Healthcare"). JSE sectors with fewer than 4 peers are topped up from EM.
- **Emerging Markets page** (`pages/25_Emerging_Markets.py`, `analysis/emerging.py`): countries, screener, currencies, country risk.
  Yahoo returns only today's value for CSI 300, Tadawul and WIG20, so the page uses SSE Composite and the iShares Saudi and Poland
  ETFs (converted to local currency for the local return).
- **AI:** `get_country_snapshot`, `screen_stocks`; system prompt asks for local-vs-USD returns on country questions.
- **Live readings (2 Dec 2026):** JSE All Share −1.3% (rand) / −3.1% (USD) over a year; rand −1.9% vs USD; R209 8.71%. Turkey: BIST flat
  in lira but −16.7% in dollars. Shoprite DCF 169 R/share vs price 347 (cost of equity 14.5%, terminal growth 4%).
- Tests: 208 passing (8 new). Browser: all four tabs and Equity Research (SHP.JO) load with no errors.

---

## Phase 8: SEC EDGAR as the main US source + US screener (2 Dec 2026)
- You chose free sources over EODHD; EDGAR first because it's official, has ~15 years and covers every US small cap.
- **Network:** the build sandbox blocked sec.gov, so www.sec.gov and data.sec.gov were added to the Claude environment's allowed hosts
  (your codespace needs nothing). Test requests used a generic contact, not your details.
- **Full statements** (`edgar_source.full_statements`): 23 lines from ~60 us-gaap tags, chosen per year in priority order (tags change
  over time), 12-month periods only, latest filing wins for restated years, year-ends matched within 7 days (52/53-week years).
  Output uses Yahoo's labels so the same normaliser and adjustments apply. Apple: 2012–2026 in 0.4 s from one 3.9 MB request.
- **Cross-check vs Yahoo** (30 companies, 116 overlapping years): net income and OCF 100% within 3%; revenue 94%; equity 91%.
  Debt was 23% at first. Investigation: the difference is operating leases (and Microsoft's finance leases). Decision: borrowings +
  finance leases (operating-lease cost is already in OCF under US GAAP). Super Micro's convertible notes were missed; component tags
  (convertibles, senior notes, credit lines) are now used where no aggregate debt tag exists. Unknown debt stays blank (not 0) so Yahoo can fill it.
- **Edge cases:** Exxon re-registered under a new SEC number in 2026 (only 10-Qs so far) → falls back to Yahoo with a warning;
  IFRS-only filers → Yahoo; small caps Yahoo has no statements for → EDGAR statements with a Yahoo profile.
- **Setting** `us_statements`: auto / EDGAR first / Yahoo + older EDGAR years / Yahoo only. The old "Extend history" toggle is gone.
- **Screener** (`edgar_frames.py`, page 26): ~18 frame requests → 5,328 listed companies in 9 s; prices batched from Yahoo
  (100 per request, cached 1 h). First run showed growth of +23,000% from near-zero revenue → growth needs a $5m base; chart capped.
- **AI:** `get_fundamentals` now returns up to 10 years of SEC data for US names; new `screen_us_stocks` (Valuation agent).
- Tests: 214 passing (6 new, incl. a tag-switch fixture). Browser: screener with prices and Equity Research for Celsius (2015–2025).

---

## Phase 9: European filings, Brazil statements, BIS rates (2 Dec 2026)
- **Network:** filings.xbrl.org, stats.bis.org, api.bcb.gov.br, dados.cvm.gov.br added to the Claude environment (codespace: nothing needed).
- **ESEF** (`data/esef_source.py`): API exploration showed Germany has 0 filings (Bundesanzeiger isn't collected); FR/NL/IT/ES/GB/
  Nordics/BE are well covered. Reports are xBRL-JSON (up to ~20 MB, mostly text); only undimensioned `ifrs-full` facts are read,
  12-month periods only, instants shifted to the year-end date. Alternate-year reports (each has the prior year) halve downloads.
  - Live test of 10 large caps found and fixed: wrong match "Volvo Car AB" for AB Volvo (threshold raised, "Aktiebolaget" ignored);
    LVMH missed because of the accent in Moët (accents stripped); Novo Nordisk's quarterly reports picked instead of annual (fiscal
    year-end now inferred); a connection reset (3 retries).
  - Safeguards after finding ASML (US GAAP vs IFRS) and Adyen (revenue basis change): 10% agreement test on Yahoo's ORIGINAL values
    (a first version compared after filling blanks, which let Adyen through) and a 2.5x continuity test at the join. Adyen's jump
    turned out to be in Yahoo too: it's how Adyen reports.
- **CVM** (`data/cvm_source.py`): yearly DFP zips (~12 MB) parsed to the kept accounts for all companies, cached per year; FCA
  register maps tickers to company IDs. Banks use different codes (Itaú equity showed R$2.3trn) → equity and net income found by
  name, per year (Banco do Brasil changed codes mid-series). Petrobras 2022 profit R$188bn matches its report.
  - **Share-count bug found via Petrobras' DCF (+222%):** Yahoo counts one class only; CVM all-class count fixed it (DCF ≈ price).
    Itaú and Vale report share counts in thousands → detected (all classes can't be < 1/100 of one class).
- **BIS** (`macro.bis`): policy rates + CPI in one request each for all countries; real policy rate on the EM dashboard; 18 BIS
  policy rates added to the Macro page list; India 10y live (FRED INDIRLTLT01STM).
- Tests: 222 passing (8 new). Browser: EM dashboard, Petrobras (CVM 2016–2025), LVMH (ESEF) load with no errors.

---

## Live Brazil and Turkey 10-year yields (2 Dec 2026)
- You asked whether placeholders could update daily from news. Answer: possible but unreliable (old, wrong maturity, misread), so
  official daily sources first, with your manual override and a last-good fallback.
- **Brazil** (`macro.tesouro_10y`): Tesouro Direto's ~15 MB daily CSV (cached 20 h). NTN-F closest to 10 years: Jan 2037, 14.23%.
- **Turkey** (`macro.turkey_10y`): EVDS moved from evds2 to evds3 in 2025 (new path `igmevdsms-dis`). Searched the catalogue: no
  published yield, only daily indicative prices of bonds and their strips (ISIN suffix K = coupon strip, A = principal strip;
  group codes with "DA" are inflation-linked). The principal strip of the 10-year nominal bond is a zero-coupon bond, so its yield
  needs no conventions: 33.71% (whole bond ~35% depending on clean/dirty price). Key stored as a network secret here; in your
  codespace it goes in Settings → API keys (`EVDS_API_KEY`, `.env`, never committed).
- **Overrides** (Settings) and **last good value** (cache, 30 days) for every currency.
- **Bug found while adding the override:** `config.save_settings` replaced the whole settings file, so pressing "Save preferences"
  reset dashboard widgets and the AI model choice. It now merges. Regression test added.
- Tests: 227 passing.

### China 10-year yield (2 Dec 2026)
- ChinaBond's detailed curve endpoint refused direct requests (405), but its Ministry of Finance curve page and CFETS's ChinaMoney
  JSON both load. `macro.china_10y` reads ChinaMoney first (clean JSON, curve CYCC000), falls back to parsing the MoF page.
  Cross-check: both 1.55% on 2026-12-02. Hosts added to the Claude environment: yield.chinabond.com.cn, www.chinabond.com.cn,
  www.chinamoney.com.cn. Tests: 228 passing.

---

## Pull request #1 merged; annual-report PDF extraction (4 Dec 2026)
- **PR #1** (https://github.com/graemeloyalty-max/Word2MD/pull/1) merged everything into `main` at your request: it only added
  `terminal/` and `.devcontainer/`; mergeable and clean; no CI checks on the repo. The working branch was fast-forwarded to `main`.
- **PDF extraction** (`gterm/pdf_statements.py`, `pages/27_Annual_Report_PDF.py`): page finder → AI JSON → checks → your approval →
  saved in data/pdf_statements/ → merged in `registry.fundamentals` (on top of Yahoo/SEC/ESEF/CVM, or alone if none).
- Built and tested on a generated 11-page report with decoy pages and company-only columns. Findings from the live Gemini runs:
  - first run: 47/48 found; the miss was a "–" (zero) → zeros count as found on the line's page;
  - total debt was skipped because the AI was told not to add numbers → it now gives borrowings, and the terminal adds leases;
  - the checker accepted "600 120" inside "4 600 120" (space thousands separator) → whole-number matching; that then rejected
    side-by-side columns ("351 900 290 100") → a match touching digits counts only next to the AI's other-year value;
    then company-only columns after the group pair caused false flags → the confirmed pair ignores what follows.
  - final live run: 50 of 50 found, balance sheet balanced both years.
- Tests: 236 passing (9 new, incl. a generated PDF and the registry path for a ticker with no other statements).

---

## Chromebook desktop app (4 Dec 2026)
- Option chosen: launcher + app window (a native bundle of Streamlit is fragile/large; in-browser Python can't run the data
  libraries). ChromeOS's own Chrome can't be opened in app-window mode from Linux, so the launcher uses Linux Chromium
  (`chromium --app=…`, own window and shelf icon) and falls back to a Chrome tab without it.
- `install.sh`: checks Python ≥3.11, installs python3-venv/git/curl/chromium if missing, private venv in
  ~/.local/share/global-equity-terminal, desktop entry + icon (appears under Linux apps), records a requirements hash.
- `start-terminal.sh`: health-checks `/_stcore/health`; starts Streamlit bound to 127.0.0.1 only if not running; reinstalls
  packages when requirements.txt changed (after `git pull`); waits up to 90 s; opens the app window.
- Tested in the build sandbox with a throwaway home folder: install (full package set), start (ready in 2 s, page 200),
  second start (instant, no duplicate), stop. Not tested on a real Chromebook: please report anything odd.

---

## European Yahoo coverage check: results (4 Dec 2026)
- Universe: 982 current members of 22 European indices (Wikipedia member tables; TecDAX, SBF 120 and WIG20 pages had no usable
  table, so Poland and France beyond the CAC 40 aren't included). Rule you chose: statements only (≥3 years, ≥75% of lines).
- **945 covered, 9 not reliably covered, 28 not currently traded** (delisted/taken private but still on stale Wikipedia lists).
- The 9: Cancom, ProSiebenSat.1, Wüstenrot & Württembergische (DE); REVO Insurance, Unipol (IT); Gjensidige (NO); CaixaBank (ES);
  Associated British Foods, Rosebank Industries (UK). Insurers and banks dominate the "under 75% filled" group (their statements
  don't have revenue/EBIT-style lines); Cancom, ProSiebenSat.1, CaixaBank and Rosebank have only 1-2 years on Yahoo.
- Lessons from the run: Wikipedia rate-limits anonymous readers (pages now cached 7 days, ~6 min back-off per refusal);
  the first version took ~17 s/company (full profile + price) → statements-only check ~1.2 s; Yahoo's search fails on umlauts and
  legal suffixes ("Dürr AG") → simpler name spellings; stale tables (BEL 20 historical members, old AMX/AScX lists) → a
  "not currently traded" group instead of false gaps; 5 Austrian/German names were search failures, confirmed covered by hand.

---

## Claude research via Claude Code (4 Dec 2026)
- You wanted Claude inside the app without an API key. The app's AI providers need an API, but Claude Code (Pro login) can be
  run headless (`claude -p … --output-format json`). `gterm/ai/claude_code.py` runs it with the terminal's MCP server
  (`--mcp-config` + `--strict-mcp-config`), no built-in tools (`--tools ""`), only `mcp__equity-terminal` allowed, `dontAsk`
  mode, a research system prompt, and ANTHROPIC_API_KEY removed so the subscription is used.
- Exposed twice: AI Research → Claude tab, and `gterm/claude_mcp_server.py` (`ask_claude`) with a one-click add on MCP
  Connections. MCP servers now have a per-server timeout (default 60 s; claude-research 600 s).
- Tests: 244 passing (command lock-down, key removal, success / not-signed-in / empty-output paths, MCP tool).
- Live checks: both MCP servers start and list their tools (16 research tools; ask_claude). A check of the real CLI with this
  sandbox's own Claude access (not yours) confirmed every option is accepted and the JSON result parses; no further Claude calls
  were made from the sandbox. Your first real use (in the codespace, signed in) is the end-to-end test.

---

## Fix: Claude's research report couldn't load official macro data (4 Dec 2026)
- Symptom (your Claude report): country comparisons, IMF data and ECB/Bank of England rates all failed; the snapshot only
  covered emerging markets, so Claude fell back to news headlines.
- Cause: over MCP, tool parameters reach Claude as plain text without the list of valid values (the Gemini/Groq chat gets the
  list). Claude asked for "GDP growth", "ECB", "Bank of England"; the terminal only accepted exact labels -> KeyError.
- Fix: (1) a forgiving name resolver (exact, synonyms such as UK/Fed/BoE/inflation, unique partial match), and otherwise an
  error listing the valid values so the AI corrects itself; euro members map to the ECB rate. (2) The MCP server now writes each
  parameter's valid values into the tool description. (3) Country snapshot extended to 10 developed markets (US, DE, FR, UK,
  JP, IT, ES, NL, CH, SE), with BIS inflation per country and the ECB rate for euro members.
- Verified with the exact failing requests from the report; tests: 246 passing.

### Claude answers saved to Reports (4 Dec 2026)
- The bridge now reads Claude Code's step-by-step output (`--output-format stream-json --verbose`) to record every tool call
  and its result, so a saved Claude report has the same Sources table as a research-team report. Plain JSON output still works.
- Saved automatically from the Claude tab and from `ask_claude` (MCP); listed in Reports with a 🟠 Claude marker; Word/PDF/Markdown
  export unchanged. Tests: 247 passing (stream parsing, tool steps, report save + Word/PDF export).

---

## Investor Lens: Lynch & Buffett (4 Dec 2026)
- `gterm/analysis/lenses.py`, page 30, AI tool `investor_lens`. Live checks: Coca-Cola stalwart (Lynch 1/6: P/E 31, PEG 2.7;
  Buffett 7/10: ROE 41%, stable 29% margins; fails debt and cash conversion), Petrobras turnaround (P/E 4.9; owner-earnings yield
  beats the Brazilian 10-year yield), Apple stalwart.
- Bug caught in the first run: the $1 test counted buybacks as payouts and mixed a 5-year price window with 4 years of earnings
  (Apple showed $109.80 per $1). Now per share, retained = net income − dividends, same window for price and earnings ($7.71).
- Tests: 255 passing (categories, PEG and Buffett numbers, owner-earnings value, $1 test, end-to-end).

---

## Data checks: share classes, group accounts, outliers, finance-arm debt (4 Dec 2026)
- Trigger: VW looked absurdly cheap (P/E 2.0x, yield 34%, P/B 0.07) because Yahoo's share count for VOW3 is the 206m preference
  shares only. Fixed centrally in the Yahoo adapter (`share_classes.total_shares`), so every page and AI tool gets it:
  VW 502m shares, €32.1bn, P/E 4.8x, yield 8.0%, P/B 0.17. Roche (RO + ROP) €327bn; Porsche AG 911m shares; Alphabet 12.3bn.
- Group vs parent-only: verified Yahoo/SEC/CVM are consolidated; ESEF parser now prefers facts tagged consolidated and skips facts
  tagged as separate (parent) accounts.
- Outlier flags (P/E < 3, yield > 15%, P/B < 0.1): Investor Lens, Equity Research summary, EU screener (18 of 927 flagged: mostly
  investment trusts whose "profit" is revaluation gains, Vistry P/B 0.07, Stellantis/Banca Ifis yields).
- Finance arms: debt tests, quality leverage, DCF debt bridge and EV multiples excluded for car/machinery makers unless the
  industrial net cash is entered; banks/insurers have no debt ratios. Car makers now get car-maker peers (VW's peer value had been
  +796% against LVMH/Hermès/Adidas; now +8% against BMW, Mercedes, Porsche, Stellantis, Renault, Volvo Cars).
- Lynch: industry-based cyclicals; earnings/margin direction; "low P/E on falling earnings" warning; trailing-12-month P/E shown.
  VW: Cyclical, earnings −38% and margin 3.4% vs 7.1%, P/E 4.8x (2025) vs 29.9x (last 12 months).
- Caches bumped (fund3 / fund_edgar2). Tests: 272 passing (new tests/test_sanity.py).

---

## Claude answers: number check, data-only switch, labelling (5 Dec 2026)
- `gterm/ai/fact_check.py`: every figure in the answer is matched against the numbers in the tool results (rounding, bn/m/k,
  %, x). Statuses: found (with tool), news-only, calculated, background, missing; ⚠/📰 inline; "Number check" section in reports.
- Bugs caught while testing: the "12" in a tool's date (2026-12-04) matched "12%" → dates/times stripped from tool text; a trial
  answer scored 16/16 though two figures were invented ("15%" matched the "≥ 15%" threshold text; "9.0 million" matched an
  EV/EBITDA of 8.995) → rule/explanation fields ignored, scaled figures only match scaled values; Claude's "background" label
  now applies to its sentence, not the whole line. Re-run: 14 found, 1 background, 2 invented figures flagged ⚠.
- "Data tools only": `--disallowedTools mcp__equity-terminal__search_news` plus a prompt note; any news result is discarded.
- System prompt: "(calculated: …)" and "(background, not from your data)" labels; headlines never a source of figures.
- `ask_claude` (MCP) gains `data_only` and returns the annotated answer, the number-check summary and unverified figures.
- Tests: 279 passing (new tests/test_fact_check.py). A live Claude run wasn't made from the sandbox (it would use sandbox
  credentials); your first question in the app is the end-to-end test.

---

## European filings: SEC 20-F (IFRS), ESEF report upload, filings page (5 Dec 2026)
- `gterm/data/sec_foreign.py`: non-US companies' 20-F IFRS facts from SEC companyfacts (annual forms only, latest filing wins,
  fiscal year-ends only), matched to the Yahoo company by name, mapped with the ESEF concept table (now shared via
  `esef_source.facts_to_statements`). Live: SAP, Shell, Unilever, Philips, GSK, Deutsche Bank, TotalEnergies, HSBC, AstraZeneca,
  BP 2015–2025 (11 years); Novartis 2016–2025; Novo Nordisk 2019–2025. Siemens, Nestlé (not SEC filers) and ASML (US GAAP) unchanged.
- `gterm/data/ixbrl_report.py` + page 31: upload an ESEF .zip/.xhtml; inline-XBRL parsed with lxml (contexts, units, scale,
  sign, num-dot/comma-decimal, fixed-zero), group annual facts only; saved per ticker and merged in `registry.fundamentals`.
- Fixes found in the live check: Novartis revenue tag (RevenueFromSaleOfGoods), Deutsche Bank profit tag, the combined
  PP&E/intangibles capex tag (SAP, BP); a year with no capex reported is now blank instead of 0 (Shell's SEC data had made free
  cash flow equal operating cash flow; the 10% safeguard had kept it out, but an SEC-only company would have shown it).
- Safeguard at work: lines whose definitions differ (cash vs cash + short-term investments, SAP's narrower capex tag) are not
  spliced onto older years. Caches bumped (fund5, esef stmts4, secf stmts2). Tests: 284 passing (tests/test_foreign_filings.py).
