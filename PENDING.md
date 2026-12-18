# Pending work (read this first on a new PC)

Last updated: 27 Nov 2026. Repo: day-trader-india. This file is self-contained, so a fresh Claude session can continue from it without any earlier chat or memory.

## Project in one paragraph

Local NSE day-trading decision-support web app, built on top of the older US "Trader" skills in this repo. Backend: `webapp/backend/dtapp` (FastAPI, SQLite). Frontend: `webapp/frontend` (React, TypeScript, Vite) with a first-open tour. It never places, modifies or cancels orders. Trading is done by hand on Zerodha. Capital Rs 50k, monthly stock F&O only, Angel One SmartAPI used only for read-only market data. Secrets live only in `webapp/.env` (never in chat, never in git).

## Set up on the new PC

1. Needs Python 3.10+ and Node 18+.
2. `cd webapp && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
3. `cp .env.example .env` and fill values yourself (see `.env.example`). Keep exactly ONE `AI_BASE_URL=` line.
4. Frontend: `cd webapp/frontend && npm install && npm run build`
5. Run: `webapp/dev.sh`. Tests: `webapp/test.sh` (669 tests passed on 27 Nov 2026).
6. Open http://127.0.0.1:8000 (the tour opens on first visit, the `?` button reopens it).

## Pending items

### 1. Connect Angel One (main item, needs a clean network)
Why it waited: the office network has a Fortinet firewall that re-signs HTTPS, so Angel hosts fail certificate checks. Do this on a PC with a clean network.

Steps for the user (details in `webapp/PENDING-angel-one.md`):
1. `curl -sI https://apiconnect.angelone.in | head -1` should print an HTTP status.
2. `python3 trader-budget/size.py --refresh` downloads the scrip master (expect over 100,000 rows in `trader/scripmaster.json`).
3. Create a SmartAPI app at https://smartapi.angelone.in, register the static IP.
4. Put `ANGEL_API_KEY`, `ANGEL_CLIENT_CODE`, `ANGEL_PIN`, `ANGEL_TOTP_SECRET` in `webapp/.env` only.
5. From `webapp/backend`: `set -a; . ../.env; set +a`, then `../.venv/bin/python -m dtapp.options check` (expect "login OK") and `... probe SBIN` (prints field names only).
6. Paste to Claude the text of these pages plus the probe output (no keys): smartapi.angelone.in/docs/MarketData, /OptionGreeks, /Historical, /RateLimit.

Then Claude does: verify option quote and greeks parsers in `webapp/backend/dtapp/options.py` (field names are unverified guesses), build the Angel 5-minute data adapter behind the existing provider interface (replaces delayed Yahoo), add a feed health monitor (LIVE only when exchange timestamp is fresh), check the option chain question, run it live and report what works.

Until then the dashboard shows "Option picks: not looked up yet".

### 2. Priority 5: options liquidity and greeks (STOPPED by the user, only after item 1 and only if they ask again)
Gamma, theta, vega, 5-level depth, slippage estimate for one lot, theta per day as percent of premium, expiry risk flags, IV percentile from our own daily IV log (about 60 days of history needed), IV skew, earnings flag ("not checked", never "safe"), separate columns for stock liquidity (proxy) and contract liquidity (live). Expect no new edge; it avoids bad contracts and hidden costs.

### 3. Priority 7 step 5: equity paper-trading log in the live app
Deliberately NOT started. Ask the user before doing it.

### 4. Small fixes waiting for a yes
- `webapp/backend/dtapp/scans.py` `_record` marks a run "partial" when anything was skipped, so older views showed "OK (PARTIAL RESULT)". The new UI uses the run status. Decide whether to change the backend semantics.
- Optional: auto-start script for the server.

### 5. Things the user should test by hand
Real mouse clicks on the dashboard (tour Next/Back/Skip, the trade form). Only screenshots and deep links were checked in headless Chrome. Keyboard: right arrow Next, left arrow Back, Esc Skip.

## Daily routine with Claude (about one month from 27 Nov 2026)

Claude in VS Code acts as the news analyst. Set `AI_PROVIDER=claude_session` (works only when `AI_BASE_URL` is empty). Procedure is in `webapp/CLAUDE-SESSION.md`. Say "jago": catch up on waiting items, then check about every 5 minutes until 15:30 IST. Say "band" to stop. Tool: `webapp/tools/claude_analyst.py` (status, pending, submit, refresh; localhost only).

## Research findings (do not forget)

10 years of data after Indian delivery costs: no strategy has a robust edge. The app's score is about -0.05R, random picks about -0.085R. ML meta-labeling, market regimes and the TRADE/WAIT/REJECT layer all came out NO EDGE. Reports are in `webapp/research/output/`. Treat discovery picks as a reading list, not signals. Priority 6 (strategy selection) is done as research only; revisit only with new base strategies or newer data.

## Rules to keep

- Never paste PIN, TOTP secret or API keys in chat; values only in `webapp/.env`. The earlier PIN and key shown in chat were a test account; rotate anything real that is ever shown.
- No automatic order execution, ever.
- Consider `DT_NSE_ANNOUNCEMENTS=0` (the NSE feed times out and its terms were not checked).
- Run the app only on a network you trust.
- Git identity for this repo: karan.prajapati. `origin` is the user's repo; `upstream` is the original project by Jake Schincariol (keep the LICENSE and credit if the repo is made public).
