---
name: trader-scanner
description: >-
  Chart Scanner. Scans hundreds of NSE charts for setups: opening-range
  breakouts, flags, oversold bounces. Builds the list of tradable Indian
  stocks (the Nifty 500, every NSE EQ-series stock, or only the stocks that
  have futures and options) from NSE's own constituent files and Angel One's
  scrip master, notes on every hit how many shares Rs 50,000 buys and whether
  one F&O lot is likely affordable, runs a pre-market scan of daily closes (20-day
  closing-high breakout, bull flag, reclaimed the 20-day average, oversold,
  oversold bounce) and an intraday opening-range breakout scan on 5-minute
  bars (9:15 AM IST open), then writes trader/watchlist.json for trader-news
  and trader-entry. Free Yahoo data (.NS tickers), bar by bar. Use when the
  user says "scan the market", "scan Nifty", "find me setups", "what is
  breaking out", "opening range breakouts", "scan for bull flags", "oversold
  stocks", "pre-market scan", "build my watchlist", "what should I look at
  today", "scan F&O stocks", "what can I afford", or at the start of a
  trading day before /trader-news.
argument-hint: "[universe | daily | orb] [--at HH:MM]"
---

# trader-scanner

The Chart Scanner is the first step of a day trade. It reads hundreds of
free NSE charts and lists the ones that match a rule. That is all it does. A
scan is a list of charts that match a rule, not a list of stocks to buy, and a
setup on a chart is not a prediction. Most people who day trade lose money;
the scanner does not change that. It only saves you from flipping through
500 charts by hand.

All times are India Standard Time (IST, UTC+5:30, no daylight saving). The
session is 9:15 AM to 3:30 PM. Prices are in rupees (Rs). Tickers are plain NSE
symbols (`RELIANCE`, `M&M`, `BAJAJ-AUTO`); the tool adds `.NS` for Yahoo and
drops it again in the output.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/scan.py" universe                       # Nifty 500 -> trader/universe.txt
python3 "${CLAUDE_SKILL_DIR}/scan.py" universe --source all          # every NSE EQ-series stock
python3 "${CLAUDE_SKILL_DIR}/scan.py" universe --source fno          # only stocks with F&O (Angel One scrip master)
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily                          # before the open -> trader/watchlist.json
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --symbols RELIANCE,TCS,INFY   # or --watchlist FILE, --limit 200
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb                            # after 9:35 AM IST -> trader/watchlist.json
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --at 10:15                 # cut the clock at 10:15 AM IST
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --watchlist trader/watchlist.json --json
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --universe fno --affordable   # F&O stocks, only what Rs 50,000 can buy
```

## The default profile: Rs 50,000 and monthly stock F&O

Unless the user says otherwise, the user has at most **Rs 50,000** to deploy and, for F&O, trades **stock**
futures and options with a **monthly** expiry only (never index contracts, never weekly). So every hit gets
an `afford` note, and `--universe fno` scans only the stocks that have F&O:

- `afford.shares`: whole shares Rs 50,000 buys at the hit's price (`max_total_capital_inr` in
  `trader/config.json`; 0 turns the note off). `--affordable` drops charts that do not fit even one share
  (MRF, PAGEIND and similar).
- `afford.fno` (only for F&O stocks): the lot size of the nearest-month future, one lot's notional
  (lot x the stock's price) and an estimated futures margin (`futures_margin_pct`, 20) with
  `future_one_lot_fits`. It is a **hint**: the future trades at its own price, margin is the broker's call,
  and the premium of an option is not known here. For the real numbers send the user to
  `/trader-budget` (`size.py --fno STOCK ...`).
- Most stock futures do not fit Rs 50,000 of margin. Say that plainly, never "it is affordable".

Flags: `--min-price 50` (Rs) and `--min-volume` (daily 500,000 shares, orb 0),
`--or-minutes 15`, `--max-confirm 200` (orb stage 2),
`--now "2026-11-03 10:15"` (IST) to pin the clock, `--offline PATH`
to read saved Yahoo files, `--no-write`, `--show N`, `--json`. Exit code 0
when the scan found something, 1 when it found nothing or could not run (the
reason is one plain line).

## What it reads and writes

| file | what |
| --- | --- |
| `trader/universe.txt` | written by `universe`: one `SYMBOL\|Name` a line, read by `daily` and `orb` |
| `trader/watchlist.json` | written by `daily` and `orb`: `mode`, `as_of`, `universe`, `scanned`, `failed`, `hits[]`. trader-news and trader-entry read `hits[].symbol` |
| `trader/config.json` | read by `orb`: `no_entries_after` (default 15:00); by both scans: `max_total_capital_inr` (50000) and `futures_margin_pct` (20) for the `afford` note |
| `trader/scripmaster.json` | Angel One's scrip master (NFO futures and options rows): `universe --source fno` writes it, `--universe fno` and the F&O lot note read it |

## The universe

`universe` downloads one of NSE's constituent files from
archives.nseindia.com and keeps a row when, in this order:

1. Its series is `EQ`. Series BE and BZ are trade-for-trade (no intraday
   squaring off, so no day trading) and RR is REIT / InvIT units.
2. It is a plain NSE symbol: letters and digits, with an `&` or `-` inside it
   (`M&M`, `BAJAJ-AUTO`, `J&KBANK`).
3. It has an equity ISIN: 12 characters starting `INE` or `IN9`. NSE's own
   placeholder rows (a `DUMMY...` symbol with a `DUM...` ISIN) are dropped here.

`--source fno` is different: it reads Angel One's public scrip master
(`OpenAPIScripMaster.json`, saved to `trader/scripmaster.json`; `--refresh` downloads it again) and keeps the
names that have a stock future or option (`FUTSTK` or `OPTSTK` on the NFO). Index contracts are left out. Stock
F&O is monthly, so every name here has a monthly expiry. The universe line is `SYMBOL|F&O stock, lot N`. Some
networks block that host (a firewall page comes back instead of JSON): download the file in a browser
and pass it with `--master FILE`. Plain `--universe fno` on `daily` or `orb` does the same without writing
a universe file, from the saved master.

`--source nifty500` (the default) reads `ind_nifty500list.csv`, the 500 most
liquid names, and is the right list for day trading. `--source all` reads
`EQUITY_L.csv`, every listed equity, which includes many stocks that trade a
few thousand shares a day. On 2026-11-03: Nifty 500 gave 501 rows and kept 495
(3 RR, 2 BE, 1 placeholder); the full list gave 2,623 rows and kept 2,391
(199 BE, 33 BZ dropped).

## The daily scan (before the open)

Yahoo's spark endpoint returns closes for 20 symbols a request, so the Nifty
500 takes 25 requests. On 2026-11-04 that took 16 seconds with the polite pause
(0.3 s): 495 of 495 charts came back, 300 passed the liquidity filter, 104
matched a setup. Liquidity comes from the spark meta: last price at least
`--min-price` (Rs50) and last session's volume at least `--min-volume`
(500,000 shares). Run it before the open or after the close: during the
session the volume is the day's so far, and today's daily bar is left out
until 3:30 PM IST.

The setups are computed from daily closes only (spark has no highs or lows),
so they are close cousins of the reel's `refs/scan.py`, which used highs and
lows:

| setup | the rule on closes |
| --- | --- |
| `breakout_20d` | the last close is above every close of the 20 sessions before it |
| `bull_flag` | up more than 10 % over the 10 sessions before the last 5, then the last 5 closes inside a 5 % range |
| `reclaim_ma20` | the close before was under its 20-day average, the last close is above it |
| `oversold` | RSI 14 (Wilder) under 30 |
| `oversold_bounce` | RSI 14 was under 30 yesterday and today closed up |

A closing-high breakout fires more often than an intraday-high one (it only
needs the close to clear the old closes, not the old highs). Hits are listed
most traded first (price times volume, in rupees).

## The opening-range breakout scan (during the session)

The opening range is the first `--or-minutes` (15) of the session: the 9:15,
9:20 and 9:25 five-minute bars. A hit is the first completed 5-minute bar
to CLOSE above the range high, at that bar's close time. The first bar that can
break the range is 9:30, which closes at 9:35 AM, so the scan has nothing to
say before 9:35 AM IST.

1. Stage 1, every symbol: spark closes of today's 5-minute bars, 20 a
   request. A chart goes on only if a completed bar after the range closed at
   or above the highest close of the range. That is a necessary condition
   (the range high is at least every range close), so no breakout is lost.
2. Stage 2, each candidate: the v8 chart with real highs and lows, one
   request each. Range high = the highest high of the range bars, range low =
   the lowest low. On a strong morning most charts are candidates, so stage 2
   checks at most `--max-confirm` (200) of them, the most traded first (price
   times volume so far), and prints PARTIAL with the count it skipped.
   `--max-confirm 0` checks them all.

A chart is usable only when every 5-minute bar from 9:15 to the cutoff is
there; a missing bar means a halt or a thin stock. Null closes are dropped,
a bar off the 5-minute grid (the live tick, like 10:58:07) is dropped, and a
bar counts only once it is complete (start + 5 minutes). Before 9:35 AM IST, on
a weekend or an NSE holiday, after the 3:30 PM close, or after `no_entries_after`
(15:00 by default: an expired setup) it prints one plain line and writes
nothing.

## Data and limits

- Yahoo's chart and spark endpoints are free, unofficial and can lag. Bars are
  5-minute bars, bar by bar, never tick by tick. query2 first, query1 on a 429
  or 5xx, one retry after a 5-second wait on a 429. A few NSE charts come back
  with one bar missing (a null close near the end of the day); that chart is
  skipped for any cutoff that needs the bar.
- The scrip master is a public file from Angel One, not an exchange feed. Lot sizes change (NSE revises
  them) and the master is the source of truth only for the day you downloaded it: refresh it daily.
- Partial results are said as partial: "Fetched 480 of 495 charts (15
  failed or had no data)". Never round a partial scan up to "the whole market".
- NSE holidays for 2026 are in the code (NSE holiday-master API, read
  2026-11-03). The 2027 list is not published yet, so a 2027 holiday is not
  known. The Diwali Muhurat session and other special sessions are not modelled.
- A stock that was renamed, merged or delisted (TATAMOTORS after its demerger)
  comes back as "no data" and counts as failed.

## Steps

1. Once a week or so: `scan.py universe`.
2. Before the open (before 9:15 AM IST): `scan.py daily`. Tell the user the
   counts (fetched, liquid, scanned, hits) and the top few by setup.
3. After 9:35 AM IST (10:15 is the classic): `scan.py orb`. Tell the user how
   many usable charts broke their range and when, and that a later hit is
   closer to the price now.
4. The user picks one chart. Hand it on: `/trader-news TICKER` (what is moving
   it), then `/trader-entry TICKER` (the entry bar by bar). Never pick for them.

## Example: Tuesday 3 November 2026

A scan at 10:30 AM IST over 47 real NSE charts
(`tests/fixtures/trader-scanner/wall5m-2026-11-03.json.gz`, real Yahoo charts,
plus two symbols Yahoo has no data for):

```
python3 scan.py orb --offline wall5m-2026-11-03.json.gz --now "2026-11-03 10:30" --min-price 0
Opening-range breakout scan, Tue 2026-11-03 10:30 AM IST: 15-minute range (9:15 AM to 9:30 AM), 5-minute bars, Yahoo.
Fetched 47 of 49 charts (2 failed or had no data); 47 usable; 34 candidates, 34 confirmed with real highs and lows.
21 of 47 charts closed above their opening-range high by 10:30 AM:
    9:35 AM  EICHERMOT     Rs7,252.00  range 7,162.50 to 7,240.00  +0.17% over
  ...
   10:25 AM  SBIN            Rs...
```

EICHERMOT's range is the 9:15 to 9:25 bars, high 7,240.00 (the 9:25 bar), low
7,162.50 (the 9:15 bar); the 9:30 bar closed at 7,252.00, 0.17 % over the
high, at 9:35 AM. The user picks EICHERMOT and Claude hands it to
`/trader-news EICHERMOT`, then `/trader-entry EICHERMOT`.

The pre-market scan before that session (closes through Mon Nov 2) tags
RELIANCE a 20-day closing-high breakout (Rs1,300.00 against a best of
Rs1,218.00 in the 20 sessions before) and a reclaim of the 20-day average,
MARUTI a breakout (Rs11,672 over Rs11,625), TCS and HCLTECH bull flags, and
YESBANK oversold.

## Rules

- Say what was scanned: how many symbols, how many charts came back, how many
  were usable, and the time of the data.
- Say "matched a rule", never "a buy", "a winner" or "a good trade".
- Never print a P&L, a return or a profit figure.
- A hit is stale once the price has moved on. Re-run before acting on it.

## What it never does

It never places, sizes or checks an order, never says which stock to buy,
never calls data real time, and never promises that a setup works.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
