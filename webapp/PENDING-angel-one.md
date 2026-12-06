# Pending: connect Angel One (do this on your personal PC)

Decision made: use **Angel One SmartAPI** (free for clients) for market data and option data. You keep trading on Zerodha by hand. This app never places orders.

Why it is pending: the office network has a Fortinet firewall that re-signs HTTPS, so Python, curl and the doc fetcher all fail certificate checks for `apiconnect.angelone.in`, `margincalculator.angelbroking.com` and `smartapi.angelone.in`. USB tethering is blocked too. A personal PC on a clean network does not have this problem.

## Steps on your personal PC

1. Get the project there (copy the folder or pull the repo). Needs Python 3.10+, Node 18+.
2. Check the network is clean (prints an HTTP status line):
   `curl -sI https://apiconnect.angelone.in | head -1`
3. Download the scrip master (the file lists option contracts, lots, strikes):
   `python3 trader-budget/size.py --refresh`
   Check it: `python3 -c "import json;d=json.load(open('trader/scripmaster.json'));print(len(d))"` (expect over 100,000)
4. In the SmartAPI dashboard (https://smartapi.angelone.in) create an app for your REAL account and register your static IP. Prefer a market-data-only key type if one is offered.
5. Put these four in `webapp/.env` (values ONLY there, never in chat): `ANGEL_API_KEY`, `ANGEL_CLIENT_CODE`, `ANGEL_PIN`, `ANGEL_TOTP_SECRET`. The TOTP secret is the text value shown next to the QR code when you enable TOTP for the API, not the 6-digit code.
6. From `webapp/backend`:
   ```
   set -a; . ../.env; set +a
   ../.venv/bin/python -m dtapp.options check        # should print: login OK
   ../.venv/bin/python -m dtapp.options probe SBIN   # prints reply field NAMES only
   ```
7. Open these four pages in a browser, copy their text, and paste them to Claude together with the `probe` output (no keys in it):
   - https://smartapi.angelone.in/docs/MarketData
   - https://smartapi.angelone.in/docs/OptionGreeks
   - https://smartapi.angelone.in/docs/Historical
   - https://smartapi.angelone.in/docs/RateLimit

## Progress (5 Dec 2026, Saturday)

- Done: network check, scrip master (`trader/scripmaster.json`, 166,246 rows, downloaded with curl because Python's own download failed TLS), login OK with all four names, `probe SBIN`.
- Probe results: the quote reply has `symbolToken`, `ltp`, `opnInterest`, `tradeVolume`, `exchFeedTime`, `depth.buy/sell[price, quantity, orders]`, which match the parser. `optionGreek` answered `AB9019 No Data Available` (market closed; recheck on a trading day).
- Built: `dtapp/angel_market.py`, a read-only 5-minute and daily candle provider from the Historical API page, selected with `MARKET_PROVIDER=angel`. 16 tests pass. NOT yet run against the real API.
- Verified 6 Dec 2026 (weekend, last-5-weeks SBIN test): 5-minute candles are stamped with the bar START (first 09:15, last 15:25) and cover every trading day to 4 Dec 15:25. About 2 to 3% of bars are missing (about 2 a day for SBIN); where they fall is still to be checked, because the scanner skips a symbol with a bar missing before the cutoff. A Sunday 8 Nov 14:20 session appeared (probably Diwali Muhurat, not modelled by the repo).
- Built 6 Dec 2026: batch quotes (`AngelMarket.quotes`, FULL mode, 50 symbols per request, 1 request a second, per the Market Data page) and the feed-health check (`check_health`, run by the 5-minute monitor job, shown as the "feed" card on System). LIVE now needs BOTH `DT_ANGEL_REALTIME=1` and a passing check (at least 80% of 10 liquid stocks with an exchange time under 2 minutes old, trusted for 10 minutes). Exchange time ahead of the PC clock shows UNVERIFIED. Three failed checks in a row force a fresh login. 30 adapter tests pass. Also fixed: Angel's failed replies carry status as the TEXT "false"; the options pace was 0.6 s and is now 1.1 s.
- Monday check: the "feed" card on the System tab should show LIVE or DELAYED (not UNVERIFIED) while the market is open. UNVERIFIED would mean exchFeedTime is not IST.
- Built 6 Dec 2026: `charges_check.py SBIN --price 800 --qty 25` in webapp/research asks Angel's Brokerage Calculator for the real charges of a buy plus a sell and compares the statutory lines (exchange fee, stamp duty, SEBI fee, STT, GST) with `webapp/research/india_costs.json`. Brokerage and the demat fee are NOT compared: you trade on Zerodha, so Angel's are not yours. 11 tests pass. RUN 6 Dec 2026 (25 x SBIN at Rs 800, delivery): every statutory line matches Angel to the paisa (exchange fee, stamp duty, SEBI fee, STT, GST), so `india_costs.json` is confirmed and the research verdicts stand. Angel also lists an IPFT line (Rs 0); the model has no such line.
- RESULT 6 Dec 2026: 5-minute history goes back AT LEAST 5 years (about 4,700 to 4,900 candles in each 100-day window tested at 6 months, 1, 2, 3 and 5 years ago, SBIN).
- Built 6 Dec 2026: the ORB backtest. `webapp/research/orb_data.py` downloads 5-minute bars for the F&O stocks into `webapp/data/orb5m/`; `webapp/research/orb_study.py` applies the app's exact rule (first 5-minute close over the 15-minute range high, stop at the range midpoint, 2R target, flat 15:15) with intraday costs and writes `output/orb_report.md`. It checks itself against trader-entry's own evaluate() and for look-ahead. 23 tests pass. NOT yet run on real data. Intraday statutory cost lines VERIFIED against Angel on 6 Dec 2026 (all five match; Zerodha's brokerage rule is still unverified). Download of 218 F&O stocks started (about 55,250 bars each for 3 years). The check was: `& $py charges_check.py SBIN --price 800 --qty 25 --product INTRADAY` (from webappesearch).
- To run it (PowerShell, after the .env loader and `$py`; from webapp\research): `& $py orb_data.py --list`, then `& $py orb_data.py --years 3 --limit 5`, then `& $py orb_data.py --years 3`, then `& $py orb_study.py`. On random-walk test data costs alone were 0.89 R per trade at a 0.26% stop; real stop distances will decide how much of that applies.
- RESULT 6 Dec 2026, ORB backtest on 135 of 218 F&O stocks (the download stopped at NAVINFLUOR; rerun `orb_data.py --years 3` to resume): NO EDGE. 51,254 trades over 735 days (Dec 2023 to Dec 2026), win 36%, -0.29 R per trade after costs (95% CI -0.32 to -0.26), profit factor 0.58. Before costs +0.008 R, so the rule is about break-even and costs (0.30 R a trade, because the stop averages only 0.89% away) decide it. Negative in both halves and every year; still -0.15 R with zero slippage. Random entries are worse (-0.54 R), so the breakout picks better than chance but not by enough. Look-ahead and trader-entry checks: 0 mismatches.
- RESULT 6 Dec 2026, variants (`webapp/research/orb_variants.py`, rules fixed before the run, later half from 9 Jun 2025 used as holdout): ALL NO EDGE. Net R per trade, full / holdout: V0 app rule -0.29 / -0.32; V1 stop at OR low -0.16 / -0.18; V2 NIFTY uptrend days -0.31 / -0.36; V3 1.5x relative volume -0.17 / -0.20; V4 OR low + NIFTY + volume -0.10 / -0.12 (4,604 trades); V5 course Module 7 VWAP pullback -0.76 / -0.84 (stop only 0.42% away, costs 0.73 R). Before costs every variant is between -0.03 and +0.03 R: the entries carry no measurable edge, the costs decide. Look-ahead 0 mismatches for all six.
- Built 6 Dec 2026: the LIVE DESK (new first tab, dark terminal theme by default). Backend `dtapp/live.py` picks up to 10 stocks (open trades, ideas, ORB hits, discovery picks, watchlist) and streams them over Server-Sent Events at `/api/stream` (every 3 s while open with Angel quotes, 30 s otherwise; one quote batch shared by every tab). `/api/chart/SYM` gives closed 5-minute bars, the opening range, VWAP and your trade levels; the chart uses TradingView lightweight-charts 4.2.3 (Apache 2.0). Each price shows its age; a tick over the range high shows "WAIT", only a closed 5-minute bar shows "CLOSED > OR". 19 tests in `tests/test_live.py`. Checked in demo mode only; Monday: open the Live desk while the market is open and check the ages stay a few seconds and the badge says DELAYED or LIVE.
- Run these on Monday during market hours (about 10:00 IST) and report: `probe SBIN`, the optionGreek reply, and the check that `exchFeedTime` matches the wall clock and that a candle's timestamp is its START (first 5-minute bar is 09:15).

## What Claude does after that

1. Verify the option quote and greeks parsers in `webapp/backend/dtapp/options.py` against the real field names (they are tolerant guesses today, never verified against Angel).
2. Write an Angel market data adapter (5-minute underlying bars via the Historical API) to replace Yahoo's delayed data, behind the existing provider interface.
3. Add a feed health monitor: age of last data, disconnect detection, reconnect, and LIVE only when the exchange timestamp is fresh.
4. Check the option chain question (Angel's sources conflict on whether option history and a full chain are available).
5. Run everything live and report what actually works.

## State of the app right now (verified 27 Nov 2026)

- Works live on delayed Yahoo data: discovery (Nifty gate, sector strength, 8-point score), scans, news, AI analysis through OpenRouter (3 items analysed, no failures).
- Built but never run against Angel: option picker, forward paper test, daily re-login. Tested only against a stand-in client.
- Never viewed the dashboard in a browser. The scheduler process (`python -m dtapp.worker`) has never been run on its own.
- 582 tests pass (`webapp/test.sh`).
- The discovery backtest found no edge (77 trades, -0.28R average against -0.26R for random picks). Treat picks as a reading list.

## Reminders

- Never paste PIN, TOTP secret or API keys in chat. Keep them in `webapp/.env`.
- `webapp/.env` had a duplicate empty `AI_BASE_URL=` line that broke AI once. Keep exactly one.
- Consider `DT_NSE_ANNOUNCEMENTS=0`: the NSE feed keeps timing out and its terms were not checked.
- The earlier PIN and API key shown in chat belonged to a test account, so no rotation is needed for those. Rotate anything real that is ever shown.
- Run the app only on a network you trust: a firewall that re-signs HTTPS can read your broker login.

## Deferred until Angel One is verified live (decided by you on 27 Nov 2026)

Do these only AFTER the steps above work on the personal PC, so field names and live behaviour are real, not guessed.

### Priority 5: options liquidity and advanced options analysis (STOPPED for now by the user on 27 Nov 2026)
- Already built: contract-level spread, open interest, volume and quote freshness are checked separately from the stock turnover proxy (which is labelled a proxy).
- To build: parse gamma, theta, vega and all 5 depth levels (field names unverified); estimated slippage to buy one lot from depth; theta per day as a percent of premium; expiry risk flags; IV percentile from our own daily IV log (needs about 60 days of history, shown as "building history" until then); IV skew from a full chain; earnings flag ("not checked" when no verified calendar, never "safe"); two separate dashboard columns: stock liquidity (proxy) and contract liquidity (live).
- Expect no new edge from this. It avoids bad contracts and hidden costs.

### Priority 6: meta-labeling and strategy selection engine (TRADE / WAIT / REJECT)
**Update 27 Nov 2026: the user asked to check it now, so it was done as research (no Angel needed).** Result: NO EDGE (`webapp/research/output/meta_strategy_report.md`). Five strategies were backtested (the app's score, 20-day breakout, momentum, pullback, oversold bounce); none has a confidence interval above zero after costs; the TRADE / WAIT / REJECT layer did not make money (TRADE -0.08 R) and strategy selection was INCONCLUSIVE. Not tested: ORB (no intraday history), short-side mean reversion (excluded by profile), news effect (no historical news). Nothing was added to the live app. Revisit only with new base strategies or newer data. The notes below are the original conditions.
- Idea: for each initial signal check market regime, past success of that setup, volume confirmation, news effect, reward:risk and agreement between strategies, then decide TRADE, WAIT or REJECT.
- Preconditions found by the research so far (do not skip):
  1. Only ONE strategy exists (20-day breakout score). Momentum, other breakouts and mean reversion are not built or backtested, so there is nothing to select between yet. Build and backtest each one first, with the same costs and chronological out-of-sample method.
  2. ML meta-labeling on the existing signal was already tested: NO EDGE (`webapp/research/output/ml_meta_report.md`). Regimes: no usable edge (`regime_report.md`). A meta layer needs at least one base strategy with a real out-of-sample edge, or it only filters noise.
  3. Mean reversion SELL means short selling, which your profile excludes (long only, no short selling). The bearish route here is buying PE.
  4. Same acceptance rules as before: no look-ahead, no shuffle, day-clustered confidence intervals, at least 20 distinct days, costs and slippage sensitivity, mechanical verdict (EDGE / INCONCLUSIVE / NO EDGE), and a stricter rule that losing money is NO EDGE.
  5. Output only as a display (TRADE / WAIT / REJECT with reasons); no orders, ever.
