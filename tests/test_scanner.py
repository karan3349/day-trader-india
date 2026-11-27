import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
import urllib.error
import urllib.parse
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX

scan = load("trader-scanner", "scan")

SDIR = os.path.join(FIX, "trader-scanner")
WALL = os.path.join(SDIR, "wall5m-2026-11-03.json.gz")        # 47 real 5-min NSE charts + 2 "no data", Tue Nov 3 2026
DAILY = os.path.join(SDIR, "daily-spark-2026-11-03.json")     # 47 real daily charts as one spark answer
LIVE = os.path.join(SDIR, "spark-3mo-2026-11-03.json")        # a real 20-symbol spark answer (19 came back)
SYMDIR = os.path.join(SDIR, "symdir")                         # trimmed ind_nifty500list.csv and EQUITY_L.csv of Nov 3
SPARK5 = os.path.join(SDIR, "spark-5m-2026-11-03.json")       # real 5-minute spark answer, same day
# a sample scrip master in Angel One's documented schema (NOT downloaded: the real file was blocked when this was
# written); RELIANCE, SBIN, TCS, INFY and TATASTEEL stock F&O, a NIFTY and a BANKNIFTY contract, one cash row
MASTER = os.path.join(FIX, "trader-budget", "scripmaster-sample.json")
DT = datetime.datetime
D = datetime.date
FIRST20 = ["RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "BHARTIARTL", "ITC", "LT", "AXISBANK",
           "KOTAKBANK", "HINDUNILVR", "BAJFINANCE", "MARUTI", "M&M", "TATAMOTORS", "TATASTEEL", "SUNPHARMA",
           "WIPRO", "HCLTECH"]


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = scan.main(argv)
    return code, out.getvalue(), err.getvalue()


def ts(ist_text):
    """IST wall-clock text -> unix seconds."""
    utc = scan.ist_to_utc(DT.strptime(ist_text, "%Y-%m-%d %H:%M:%S" if ist_text.count(":") == 2
                                      else "%Y-%m-%d %H:%M"))
    return int((utc - DT(1970, 1, 1)).total_seconds())


def bars_series(day, closes, highs=None, lows=None, start="09:15", extra=None):
    """A v8-like series of 5-min bars from `start` on `day` (YYYY-MM-DD)."""
    t0 = DT.strptime(day + " " + start, "%Y-%m-%d %H:%M")
    t = [ts((t0 + datetime.timedelta(minutes=5 * i)).strftime("%Y-%m-%d %H:%M")) for i in range(len(closes))]
    s = {"t": t, "c": list(closes), "h": list(highs or [c + 0.1 if c is not None else None for c in closes]),
         "l": list(lows or [c - 0.1 if c is not None else None for c in closes]), "o": None,
         "v": [1000] * len(closes), "meta": {}}
    for when, c in (extra or []):
        s["t"].append(ts(when))
        for k in ("c", "h", "l"):
            s[k].append(c)
        s["v"].append(10)
    return s


def bare(hit):
    """A watchlist hit without its Rs 50,000 "afford" note."""
    return {k: v for k, v in hit.items() if k != "afford"}


def read_text(name):
    with open(os.path.join(SYMDIR, name), encoding="utf-8-sig") as fh:
        return fh.read()


class Universe(unittest.TestCase):
    def test_the_nifty500_list(self):
        kept, counts = scan.build_universe(read_text("ind_nifty500list.csv"))
        self.assertEqual([s for s, _ in kept],
                         ["ABB", "BAJAJ-AUTO", "HDFCBANK", "INFY", "J&KBANK", "M&M", "RELIANCE", "TCS"])
        self.assertEqual(counts, {"rows": 10, "keep": 8, "series RR (REIT / InvIT units)": 1,
                                  "series BE (trade for trade)": 1})
        self.assertEqual(dict(kept)["M&M"], "Mahindra & Mahindra Ltd.")

    def test_the_full_nse_list(self):
        kept, counts = scan.build_universe(read_text("EQUITY_L.csv"))
        self.assertEqual([s for s, _ in kept], ["BAJAJ-AUTO", "JISLDVREQS", "M&M", "RELIANCE", "SBIN", "TCS"])
        self.assertEqual(counts["rows"], 11)
        self.assertEqual(counts["series BE (trade for trade)"], 3)    # the header pads " SERIES" with a space
        self.assertEqual(counts["series BZ (trade for trade)"], 2)
        self.assertEqual(dict(kept)["RELIANCE"], "Reliance Industries Limited")

    def test_one_case_per_rule(self):
        def row(symbol, series="EQ", isin="INE002A01018"):
            return {"symbol": symbol, "name": "X", "series": series, "isin": isin}
        cases = [
            (row("TCS", "BE"), "series BE (trade for trade)"),         # 1. trade for trade: no intraday
            (row("HFCL", "BZ"), "series BZ (trade for trade)"),
            (row("BAGMANE", "RR"), "series RR (REIT / InvIT units)"),
            (row("XYZ", "N1"), "series N1"),                           # 1. any other series
            (row("TCS", ""), "series unknown"),
            (row("TCS LTD"), "not a plain symbol"),                    # 2. spaces, odd characters
            (row("-TCS"), "not a plain symbol"),
            (row("tcs$"), "not a plain symbol"),
            (row("TCS", isin="US0378331005"), "not an equity ISIN"),   # 3. not an Indian equity
            (row("TCS", isin=""), "not an equity ISIN"),
            (row("TCS"), "keep"),
            (row("M&M"), "keep"), (row("BAJAJ-AUTO"), "keep"), (row("3MINDIA", isin="INE470A01017"), "keep"),
            (row("JISLDVREQS", isin="IN9175A01010"), "keep"),
        ]
        for r, want in cases:
            self.assertEqual(scan.classify(r), want, r)

    def test_not_a_symbol_file(self):
        with self.assertRaises(scan.ScanError):
            scan.build_universe("<html>maintenance</html>")
        with self.assertRaises(scan.ScanError):
            scan.build_universe("a,b,c\n1,2,3\n")

    def test_a_bom_and_crlf_are_fine(self):
        text = "﻿Company Name,Industry,Symbol,Series,ISIN Code\r\nTata Consultancy Services Ltd.,IT,TCS,EQ,INE467B01029\r\n"
        kept, _ = scan.build_universe(text)
        self.assertEqual(kept, [("TCS", "Tata Consultancy Services Ltd.")])


class Time(unittest.TestCase):
    def test_ist_clock(self):
        self.assertEqual(scan.to_ist(DT(2026, 11, 3, 4, 45)), DT(2026, 11, 3, 10, 15))   # no daylight time, ever
        self.assertEqual(scan.to_ist(DT(2026, 7, 1, 4, 45)), DT(2026, 7, 1, 10, 15))
        self.assertEqual(scan.ts_to_ist(ts("2026-11-03 09:15")), DT(2026, 11, 3, 9, 15))
        self.assertEqual(scan.ts_to_ist(1793677500), DT(2026, 11, 3, 9, 15))           # a real first bar (03:45 UTC)
        self.assertEqual(scan.parse_now("2026-11-03 10:15"), DT(2026, 11, 3, 4, 45))
        self.assertEqual(scan.parse_now("2026-11-03T04:45:00Z"), DT(2026, 11, 3, 4, 45))
        self.assertEqual(scan.parse_now("2026-11-03T10:15:00+05:30"), DT(2026, 11, 3, 4, 45))
        self.assertEqual(scan.clock_label(DT(2026, 11, 3, 10, 15)), "10:15 AM")
        self.assertEqual(scan.clock_label(datetime.time(15, 30)), "3:30 PM")
        with self.assertRaises(scan.ScanError):
            scan.parse_now("tomorrow")
        with self.assertRaises(scan.ScanError):
            scan.parse_hhmm("25:00")

    def test_session_and_calendar(self):
        self.assertEqual(scan.session(D(2026, 11, 3)), (datetime.time(9, 15), datetime.time(15, 30)))
        self.assertIsNone(scan.session(D(2026, 11, 7)))                                  # Saturday
        self.assertEqual(scan.trading_day(D(2026, 11, 10)), (False, "NSE holiday: Diwali-Balipratipada"))
        self.assertEqual(scan.trading_day(D(2026, 10, 20)), (False, "NSE holiday: Dussehra"))
        self.assertEqual(scan.trading_day(D(2026, 11, 8)), (False, "weekend"))
        self.assertEqual(scan.trading_day(D(2026, 11, 4)), (True, ""))
        self.assertEqual(len(scan.NSE_HOLIDAYS), 16)
        self.assertTrue(all(D.fromisoformat(d).weekday() < 5 for d in scan.NSE_HOLIDAYS))


class Spark(unittest.TestCase):
    def test_a_real_spark_answer(self):
        with open(LIVE, encoding="utf-8") as fh:
            text = fh.read()
        wanted = {scan.to_yahoo(s): s for s in FIRST20}
        data = scan.parse_spark(text, wanted)
        self.assertEqual(len(data), 19)            # 20 asked; Yahoo silently drops TATAMOTORS (no longer listed)
        self.assertNotIn("TATAMOTORS", data)
        self.assertIn("M&M", data)                 # M&M.NS comes back as ours
        t = data["TCS"]
        self.assertEqual(len(t["t"]), 63)
        self.assertIsNone(t["h"])                  # spark is closes only
        self.assertEqual(t["c"][-1], 2499.1)
        self.assertEqual(t["meta"]["regularMarketVolume"], 3485800)
        self.assertEqual(t["meta"]["currency"], "INR")
        self.assertEqual(data["M&M"]["meta"]["regularMarketPrice"], 2908.0)
        self.assertEqual(sorted(scan.parse_spark(text))[:2], ["AXISBANK", "BAJFINANCE"])   # no map: .NS is dropped
        closes = scan.daily_closes(t, scan.parse_now("2026-11-04 08:00"))
        self.assertEqual(closes[-1], (D(2026, 11, 3), 2499.1))
        # the same answer read during Monday's session: Monday's bar is still in progress, Tuesday's is in the future
        closes = scan.daily_closes(t, scan.parse_now("2026-11-02 12:00"))
        self.assertEqual(closes[-1][0], D(2026, 10, 30))

    def test_spark_errors(self):
        too_many = '{"spark":{"result":null,"error":{"code":"Bad Request",' \
                   '"description":"Number of symbols needs to be less than or equal to 20"}}}'
        with self.assertRaises(scan.ScanError) as cm:
            scan.parse_spark(too_many)
        self.assertIn("less than or equal to 20", str(cm.exception))
        self.assertEqual(scan.parse_spark('{"spark":{"result":[],"error":null}}'), {})
        with self.assertRaises(scan.ScanError):
            scan.parse_spark('{"chart":{}}')

    def test_urls(self):
        self.assertEqual(scan.to_yahoo("tcs"), "TCS.NS")
        self.assertEqual(scan.to_yahoo("BAJAJ-AUTO"), "BAJAJ-AUTO.NS")      # the hyphen stays, a dot is never swapped
        self.assertEqual(scan.to_yahoo("RELIANCE.NS"), "RELIANCE.NS")
        self.assertEqual(scan.to_yahoo("500325.bo"), "500325.BO")
        self.assertEqual(scan.from_yahoo("M&M.NS"), "M&M")
        self.assertEqual(scan.from_yahoo("500325.BO"), "500325.BO")
        self.assertEqual(scan.spark_path(["M&M", "tcs"], "3mo", "1d"),
                         "/v7/finance/spark?symbols=M%26M.NS,TCS.NS&range=3mo&interval=1d")
        self.assertEqual(scan.chart_path("RELIANCE", "1d", "5m"), "/v8/finance/chart/RELIANCE.NS?range=1d&interval=5m")
        self.assertEqual(scan.chart_path("M&M", "5d", "5m"), "/v8/finance/chart/M%26M.NS?range=5d&interval=5m")


class Network(unittest.TestCase):
    """429s and 5xx without the network."""

    def setUp(self):
        self.calls, self.sleeps = [], []
        self._get, self._sleep = scan.http_get, scan.SLEEP
        scan.SLEEP = self.sleeps.append
        with open(LIVE, encoding="utf-8") as fh:
            self.body = fh.read()

    def tearDown(self):
        scan.http_get, scan.SLEEP = self._get, self._sleep

    def answers(self, codes):
        codes = list(codes)

        def fake(url, timeout=20):
            self.calls.append(url.split("/v")[0])
            code = codes.pop(0) if codes else 200
            if code != 200:
                raise urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(b""))
            return self.body
        scan.http_get = fake

    def test_429_falls_back_then_waits_once(self):
        self.answers([429, 429, 200])
        text = scan.yahoo_get("/v7/finance/spark?symbols=TCS.NS&range=3mo&interval=1d")
        self.assertEqual(text, self.body)
        self.assertEqual(self.calls, ["https://query2.finance.yahoo.com", "https://query1.finance.yahoo.com",
                                      "https://query2.finance.yahoo.com"])
        self.assertEqual(self.sleeps, [scan.BACKOFF])

    def test_5xx_goes_to_query1_without_waiting(self):
        self.answers([503, 200])
        scan.yahoo_get("/v8/finance/chart/TCS.NS?range=1d&interval=5m")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.sleeps, [])

    def test_429_for_good_is_reported_as_partial(self):
        self.answers([200] + [429] * 10)
        syms = FIRST20 + ["X%02d" % i for i in range(20)]
        data, failed = scan.fetch_spark(syms, "3mo", "1d", 0.3)
        self.assertEqual(len(data), 19)
        self.assertEqual(failed["TATAMOTORS"], "no data from Yahoo")
        self.assertEqual(len(failed), 21)
        self.assertIn("HTTP 429", failed["X00"])
        self.assertEqual(self.sleeps, [0.3, scan.BACKOFF])  # a pause between batches, one backoff
        hits, counts, _ = scan.scan_daily(data, syms, scan.parse_now("2026-11-04 08:00"), 50, 500000)
        self.assertEqual(counts["requested"], 40)
        self.assertEqual(counts["fetched"], 19)

    def test_a_404_is_final(self):
        self.answers([404])
        with self.assertRaises(scan.ScanError):
            scan.yahoo_get("/v8/finance/chart/NOPE.NS?range=1d&interval=5m")
        self.assertEqual(len(self.calls), 1)


class Daily(unittest.TestCase):
    # Hand-checked from the closes: through Mon Nov 2 2026 (Tuesday's bar is dropped before 3:30 PM).
    EXPECT = {
        "RELIANCE": ["breakout_20d", "reclaim_ma20"], "BHARTIARTL": ["breakout_20d"], "SBIN": ["breakout_20d"],
        "M&M": ["reclaim_ma20"], "TCS": ["bull_flag"], "LT": ["breakout_20d"], "BAJFINANCE": ["reclaim_ma20"],
        "COALINDIA": ["reclaim_ma20"], "ASIANPAINT": ["reclaim_ma20"],
        "MARUTI": ["breakout_20d"],           # 11672 > 11625, the best close of the 20 before
        "NESTLEIND": ["oversold_bounce"], "HINDALCO": ["reclaim_ma20"], "APOLLOHOSP": ["breakout_20d"],
        "ULTRACEMCO": ["breakout_20d"], "JSWSTEEL": ["breakout_20d"], "HCLTECH": ["breakout_20d", "bull_flag"],
        "HINDUNILVR": ["breakout_20d"], "ONGC": ["breakout_20d"], "TATASTEEL": ["reclaim_ma20"],
        "POWERGRID": ["breakout_20d"], "TECHM": ["bull_flag"], "NTPC": ["breakout_20d"],
        "YESBANK": ["oversold", "oversold_bounce"], "CIPLA": ["breakout_20d"], "SUZLON": ["oversold_bounce"],
        "GRASIM": ["breakout_20d"], "BPCL": ["reclaim_ma20"],
    }

    def setUp(self):
        self.data, self.errors = scan.load_offline(DAILY)
        self.syms = sorted(self.data)

    def test_setups_before_the_open(self):
        self.assertEqual(len(self.syms), 47)
        hits, counts, last = scan.scan_daily(self.data, self.syms, scan.parse_now("2026-11-03 09:00"), 0, 0)
        self.assertEqual({h["symbol"]: h["setups"] for h in hits}, self.EXPECT)
        self.assertEqual(last, D(2026, 11, 2))
        self.assertEqual(counts, {"requested": 47, "fetched": 47, "illiquid": 0, "short": 0, "scanned": 47,
                                  "hits": 27})
        maruti = [h for h in hits if h["symbol"] == "MARUTI"][0]
        self.assertEqual((maruti["price"], maruti["rsi"], maruti["close_date"], maruti["volume"]),
                         (11672.0, 50.7, "2026-11-02", 363540))

    def test_after_the_close_the_new_bar_counts(self):
        hits, _, last = scan.scan_daily(self.data, self.syms, scan.parse_now("2026-11-03 15:30"), 0, 0)
        self.assertEqual(last, D(2026, 11, 3))
        self.assertEqual(len(hits), 21)
        found = {h["symbol"]: h["setups"] for h in hits}
        self.assertEqual(found["YESBANK"], ["oversold"])
        self.assertEqual(found["HDFCBANK"], ["reclaim_ma20"])

    def test_the_in_progress_bar_is_dropped(self):
        before = scan.scan_daily(self.data, self.syms, scan.parse_now("2026-11-03 09:00"), 0, 0)
        during = scan.scan_daily(self.data, self.syms, scan.parse_now("2026-11-03 12:00"), 0, 0)
        self.assertEqual(before, during)
        bars = scan.daily_closes(self.data["TCS"], scan.parse_now("2026-11-03 15:29"))
        self.assertEqual(bars[-1], (D(2026, 11, 2), 2501.7))
        bars = scan.daily_closes(self.data["TCS"], scan.parse_now("2026-11-03 15:30"))
        self.assertEqual(bars[-1], (D(2026, 11, 3), 2499.1))

    def test_a_holiday_bar_is_complete_all_day(self):
        # no session on Diwali-Balipratipada (Nov 10): a bar dated that day is never "in progress"
        s = {"t": [ts("2026-11-06 09:15"), ts("2026-11-10 09:15")], "c": [10.0, 11.0], "meta": {}}
        self.assertEqual(len(scan.daily_closes(s, scan.parse_now("2026-11-10 09:00"))), 2)

    def test_liquidity_filter(self):
        hits, counts, _ = scan.scan_daily(self.data, self.syms, scan.parse_now("2026-11-03 10:50"), 50, 500000)
        self.assertEqual(sorted(h["symbol"] for h in hits),
                         ["ASIANPAINT", "BAJFINANCE", "BHARTIARTL", "BPCL", "CIPLA", "COALINDIA", "GRASIM", "HCLTECH",
                          "HINDALCO", "HINDUNILVR", "JSWSTEEL", "LT", "M&M", "NESTLEIND", "NTPC", "ONGC",
                          "POWERGRID", "RELIANCE", "SBIN", "TATASTEEL", "TCS", "TECHM"])
        # under Rs50: IDEA 12.26, YESBANK, SUZLON, IRFC, ...; under 500,000 shares: MARUTI (363,540), ...
        self.assertEqual(counts["illiquid"], 8)
        self.assertEqual(counts["scanned"], 39)
        self.assertNotIn("MARUTI", [h["symbol"] for h in hits])
        self.assertNotIn("YESBANK", [h["symbol"] for h in hits])

    def test_short_and_empty_charts(self):
        s = {"t": [ts("2026-10-%02d 09:15" % d) for d in range(1, 11)], "c": [100.0] * 10,
             "meta": {"regularMarketPrice": 100, "regularMarketVolume": 5000000}}
        hits, counts, last = scan.scan_daily({"X": s, "E": {"t": [], "c": [], "meta": {}}}, ["X", "E", "GONE"],
                                             scan.parse_now("2026-11-04 09:00"), 50, 500000)
        self.assertEqual(hits, [])
        self.assertEqual((counts["fetched"], counts["short"], counts["illiquid"], counts["scanned"]), (2, 1, 1, 0))
        self.assertIsNone(last)

    def test_rsi_matches_the_reel_math(self):
        self.assertIsNone(scan.rsi([1.0] * 10))
        self.assertEqual(scan.rsi([float(x) for x in range(1, 40)]), 100.0)
        closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61,
                  46.28, 46.28]
        self.assertAlmostEqual(scan.rsi(closes), 70.46, places=1)  # Wilder's textbook example


class Orb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.errors = scan.load_offline(WALL)
        cls.syms = sorted(set(cls.data) | set(cls.errors))

    def scan_at(self, now, min_price=0, syms=None, or_minutes=15):
        day, cutoff = scan.orb_window(scan.parse_now(now), None, or_minutes, datetime.time(15, 0))
        return scan.scan_orb(self.data, syms or self.syms, day, cutoff, or_minutes, min_price, 0)

    def test_the_scan_at_1030(self):
        hits, counts, failed = self.scan_at("2026-11-03 10:30")
        self.assertEqual(len(self.syms), 49)
        self.assertEqual(counts["scanned"], 47)           # usable charts
        self.assertEqual(len(hits), 21)
        self.assertEqual(self.errors, {"TATAMOTORS": "no data for TATAMOTORS: No data found, symbol may be delisted",
                                       "NOSUCHSTK": "no data for NOSUCHSTK: No data found, symbol may be delisted"})
        self.assertEqual(counts["unusable"], 0)
        # range 9:15 to 9:25: highs 7239.5, 7214, 7240; the 9:30 bar closed 7252 (checked by hand on the raw bars)
        self.assertEqual(hits[0], {"symbol": "EICHERMOT", "setups": ["orb"], "price": 7252.0, "at": "9:35 AM",
                                   "bar_start": "09:30", "bar_index": 3, "or_high": 7240.0, "or_low": 7162.5,
                                   "pct_over": 0.17})
        hul = [h for h in hits if h["symbol"] == "HINDUNILVR"][0]
        self.assertEqual(hul, {"symbol": "HINDUNILVR", "setups": ["orb"], "price": 1936.8, "at": "9:45 AM",
                               "bar_start": "09:40", "bar_index": 5, "or_high": 1936.2, "or_low": 1910.3,
                               "pct_over": 0.03})
        self.assertEqual([h["symbol"] for h in hits if h["at"] == "9:35 AM"],
                         ["EICHERMOT", "HCLTECH", "HDFCBANK", "JSWSTEEL", "NTPC"])   # sorted by time, then symbol
        self.assertEqual(hits[-1]["symbol"], "SBIN")
        self.assertEqual(hits[-1]["at"], "10:25 AM")
        mins = [scan.parse_hhmm(h["at"][:-3]).hour % 12 * 60 + scan.parse_hhmm(h["at"][:-3]).minute for h in hits]
        self.assertEqual(mins, sorted(mins))

    def test_earlier_cut_finds_fewer(self):
        hits, counts, _ = self.scan_at("2026-11-03 10:00")
        self.assertEqual((len(hits), counts["candidates"]), (12, 29))

    def test_price_floor(self):
        hits, counts, _ = self.scan_at("2026-11-03 10:30", min_price=500)
        self.assertEqual(len(hits), 17)                    # NTPC, KOTAKBANK, ONGC and IDEA are under Rs500
        self.assertEqual(counts["illiquid"], 15)
        self.assertNotIn("IDEA", [h["symbol"] for h in hits])

    def test_in_progress_bar_and_no_breakout_yet(self):
        hits, _, _ = self.scan_at("2026-11-03 09:44", syms=["HINDUNILVR"])
        self.assertEqual(hits, [])                         # the 9:40 bar is not done until 9:45
        hits, _, _ = self.scan_at("2026-11-03 09:45", syms=["HINDUNILVR"])
        self.assertEqual(hits[0]["at"], "9:45 AM")

    def test_the_live_tick_is_dropped(self):
        s = bars_series("2026-11-03", [100, 101, 100.5, 102, 103, 104, 105, 106], extra=[("2026-11-03 09:58:07", 99.0)])
        self.assertEqual(scan.ts_to_ist(s["t"][-1]), DT(2026, 11, 3, 9, 58, 7))     # off the grid
        bars = scan.session_bars(s, D(2026, 11, 3), DT(2026, 11, 3, 9, 59))
        self.assertEqual(len(bars), 8)                     # 9:15 to 9:50; 9:55 would be in progress, the tick dropped
        self.assertTrue(scan.usable(bars, D(2026, 11, 3), DT(2026, 11, 3, 9, 59), 3))
        s["t"].pop(7), s["c"].pop(7), s["h"].pop(7), s["l"].pop(7), s["v"].pop(7)
        bars = scan.session_bars(s, D(2026, 11, 3), DT(2026, 11, 3, 9, 59))
        self.assertEqual(len(bars), 7)

    def test_stage_one_is_a_necessary_condition(self):
        day, cut = D(2026, 11, 3), DT(2026, 11, 3, 10, 30)
        for sym, s in self.data.items():
            bars = scan.session_bars(s, day, cut)
            if scan.usable(bars, day, cut, 3) and scan.orb_hit(bars, 3):
                self.assertTrue(scan.orb_candidate(bars, 3), sym)

    def test_confirm_uses_the_v8_highs(self):
        spark_like = {k: dict(v, h=None, l=None) for k, v in self.data.items()}  # closes only, like spark
        asked = []

        def confirm(sym):
            asked.append(sym)
            return self.data[sym]
        hits, counts, failed = scan.scan_orb(spark_like, self.syms, D(2026, 11, 3), DT(2026, 11, 3, 10, 30), 15,
                                             0, 0, confirm)
        self.assertEqual(len(hits), 21)
        self.assertEqual(counts["candidates"], len(asked))
        self.assertLess(len(asked), 47)                    # stage 1 skipped the charts that never rose

        def broken(sym):
            raise scan.ScanError("Yahoo answered HTTP 429 for /v8/finance/chart/%s.NS" % sym)
        hits, counts, failed = scan.scan_orb(spark_like, ["HDFCBANK", "TCS"], D(2026, 11, 3),
                                             DT(2026, 11, 3, 10, 30), 15, 0, 0, broken)
        self.assertEqual(hits, [])
        self.assertIn("429", failed["HDFCBANK"])

    def test_a_missing_bar_makes_a_chart_unusable(self):
        s = bars_series("2026-11-04", [100, 100.2, 100.1, None, 100.5, 100.6, 100.7, 100.8, 100.9])
        bars = scan.session_bars(s, D(2026, 11, 4), DT(2026, 11, 4, 10, 0))
        self.assertFalse(scan.usable(bars, D(2026, 11, 4), DT(2026, 11, 4, 10, 0), 3))

    def test_a_30_minute_range_and_the_close(self):
        closes = [100, 101, 100.5, 100.8, 101.2, 100.9, 101.5] + [101.0] * 40
        s = bars_series("2026-11-03", closes, highs=[c + 0.2 for c in closes],
                        extra=[("2026-11-03 15:30", 120.0), ("2026-11-03 09:10", 90.0)])   # closing print, pre-open
        hits, counts, _ = scan.scan_orb({"X": s}, ["X"], D(2026, 11, 3), DT(2026, 11, 3, 12, 0), 30, 0, 0)
        self.assertEqual(counts["scanned"], 1)
        self.assertEqual(hits[0]["at"], "9:50 AM")          # range 9:15 to 9:45 (high 101.4), the 9:45 bar closed 101.5
        self.assertEqual(hits[0]["or_high"], 101.4)
        self.assertEqual(scan.ts_to_ist(s["t"][0]), DT(2026, 11, 3, 9, 15))
        bars = scan.session_bars(s, D(2026, 11, 3), DT(2026, 11, 3, 15, 29))
        self.assertEqual(len(bars), 47)                    # the 3:30 PM print and the 9:10 AM pre-open bar are dropped
        self.assertEqual(bars[0]["start"], DT(2026, 11, 3, 9, 15))

    def test_window_messages(self):
        until = datetime.time(15, 0)

        def msg(now, at=None, until=until):
            with self.assertRaises(scan.ScanError) as cm:
                scan.orb_window(scan.parse_now(now), at, 15, until)
            return str(cm.exception)
        self.assertIn("weekend", msg("2026-11-07 10:15"))
        self.assertIn("NSE holiday: Diwali-Balipratipada", msg("2026-11-10 10:15"))
        self.assertIn("Run orb again after 9:35 AM", msg("2026-11-03 09:25"))
        self.assertIn("runs 9:15 AM to 9:30 AM", msg("2026-11-03 09:25"))
        self.assertIn("IST", msg("2026-11-03 09:25"))
        self.assertIn("Run orb again after 9:35 AM", msg("2026-11-03 09:32"))
        self.assertIn("expired", msg("2026-11-03 15:15"))
        self.assertIn("expired", msg("2026-11-03 11:30", until=datetime.time(11, 0)))
        self.assertIn("closed at 3:30 PM IST", msg("2026-11-03 16:30"))
        self.assertIn("later than now", msg("2026-11-03 10:00", at=datetime.time(10, 15)))
        self.assertIn("after the 3:30 PM close", msg("2026-11-03 17:00", at=datetime.time(16, 0)))
        self.assertEqual(scan.orb_window(scan.parse_now("2026-11-03 16:30"), datetime.time(10, 15), 15, until),
                         (D(2026, 11, 3), DT(2026, 11, 3, 10, 15)))
        self.assertEqual(scan.orb_window(scan.parse_now("2026-11-03 09:35"), None, 15, until)[1],
                         DT(2026, 11, 3, 9, 35))
        with self.assertRaises(scan.ScanError):
            scan.orb_window(scan.parse_now("2026-11-03 10:15"), None, 7, until)


class FiveMinuteSpark(unittest.TestCase):
    """A real spark 5-minute answer (closes only) and the v8 charts of the same day."""

    def setUp(self):
        with open(SPARK5, encoding="utf-8") as fh:
            self.spark = scan.parse_spark(fh.read())
        self.v8, _ = scan.load_offline(WALL)

    def test_spark_bars_on_the_ist_grid(self):
        self.assertEqual(len(self.spark), 19)              # TATAMOTORS is not there
        self.assertIn("M&M", self.spark)
        t = self.spark["RELIANCE"]
        self.assertEqual(scan.ts_to_ist(t["t"][0]), DT(2026, 11, 3, 9, 15))
        self.assertIsNone(t["h"])
        day, cut = scan.orb_window(scan.parse_now("2026-11-03T04:31:00Z"), None, 15, datetime.time(15, 0))
        self.assertEqual(cut, DT(2026, 11, 3, 10, 1))
        bars = scan.session_bars(t, day, cut)
        self.assertEqual([b["start"].strftime("%H:%M") for b in bars],
                         ["09:15", "09:20", "09:25", "09:30", "09:35", "09:40", "09:45", "09:50", "09:55"])
        self.assertEqual(len(scan.session_bars(self.v8["RELIANCE"], day, cut)), 9)

    def test_hdfcbank_broke_its_range_at_935(self):
        day, cut = scan.orb_window(scan.parse_now("2026-11-03 10:00"), None, 15, datetime.time(15, 0))
        hits, counts, failed = scan.scan_orb(self.spark, ["HDFCBANK", "RELIANCE", "IDEA"], day, cut, 15, 0, 0,
                                             lambda s: self.v8[s])
        # range 9:15 to 9:25: high 715.65, low 706.6; the 9:30 bar closed 716.25
        self.assertEqual(hits, [{"symbol": "HDFCBANK", "setups": ["orb"], "price": 716.25, "at": "9:35 AM",
                                 "bar_start": "09:30", "bar_index": 3, "or_high": 715.65, "or_low": 706.6,
                                 "pct_over": 0.08}])
        self.assertEqual((counts["fetched"], counts["candidates"], counts["confirmed"]), (2, 1, 1))  # IDEA is not in it

    def test_stage_two_cap_takes_the_most_traded(self):
        spark_like = {k: dict(v, h=None, l=None) for k, v in self.v8.items()}
        asked = []

        def confirm(sym):
            asked.append(sym)
            return self.v8[sym]
        day, cut = D(2026, 11, 3), DT(2026, 11, 3, 10, 30)
        syms = sorted(self.v8)
        hits, counts, _ = scan.scan_orb(spark_like, syms, day, cut, 15, 0, 0, confirm, max_confirm=10)
        self.assertEqual((counts["confirmed"], counts["unconfirmed"]), (10, counts["candidates"] - 10))
        self.assertEqual(asked[:3], ["HDFCBANK", "ICICIBANK", "SBIN"])   # the most rupees traded by 10:30
        self.assertEqual(len(hits), 8)
        hits_all, _, _ = scan.scan_orb(spark_like, syms, day, cut, 15, 0, 0, confirm, max_confirm=0)
        self.assertEqual(len(hits_all), 21)
        for h in hits:
            self.assertIn(h, hits_all)


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.t = os.path.join(self.d, "trader")
        self.wl = os.path.join(self.t, "watchlist.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def read(self, path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def test_universe_daily_orb_end_to_end(self):
        uni = os.path.join(self.t, "universe.txt")
        code, text, _ = run(["universe", "--offline", SYMDIR, "--out", uni])
        self.assertEqual(code, 0)
        self.assertIn("Kept 8 NSE equities (series EQ)", text)
        self.assertIn("Dropped: 1 series RR (REIT / InvIT units), 1 series BE (trade for trade).", text)
        with open(uni, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        self.assertEqual(len(lines), 8)
        self.assertIn("M&M|Mahindra & Mahindra Ltd.", lines)
        self.assertIn("BAJAJ-AUTO|Bajaj Auto Ltd.", lines)
        code, text, _ = run(["universe", "--offline", SYMDIR, "--source", "all", "--no-write", "--json"])
        out = json.loads(text)
        self.assertEqual((out["count"], out["rows"], out["source"], out["out"]), (6, 11, "all", None))

        # daily over that universe with the fixture charts: 6 of the 8 are in both, so partial
        code, text, _ = run(["daily", "--universe", uni, "--offline", DAILY, "--now", "2026-11-03 09:00",
                             "--out", self.wl, "--min-volume", "0"])
        self.assertEqual(code, 0)
        self.assertIn("Fetched 6 of 8 charts (2 failed or had no data)", text)
        self.assertIn("Rs50+", text)
        doc = self.read(self.wl)
        self.assertEqual((doc["mode"], doc["universe"], doc["scanned"], doc["failed"]), ("daily", 8, 6, 2))
        self.assertEqual([h["symbol"] for h in doc["hits"]], ["RELIANCE", "M&M", "TCS"])   # most rupees traded first
        self.assertEqual(bare(doc["hits"][0]), {"symbol": "RELIANCE", "setups": ["breakout_20d", "reclaim_ma20"],
                                                "price": 1300.0, "close_date": "2026-11-02", "rsi": 65.7,
                                                "volume": 42318217})
        self.assertEqual(doc["hits"][0]["afford"], {"capital_inr": 50000.0, "shares": 38})   # Rs 50,000 / 1300
        self.assertEqual(doc["as_of"], "2026-11-02 close")

        # the 10:30 scan
        code, text, _ = run(["orb", "--offline", WALL, "--now", "2026-11-03 10:30", "--min-price", "0",
                             "--out", self.wl])
        self.assertEqual(code, 0)
        self.assertIn("21 of 47 charts closed above their opening-range high by 10:30 AM", text)
        self.assertIn("(9:15 AM to 9:30 AM)", text)
        self.assertIn("9:45 AM  HINDUNILVR     Rs1,936.80  range 1,910.30 to 1,936.20  +0.03% over", text)
        self.assertIn("not a list of stocks to buy", text)
        doc = self.read(self.wl)
        self.assertEqual({k: doc[k] for k in ("created_by", "created_at", "mode", "as_of", "universe", "scanned",
                                              "source")},
                         {"created_by": "trader-scanner", "created_at": "2026-11-03T05:00:00Z",
                          "mode": "orb", "as_of": "2026-11-03 10:30 IST", "universe": 49, "scanned": 47,
                          "source": "yahoo"})
        self.assertEqual(len(doc["hits"]), 21)
        self.assertIn({"symbol": "HINDUNILVR", "setups": ["orb"], "price": 1936.8, "at": "9:45 AM",
                       "bar_start": "09:40", "bar_index": 5, "or_high": 1936.2, "or_low": 1910.3,
                       "pct_over": 0.03}, [bare(h) for h in doc["hits"]])

        # the hits read back as a watchlist, with --at instead of --now
        code, text, _ = run(["orb", "--offline", WALL, "--at", "10:30", "--watchlist", self.wl, "--min-price", "0",
                             "--json", "--no-write"])
        self.assertEqual(code, 0)
        out = json.loads(text)
        self.assertEqual((out["universe"], out["scanned"], len(out["hits"])), (21, 21, 21))

    def test_partial_stage_two_is_said(self):
        """The networked path with a fake Yahoo that answers from the Nov 3 bundle."""
        bundle = json.loads(scan._read_maybe_gz(WALL))
        calls = []

        def ours(path_symbol):
            return scan.from_yahoo(urllib.parse.unquote(path_symbol))

        def get(path):
            calls.append(path)
            if path.startswith("/v7/finance/spark"):
                res = []
                for y in path.split("symbols=")[1].split("&")[0].split(","):
                    r = ((bundle.get(ours(y)) or {}).get("chart") or {}).get("result")
                    if r:
                        closes = r[0]["indicators"]["quote"][0].get("close", [])
                        res.append({"symbol": urllib.parse.unquote(y),
                                    "response": [dict(r[0], indicators={"quote": [{"close": closes}]})]})
                return json.dumps({"spark": {"result": res, "error": None}})
            return json.dumps(bundle[ours(path.split("/chart/")[1].split("?")[0])])
        old_get, old_sleep, real_now = scan.yahoo_get, scan.SLEEP, scan.parse_now
        scan.yahoo_get, scan.SLEEP = get, (lambda s: None)
        scan.parse_now = lambda text: real_now(text or "2026-11-03 10:35")  # the machine clock, pinned
        uni = os.path.join(self.d, "u.txt")
        with open(uni, "w") as fh:
            fh.write("\n".join(sorted(bundle)) + "\n")
        try:
            code, text, _ = run(["orb", "--universe", uni, "--now", "2026-11-03 10:30", "--min-price", "0",
                                 "--max-confirm", "10", "--no-write"])
        finally:
            scan.yahoo_get, scan.SLEEP, scan.parse_now = old_get, old_sleep, real_now
        self.assertEqual(code, 0)
        self.assertIn("47 usable; 34 candidates, 10 confirmed", text)
        self.assertIn("PARTIAL: 24 more candidates were not checked", text)
        self.assertIn("8 of the 10 checked charts closed above their opening-range high by 10:30 AM", text)
        self.assertEqual(sum(1 for c in calls if c.startswith("/v8/")), 10)
        self.assertEqual(sum(1 for c in calls if c.startswith("/v7/")), 3)    # 49 symbols, 20 a request
        self.assertTrue(all("range=1d&interval=5m" in c for c in calls))
        self.assertTrue(any("M%26M.NS" in c for c in calls))                  # & is escaped on the wire

    def test_plain_messages_and_exit_codes(self):
        code, _, err = run(["orb", "--offline", WALL, "--now", "2026-11-07 10:15", "--out", self.wl])
        self.assertEqual(code, 1)
        self.assertIn("No session on Sat 2026-11-07 (weekend)", err)
        self.assertNotIn("Traceback", err)
        self.assertFalse(os.path.exists(self.wl))
        code, _, err = run(["orb", "--offline", WALL, "--now", "2026-11-03 09:29", "--out", self.wl])
        self.assertIn("after 9:35 AM", err)
        cfg = os.path.join(self.t, "config.json")
        os.makedirs(self.t)
        with open(cfg, "w") as fh:
            json.dump({"no_entries_after": "10:00"}, fh)
        code, _, err = run(["orb", "--offline", WALL, "--now", "2026-11-03 10:30", "--config", cfg])
        self.assertEqual(code, 1)
        self.assertIn("expired", err)
        code, _, err = run(["orb", "--offline", WALL])
        self.assertIn("--at HH:MM", err)
        code, text, _ = run(["orb", "--offline", WALL, "--now", "2026-11-03 09:40", "--symbols", "HINDUNILVR",
                             "--out", self.wl])
        self.assertEqual(code, 1)                          # no breakout yet, but the empty list is written
        self.assertIn("No chart closed above its opening-range high by 9:40 AM", text)
        self.assertEqual(self.read(self.wl)["hits"], [])
        code, _, err = run(["daily", "--universe", os.path.join(self.d, "nope.txt")])
        self.assertEqual(code, 1)
        self.assertIn("scan.py universe", err)
        code, _, err = run(["daily", "--offline", os.path.join(self.d, "nothing-here")])
        self.assertIn("no offline file", err)
        empty = os.path.join(self.d, "empty.json")
        with open(empty, "w") as fh:
            fh.write("{}")
        code, _, err = run(["daily", "--offline", empty])
        self.assertEqual(code, 1)
        self.assertIn("no symbols to scan", err)
        code, _, err = run(["universe", "--offline", self.d])
        self.assertEqual(code, 1)
        self.assertIn("no ind_nifty500list.csv", err)
        with open(os.path.join(self.d, "ind_nifty500list.csv"), "w") as fh:
            fh.write("<html>Access Denied</html>")
        code, _, err = run(["universe", "--offline", self.d])
        self.assertEqual(code, 1)
        self.assertIn("not an NSE symbol list", err)

    def test_offline_folder_of_v8_files(self):
        folder = os.path.join(self.d, "charts")
        os.makedirs(folder)
        bundle = json.loads(scan._read_maybe_gz(WALL))
        for sym in ("HDFCBANK", "M&M", "TCS", "NOSUCHSTK"):
            with open(os.path.join(folder, sym + ".json"), "w") as fh:
                json.dump(bundle[sym], fh)
        code, text, _ = run(["orb", "--offline", folder, "--now", "2026-11-03 10:30", "--no-write", "--json"])
        out = json.loads(text)
        self.assertEqual((out["universe"], out["scanned"], out["failed"]), (4, 3, 1))
        self.assertEqual([h["symbol"] for h in out["hits"]], ["HDFCBANK", "M&M"])
        self.assertEqual(code, 0)

    def test_symbol_lists(self):
        txt = os.path.join(self.d, "list.txt")
        with open(txt, "w") as fh:
            fh.write("# my list\nRELIANCE|Reliance Industries Ltd.\ntcs\nm&m\n\nRELIANCE\n")
        self.assertEqual(scan.symbols_from_file(txt), ["RELIANCE", "TCS", "M&M", "RELIANCE"])
        js = os.path.join(self.d, "wl.json")
        with open(js, "w") as fh:
            json.dump({"hits": [{"symbol": "tcs"}, {"symbol": "BAJAJ-AUTO"}]}, fh)
        self.assertEqual(scan.symbols_from_file(js), ["TCS", "BAJAJ-AUTO"])
        code, text, _ = run(["daily", "--offline", DAILY, "--watchlist", txt, "--now", "2026-11-03 09:00",
                             "--json", "--no-write", "--min-volume", "0"])
        out = json.loads(text)
        self.assertEqual((out["universe"], out["scanned"]), (3, 3))
        code, text, _ = run(["daily", "--offline", DAILY, "--symbols", "m&m, tcs", "--now", "2026-11-03 09:00",
                             "--json", "--no-write", "--min-volume", "0"])
        self.assertEqual(json.loads(text)["universe"], 2)
        code, text, _ = run(["daily", "--offline", DAILY, "--limit", "4", "--now", "2026-11-03 09:00", "--json",
                             "--no-write", "--min-volume", "0"])
        self.assertEqual(json.loads(text)["universe"], 4)

    def test_daily_json(self):
        code, text, _ = run(["daily", "--offline", DAILY, "--now", "2026-11-03 09:00", "--json", "--no-write",
                             "--min-volume", "0", "--min-price", "0"])
        self.assertEqual(code, 0)
        out = json.loads(text)
        self.assertEqual(len(out["hits"]), 27)
        self.assertEqual(out["filters"], {"min_price": 0.0, "min_volume": 0})
        self.assertEqual(out["note"], "A scan is a list of charts that match a rule, not a list of stocks to buy.")

    def test_default_floors_are_rupees(self):
        code, text, _ = run(["daily", "--offline", DAILY, "--now", "2026-11-03 09:00", "--json", "--no-write"])
        out = json.loads(text)
        self.assertEqual(out["filters"], {"min_price": 50.0, "min_volume": 500000})
        self.assertEqual(scan.money(1307.9), "Rs1,307.90")


class StockFnoUniverse(unittest.TestCase):
    """The Rs 50,000 profile: stocks with F&O only, and what the capital limit buys."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.t = os.path.join(self.d, "trader")
        self.wl = os.path.join(self.t, "watchlist.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def config(self, **cfg):
        path = os.path.join(self.d, "config.json")
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        return path

    def read(self, path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def row(self, name, itype, expiry, lot, exch="NFO"):
        return {"token": "1", "symbol": name + expiry + "X", "name": name, "expiry": expiry, "lotsize": str(lot),
                "instrumenttype": itype, "exch_seg": exch}

    def test_parse_master_keeps_stock_derivatives_only(self):
        with open(MASTER) as fh:
            lots = scan.parse_master(fh.read(), D(2026, 11, 3))
        self.assertEqual(lots, {"INFY": 400, "RELIANCE": 500, "SBIN": 750, "TATASTEEL": 5500, "TCS": 175})
        self.assertNotIn("NIFTY", lots)          # index contracts are left out
        self.assertNotIn("BANKNIFTY", lots)

    def test_the_lot_is_the_nearest_month_futures_lot(self):
        rows = [self.row("ABC", "FUTSTK", "23NOV2026", 100), self.row("ABC", "FUTSTK", "29DEC2026", 125),
                self.row("DEF", "OPTSTK", "29DEC2026", 300), self.row("GHI", "FUTSTK", "29OCT2026", 50),
                self.row("JKL", "FUTIDX", "23NOV2026", 75), self.row("MNO", "FUTCOM", "23NOV2026", 10, "MCX")]
        self.assertEqual(scan.parse_master(rows, D(2026, 11, 3)), {"ABC": 100, "DEF": 300})
        self.assertEqual(scan.parse_master(rows, D(2026, 11, 24)), {"ABC": 125, "DEF": 300})   # the Nov future is gone
        with self.assertRaises(scan.ScanError):
            scan.parse_master("<html>Web Filter Violation</html>", D(2026, 11, 3))
        with self.assertRaises(scan.ScanError):
            scan.parse_master({"not": "a list"}, D(2026, 11, 3))

    def test_affordability_is_a_hint_with_a_margin_estimate(self):
        a = scan.affordability(1300.0, 500, 50000.0, 20.0)
        self.assertEqual(a["shares"], 38)
        self.assertEqual(a["fno"], {"lot_size": 500, "lot_notional_inr": 650000.0, "futures_margin_est_inr": 130000.0,
                                    "future_one_lot_fits": False, "hint": True})
        self.assertTrue(scan.affordability(20.0, 1000, 50000.0, 20.0)["fno"]["future_one_lot_fits"])   # Rs 4,000
        self.assertNotIn("fno", scan.affordability(1300.0, None, 50000.0, 20.0))
        self.assertEqual(scan.affordability(60000.0, None, 50000.0, 20.0)["shares"], 0)

    def test_annotate_and_the_affordable_filter(self):
        hits = [{"symbol": "RELIANCE", "price": 1300.0}, {"symbol": "MRF", "price": 130000.0}]
        out, dropped = scan.annotate([dict(h) for h in hits], {"RELIANCE": 500}, {})
        self.assertEqual((len(out), dropped), (2, 0))
        self.assertEqual(out[1]["afford"]["shares"], 0)
        out, dropped = scan.annotate([dict(h) for h in hits], {"RELIANCE": 500}, {}, True)
        self.assertEqual(([h["symbol"] for h in out], dropped), (["RELIANCE"], 1))
        out, dropped = scan.annotate([dict(h) for h in hits], {}, {"max_total_capital_inr": 0}, True)   # 0 = off
        self.assertEqual((len(out), dropped, "afford" in out[0]), (2, 0, False))
        out, _ = scan.annotate([dict(hits[0])], {}, {"max_total_capital_inr": 25000})
        self.assertEqual(out[0]["afford"]["shares"], 19)

    def test_the_hit_line_text(self):
        h = {"symbol": "RELIANCE", "afford": scan.affordability(1300.0, 500, 50000.0, 20.0)}
        self.assertEqual(scan.afford_text(h), "  [38 sh; F&O lot 500 ~Rs 6,50,000 (future too big)]")
        h = {"symbol": "MRF", "afford": scan.affordability(130000.0, None, 50000.0, 20.0)}
        self.assertEqual(scan.afford_text(h), "  [0 sh (over Rs 50,000)]")
        self.assertEqual(scan.afford_text({"symbol": "X"}), "")
        self.assertEqual(scan.inr(123456789), "Rs 12,34,56,789")

    def test_universe_source_fno_writes_the_stocks_with_f_and_o(self):
        folder = os.path.join(self.d, "offline")
        os.makedirs(folder)
        shutil.copy(MASTER, os.path.join(folder, "scripmaster.json"))
        uni = os.path.join(self.t, "universe.txt")
        code, text, _ = run(["universe", "--source", "fno", "--offline", folder, "--out", uni,
                             "--master", os.path.join(self.t, "scripmaster.json")])
        self.assertEqual(code, 0)
        self.assertIn("5 stocks with futures or options", text)
        with open(uni, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        self.assertEqual(lines, ["INFY|F&O stock, lot 400", "RELIANCE|F&O stock, lot 500", "SBIN|F&O stock, lot 750",
                                 "TATASTEEL|F&O stock, lot 5500", "TCS|F&O stock, lot 175"])
        self.assertFalse(os.path.exists(os.path.join(self.t, "scripmaster.json")))   # offline: no cache written

    def test_universe_source_fno_downloads_and_caches_a_trimmed_master(self):
        orig = scan.http_get
        with open(MASTER) as fh:
            text = fh.read()
        seen = []
        scan.http_get = lambda url, timeout=20: (seen.append(url), text)[1]
        try:
            master = os.path.join(self.t, "scripmaster.json")
            code, out, _ = run(["universe", "--source", "fno", "--out", os.path.join(self.t, "u.txt"),
                                "--master", master])
        finally:
            scan.http_get = orig
        self.assertEqual(code, 0)
        self.assertEqual(seen, [scan.UNIVERSE_SOURCES["fno"][1]])
        cached = self.read(master)
        self.assertTrue(all(r["exch_seg"] == "NFO" for r in cached))
        self.assertNotIn("RELIANCE-EQ", [r["symbol"] for r in cached])

    def test_a_blocked_download_says_what_to_do(self):
        orig = scan.http_get

        def blocked(url, timeout=20):
            raise urllib.error.URLError("certificate verify failed")
        scan.http_get = blocked
        try:
            code, _, err = run(["universe", "--source", "fno", "--out", os.path.join(self.t, "u.txt"),
                                "--master", os.path.join(self.t, "scripmaster.json")])
        finally:
            scan.http_get = orig
        self.assertEqual(code, 1)
        self.assertIn("download", err)
        self.assertIn("--master FILE", err)

    def test_daily_universe_fno_scans_only_those_stocks_with_lots(self):
        code, text, _ = run(["daily", "--universe", "fno", "--master", MASTER, "--offline", DAILY,
                             "--now", "2026-11-03 09:00", "--out", self.wl, "--min-volume", "0",
                             "--config", self.config()])
        self.assertEqual(code, 0, text)
        doc = self.read(self.wl)
        self.assertEqual(doc["universe"], 5)
        self.assertEqual(doc["capital_inr"], 50000.0)
        by = {h["symbol"]: h for h in doc["hits"]}
        self.assertEqual(sorted(by), ["RELIANCE", "SBIN", "TATASTEEL", "TCS"])   # INFY is in the universe, no setup
        self.assertEqual({k: v["afford"]["fno"]["lot_size"] for k, v in by.items()},
                         {"RELIANCE": 500, "SBIN": 750, "TATASTEEL": 5500, "TCS": 175})
        self.assertEqual(by["RELIANCE"]["afford"]["fno"], {"lot_size": 500, "lot_notional_inr": 650000.0,
                                                           "futures_margin_est_inr": 130000.0,
                                                           "future_one_lot_fits": False, "hint": True})
        self.assertIn("[38 sh; F&O lot 500 ~Rs 6,50,000 (future too big)]", text)

    def test_daily_without_the_master_still_notes_shares_and_universe_fno_needs_it(self):
        code, text, _ = run(["daily", "--symbols", "RELIANCE,TCS", "--offline", DAILY, "--now", "2026-11-03 09:00",
                             "--out", self.wl, "--min-volume", "0", "--config", self.config(),
                             "--master", os.path.join(self.d, "none.json")])
        self.assertEqual(code, 0, text)
        for h in self.read(self.wl)["hits"]:
            self.assertNotIn("fno", h["afford"])
        code, _, err = run(["daily", "--universe", "fno", "--offline", DAILY, "--now", "2026-11-03 09:00",
                            "--out", self.wl, "--master", os.path.join(self.d, "none.json")])
        self.assertEqual(code, 1)
        self.assertIn("no scrip master", err)

    def test_the_capital_comes_from_the_config_and_affordable_drops_the_rest(self):
        argv = ["daily", "--symbols", "RELIANCE,TCS", "--offline", DAILY, "--now", "2026-11-03 09:00",
                "--out", self.wl, "--min-volume", "0", "--master", os.path.join(self.d, "none.json")]
        code, text, _ = run(argv + ["--config", self.config(max_total_capital_inr=2000), "--affordable"])
        self.assertEqual(code, 0, text)
        doc = self.read(self.wl)
        self.assertEqual([h["symbol"] for h in doc["hits"]], ["RELIANCE"])   # TCS at 3,000+ is over Rs 2,000
        self.assertEqual(doc["hits"][0]["afford"]["shares"], 1)
        self.assertEqual((doc["filters"]["affordable"], doc["unaffordable_dropped"]), (True, 1))
        self.assertIn("Dropped 1 chart: not even one share fits your Rs 2,000 limit", text)
        code, text, _ = run(argv + ["--config", self.config(max_total_capital_inr=0), "--json", "--no-write"])
        out = json.loads(text)
        self.assertNotIn("capital_inr", out)
        self.assertTrue(all("afford" not in h for h in out["hits"]))

    def test_orb_hits_carry_the_note_too(self):
        code, text, _ = run(["orb", "--offline", WALL, "--now", "2026-11-03 10:30", "--min-price", "0",
                             "--out", self.wl, "--master", MASTER, "--config", self.config()])
        self.assertEqual(code, 0)
        hits = {h["symbol"]: h for h in self.read(self.wl)["hits"]}
        self.assertTrue(all("afford" in h for h in hits.values()))
        with_fno = [h for h in hits.values() if "fno" in h["afford"]]
        self.assertTrue(with_fno)
        self.assertIn("F&O lot", text)



if __name__ == "__main__":
    unittest.main()
