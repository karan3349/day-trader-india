---
name: trader-news
description: >-
  News Monitor. Tracks breaking news on every Indian stock you watch and flags
  what moves it: Yahoo Finance headlines per NSE ticker, each company's
  corporate announcements on NSE (financial results, board meetings,
  dividends, acquisitions, insider and takeover disclosures, director and KMP
  changes, SEBI Regulation 30 events) and how far each stock is from
  yesterday's close. Shows only what is new since the last check, newest
  first, in Indian Standard Time, tags each item (earnings, board, capital,
  deal, insider, people, regulatory, halt, macro...) and never repeats one.
  Use when the user says "any news on RELIANCE", "why is this moving", "what's
  the news on my watchlist", "morning briefing", "pre-market news", "monitor
  the news", "did anything break", "check the announcements", or after
  /trader-scanner finds setups.
argument-hint: "[tickers]"
---

# trader-news

A chart can look perfect and still be about to gap on a results date, a
circuit filter or a SEBI order. Before a setup becomes a trade, this skill
reads the two feeds that carry those first, for every stock on the watchlist,
and tells you only what is new. It also prints how far each stock has moved
today, so a headline and a move sit side by side.

Tool in this folder (standard library Python, no keys):

```bash
python3 "${CLAUDE_SKILL_DIR}/news.py"                         # watchlist + plan + portfolio
python3 "${CLAUDE_SKILL_DIR}/news.py" --tickers RELIANCE TCS --hours 12
python3 "${CLAUDE_SKILL_DIR}/news.py" --no-filings --json
```

Tickers are NSE symbols as you type them: `RELIANCE`, `M&M`, `BAJAJ-AUTO`.
`RELIANCE.NS` means the same stock; a `.BO` ticker gets headlines and a price
line but no NSE announcements.

## What it reads and writes

| file / feed | what |
| --- | --- |
| `--tickers`, else `trader/watchlist.json` | the scanner's hits (trader-scanner) |
| `trader/plan.json` | the trade you are planning (trader-exit) |
| `trader/portfolio.json` | what you hold |
| Yahoo Finance headline RSS | `https://feeds.finance.yahoo.com/rss/2.0/headline?s=RELIANCE.NS&region=IN&lang=en-IN` |
| Yahoo Finance chart endpoint | the last price against yesterday's close (unofficial, can lag) |
| NSE corporate announcements | `https://www.nseindia.com/api/corporate-announcements?index=equities&symbol=RELIANCE&from_date=...&to_date=...`; skipped with `--no-filings` |
| `trader/state/news.json` | what has been shown (kept 30 days) |

NSE is not an official data feed for scripts. It sets cookies from its home
page and often answers 403 or simply stalls. The tool does not try to get
around that: the announcements part is skipped with one note and the headlines
still run. The same list is on
`https://www.nseindia.com/companies-listing/corporate-filings-announcements`,
so when the note appears, read it there. Yahoo's RSS also rate-limits (HTTP
429); then there are no headlines either, and the note says so.

## The rules

- **Headlines are leads, not facts.** Before telling the user something
  happened, open the story or the announcement and read it. Quote the source
  and link it. Never summarise a paywalled story you could not read: say so.
- **Announcements beat headlines.** If an NSE announcement and a headline
  disagree, the announcement is what the company told the exchange.
- **Say what it touches.** Every item lists the tickers it touches and its
  tags: earnings, board, capital, deal, insider, sast, trading window, people,
  regulatory, risk, analyst, legal, halt, macro. Announcements marked `!` are
  the kinds that can move a stock on the day: financial results and board
  meeting outcomes, acquisitions and schemes of arrangement, buybacks and
  dividends, credit ratings, director and key managerial changes, SEBI or
  exchange actions, fraud, default, insolvency, delisting and fund raising.
- **Routine paperwork is dropped.** Lost share certificates, newspaper
  copies, ESOP allotments and compliance certificates do not show.
- **MOVING** marks a stock 3 % or more from yesterday's close (`--move-pct`).
  A move with no headline is worth saying out loud too. Circuit and price
  band news (halt tag) matters more in India than in most markets: a stock
  locked at its band cannot be exited.
- **No predictions.** Report what was published and how far the price is from
  yesterday's close. Never say what the stock will do next.

## Steps

1. Run the check: `python3 "${CLAUDE_SKILL_DIR}/news.py"`. Exit code 1 means
   nothing new. `--all` shows items already seen, `--json` gives everything
   machine readable, `--dry-run` leaves the state alone.
2. Read the items that matter: every `!` announcement, anything tagged
   earnings, board, halt, regulatory or risk, and every MOVING ticker first.
3. Write a short brief, per ticker: what happened, the source and link, the
   move, and one line on why it matters to the setup (for example "the board
   meets on results this week: an overnight gap can jump past any stop, and an
   option bought before results can lose value after them even if the stock
   moves your way").
4. If a story changes the picture, say so before `/trader-entry` and
   `/trader-exit`: a results date inside the trade, a halt, a fund raise.
   Never act on a headline alone. `/trader-analyst` has a `--results-date`
   lookup for the next results meeting.

During the session: `/loop 15m /trader-news`, or a scheduled task each
morning before the 09:15 open.

## Example

Wednesday 2026-11-04, 10:09 IST, a live run for RELIANCE and TCS prints the
price lines first: `RELIANCE 1,310.00 +0.16% vs yesterday's close 1,307.90 at
10:09 IST` and `TCS 2,477.30 -0.87% vs yesterday's close 2,499.10`. On that
run NSE did not answer (the note said so) and Yahoo had no headlines for the
window, so the brief said exactly that: no news found, announcements not
checked, here is the link to read them by hand. Reliance's announcements list
on NSE showed an investor presentation on 30 Oct and a conference call
update on 31 Oct and 1 Nov, which the brief would quote with their links when
the tool can reach NSE. When a ticker has no news, say so rather than padding
the brief.

## What it never does

- Never invents or embellishes a story, a quote or a number.
- Never trades on news, and never tells the user to buy or sell because of a
  headline.
- Never hammers a server: one request per feed per ticker, a pause between
  calls, and it stops asking NSE after the first failure in a run.

## Safety

Education and tooling, not financial advice. This skill only reads and
reports. Nothing places an order except `/trader-broker`, after
`/trader-risk` passes and the user types an explicit yes for that order.
