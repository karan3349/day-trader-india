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
