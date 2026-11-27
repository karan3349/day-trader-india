---
name: trader-broker
description: >-
  Order Executor for the Indian market. Sends approved orders to your Angel One
  account through Angel One's official SmartAPI (the smartapi-python SDK), never
  without your yes, and as a dry run by default because Angel One has no paper
  account. Shows each order as a plain ticket (a bracket shows its stop-loss,
  target and the max loss at the stop in rupees; an F&O order shows its lots and
  lot size) plus the exact orderparams of the SmartApi call, records your yes
  word for word, and only then lets angel_exec.py send it, behind Claude's own
  Allow once / Deny card. Angel One has no bracket order here, so a bracket is an
  entry order plus a separate stop-loss order and a separate target order placed
  after the fill; those two do NOT cancel each other. Resolves symbol tokens and
  lot sizes from Angel's public instrument master (stock futures and options go
  to NFO). Builds the sell ticket that closes a day trade by your flat-by time
  (15:15 IST by default), records fills, and logs each trade's max loss so
  trader-risk can hold the daily limit. Covers setting up the credentials in
  environment variables, the static IP Angel One now asks for, other brokers as
  ticket-only, and setting the executor to ask first. Use when the user says
  "place the order", "buy it", "execute", "send it to my broker", "close my
  position", "flatten", "get me out", "connect Angel One", "set up Angel One",
  or after /trader-risk passes.
argument-hint: "[order number]"
---

# trader-broker

The Order Executor is the only skill in this pack that can lead to a real
order, so it is the strictest. An order reaches the market only after three
separate gates, every time, for every order:

1. **trader-risk passed this exact order today** (matched by fingerprint).
2. **The user typed an explicit yes for this one order** in the chat.
3. **The user clicked Allow once** on Claude's own permission card for running
   `angel_exec.py`, which appears because that command is set to ask first.

Two yeses from the user, one PASS from the rules. No yes, no order.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/angel_exec.py" master                 # once a day: Angel's public instrument master
python3 "${CLAUDE_SKILL_DIR}/ticket.py" show                       # every ticket, READY or not
python3 "${CLAUDE_SKILL_DIR}/ticket.py" approve --index 1 --reply "yes"
python3 "${CLAUDE_SKILL_DIR}/ticket.py" angel --index 1            # the SmartApi call, printed only
python3 "${CLAUDE_SKILL_DIR}/angel_exec.py" place --index 1 --yes-order FINGERPRINT --live
python3 "${CLAUDE_SKILL_DIR}/angel_exec.py" orders                 # read only: did it fill?
python3 "${CLAUDE_SKILL_DIR}/ticket.py" result --index 1 --status placed --filled-qty 117 --filled-price 1290.40
python3 "${CLAUDE_SKILL_DIR}/angel_exec.py" protect --index 1 --yes-order FINGERPRINT --live
python3 "${CLAUDE_SKILL_DIR}/angel_exec.py" cancel --order-id ID --variety STOPLOSS --live
python3 "${CLAUDE_SKILL_DIR}/ticket.py" fill --symbol RELIANCE --side sell --qty 117 --price 1298.50
python3 "${CLAUDE_SKILL_DIR}/ticket.py" flatten --symbol RELIANCE --qty 117
python3 "${CLAUDE_SKILL_DIR}/ticket.py" log
```

`ticket.py` never talks to a broker and never reads a credential. It renders
tickets, checks that a reply is a real yes for that order, builds the flatten
ticket, and keeps the log in `trader/state/broker.json`. `--now "2026-11-02 10:15"`
pins the clock (IST). `angel_exec.py` is the only file that can send anything,
and only when every gate in its docstring holds. (`angel_exec.py master` only
downloads a public file; it sends nothing.)

## What it reads and writes

| file | what |
| --- | --- |
| `trader/orders.json` | the proposed orders (trader-budget writes it; `flatten` replaces it). Optional `exchange` (default NSE) and `product` (default MIS) per order, or in `trader/config.json` |
| `trader/state/risk.json` | trader-risk's verdicts; only a PASS from today is READY |
| `trader/state/broker.json` | every yes, no, sent, placed, protected, failed and filled, with each entry's max loss |
| `trader/state/OpenAPIScripMaster.json` | Angel One's instrument master (`angel_exec.py master` writes it) |
| `trader/portfolio.json` | cash and shares, updated by `fill` and by `result --filled-qty` |
| `trader/plan.json` | the flat-by time for `flatten` |

Config keys it reads from `trader/config.json`: `broker` (`angel`, the default,
or anything else for ticket-only), `paper` (default true), `product` (`MIS`,
`CNC`, or `NRML` for F&O), `exchange`, `flat_by`, `stop_order_type` (`SL-M`, the
default, or `SL`) and `scrip_master` (path of the instrument master).

## Paper means dry run

Angel One has no paper-trading account. So `"paper": true` (the default) means a
**dry run**: the ticket, your yes and the log all work, but nothing is sent to
any broker; `angel_exec.py` prints the call and says DRY RUN, and it refuses
`--live` while paper is true. After your yes you record a simulated fill with
`result --filled-qty Q --filled-price P`. Going live is the user's own edit:
`"paper": false` in their own config, plus `--live` on the command. Never
switch it for them.

## Setup: Angel One SmartAPI

What was checked (2026-11-03). The SDK facts come from the official repository,
https://github.com/angel-one/smartapi-python (its README and `SmartApi/smartConnect.py`).
Angel One's own pages (smartapi.angelone.in and its notices) could not be opened
from the machine this skill was built on, so the static-IP, GTT and rate-limit
points below come from search results quoting them and are marked as such.

- You need an Angel One account, a SmartAPI app (the API key), Python 3, and
  `pip install smartapi-python pyotp`. The user says the API is free; that is
  not confirmed on an Angel One page, so check the SmartAPI site.
- **There is no Angel One MCP server that this pack could find**, so there is no
  connector and no "Needs approval" tool setting. The order goes out through
  the official SDK, run by `angel_exec.py`. That needs Claude to run a command
  on the user's computer (Claude Code). In an app with no shell, use "Other
  brokers" below.
- **Login** is `SmartConnect(api_key).generateSession(client_code, pin, totp)`,
  where the password is the user's Angel One login PIN and the TOTP comes from
  `pyotp.TOTP(secret).now()`. `angel_exec.py` does that from environment
  variables and never prints them.
- **Session expiry** (reported, not official): the session token is said to end
  at 00:00 IST, so log in again each trading day. The script logs in on every run.
- **A registered static IP is required for orders** (Angel One's notice, read via
  search results): from 1 April 2026 order execution is accepted only from the
  primary static IP registered on the SmartAPI dashboard (Add App); one secondary IP
  can be added; a change is allowed about once a week; IPv4 only. It covers
  place, modify and cancel order and the GTT calls, not data calls. A home
  connection with a changing IP will have its orders rejected. Set this up
  before the first live order, and tell the user to confirm the exact rule on
  Angel One's own page.
- **Rate limit** (forum notice, via search): about 9 orders a second on the
  order and GTT calls (an older notice said 10).
- The SDK writes a `logs/` folder in the current directory when it starts.
  Run it from a scratch folder or keep `logs/` out of git.
- The SDK source sets the client IP headers (X-ClientLocalIP, X-ClientPublicIP,
  X-MACAddress) and, in the version read, overwrites the detected IPs with fixed
  placeholder values in a `finally` block. So Angel's IP check must be on the
  connection's source address; do not rely on those headers.

Steps for the user:

1. Create the SmartAPI app on the SmartAPI dashboard, enable TOTP for the API,
   and register the static IP there.
2. Put the values in environment variables, in their own shell or a private
   file that is never committed. The names are in `angel.env.example` (no values in it):
   `ANGEL_API_KEY`, `ANGEL_CLIENT_CODE`, `ANGEL_PIN`, `ANGEL_TOTP_SECRET`.
   **Credentials never go in the chat.** Never ask for them, never read the
   shell profile or a `.env` back into the conversation, and if the user pastes
   one anyway, tell them to delete that message and change the PIN and the
   TOTP on Angel One.
3. `pip install smartapi-python pyotp`.
4. **Set the executor to ask first.** In Claude Code, `.claude/settings.json`:
   `"permissions": {"ask": ["Bash(python3 *angel_exec.py*)"]}`. Never put it
   in `allow`. Read-only use (`angel_exec.py orders`, `positions`) may be allowed.
5. `angel_exec.py master` to fetch the instrument master, then check the login:
   `angel_exec.py positions` (read only) and confirm they are the user's own account.

### The calls (from the SDK; nothing else is used)

| step | call | arguments |
| --- | --- | --- |
| entry or flatten | `placeOrderFullResponse(orderparams)` | `variety` NORMAL (STOPLOSS for a stop order), `tradingsymbol` (SBIN-EQ, or the F&O symbol), `symboltoken`, `transactiontype`, `exchange` (NSE, BSE, NFO), `ordertype` (MARKET, LIMIT, STOPLOSS_MARKET, STOPLOSS_LIMIT), `producttype` (INTRADAY, DELIVERY, CARRYFORWARD), `duration` (DAY, IOC), `price`, `triggerprice`, `squareoff`, `stoploss`, `quantity` |
| after the fill | the same call, twice | a stop-loss order (variety STOPLOSS, `triggerprice`) and a target order (LIMIT) |
| cancel a leg | `cancelOrder(orderid, variety)` | |
| fill check | `orderBook()` | `orderid`, `filledshares`, `orderstatus` |
| positions | `position()` | |

`placeOrderFullResponse` is used (not `placeOrder`) because `placeOrder` returns
nothing useful on a rejection. A reply with `status` true and `data.orderid` is
an accepted order; anything else is shown as the error.

Verified in the SDK source: the method names and arguments above, the README's
example `orderparams` (variety NORMAL, ordertype LIMIT, producttype INTRADAY,
duration DAY, string prices and quantity). **Not verified** (the order guide on
Angel One's own site could not be opened): the other enum values (STOPLOSS,
STOPLOSS_MARKET, STOPLOSS_LIMIT, CARRYFORWARD, DELIVERY, IOC), the `orderBook`
field names, whether a stop-loss market order is accepted for every stock, and
that an F&O `quantity` is units (lots x lot size) rather than lots. If Angel
rejects a call, show its message and let the user correct the config
(`"stop_order_type": "SL"`, the product); never guess new values.

### Symbols, tokens and lots (F&O)

Angel One needs a `symboltoken` and, for F&O, the lot size. Both come from the
public instrument master, https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json
(also unreachable from the build machine, so the tests use a small sample in the
same layout, not the real file). A cash symbol is looked up as `SYMBOL-EQ` on NSE
(BSE for `.BO`). A derivative is found by its exact Angel tradingsymbol
(`RELIANCE23NOV261300CE`, `RELIANCE23NOV26FUT`) or the compact form
`NAME DD MON [YY] STRIKE CE|PE` (`RELIANCE23NOV1300CE`) or `NAME DD MON [YY] FUT`,
and goes to NFO. The ticket refuses a quantity that is not a whole number of
lots and shows "1 lot x 500 = 500 units". Product `MIS` is INTRADAY; for cash,
`CNC` is DELIVERY; for F&O, `NRML` or `CNC` is CARRYFORWARD (positions held
overnight, monthly stock F&O included).

**A bracket on Angel One.** Angel One's SDK offers variety ROBO, but whether it
still works for equity is not confirmed (a forum thread reports it refused on BFO),
so this skill does not use it. GTT rules (`gttCreateRule`) exist but are reported
for NSE and BSE in the DELIVERY and MARGIN segments only, not for intraday, and
no OCO was found. So trader-budget's bracket becomes three sends, for the same
user yes, each behind its own Allow once card:

1. the entry: MARKET (or LIMIT);
2. once the entry has **filled**: a stop-loss order (variety STOPLOSS) and a target
   order (LIMIT) for the filled quantity, both from `angel_exec.py protect`, which
   reads `orderBook()` for `filledshares` first.

**What is cancelled for you, and what is not: nothing.** The stop-loss and the
target are two live orders. When one fills, the other stays open until you cancel
it with `angel_exec.py cancel`. If it is left, it can fill later and open a
position you did not want (for example a second sell, which is a short sale).
`protect` prints both order ids and the two cancel commands. Not covered either: a
stop that fills worse than its price in a fast market, and costs. MIS orders are
squared off by the broker around 15:20 IST with a fee, so be flat well before.

**Double sends.** Angel One has no idempotency key, so a repeated `place` could
create a second order. `angel_exec.py` records `sent` the moment Angel accepts the
order and refuses a second `place` for that ticket; a rejected order is recorded
as `failed`, and `protect` records `protected`, so it cannot run twice.

## Other brokers (Groww, Zerodha, Upstox, Dhan, ...), ticket only

Set `"broker": "zerodha"` (any name that is not `angel`) in `trader/config.json`
and the skill still does everything up to the order: the ticket, trader-risk,
your yes, the log. The user then places that one order in their own broker app,
and you record the result with `ticket.py result` and `ticket.py fill`. The
ticket cannot show a broker call for those brokers, and the Angel One instrument
master is not needed.

## Steps: the entry

1. `ticket.py show`. Only READY tickets go to the user. A ticket that is NOT
   READY or BLOCKED goes back to `/trader-risk`. (A ticket that cannot become an
   Angel One call, like 117.5 shares, an F&O quantity that is not whole lots, a
   symbol missing from the instrument master, a good-till-canceled order, or a
   bracket with only a stop or only a target, is NOT READY too: run
   `angel_exec.py master` if the master is missing.)
2. Show ONE ticket and ask: "Place this order? Reply yes or no." One order
   per question. Never offer "yes to all". For a bracket the yes covers its
   entry, its stop-loss order and its target order, which the ticket shows in full.
3. Run `ticket.py approve --index N --reply "<the user's reply, word for word>"`.
   If it prints "Not recorded", the reply was not an explicit yes for this
   order (for example "sure", "yes to all", or a yes that names a different
   stock or amount). Ask again. Never turn a reply into a yes yourself.
4. Only after "Recorded your yes", and only when the config says `"paper": false`,
   run the `angel_exec.py place ... --live` command that `approve` printed. Claude's
   card appears: Allow once or Deny. In a dry run, run it without `--live` to see
   the call, or just skip it: nothing is sent either way.
5. Check the fill with `angel_exec.py orders` (read only), then record it:
   `ticket.py result --index N --status placed --filled-qty Q --filled-price P`
   (in a dry run, the simulated fill), or `--status denied`, or `--status failed`
   with `--note`. A failed order is not retried without a changed order, a new
   check and a new yes. The log keeps the entry's max loss for trader-risk's daily limit.
6. After a real fill, run `angel_exec.py protect ... --live` for the stop-loss and
   the target, behind its own Allow once. Keep the two order ids it prints.

## Steps: while it is open, and out before the auto square-off

- trader-alerts watches the stop, the target and the flat-by time
  (`alerts.py add --from-plan`). The stop-loss order at Angel One does the stopping.
- When the stop-loss or the target fills, cancel the other one
  (`angel_exec.py cancel --order-id ID --variety NORMAL|STOPLOSS --live`) and record
  the sell: `ticket.py fill --symbol RELIANCE --side sell --qty 117 --price 1281.50`.
- By `flat_by` (15:15 IST), anything still open gets closed:
  1. Ask Angel One how many shares are held: `angel_exec.py positions` (read only).
  2. `ticket.py flatten --symbol RELIANCE --qty 117` writes a market sell for
     those shares to `trader/orders.json`.
  3. `/trader-risk`. A sell that only closes what the user holds is never
     blocked by the daily limits or the entry window.
  4. `ticket.py show`, then the user's yes for that one order, as above.
  5. Cancel the stop-loss and target orders if they are still open
     (`angel_exec.py orders` lists their ids, then `angel_exec.py cancel`).
     Otherwise one can still fill and leave you with a position you did not want.
     Then `angel_exec.py place`, then `result`.

## Example: the reel

```
ORDER 1 of 1, LIVE ACCOUNT, REAL MONEY, Angel One
  BUY 117 RELIANCE, market, good for today
  stop-loss 1281.50
  target 1298.50
  max loss about Rs 994.50 if the stop fills at 1281.50 (it can fill worse in a fast market)
  why: opening-range breakout on RELIANCE: 117 shares, bound by your Rs 1,000 max loss per trade (117 x 8.5 = Rs 994.50 at the stop)
  READY: trader-risk PASS, waiting for your yes
  NSE RELIANCE-EQ, symbol token 2885, product INTRADAY
  angel_exec.py will call SmartConnect.placeOrderFullResponse with exactly:
    {"variety": "NORMAL", "tradingsymbol": "RELIANCE-EQ", "symboltoken": "2885", "transactiontype": "BUY",
     "exchange": "NSE", "ordertype": "MARKET", "producttype": "INTRADAY", "duration": "DAY",
     "price": "0", "squareoff": "0", "stoploss": "0", "quantity": "117"}
  Angel One has no bracket order here. Once the entry has FILLED, two separate orders are
  placed (placeOrderFullResponse again), after their own approval:
  stop-loss order: {"variety": "STOPLOSS", "ordertype": "STOPLOSS_MARKET", "triggerprice": "1281.50", ...}
  target order: {"variety": "NORMAL", "ordertype": "LIMIT", "price": "1298.50", ...}
  These two do NOT cancel each other. When one fills, you must cancel the other
```

(The tokens in the tests' instrument master are illustrative. Use the real file.)

The user replies "yes". Claude records it and runs `angel_exec.py place ... --live`;
the card asks to run that command, with two buttons: Allow once, Deny. Allow once
sends it to Angel One. The `why` and the plan stay in the file; they are never sent.

## What it never does

- Never places an order without all three gates, and never two orders on one yes
  (a bracket is one yes for the three sends the ticket shows).
- Never places orders from a scheduled or background task: nobody is there to say yes.
- Never asks for, reads, stores or repeats API keys, PINs, TOTP secrets or codes.
- Never switches `"paper"` to live. The user does that themselves.
- Never sends commodity, currency, index-option or other-segment orders; it sends NSE or BSE
  cash equities and NFO stock futures and options (only when trader-risk lets F&O through),
  whole shares or whole lots, and refuses anything else.
- Never promises a fill price: a market order and a stop-loss market order fill at whatever
  the market gives.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Dry run by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card for running `angel_exec.py`, which is set to ask first.
  Never put it in `allow`.
- No margin products (MTF), short selling or leverage unless the config allows it and the user
  confirms. F&O is high risk: a bought option can lose its whole premium, and a futures or sold-option
  position can lose more than the account holds. Day trades are product MIS, which the broker squares
  off by itself near 15:20 IST.
- Broker credentials live in environment variables, never in the chat or in any file in this repo.
- Costs (brokerage, STT, exchange and GST charges, the auto square-off fee) are not in the max loss shown.
