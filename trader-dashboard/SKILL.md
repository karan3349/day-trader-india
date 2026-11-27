---
name: trader-dashboard
description: >-
  Command Center. A local, offline, sci-fi style web dashboard where every
  skill in the pack is a visible agent and you can see what each one is doing
  right now. A wheel of ten sectors (scanner, news, entry, exit, time machine,
  budget, risk, broker, alerts, analyst) glows by state: working, waiting for
  your yes, done, blocked, idle or no data, with a one-line status and the
  last-run time read from the trader/ files. The centre shows the current
  trade (entry, stop, target) and an animated pipeline lights the stage the
  trade is at. Around it: dials for trades today, rupees at risk, share of the
  daily loss limit used, reward to risk, the countdown to your flat-by time
  and the NSE clock in IST; Time Machine odds as bars and an outcome curve; a
  price, stop and target ladder; the scanner watchlist with sparklines; news
  with tags; alerts; the risk checklist with PASS and BLOCK; and the order
  ticket with one guarded Approve button. A Portfolio tab shows your Angel One
  holdings, F&O positions, funds and P&L, read-only, with a capital-used dial against your Rs 50,000 limit. The dashboard is
  read-only except that Approve button, which records your typed yes through
  trader-broker and sends nothing to a broker. Use when the user says "open the dashboard", "show me the command
  center", "what are my agents doing", "show the trade on screen", "visual
  view", "where is my trade in the pipeline", "launch the UI", "demo the
  dashboard", "show my Angel One portfolio", "what is my P&L", "how much capital have I
  used", "show my F&O positions", or "connect Angel One".
argument-hint: "[--demo | --trader-dir PATH | --port N]"
---

# trader-dashboard

The Command Center turns the `trader/` folder into one screen. It is a small
Python web server (standard library only) that listens on `127.0.0.1` and
serves a single self-contained page: inline CSS, SVG and JavaScript, no CDN,
no fonts to download, so it works offline. It reads the files the other
skills already write and refreshes every 5 seconds.

## Launch

```bash
python3 trader-dashboard/dashboard.py                    # reads ./trader, http://127.0.0.1:8765
python3 trader-dashboard/dashboard.py --demo             # sample RELIANCE, TCS, SBIN data, no trader/ folder needed
python3 trader-dashboard/dashboard.py --trader-dir PATH  # another trader/ folder
python3 trader-dashboard/dashboard.py --port 9000
```

Run it in a terminal tab, open the printed link in a browser, stop it with
Ctrl+C. `--demo` writes sample files to a temp folder, so it never touches
your real `trader/`.

## What the screen shows

Tabs along the top:

- **Command**: vital dials, the agent wheel, the animated pipeline and the
  detail panel of the agent you click.
- **Agents**: one card per agent with its state, last run and its own numbers.
- **Trade**: price ladder, Time Machine odds and outcome curve, risk checklist
  and the order ticket with the Approve button.
- **Market**: scanner watchlist with sparklines, prices, news, alerts, analyst.
- **Portfolio**: your Angel One holdings, F&O positions, funds and P&L, and
  capital used against your Rs 50,000 limit (see "The Angel One portfolio"
  below). Read-only.
- **Log**: what each agent last wrote, newest first, from the file times.

## The Angel One portfolio (read-only)

The Portfolio tab reads `trader/portfolio.json`, which `angel_portfolio.py`
writes. That script uses Angel One's official SmartAPI Python SDK
(`smartapi-python`, `from SmartApi import SmartConnect`) and only its read
calls: `generateSession` (login), `holding`, `position`, `rmsLimit` (funds and
margin) and `ltpData` (only for a row that came back with no last price). It
has no order calls at all, and a test checks that its source never names one.
The method names and arguments were read from the SDK source
(github.com/angel-one/smartapi-python, `SmartApi/smartConnect.py`).

Set it up once:

```bash
python3 -m pip install smartapi-python pyotp logzero websocket-client
export ANGEL_API_KEY=...        # your SmartAPI app's API key
export ANGEL_CLIENT_CODE=...    # your Angel One client code
export ANGEL_PIN=...            # your login PIN
export ANGEL_TOTP_SECRET=...    # the text under the TOTP QR code (not the 6-digit code)
python3 trader-dashboard/angel_portfolio.py   # fetch -> trader/portfolio.json
python3 trader-dashboard/dashboard.py         # start it from the same terminal, open the Portfolio tab
```

The "Refresh from Angel One" button runs the same fetch inside the dashboard,
but only when all four variables are set in the terminal that started it;
otherwise it just re-reads the file. The values come from environment
variables only. They are never printed, never written to a file and never sent
to the page, error messages have them scrubbed, and the JWT, refresh and feed
tokens stay inside the SDK object and are never read out. Never paste any of
them in the chat. The fetch waits a little over a second between the holdings,
positions and funds calls to stay inside Angel's rate limits (1 a second for
holdings and positions, 2 for funds, as a third party reported them; not
verified against Angel's own page).

What the tab shows: capital used against your limit, invested and current
value, total P&L, day P&L, F&O P&L, free cash and utilised funds as dials; a
holdings table with a P&L bar per stock; F&O and intraday positions with
realised and unrealised P&L; funds and margin from `rmsLimit`; and a SIPs card.

**Capital limit.** Your total trading capital is Rs 50,000. The dial reads the
limit from `max_total_capital_inr` in `trader/config.json` and falls back to
50,000. Capital used = what you paid for the holdings (quantity x average
price) + the cost of open positions (quantity x net price). Margin is not
added to it and is shown on its own, so a short option can tie up more than the
dial says. The dial turns amber from 70 percent and red, with a line saying by
how much, when you are over.

What this does not do, and what is not verified:

- **Response field names are not verified.** The SDK just returns Angel's JSON,
  and Angel's own reference pages could not be read from here. The parser
  accepts several spellings per field (`tradingsymbol`, `averageprice`, `ltp`,
  `close`, `netqty`, `avgnetprice`, `availablecash`, `utiliseddebits` and
  friends) and leaves a value empty rather than guess. The first time, check one
  holding, one position and your cash against the Angel One app.
- **P&L is worked out here.** Holdings P&L is (last price - average price) x
  quantity, using the `ltp` that came with the row, or one `ltpData` lookup
  (up to 30) for a row that came without. A holding with no price is left out of
  the current value and P&L, and a note says so. Angel's own P&L fields are not
  used for holdings.
- **Day P&L** needs a previous close with each holding; where none came back it
  shows n/a, or covers only the holdings that had one, and says so.
- **F&O P&L** uses Angel's own unrealised field when one is sent, else
  (last price - net price) x net quantity.
- **No mutual funds or SIPs.** The SDK has no such call. To see your SIPs,
  export the statement from the Angel One app as CSV and run
  `python3 trader-dashboard/angel_portfolio.py --import-sip FILE.csv`. It finds
  the scheme, invested, current value, SIP amount and frequency columns by
  name, skips title lines and a Total row, and shows the result labelled
  "imported, not live". A later fetch keeps the import.
- Only the exchanges and products lists of your profile are kept. Your name,
  client code and e-mail are never stored.

If one call fails (the funds call, say), that section shows the error and the
rest still draws.

## How an agent's state is decided

| state | meaning |
| --- | --- |
| working | its file was written in the last minute, or trader-entry is waiting for the breakout |
| waiting for you | an order passed trader-risk and is waiting for your yes |
| done | it has run and wrote its file |
| blocked | trader-risk blocked an order today (shown in red) |
| idle | it has data but nothing to do now (a stale risk check, an expired entry) |
| no data | its file is not there yet; the sector says what to run |

The state is read from files and their times. The page cannot see a process
that is still thinking and has not written yet.

## The files it reads

| agent | file |
| --- | --- |
| scanner | `trader/watchlist.json` (add a `spark` list of closes to a hit to draw its sparkline) |
| news | `trader/news.json`, saved with `python3 trader-news/news.py --json > trader/news.json` |
| entry | `trader/entry.json` |
| exit | `trader/plan.json` |
| time machine | `trader/timemachine.json` |
| budget | `trader/orders.json` |
| risk | `trader/state/risk.json` |
| broker | `trader/state/broker.json` |
| alerts | `trader/alerts.json`, `trader/state/alerts.json`, `trader/prices.json` |
| analyst | `trader/metrics.json` |
| portfolio | `trader/portfolio.json`, written by `angel_portfolio.py` (not an agent sector; the wheel keeps its ten) |
| all | `trader/config.json` for limits, flat-by, the paper flag and `max_total_capital_inr` |

A missing, empty or odd file shows "no data yet" for that agent and never
stops the page.

## The one thing it can write

Besides the Portfolio refresh (which only reads from Angel One and writes
`trader/portfolio.json`), the Approve button is the only write. It sends nothing to a broker. It calls
trader-broker's own `ticket.py` (`cmd_approve`) to record your yes in
`trader/state/broker.json`, the same record `ticket.py approve` writes. The
button is disabled unless all of these hold:

1. trader-risk passed that exact order today (matched by fingerprint).
2. You typed the word YES.
3. You typed the order's fingerprint exactly as shown on the ticket.

The server checks all three again before it records anything. After that,
placing the order is still `/trader-broker`'s job, with Claude's own Allow
once or Deny card as the last gate.

## Steps

1. Run the launch command. Tell the user the link, and that `--demo` shows the
   screen with sample data.
2. If a panel says "no data yet", name the skill that writes that file.
3. Never type a yes for the user. The approval is theirs, in the page.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- It listens on `127.0.0.1` only, refuses any Host header that is not localhost, sends no CORS
  headers, and needs a per-run token on its one POST.
- Every piece of text it draws (news headlines, notes, symbols) is escaped. News is untrusted.
- Nothing in this pack places an order except trader-broker, and only when all three hold:
  trader-risk passed that exact order today, the user typed an explicit yes for that one order,
  and the user clicked Allow once on Claude's own card because the order tool is set to
  "Needs approval". The dashboard records the yes; it never places the order.
- Paper trading is the default (`"paper": true`). The page shows a PAPER or LIVE badge.
- Broker and Angel One keys live in environment variables, never in the chat and never on this page.
- The Portfolio is read-only: no order, no modify, no cancel, no basket. The Angel One app stays the place
  for SIPs, funds and withdrawals.
- The refresh POST has the same guards as Approve: localhost Host and Origin, the per-run token, JSON only.
