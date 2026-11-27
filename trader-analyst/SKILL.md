---
name: trader-analyst
description: >-
  The Earnings Analyst. Reads an Indian company's reported quarterly results
  from NSE (the XBRL file filed with each result) and sums up what changed:
  revenue, operating and net margins, net profit and diluted EPS, quarter by
  quarter, each against the same quarter a year earlier, with the last four
  quarters, in Rs crore with the Indian fiscal quarter (Q3 FY25). Also says
  when the next results board meeting is, so an option is not held through
  results by accident. Reads an earnings call transcript when you paste one,
  and takes numbers you type in when NSE does not answer. Use when the user
  says "how did Reliance's results look", "analyze the earnings", "what
  changed this quarter", "is revenue growing", "compare margins", "sum up the
  call", "does it report this week", "when are the results", or before trading
  a stock around its results.
argument-hint: "[symbols]"
---

# trader-analyst

Results move stocks more than anything else on the calendar, and the press
release is written to put the best number first. This skill reads the numbers
the company actually filed with NSE, lines them up quarter by quarter, and
says plainly what changed. For a trader it answers two questions before a
trade: what did the last result say, and is the next one inside this trade?

Tool in this folder (standard library Python, no keys):

```bash
python3 "${CLAUDE_SKILL_DIR}/facts.py" --help
```

## What it reads and writes

- Reads the list of a company's quarterly results filings from NSE
  (`https://www.nseindia.com/api/corporates-financial-results?...&period=Quarterly`)
  and, for each quarter, the XBRL file linked in it
  (`https://nsearchives.nseindia.com/corporate/xbrl/...`). It takes the
  three-month figures from the file: revenue from operations (banks: total
  income), profit before tax, finance costs, other income, net profit
  (attributable to owners) and diluted EPS.
- Consolidated results when the newest quarter has them, otherwise
  standalone; `--standalone` forces standalone. The quarters it shows are all
  on that one basis.
- The next results date comes from NSE's board-meeting list and event
  calendar (`corporate-board-meetings`, `event-calendar`). It is shown under
  every report and on its own with `--results-date`.
- Writes `trader/metrics.json` with `--metrics`: one row per company (last
  four quarters' revenue, net profit and EPS, the latest margins and growth),
  for your notes or a spreadsheet. `metrics.example.json` in this folder is a
  replay of TCS and HDFC Bank from NSE data saved in the tests (quarter ending
  31 Dec 2024).
- Earnings calls: the tool does not fetch transcripts. If the user pastes one
  (or the company's investor page has it), read it and sum up what management
  said changed: guidance, margins, demand, anything they declined to answer.

NSE is not an official feed for scripts. It often answers 403 or stalls, and
the tool does not try to get around that; it says so and stops. Two ways on:

- Read the result by hand at
  `https://www.nseindia.com/companies-listing/corporate-filings-financial-results`
  and type the quarters into a CSV (`quarter_end,revenue,operating_profit,
  net_profit,eps`, money in Rs crore, EPS in Rs; operating_profit and eps may
  be empty), then `facts.py --csv my-quarters.csv --name "My Co"`. The same
  table and "what changed" lines come out.
- Try again later: when NSE does answer, it answers in under a second.

No other free source worked from the test machine: BSE's API answered 403 and
Yahoo's fundamentals endpoint answered 429. SIP, mutual fund and bond data are
not here.

## The rules

- **Filed numbers first.** The table comes from the XBRL the company filed.
  Use the press release and the results note for context (guidance, segment
  colour), and say which numbers came from where.
- **Compare like with like.** Growth is against the same quarter a year
  earlier. Quarter-on-quarter changes are shown, but many businesses are
  seasonal (a festive quarter is always the biggest for autos and consumer
  names).
- **Know what the margins are.** Operating margin is profit before tax plus
  finance costs minus other income, as a share of revenue from operations. For
  a bank it is operating profit before provisions over total income. There is
  no gross margin: Indian results are not filed with a cost of goods line.
  Margins can be blank for formats the tool does not read; blank, not zero.
- **Say when the data lags.** If the newest quarter NSE returned ended more
  than about 135 days ago, the tool prints a NOTE with the link: a newer
  result may exist, read it before summarising. When this was tested on
  2026-11-04, NSE's list for TCS, Reliance and HDFC Bank stopped at the
  December 2024 quarter, so treat the first run on any company with this
  check in mind.
- **Flag one-offs.** An exceptional item in the quarter is shown in rupees;
  net profit is then not a clean read of the business.
- **Say what is unaudited.** Quarterly results are usually unaudited (limited
  review); the tool says so when the filing says so.
- **A typed or missing quarter is not guessed.** An old filing in a layout the
  tool cannot read is listed as a NOTE and its quarter is left out, so a
  growth figure can show `-`.

## Steps

1. Run it for the companies in question (or the symbols on
   `trader/watchlist.json`):

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/facts.py" RELIANCE
   python3 "${CLAUDE_SKILL_DIR}/facts.py" TCS INFY HDFCBANK --metrics trader/metrics.json
   python3 "${CLAUDE_SKILL_DIR}/facts.py" RELIANCE TCS --results-date
   ```

   `--quarters 8` shows two years (it reads four more quarters for the growth
   figures), `--json` everything machine-readable, `--no-calendar` skips the
   next-results lookup.
2. Open the latest results press release and the results note on NSE when the
   numbers need context, and read them.
3. Write the summary: one line on the quarter (revenue, EPS, growth), one on
   margins, one on anything unusual (a one-off, a missing quarter, data that
   lags), and the links. Plain words, real numbers, no adjectives the numbers
   do not support.
4. If the next results fall inside the planned trade, say it before
   `/trader-exit` sets the stop: a stop does not protect against a gap, and an
   option bought before results can lose value after them even when the stock
   moves the right way (the implied volatility falls once the news is out).
   For a swing option trade, results inside the holding period are a reason
   to skip the setup or choose an expiry and size you can lose entirely.

## Example

Replay of NSE data saved in the tests, `facts.py TCS` as of January 2025: the
quarter ending 2024-12-31 (Q3 FY25) shows revenue Rs 63,973 crore, +5.6%
against a year earlier, net profit Rs 12,380 crore, diluted EPS Rs 34.21
(+12.9%), operating margin 24.5% and net margin 19.4%; the last four quarters
add up to Rs 2,52,082 crore of revenue and EPS Rs 134.78. HDFC Bank's total
income for the same quarter was Rs 1,12,194 crore, with the bank format note.

`facts.py RELIANCE --results-date` (tests, dated 2026-10-28) answered "next
results board meeting 2026-10-30 (in 2 days)  REPORTS THIS WEEK", quoting
NSE's notice for the half-yearly results. After the meeting it says no
upcoming meeting is shown and gives the last one's date. That is not proof the
next result is far off: companies announce the date shortly before.

## What it never does

- Never says a stock is cheap, expensive, a buy or a sell. It reports what
  the company filed.
- Never invents a number the filings do not have, or estimates a quarter it
  cannot read.
- Never gets around NSE blocking it, and stays well under one request a
  second.

## Safety

Education and tooling, not financial advice. This skill only reads filings.
Nothing places an order except `/trader-broker`, after `/trader-risk` passes
and the user types an explicit yes for that order.
