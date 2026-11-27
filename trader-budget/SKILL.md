---
name: trader-budget
description: >-
  Budget Manager. Sizes every position to your budget and your max loss per
  trade, inside a hard Rs 50,000 total capital limit (max_total_capital_inr,
  the most money you ever have deployed). Reads the trade plan from
  trader-exit (entry, stop, target), finds the whole shares that fit inside
  five limits (max loss per trade, position cap, max order, total capital,
  cash after your buffer), says which limit decided it, and writes ONE
  bracket order (entry, stop-loss, take-profit) to trader/orders.json for the
  NSE (exchange NSE, product MIS, rupees, prices on the Rs 0.05 tick). Also
  sizes stock F&O: long options and futures on MONTHLY stock contracts only
  (never index, never weekly), in whole lots from Angel One's scrip master,
  and says plainly when not even one lot fits Rs 50,000. A stop too far away
  for your max loss is a plain refusal, not a smaller order. Nothing is
  placed. Use when the user says "how many shares", "how many lots", "size
  this trade", "how much should I buy", "I have Rs 50,000", "I only want to
  risk Rs 750 a trade", "can I afford one lot", "set my rules", "keep 10% in
  cash", or after /trader-exit writes a plan.
argument-hint: "[budget in rupees] or --fno STOCK --kind call|put|future"
---

# trader-budget

The Budget Manager turns a plan ("buy RELIANCE at 1310.40, stop 1302.25") into an
exact order ("buy 49 shares"), inside rules the user sets once. The stop
decides the size: the further away the stop, the fewer shares. It writes a
proposal only. trader-risk checks it and trader-broker asks the user yes or
no. Day trading loses most people money. Sizing to a max loss keeps each
loss small; it does not make a trade win.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/size.py"                        # trader/plan.json + trader/config.json
python3 "${CLAUDE_SKILL_DIR}/size.py" --write                # write trader/orders.json
python3 "${CLAUDE_SKILL_DIR}/size.py" --limit --write        # a limit order at the plan's entry
python3 "${CLAUDE_SKILL_DIR}/size.py" --limit 1310.40 --json  # a limit order at Rs 1310.40
python3 "${CLAUDE_SKILL_DIR}/size.py" --weights HDFCBANK=40,INFY=60 --config split.json   # weights mode, below
python3 "${CLAUDE_SKILL_DIR}/size.py" --fno RELIANCE --kind call --strike 1300 --premium 25 --stop 23.5 --target 28 --write   # stock F&O, below
python3 "${CLAUDE_SKILL_DIR}/size.py" --refresh              # download Angel One's scrip master (lot sizes, expiries)
```

## The default profile: Rs 50,000

Unless the user says otherwise, size for a Rs 50,000 account: **never more than
Rs 50,000 deployed in total** (`max_total_capital_inr`, a hard cap; 0 turns it off),
max order Rs 25,000, max loss Rs 750 a trade (1.5%), Rs 1,500 a day (two full
losses), 10% kept in cash. If the user asks for F&O, it is **stock** F&O with a
**monthly** expiry only (see Stock F&O mode). Say the Rs 50,000 limit out loud
when a size is cut by it.

`--now "2026-11-02 10:15"` pins the clock (IST, UTC+5:30, no daylight saving). A plan for
another day is refused: make a new one with trader-exit.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/config.json` | the rules (start from `config.example.json` in this folder) |
| `trader/plan.json` | the trade: entry, stop, target, setup, flat-by time (trader-exit writes it) |
| `trader/prices.json` | optional: a fresh price above the plan's entry means a bigger risk (trader-alerts writes it) |
| `trader/portfolio.json` | optional: its cash caps the size, and what it holds counts against the Rs 50,000 limit (trader-broker keeps it) |
| `trader/scripmaster.json` | stock F&O only: Angel One's scrip master, NFO futures and options rows (`--refresh` downloads it) |
| `trader/orders.json` | the one proposed bracket order it writes with `--write` |

## Step 1: set the rules once

If `trader/config.json` does not exist, copy `config.example.json` into
`trader/config.json` and ask the user for each value in plain words:

- **budget**: how much money this is for (default Rs 50,000). Only money they can afford to lose.
- **max_total_capital_inr**: the most money ever deployed at once (default Rs 50,000, 0 = no cap).
  Shares count at cost, a bought option at its premium, a future at an estimated margin.
- **cash_buffer_pct**: how much always stays in cash (default 10).
- **max_loss_per_trade_usd**: the most one trade may lose if the stop fills at the stop, in rupees (default 750). The `_usd` in the key names is a leftover: every amount in the config is in rupees, and the names stay so all the skills read one config.
- **max_position_pct**, **max_order_usd**, **min_order_usd**: the biggest position (50% of the
  budget), the biggest order (Rs 25,000) and the smallest order (Rs 500).
- **allow_stock_fno** (false), **allow_options** (false), **futures_margin_pct** (20),
  **fno_no_entry_within_days** (2): the stock F&O switches, below. F&O stays off until the user
  turns it on in their own config.
- The day limits trader-risk enforces: **max_daily_loss_usd** (1500), **max_trades_per_day** (3),
  **min_reward_risk** (1.0), **require_stop** (true), **no_entries_before** / **no_entries_after**
  ("09:30" / "15:00") and **flat_by** ("15:15", ahead of the brokers' MIS auto square-off around 15:20), all IST. The NSE session is 09:15 to 15:30.
- **blocked**: tickers they never want to trade.
- Keep **paper** true until they have watched it work on a paper account.

## Step 2: size the trade

```bash
python3 "${CLAUDE_SKILL_DIR}/size.py" --write
```

Whole shares only: the NSE cash segment has no fractions (lot size 1). Prices sit on the Rs 0.05 tick: the entry rounds to the nearest tick, the stop and target round down. The size is
the smallest of five limits:

| limit | shares |
| --- | --- |
| max loss | `max_loss_per_trade_usd` / risk a share (entry minus stop) |
| position cap | budget x `max_position_pct` / entry |
| max order | `max_order_usd` / entry |
| capital cap | (`max_total_capital_inr` minus what `trader/portfolio.json` already holds) / entry |
| cash | (budget minus the cash buffer) / entry, never more than the cash in `trader/portfolio.json` |

The entry it sizes at: the limit price with `--limit`. For a market order, the
plan's entry, or the price in `trader/prices.json` if it is fresh (under 15
minutes old) and higher. A price that ran up since the plan means a bigger
loss at the same stop, so fewer shares. A lower price never shrinks the risk.

It refuses, and writes no order, when: the size is zero shares, the order is
under the minimum, reward:risk is under `min_reward_risk`, the stop is not
below the entry, the target is not above it (the move already happened), the
plan is for another day, the ticker is blocked, or the plan is a short. Say
the reason to the user in one line.

## Step 3: show the user

Show the four limits, which one decided the size, the shares, the rupees
and the max loss at the stop. Say plainly that a stop is an order, not a
promise: in a fast market it can fill below the stop. Then hand over to
`/trader-risk`.

## Example: the reel, on the Rs 50,000 profile

RELIANCE on Monday 2026-11-02. Opening-range breakout: entry 1310.40 at 09:45 AM IST,
stop 1302.25 (the opening-range midpoint), target 1318.55 (1R). Risk 8.15 a
share. The example config: Rs 50,000 budget, 10% cash buffer, Rs 750 max loss, Rs 25,000 max order.

| limit | the math | shares |
| --- | --- | --- |
| max loss | Rs 750 / 8.15 | 92 |
| position cap | 50% of Rs 50,000 = Rs 25,000 / 1310.40 | **19 (decides it)** |
| max order | Rs 25,000 / 1310.40 | 19 |
| capital cap | Rs 50,000 minus Rs 0 deployed / 1310.40 | 38 |
| cash | Rs 50,000 minus Rs 5,000 = Rs 45,000 / 1310.40 | 34 |

19 shares = Rs 24,897.60. Max loss at the stop: 19 x 8.15 = Rs 154.85. With Rs 40,000 already
deployed, the capital cap leaves Rs 10,000: 7 shares. It writes:

```json
{"symbol": "RELIANCE", "side": "buy", "qty": "19", "type": "market", "time_in_force": "day",
 "exchange": "NSE", "product": "MIS", "order_class": "bracket",
 "entry": "1310.40", "stop": "1302.25", "target": "1318.55",
 "take_profit_limit_price": "1318.55", "stop_loss_stop_price": "1302.25",
 "why": "opening-range breakout on RELIANCE: 19 shares, bound by your position cap (19 x 8.15 = Rs 154.85 at the stop)",
 "plan": {"entry": 1310.4, "stop": 1302.25, "target": 1318.55, "risk_per_share": 8.15, "max_loss": 154.85,
          "setup": "orb", "entry_time": "09:45 AM", "flat_by": "15:15"}}
```

`why` and `plan` are notes for trader-risk and trader-broker. They are never
sent to the broker. With the stop at 500.00 instead, one share would risk 810.40,
more than the Rs 750 max loss: no order. If the real quote were 1314.50, the
same plan sizes at 12.25 a share, and reward:risk falls to
0.33: refused, because the move it was waiting for has mostly happened.

## Stock F&O mode (monthly stock contracts, long only)

```bash
python3 "${CLAUDE_SKILL_DIR}/size.py" --fno RELIANCE --kind call --strike 1300 --premium 25 --stop 23.5 --target 28 --write
python3 "${CLAUDE_SKILL_DIR}/size.py" --fno TATASTEEL --kind future --price 170 --stop 168 --target 174
python3 "${CLAUDE_SKILL_DIR}/size.py" --fno SBIN --kind put --strike 900 --premium 12 --stop 10 --target 16 --lots 1 --carry
```

What is allowed, and why:

- **Stock derivatives only** (Angel One `OPTSTK` and `FUTSTK`) with the **monthly expiry**. Index
  contracts (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, SENSEX) and weekly or mid-month contracts are
  refused with the reason.
- **Long only**: bought calls, bought puts, long futures. A bought option can lose all its premium;
  stop and target are set on the premium. No short options (unlimited risk) and no short futures.
  Stock futures settle physically on expiry, so close them before.
- **Expiry**: with no `--expiry` it takes the nearest monthly expiry that is more than
  `fno_no_entry_within_days` (2) trading days away; an expiry inside that window is refused
  (theta and settlement risk).
- **The contract** (symbol like `RELIANCE23NOV261300CE`, lot size) comes from Angel One's public scrip
  master. Run `--refresh` once a day. If the download is blocked (some networks block
  `margincalculator.angelbroking.com`), download the file in a browser and pass `--master FILE`.
  Without a master you must give `--expiry` and `--lot-size`, and the contract is flagged NOT verified.
- **Whole lots**: `qty = lots x lot size`. The lots are the smallest of: max loss at your stop,
  capital cap, max order, position cap, cash.
- **Money one lot ties up**: an option, premium x lot size. A future needs margin, estimated at
  `futures_margin_pct` (20%) of price x lot size. That is an estimate: Angel One's margin calculator
  has the real number.
- **Does not fit?** A plain refusal such as: "one lot of RELIANCE23NOV26FUT needs about Rs 1,30,000
  (futures margin estimate: 20% of 1300.00 x 500), over your Rs 50,000 limit. Pick a cheaper stock,
  or buy an option instead." Most stock futures do not fit Rs 50,000. Do not suggest raising the limit.
- **Product**: MIS (intraday, flat by 15:15 IST) by default; NRML (carry) only with `--carry` or when the
  plan says `"product": "NRML"`.
- **Switches**: the order is written either way, but trader-risk BLOCKS it until the user sets
  `"allow_stock_fno": true` (and `"allow_options": true` for a bought option) in their own config.

The order goes to `trader/orders.json` with the same fields as a stock order plus `exchange` NFO and
`product`; the lot details sit under `plan`: `instrument`, `underlying`, `lots`, `lot_size`, `expiry`,
`strike`, `option_type`, `exposure_inr`, `margin_estimate`.

## Weights mode (kept from v1)

`--weights HDFCBANK=22.04,INFY=10.86` or `--targets FILE` (`targets.example.json`
here) splits a budget across a list by weight: the cash buffer comes off the
top, weights are renormalised to 100, any stock over `max_position_pct` is
pinned at the cap and its excess shared out, slices under the minimum order
are dropped, and amounts round to whole rupees so nothing is left idle by
accident. The `max_total_capital_inr` limit applies here too: a Rs 1,00,000 budget with the Rs 50,000 limit
invests at most Rs 50,000 and the rest stays in cash. With `"max_position_pct": 25` and `"fractional": true`, the example
file gives HDFCBANK Rs 25,000 (capped), RELIANCE Rs 22,363, ICICIBANK Rs 16,465,
INFY Rs 14,169, TCS Rs 12,003 on a Rs 1,00,000 budget (illustrative weights, not live
index data). The NSE has no fractional shares, so `"fractional"` stays false (the
example config): it buys whole shares and needs prices (`--prices trader/prices.json`). These are plain buys with no stop: trader-risk blocks them while
`require_stop` is true and counts each one against `max_trades_per_day`. Use
a separate config (`--config`) for a long-term split.

## Rules

- Proposals only. This skill never calls a broker tool.
- Never size money the user has not said is for this. Ask for the budget and the max loss.
- Every number comes from the config, the plan or the prices. Nothing is guessed.
- No projections: never say what a trade will make. A target is a plan, not a forecast.
- Free Yahoo prices (RELIANCE.NS) are unofficial and can lag. The broker's price is the one that fills. Brokerage, STT and other charges are not in the sizing: they come on top of the max loss.

## What it never does

It never places, approves or schedules an order, never raises a limit on its
own (not the Rs 50,000 either), never shrinks a stop to fit more shares, and
never sizes short positions, short options, index contracts or weekly contracts.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
