---
name: trader-risk
description: >-
  Risk Manager. Checks every trade against your limits and stops anything
  over them, before it can reach the broker. For a day trade: a stop is
  required, the loss at the stop must fit your max loss per trade (measured
  from the higher of the plan's entry and a fresh price), reward:risk must
  meet your minimum, the day's total risk must fit your daily loss limit, no
  more than your trades per day, and no new entries outside your entry
  window or when the market is closed. It also keeps the basics: blocked
  tickers, order size, position cap, cash buffer, margin, short sales,
  non-NSE symbols, malformed or bad bracket orders, duplicates and a daily
  order limit. Default profile: a Rs 50,000 account with a hard total capital
  limit (max_total_capital_inr: what is already deployed plus this order may
  never pass it). F&O is blocked unless switched on, and then only stock
  futures and bought options on MONTHLY expiries, in whole lots, never index
  or weekly contracts, never within 2 trading days of expiry. All amounts are
  in rupees, times in IST. Getting out is never blocked by a day limit. Prints PASS or
  BLOCK with the reason and records the verdicts so trader-broker only shows
  an order that passed. Use when the user says "check my order", "is this
  safe", "risk check", "does this break my rules", "can I take this trade",
  "how much have I risked today", or before /trader-broker, always.
argument-hint: "[path to orders.json]"
---

# trader-risk

The Risk Manager is the gate between a proposal and the broker. Every order
written by trader-budget or trader-broker's flatten passes through it. A
BLOCK is final for that order: it does not go to the user for a yes, and it
does not go to the broker. Most people who day trade lose money. These limits
keep each loss and each day's losses small. They do not make a trade win.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/check.py"                           # trader/ files; writes trader/state/risk.json
python3 "${CLAUDE_SKILL_DIR}/check.py" --json
python3 "${CLAUDE_SKILL_DIR}/check.py" --no-write                # look without recording
python3 "${CLAUDE_SKILL_DIR}/check.py" --now "2026-11-02 10:15"  # pin the clock (IST)
python3 "${CLAUDE_SKILL_DIR}/check.py" --master trader/scripmaster.json   # F&O lot sizes and monthly expiries
```

The default profile is a **Rs 50,000 account**: max order Rs 25,000, max loss Rs 750 a trade (1.5%),
Rs 1,500 a day, and never more than Rs 50,000 deployed in total. The numbers come from
`trader/config.json`; these are only what an empty config means.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/orders.json` | the proposed orders (trader-budget, or trader-broker's flatten) |
| `trader/config.json` | the limits (trader-budget ships `config.example.json`) |
| `trader/portfolio.json` | cash and holdings; if missing, a fresh account funded with the budget |
| `trader/prices.json` | a fresh price raises the entry it measures risk from; also values holdings |
| `trader/scripmaster.json` | optional: Angel One's scrip master (trader-budget: `size.py --refresh`), for F&O lot sizes and monthly expiries |
| `trader/state/broker.json` | what was placed today: duplicates, trades per day, daily loss, capital already used |
| `trader/state/risk.json` | the verdicts it writes, with a fingerprint of each exact order |

## Entries and exits

An **entry** opens or adds to a position: a buy, or a sell that would go
short. An **exit** only reduces what you already hold. Getting out must
always be possible, so an exit is checked for format, asset and short sales
only. Every other rule (day limits, entry window, loss, reward:risk, blocked
list, size, duplicates) turns into a warning for an exit, never a BLOCK.

## The checks

Orders are checked in file order, as if each passed order had filled, so a
batch that is fine order by order but breaks a limit together is caught.

| check | blocks when |
| --- | --- |
| format | no symbol, side not buy or sell, no qty or a rupee amount (`notional`: Indian brokers take whole shares only), a fractional qty, a limit order with no limit price, extended-hours flag (the NSE has none); a bracket that is not `day` or `gtc`, or misses its stop-loss or take-profit |
| asset | a futures or options symbol (`...FUT`, `...CE`, `...PE`) while `allow_stock_fno` is false, or a bought option while `allow_options` is false; anything that is not an NSE / BSE stock or ETF symbol (`RELIANCE`, `M&M`, `BAJAJ-AUTO`, `TCS.NS`); an F&O contract that is not on exchange NFO, or an order on BFO, MCX, CDS or NCDEX |
| stock F&O | (entries) the contract is not a monthly STOCK contract in Angel One's form (`RELIANCE24NOV26FUT`, `RELIANCE24NOV262500CE`): an index contract (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, SENSEX), a weekly or oddly named one, an expiry that is not the monthly one, or a contract missing from the scrip master |
| expiry | (entries) `fno_no_entry_within_days` (2) trading days or fewer left, counting from tomorrow up to and including the expiry day, or already expired |
| lot size | qty is not a whole number of lots (the lot comes from the scrip master, else the order's `plan.lot_size`; with neither it only warns) |
| short | a sell of more than you hold (`allow_short` false) |
| blocked | (entries) the ticker is on the `blocked` list |
| size | (entries) under `min_order_usd` or over `max_order_usd` of the money it ties up (the `_usd` keys hold rupees; the names stay so one config serves every skill) |
| capital | (entries) what is already deployed plus this order is over `max_total_capital_inr` (Rs 50,000; 0 turns it off) |
| position | (entries) the stock would be over `max_position_pct` of the account |
| cash | (entries) the buy would leave less than the cash buffer, or need margin |
| stop | (entries) no stop while `require_stop` is true (a bracket `stop_loss_stop_price`, or the order's plan stop); a stop on the wrong side of the entry |
| loss | (entries) qty x (entry minus stop) over `max_loss_per_trade_usd` |
| reward:risk | (entries) (target minus entry) / (entry minus stop) under `min_reward_risk` |
| daily loss | (entries) the max losses at the stops of today's entries, plus this one, over `max_daily_loss_usd` |
| trades | (entries) `max_trades_per_day` entries already placed today |
| window | (entries) before `no_entries_before` or after `no_entries_after`, or the market is closed |
| duplicate | (entries) the same symbol and side twice in one batch, or already placed today |
| daily limit | (entries) `max_orders_per_day` orders already placed today |

How the numbers work:

- **The entry it measures from**: the limit price for a limit order. For a
  market order, the HIGHER of the plan's entry and a fresh price from
  `trader/prices.json` (under 15 minutes old). A plan written at 10:15 cannot
  understate the risk at 10:55 after the price ran up. An older price is not
  used, and it says so.
- **Daily loss** counts the full max loss of every entry placed today, win or
  lose, as trader-broker logged it. Two full-size trades use up a Rs 1,500 day.
- **The capital limit** counts money tied up: a share at cost, a bought option at premium x
  qty, a future at `futures_margin_pct` (20%) of its value, which is an ESTIMATE (the broker's
  margin calculator is the truth). Open exposure is read from `trader/portfolio.json`, plus the
  orders that passed earlier in the same batch, plus entries trader-broker logged today that the
  portfolio does not show yet (valued at `trader/prices.json`; with no price it warns that they are
  not counted). Size, cash and position checks use the same money.
- **Stock F&O** is off until the user sets `"allow_stock_fno": true` (and `"allow_options": true` for
  bought options). Even then it is stock futures and bought options on the monthly expiry only.
  Selling an option or going short a future is a short: blocked while `allow_short` is false.
  Stock futures and short options carry physical settlement and unlimited risk, so this pack
  does not support them. Without a scrip master the monthly check is a heuristic (a weekday in the
  last 10 days of the month) and it says so; with one, the monthly expiry is the latest expiry of
  that stock in that month.
- **The window** is IST (UTC+5:30, no daylight saving), worked out in the
  tool, never from the computer's clock zone. The session is 09:15 to 15:30;
  weekends and the 2026 NSE holidays are closed (the same list as
  trader-alerts; outside 2026 it warns the list is unknown). The defaults keep
  entries to 09:30 to 15:00: the first 15 minutes are the opening range, and
  the last 30 leave no room to exit. Set both `no_entries_*` to null to
  switch the window off.
- **Whole shares and ticks**: orders are whole shares (lot size 1 in the cash
  segment). Prices sit on the Rs 0.05 tick, so the entry it measures from is
  rounded to it. Amounts print with Indian digit grouping (Rs 1,50,930).
- **No PDT rule in India**: the old US pattern-day-trader check is gone. SEBI
  has no day-trade count limit, but brokers square off intraday (MIS)
  positions around 15:20, so the default `flat_by` is 15:15.

Warnings do not block, but say them to the user: a LIVE account, a number
sent as a number instead of a string, a stop that lives only in the plan and
not at the broker, a price too old to use, a holiday list that does not cover the year.

## Steps

1. If the price may have moved since the plan, refresh it first
   (trader-alerts: `alerts.py quote RELIANCE --write`).
2. Run `check.py`. Exit code 0 means every order passed, 1 means at least one
   was blocked.
3. Tell the user the result in plain words, order by order: the max loss at
   the stop, reward:risk, and how much of today's limits it uses. For a
   BLOCK, give the reason and the fix (fewer shares, a closer stop from
   trader-exit, wait for the window, or skip the trade). Never change a
   limit yourself.
4. If the order changes in any way, run the check again. trader-broker matches
   each order to its verdict by fingerprint, so an edited order is not ready
   until it passes again, and a verdict from yesterday does not count today.

## Example: a RELIANCE trade

The RELIANCE bracket from trader-budget at 10:15 AM on Monday 2026-11-02, on
a fresh Rs 5,00,000 paper account with the Rs 50,000 capital limit switched off and these limits
(max loss Rs 1,000 a trade, Rs 3,000 a day). On the default Rs 50,000 profile this order is
blocked by `capital` (117 shares are Rs 1,50,930); trader-budget would have sized it to 19 shares:

```
PASS  #1 buy RELIANCE 117 shares, entry
          entry 1290.00 (the plan's entry), stop 1281.50, target 1298.50: risk 8.50 a share
          max loss Rs 994.50 (limit Rs 1,000), reward:risk 1.00 (min 1)
          today before this: 0 of 3 trades, Rs 0 of Rs 3,000 daily loss

1 passed, 0 blocked at 2026-11-02 10:15 IST. Cash after the passed orders: Rs 3,49,070 (paper account).
```

One more share and it is blocked:

```
BLOCK #1 buy RELIANCE 118 shares, entry
          entry 1290.00 (the plan's entry), stop 1281.50, target 1298.50: risk 8.50 a share
          max loss Rs 1,003 (limit Rs 1,000), reward:risk 1.00 (min 1)
          today before this: 0 of 3 trades, Rs 0 of Rs 3,000 daily loss
        - loss: 118 shares x 8.50 risk a share = Rs 1,003 at the stop, over your Rs 1,000 max loss per trade
```

The same 117 shares checked at 10:55 with the 10:52 quote (Rs 1294.65) in
`trader/prices.json` are blocked twice: 117 x 13.15 = Rs 1,538.55 at the
stop, and reward:risk 0.29. At 09:25 they are blocked by the window (no new
entries before 09:30). The 15:15 sell that closes the position passes, even
though it is after the 15:00 entry cutoff: it is an exit.

An F&O example on the Rs 50,000 profile (`allow_stock_fno` and `allow_options` true): one RELIANCE
call lot, 500 x Rs 25.00 premium, stop 23.50, target 28.00, expiry 2026-12-29:

```
PASS  #1 buy RELIANCE29DEC261300CE 500 shares, entry
          entry 25.00 (the limit price), stop 23.50, target 28.00: risk 1.50 a share
          max loss Rs 750 (limit Rs 750), reward:risk 2.00 (min 1)
        ~ F&O order: contracts trade in lots, a bought option can lose 100% of what you pay and a future can lose more than the margin
```

The same call on 2026-11-19, four days before its 2026-11-23 expiry, is blocked by `expiry`. A NIFTY future is
blocked by `stock F&O`. A RELIANCE future (Rs 6,50,000 of stock, about Rs 1,30,000 of margin) is blocked by
`capital` and `size`. 100 units of a 500-lot contract are blocked by `lot size`.

## Rules

- A PASS only means the order is allowed to be shown to the user. It is not a yes.
- Every number comes from the config, the order, the portfolio, the prices or the broker log.
- Free Yahoo prices are unofficial and can lag; the broker's price is the one that fills, and a
  stop can fill worse than its price in a fast market.

## What it never does

It never places an order, never edits an order to make it pass, never
loosens a limit (not the Rs 50,000 either), never blocks a sell that only gets
the user out, and never treats a PASS as the user's yes.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
