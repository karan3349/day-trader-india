# The Day Trader skill

11 Claude skills for day trading the Indian market (NSE): scan Nifty 500 charts, time every entry and exit, size to your budget, and replay every outcome before you risk a rupee.

Free, MIT, no signup. The tools are plain Python that read free public data (Yahoo Finance charts, NSE lists) and, for your own account, Angel One's SmartAPI.

This is an India adaptation of Jake Schincariol's US day-trader-skill (MIT, credit kept). Times are IST, money is in rupees, tickers are NSE (`RELIANCE`, `TCS`, `M&M`).

No trade goes through until you say yes. Nothing here places an order on its own, and the broker tool defaults to a dry run.

## Status, honestly

| skill | state |
| --- | --- |
| scanner, entry, exit, timemachine, budget, risk, alerts, broker, dashboard | converted to NSE and IST, tests pass |
| news | NSE announcements plus Yahoo headlines; NSE sometimes stalls or times out from Python, headlines still run |
| analyst | reads NSE quarterly results (XBRL) and the results calendar; NSE's lists can be stale (TCS, Reliance and HDFC Bank stopped at December 2024 when tested), so a `--csv` fallback exists; older pre-2023 filings are not readable |

Not verified against a live account: the Angel One response field names, whether SmartAPI is free, whether equity bracket (ROBO) orders exist, and the real instrument master (the F&O lot sizes in the tests are synthetic). Orders need a static IP registered with Angel One (a notice says from 1 April 2026; check it on your account).

## Your profile (defaults)

Total capital Rs 50,000 (`max_total_capital_inr`). F&O only on stock derivatives with monthly expiry; index contracts and weekly expiries are blocked. Stock F&O is off until you set `allow_stock_fno`. Long side only, no margin, no short selling.

## Install

Copy the folders into your Claude skills directory:

```bash
cp -r trader-* ~/.claude/skills/
```

The tools need Python 3.8 or newer and nothing to pip install, except the optional Angel One tools: `pip install smartapi-python pyotp logzero websocket-client`.

## The eleven

| command | job |
| --- | --- |
| `/trader-scanner` | Scans Nifty 500 (or F&O stocks) for opening-range breakouts, flags, oversold bounces. |
| `/trader-news` | Headlines and NSE announcements for the stocks you watch. |
| `/trader-entry` | Watches a setup bar by bar and says when to get in (opening range 09:15 to 09:30 IST). |
| `/trader-exit` | Sets your stop and target before you enter (0.05 tick). |
| `/trader-timemachine` | Replays 10,000 simulated sessions plus every past time the setup fired. |
| `/trader-risk` | Checks every trade against your limits, including the Rs 50,000 cap. |
| `/trader-budget` | Sizes shares or F&O lots to your budget and max loss. |
| `/trader-broker` | Angel One ticket and executor, dry run by default, never without your yes. |
| `/trader-alerts` | Price alerts and the NSE clock (holidays for 2026). |
| `/trader-analyst` | Reads NSE quarterly results and tells you when a company reports. |
| `/trader-dashboard` | Local HUD dashboard: every agent, its state, your portfolio, the guarded Approve button. |

## How to use it

Everything lands in a `trader/` folder, and each skill reads what the last one wrote:

```
scanner -> news -> entry -> exit -> timemachine -> budget -> risk -> broker   (one trade)
alerts: stop, target, flat by 15:15                                          (while it is open)
dashboard                                                                     (shows all of it)
```

## The tools

```bash
python3 trader-scanner/scan.py universe                       # Nifty 500 (--source all, --source fno)
python3 trader-scanner/scan.py daily                          # pre-market setups
python3 trader-scanner/scan.py orb --at 09:35                 # opening-range breakouts so far
python3 trader-entry/entry.py check RELIANCE --setup orb
python3 trader-exit/exit.py plan --stop or-mid --target 1R --write
python3 trader-timemachine/timemachine.py run --write
python3 trader-budget/size.py --write                         # -> trader/orders.json
python3 trader-budget/size.py --fno SBIN --kind call          # F&O lots (monthly stock options)
python3 trader-risk/check.py                                  # PASS / BLOCK per order
python3 trader-broker/ticket.py show                          # the tickets, READY or not
python3 trader-alerts/alerts.py clock                         # is NSE open?
python3 trader-dashboard/morning.py                           # the whole morning routine, one summary (waits for 9:35 IST)
python3 trader-dashboard/track_record.py                    # replay every logged plan: win rate, average R (morning.py logs them)
python3 trader-dashboard/dashboard.py --demo                  # http://127.0.0.1:8765
python3 trader-dashboard/angel_portfolio.py                   # read-only portfolio from Angel One
python3 -m unittest discover -s tests -q
```

Angel One keys go in environment variables only (`ANGEL_API_KEY`, `ANGEL_CLIENT_CODE`, `ANGEL_PIN`, `ANGEL_TOTP_SECRET`), never in a chat or a file.

## The web app (decision support, local only)

`webapp/` is a local dashboard on top of the skills above: scheduled NSE scans, news analysis, conditional trade candidates and monitoring of trades you have taken. It reuses the tested scanner, entry, exit, budget and risk code; it adds no new trading rules. **It never places, modifies or cancels a broker order**: no route touches a broker, and it does not load `trader-broker` at all. It is decision-support software, not financial advice.

### Install and run

```bash
webapp/dev.sh demo     # fixtures, no keys, no scheduler:  UI http://127.0.0.1:5173
webapp/dev.sh          # real mode: delayed Yahoo data, scheduler on
webapp/test.sh         # the whole test suite plus the frontend typecheck and build
```

`dev.sh` creates `webapp/.venv` (FastAPI, uvicorn, httpx) and runs `npm install` on first use. It needs Python 3.8+ (3.10+ for FastAPI) and Node 18+. To start the pieces yourself:

```bash
cd webapp/backend && ../.venv/bin/python -m uvicorn dtapp.api:build --factory --host 127.0.0.1 --port 8000   # API
cd webapp/backend && ../.venv/bin/python -m dtapp.worker                                                       # scheduler
cd webapp/frontend && npm run dev                                                                              # UI (proxies /api)
```

For a single served app, run `npm run build` in `webapp/frontend`; the API then serves `dist/` at http://127.0.0.1:8000.

### Demo mode

`DT_DEMO=1` (or `webapp/dev.sh demo`) replays the repo's recorded fixtures for Tuesday 3 November 2026 at a fixed demo clock of 10:30 IST, with its own database (`webapp/data/demo.sqlite`). Every badge says DEMO, a banner says so, and the demo headlines are prefixed "[DEMO]" and are synthetic. The "AI analyses" are hand-written canned text (`webapp/demo/analyses.json`), not a model's output. The scheduler is off in demo; press the Refresh buttons. The demo produces one card in every state: CANDIDATE, CONDITIONAL, INVALIDATED, WATCH and NO TRADE.

### Environment variables

Copy `webapp/.env.example` to `webapp/.env`. Names only; put your own values there, never in chat, never in git.

| name | purpose |
| --- | --- |
| `AI_PROVIDER` | `none` (default), `anthropic` or `openai_compatible` |
| `AI_MODEL`, `AI_API_KEY`, `AI_BASE_URL` | model, key (server side only, never sent to the UI or logged), endpoint for `openai_compatible` |
| `MARKET_PROVIDER` | `yahoo` (default, unofficial and delayed), `angel` (Angel One historical candles, needs the four `ANGEL_*` names and `trader/scripmaster.json`) or `licensed` (needs an adapter you write) |
| `DT_ANGEL_REALTIME` | `1` to label Angel candles LIVE. Leave it off until you have checked on a trading day that the newest candle keeps up with the clock; until then they show DELAYED |
| `LICENSED_FEED_API_KEY` | read by your own licensed-feed adapter |
| `DT_NSE_ANNOUNCEMENTS` | `1` to opt in to NSE corporate announcements (an undocumented endpoint; off by default) |
| `DT_WATCHLIST` | NSE symbols to watch; otherwise `trader/watchlist.json`, then the first 50 of `trader/universe.txt` |
| `DT_OR_MINUTES`, `DT_SCAN_INTERVAL_MIN`, `DT_NEWS_INTERVAL_MIN`, `DT_MONITOR_INTERVAL_MIN` | opening range (15), repeat scan (15), news (10), trade monitor (5) |
| `DT_MAX_DATA_AGE_MIN`, `DT_NEWS_MAX_AGE_HOURS` | data older than this is STALE (25 min); news older than this makes no candidate (24 h) |
| `TRADER_CONFIG` | your budget and risk rules (default `trader/config.json`, else the repo's example Rs 50,000 rules) |
| `DT_HOST`, `DT_PORT`, `DT_ALLOWED_ORIGINS`, `DT_DB`, `DT_DEMO` | network and storage; the host must be localhost |

### Data sources and freshness labels

Every price, scan and headline carries a source, a timestamp and one of these labels:

| label | meaning |
| --- | --- |
| LIVE | from a provider that declares itself real-time (a licensed feed you configure). Nothing in this repo is LIVE by default. |
| DELAYED | fresh enough for the strategy, but from a delayed source. Yahoo Finance is always DELAYED at best; it is never called real-time. |
| STALE | older than `DT_MAX_DATA_AGE_MIN`. Stale data cannot produce a candidate or a breakout. |
| DEMO | recorded or synthetic fixtures. |
| UNAVAILABLE | the provider failed. The UI says "feed unavailable" with the error. A failed request is never shown as "no news" or an empty result. |

Limits you should know: Yahoo's chart and RSS endpoints are unofficial, rate limited (the app caches 60 seconds, spaces calls and backs off once on HTTP 429) and may change or fail without notice. NSE's announcements endpoint is undocumented and often refuses scripts, so it is opt-in. Check each provider's terms before relying on it. No scraping of web pages is done. A licensed real-time feed, and an AI key, are yours to supply.

### How scan timing works

All times are IST. On trading days (weekdays not in the repo's NSE holiday list; a year the list does not cover shows "holiday status unknown" rather than inventing holidays) the scheduler:

- **09:15** starts the workflow: the pre-market daily scan on the latest *completed* daily bars (today's bar is dropped until the close), a news refresh and a trade monitor pass.
- **09:35** (09:15 plus the 15-minute opening range plus a 5-minute grace) is the earliest ORB scan. The scan itself refuses to run until the range's bars have closed, so an ORB result never appears at 09:15. It then repeats every `DT_SCAN_INTERVAL_MIN` minutes until the entry cutoff (`no_entries_after`, 15:00).
- After the cutoff no new CONDITIONAL or CANDIDATE cards appear; monitoring and exit alerts for your trades continue until the close.
- If the app starts late it runs each missed one-shot job once and only the latest slot of a repeating job. A UNIQUE claim per slot in SQLite plus a lease means two workers, a second web process or a restart cannot run the same slot twice. The scheduler is a separate process (`dtapp.worker`), so extra web workers never schedule anything.
- Each run records symbols scanned, succeeded, failed and skipped, the data timestamp, and a PARTIAL warning when anything failed.

### Discovery and option picks

`dtapp.discovery` replaces a hand-made watchlist. At 09:15 IST it scores the Nifty 500 on yesterday's daily bars with your 5-step strategy: a Nifty gate (20/50 EMA and higher highs and lows: bullish gives CE ideas only, bearish PE ideas only, sideways means wait), sector strength against Nifty, and an 8-point stock score (sector 2, trend 2, 20-day breakout 2, volume 1, liquidity 1; 6 to 8 is GO). The GO and WAIT stocks join the news and breakout checks. CLI: `python -m dtapp.discovery fetch | today | backtest` (run from `webapp/backend`).

**The backtest found no edge**: over Feb 2025 to Nov 2026, 77 trades of the underlying with a 1.5 ATR stop, a 2R target and a 10-day limit averaged -0.28R against -0.26R for random liquid stocks. Treat the score as a reading list, not a signal. It also ignores option premium, volatility and spreads, and uses today's Nifty 500 (survivorship bias).

`dtapp.options` adds live option data from Angel One, read only (login, `getMarketData`, `optionGreek`; no order calls, and a test enforces it). At 10:00 IST (after the open's wide spreads) it picks an expiry 20 to 45 days out, the ATM and one in-the-money strike, and passes a contract only if delta is 0.5 to 0.7, the bid-ask spread is 5% or less, open interest and volume clear a floor, one lot fits your limits, and the quote's own exchange timestamp is fresh. Anything unreadable is a stated rejection, never a guess. Earnings and event dates are not checked. Angel's reply field names are unverified, so run `python -m dtapp.options probe SBIN` once.

Options cannot be backtested (Angel does not serve expired option history), so they are judged by a **forward paper test**: each chosen contract is logged at the ask and re-priced at the bid at 15:15 on later days, with results on the dashboard. Fewer than about 30 picks says almost nothing.

### Market regime (display and research only)

`dtapp.regime` describes the Nifty on its daily bars as **separate dimensions**, because a market can be bullish and volatile at once: trend (STRONG_BULL, BULL, SIDEWAYS, BEAR, STRONG_BEAR), volatility (HIGH, NORMAL, LOW, ranked against the trailing 250 bars), structure (TREND, TRANSITION, RANGE by the 20-day efficiency ratio), breakout (close beyond the prior 20-day high or low) and a reversal watch (EMA20 crossed EMA50 in the last 10 bars). Event-driven regimes are **not assessed**: no verified event calendar exists here. The thresholds are fixed in the module's header and were not tuned; BULL and BEAR have no minimum EMA spread, so a flat noisy market can still flip between them. Every dashboard reading shows its reasons with the actual numbers and the date of the last bar used. **It feeds no signal, stop, entry, size, risk check or order.**

`webapp/research/regime_study.py` tests the signals by regime (same data, costs and rules as the ML experiment), with a chronological train/test split, day-clustered confidence intervals, a look-ahead check, and a mechanical verdict. Result on this data: **no regime is a usable edge**. Strong bull days were break-even (+0.00 R, 35 days), strong bear days lost the most (-0.45 R), and the one test result that looked good (low volatility, +0.17 R) came from only 4 distinct days, so it is marked inconclusive. Report: `webapp/research/output/regime_report.md`. ML meta-labeling result: `webapp/research/output/ml_meta_report.md` (NO EDGE).

### Backtesting and validation (research only)

`webapp/research/validation_study.py` tests the strategies on **10 years** of Yahoo daily bars for the Nifty 500 (`long_data.py` downloads them to its own folder, never touching the live cache), with an **Indian equity-delivery cost model** (`india_costs.json`: STT, stamp duty, exchange and SEBI charges, GST, DP charge, plus a slippage assumption; rates come from search results quoting Zerodha's page and an NSE circular, dated, with conflicting older figures noted; check your contract note). It compares against Nifty buy and hold, equal-weight buy and hold (survivor-biased) and random liquid entries with the same exits, checks year-by-year stability and an unseen-data holdout (before 2024-11-27), simulates a Rs 50,000 portfolio (1.5% risk, max 2 open) and runs a 5,000-sequence Monte Carlo. Result: **no strategy has a robust edge after costs** (RULE_SCORE -0.05 R, breakout -0.10 R, momentum -0.01 R, oversold bounce -0.04 R per trade; pullback has too few signals). Even random liquid entries with the same exits average -0.09 R, so the exit rules plus costs are themselves a drag. Report: `webapp/research/output/validation_report.md`. Run: `cd webapp/research && python long_data.py && python validation_study.py`.

### The dashboard

Seven tabs (Overview, Ideas, Discovery, Scans, News, My trades, System). Overview answers "what is going on today?" in one sentence. The first time you open it a guided tour walks through every section with **Skip tour / Back / Next** (English or Gujarati; the `?` button reopens it). Each section has a plain subtitle and a "What is this section?" help. Dark and light themes, phone layout, keyboard and screen-reader friendly. Deep links: `#/news?news=ID`, `#/overview?tour=off` (no tour), `?lang=gu`, `?theme=light`. It is display only: no signal, rule or order changed.

### Claude session mode (analysis by Claude in VS Code, no AI API)

Set `AI_PROVIDER=claude_session` and leave `AI_BASE_URL` **empty** in `webapp/.env`. News is stored as "waiting"; Claude, in your VS Code session, reads the waiting items (`python3 webapp/tools/claude_analyst.py pending`), writes an analysis for each and submits it (`submit`). The app checks it with the same strict schema as any API (no prices, stops or probabilities, only the source URLs the app supplied, the stored publish time, the market reaction added by the backend) and labels it "Claude (VS Code session)". Nothing is sent to any AI service. If `AI_BASE_URL` is set, this mode refuses to switch on. Routine: say "jago" before 09:15 for a catch-up, then Claude checks every 5 minutes until 15:30 (see `webapp/CLAUDE-SESSION.md`). It only works while your VS Code session and PC are on, and each wake-up uses your Claude usage. The analysis is an interpretation, can be wrong, and is not advice.

### News to candidate

For each new item the app stores the headline, source, link, publish and fetch times and the symbols it confidently maps to; merges repeats by normalised headline while keeping every source link; ranks official disclosures first; and sends only the headline, a short excerpt and the source list to your AI provider. Article text is treated as untrusted data (fenced in the prompt, stripped of markup, links limited to http and https). The AI must return JSON that is validated before it is saved: unknown fields (probabilities, prices, stops, sizes) are rejected and every citation must be a URL the app supplied. If AI is off or fails, the item shows "AI analysis unavailable". Whether the market has reacted is computed from timestamped bars, not by the AI.

A card can only reach CANDIDATE when recent news reads positive, data is DELAYED, LIVE or DEMO (not STALE or UNAVAILABLE), the opening-range breakout has triggered and still holds, and `trader-exit`, `trader-budget` and `trader-risk` produce a plan, a size and a PASS. The AI never supplies entry, stop, target or quantity. States: WATCH, CONDITIONAL, CANDIDATE, NO TRADE, INVALIDATED.

### Security and risk

- Binds to 127.0.0.1 and refuses other hosts unless `DT_ALLOW_REMOTE=1`; there is no login, so never expose it publicly without your own authentication and hardening.
- CORS allows only the listed origins. State-changing routes (record a trade, refresh) need a per-process CSRF token, an allowed Origin and a JSON content type.
- Secrets come from environment variables only and are never returned or logged. Untrusted news is escaped on render; the UI uses no raw-HTML injection.
- Active trades are typed in by you. A price crossing your stop or target raises an alert, never an inferred fill.
- Not financial advice. Signals fail and stops can slip. Distributing this publicly, or giving personalised buy or sell recommendations to others, may need review under Indian securities regulation (for example SEBI's investment adviser and research analyst rules); get legal advice first.

## Fine print

**Not financial advice.** This is software that reads public data and does arithmetic. Most people who day trade lose money. You can lose money.

**No trade goes through until you say yes.** Only `/trader-broker` can lead to an order, only after `/trader-risk` passes that exact order and you type yes for it. Set your brokerage tool to "Needs approval".

**A stop is a plan, not a guarantee.** Across a gap a stop can fill far past its price. On Angel One a bracket is an entry plus separate stop and target orders that do not cancel each other.

**The data is free and unofficial.** Yahoo's chart endpoint can lag or change. NSE 5-minute bars often have no price for the 15:20 and 15:25 bars, so the Time Machine fills small gaps flat.

**Not modelled:** Diwali Muhurat sessions, 2027 holidays, SIPs and mutual funds (not in the trading API; export a statement and use `--import-sip`).

**Taxes and charges.** Brokerage, STT and other charges are not in the sizing. Nothing here is tax advice.

MIT. Original by [Jake Schincariol](https://opusjake.ai); India adaptation by the repo owner.
