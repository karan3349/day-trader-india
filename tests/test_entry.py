"""trader-entry tests. Fixtures in tests/fixtures/trader-entry/:

SBIN-2026-11-02-5m.json  SBIN.NS's Nov 2 2026 five-minute bars (Yahoo chart JSON v8, cut
                         from a range=5d answer fetched 2026-11-03). It ends with the
                         in-progress 10:50 bar and a SYNTHETIC live tick at 10:54:45, the
                         way a range=1d answer looks mid-session. meta trimmed to one day.
DEMO-1m-synthetic.json   SYNTHETIC one-minute bars (not market data): a wick above the
                         range high, a close AT the high, a null bar, a live tick.
"""

import copy
import datetime
import gzip
import io
import json
import os
import shutil
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX, ROOT

entry = load("trader-entry", "entry")

EDIR = os.path.join(FIX, "trader-entry")
SBIN = os.path.join(EDIR, "SBIN-2026-11-02-5m.json")
DEMO = os.path.join(EDIR, "DEMO-1m-synthetic.json")
DT = datetime.datetime
OPEN_TS = int((DT(2026, 11, 2, 3, 45) - DT(1970, 1, 1)).total_seconds())     # 2026-11-02 09:15 IST


def ist(text):
    return entry.parse_now(text)


def doc(path=SBIN):
    with open(path) as fh:
        return json.load(fh)


def chart(d=None, sym="SBIN"):
    return entry.parse_chart(json.dumps(d if d is not None else doc()), sym)


def at(text, d=None, **kw):
    return entry.evaluate(chart(d), ist(text), **kw)


def shift_to(d, day):
    """The same session moved to another date: 9:15 IST is 03:45 UTC all year (no daylight time)."""
    d = copy.deepcopy(d)
    r = d["chart"]["result"][0]
    new_open = int((DT.combine(day, datetime.time(3, 45)) - DT(1970, 1, 1)).total_seconds())
    delta = new_open - OPEN_TS
    r["timestamp"] = [t + delta for t in r["timestamp"]]
    r["meta"]["regularMarketTime"] += delta
    return d


def no_breakout(d=None):
    """Every bar after the range stays under the 978.45 high."""
    d = copy.deepcopy(d if d is not None else doc())
    q = d["chart"]["result"][0]["indicators"]["quote"][0]
    for i in range(3, len(q["close"])):
        q["close"][i] = min(q["close"][i], 978.00)
        q["high"][i] = min(q["high"][i], 978.20)
        q["open"][i] = min(q["open"][i], 978.00)
    return d


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = entry.main(argv)
    return code, out.getvalue(), err.getvalue()


class TheSession(unittest.TestCase):
    def test_triggers_at_1025_on_the_1020_bar(self):
        r = at("2026-11-02 10:25")
        self.assertEqual(r["status"], "triggered")
        self.assertEqual(r["symbol"], "SBIN.NS")
        self.assertEqual((r["currency"], r["exchange"]), ("INR", "NSE"))
        self.assertEqual(r["opening_range"]["high"], 978.45)
        self.assertEqual(r["opening_range"]["low"], 968.75)
        self.assertEqual(r["opening_range"]["bars"], 3)
        t = r["trigger"]
        self.assertEqual(t["time"], "10:25 AM")
        self.assertEqual(t["bar_start"], "10:20")
        self.assertEqual(t["bar_index"], 13)
        self.assertEqual(t["price"], 978.8)
        self.assertEqual(t["close"], 978.7999877929688)
        self.assertEqual(t["pct_over"], 0.04)
        self.assertEqual(r["level"], 978.45)
        self.assertEqual(r["prev_close"], 961.8499755859375)
        self.assertEqual((r["opens"], r["closes"]), ("09:15", "15:30"))
        self.assertEqual((r["no_entries_before"], r["no_entries_after"]), ("09:30", "15:00"))

    def test_at_1022_the_1020_bar_is_still_forming(self):
        r = at("2026-11-02 10:22")
        self.assertEqual(r["status"], "waiting")
        self.assertIsNone(r["trigger"])
        self.assertEqual(r["last"]["bar_start"], "10:15")
        self.assertEqual(r["last"]["close"], 975.45)
        self.assertEqual(r["forming"]["bar_start"], "10:20")
        self.assertIn("Rs 3.00 under the range high Rs 978.45", r["reason"])
        self.assertEqual(at("2026-11-02 10:24:59")["status"], "waiting")

    def test_before_the_open_and_while_the_range_forms(self):
        r = at("2026-11-02 09:05")
        self.assertEqual((r["status"], r["phase"]), ("waiting", "pre-open"))
        self.assertIn("the NSE opens at 9:15", r["reason"])
        r = at("2026-11-02 09:29")
        self.assertEqual((r["status"], r["phase"]), ("waiting", "forming"))
        self.assertEqual(r["opening_range"]["bars"], 2)
        self.assertFalse(r["opening_range"]["complete"])
        r = at("2026-11-02 09:31")
        self.assertEqual((r["status"], r["phase"]), ("waiting", "open"))
        self.assertEqual(r["opening_range"]["bars"], 3)

    def test_the_live_tick_and_the_in_progress_bar_are_dropped(self):
        c = chart()
        self.assertEqual(c["bars"][-1]["t"], OPEN_TS + 19 * 300 + 285)       # 10:54:45 is in the file
        r = entry.evaluate(c, entry.utc_of(c["data_time"]))     # read as of the file's own time
        self.assertEqual(r["now"], "2026-11-02 10:54:45")
        self.assertEqual(r["_bars"][-1]["slot"], 18)               # the 10:45 bar
        self.assertEqual(r["forming"]["bar_start"], "10:50")
        self.assertEqual(r["bars_closed"], 19)
        # 10:55: closed by the clock, but Yahoo's last trade (10:54:45) is before its close
        r = at("2026-11-02 10:55")
        self.assertEqual(r["_bars"][-1]["slot"], 18)
        self.assertIn("Yahoo's last trade is 10:54:45", r["lag_note"])
        # a minute later with no newer trade it counts; the 10:54:45 tick never becomes a bar
        r = at("2026-11-02 10:56")
        self.assertEqual(r["_bars"][-1]["slot"], 19)
        self.assertEqual(r["bars_closed"], 20)
        self.assertTrue(all(b["t"] % 300 == 0 for b in r["_bars"]))

    def test_after_the_close_it_stays_triggered_and_says_it_is_late(self):
        r = at("2026-11-02 15:35")
        self.assertEqual((r["status"], r["phase"]), ("triggered", "after-close"))
        self.assertEqual(r["trigger"]["time"], "10:25 AM")
        text = "\n".join(entry.describe(r))
        self.assertIn("minutes ago", text)
        self.assertNotIn("This is the moment", text)

    def test_words_are_in_rupees_and_ist(self):
        text = "\n".join(entry.describe(at("2026-11-02 10:25")))
        self.assertIn("SBIN.NS  Mon 2026-11-02 10:25 IST", text)
        self.assertIn("Opening range 9:15-9:30: high Rs 978.45, low Rs 968.75", text)
        self.assertIn("TRIGGERED 10:25 AM at Rs 978.80", text)
        self.assertNotIn("$", text)
        self.assertNotIn(" ET", text)


class Rules(unittest.TestCase):
    def test_volume_confirmation_moves_the_trigger(self):
        r = at("2026-11-02 10:54", min_volume_x=1.2)
        self.assertEqual(r["opening_range"]["avg_volume"], 125055)
        t = r["trigger"]
        self.assertEqual((t["time"], t["bar_index"], t["price"]), ("10:30 AM", 14, 979.05))
        self.assertEqual(t["volume_x"], 1.51)
        r = at("2026-11-02 10:26", min_volume_x=1.2)
        self.assertEqual(r["status"], "waiting")
        self.assertIn("1.17x the range's volume, under your 1.20x", r["reason"])

    def test_level_setup(self):
        r = at("2026-11-02 10:54", setup="level", level=980)
        self.assertEqual(r["trigger"]["time"], "10:35 AM")
        self.assertEqual(r["trigger"]["bar_index"], 15)
        self.assertEqual(r["trigger"]["price"], 980.85)
        # a level under the open: the first eligible close is the 9:25 bar's, at 9:30 (no_entries_before)
        r = at("2026-11-02 10:54", setup="level", level=950)
        self.assertEqual((r["trigger"]["time"], r["trigger"]["bar_index"]), ("9:30 AM", 2))
        with self.assertRaises(entry.EntryError):
            at("2026-11-02 10:30", setup="level")

    def test_no_breakout_waits_then_expires_at_the_cutoff(self):
        d = no_breakout()
        r = at("2026-11-02 10:54", d)
        self.assertEqual(r["status"], "waiting")
        self.assertEqual(at("2026-11-02 14:59", d)["status"], "waiting")
        r = at("2026-11-02 15:00", d)
        self.assertEqual(r["status"], "expired")
        self.assertIn("by 15:00", r["reason"])
        self.assertEqual(at("2026-11-02 15:35", d)["phase"], "after-close")

    def test_the_bar_closing_at_the_cutoff_still_counts_when_yahoo_lags(self):
        d = no_breakout()
        r0 = d["chart"]["result"][0]
        keep = [i for i, t in enumerate(r0["timestamp"]) if t <= OPEN_TS + 18 * 300]   # live: up to the 10:45 bar
        r0["timestamp"] = [r0["timestamp"][i] for i in keep]
        q = r0["indicators"]["quote"][0]
        for k in q:
            q[k] = [q[k][i] for i in keep]
        r0["meta"]["regularMarketTime"] = OPEN_TS + 94 * 60 + 40                       # last trade 10:49:40
        cfg = {"no_entries_before": "09:30", "no_entries_after": "10:50"}
        r = at("2026-11-02 10:50:10", d, cfg=cfg)                           # the 10:45 bar closed by the clock only
        self.assertEqual(r["status"], "waiting")
        self.assertIn("Yahoo's last trade is 10:49:40", r["lag_note"])
        self.assertEqual(at("2026-11-02 10:51", d, cfg=cfg)["status"], "expired")

    def test_config_cutoff(self):
        cfg = {"no_entries_before": "09:30", "no_entries_after": "10:20"}
        r = at("2026-11-02 10:25", cfg=cfg)
        self.assertEqual(r["status"], "expired")
        cfg = {"no_entries_before": "10:30", "no_entries_after": "15:00"}
        r = at("2026-11-02 10:35", cfg=cfg)
        self.assertEqual(r["trigger"]["time"], "10:30 AM")       # the 10:25 bar, first to close at or after 10:30

    def test_the_cutoff_never_runs_past_the_close(self):
        r = at("2026-11-02 10:25", cfg={"no_entries_before": "09:30", "no_entries_after": "16:00"})
        self.assertEqual((r["closes"], r["no_entries_after"]), ("15:30", "15:30"))

    def test_bad_inputs(self):
        with self.assertRaises(entry.EntryError):
            at("2026-11-02 10:25", or_minutes=7)
        with self.assertRaises(entry.EntryError):
            at("2026-11-02 10:25", interval="15m")
        with self.assertRaises(entry.EntryError):
            entry.parse_now("tomorrow")
        with self.assertRaises(entry.EntryError):
            entry.parse_hhmm("25:00", "x")
        self.assertEqual(entry.parse_now("2026-11-02 10:15"), DT(2026, 11, 2, 4, 45))
        self.assertEqual(entry.parse_now("2026-11-02T04:45:00Z"), DT(2026, 11, 2, 4, 45))
        self.assertEqual(entry.parse_now("2026-11-02 10:15 IST"), DT(2026, 11, 2, 4, 45))

    def test_or_minutes_30(self):
        r = at("2026-11-02 10:54", or_minutes=30)
        self.assertEqual(r["opening_range"]["bars"], 6)
        self.assertEqual(r["opening_range"]["high"], 978.45)
        self.assertEqual(r["trigger"]["time"], "10:25 AM")
        self.assertEqual(r["trigger"]["volume_x"], 0.98)


class OneMinute(unittest.TestCase):
    def c(self):
        return entry.parse_chart(json.dumps(doc(DEMO)), "DEMO")

    def test_wick_and_close_at_the_high_do_not_trigger(self):
        c = self.c()
        r = entry.evaluate(c, entry.utc_of(c["data_time"]), interval="1m")
        self.assertEqual(r["now"], "2026-11-02 09:51:30")
        self.assertEqual(r["opening_range"], {"high": 100.5, "low": 99.0, "minutes": 15, "bars": 15, "of": 15,
                                              "complete": True, "avg_volume": 10667})
        t = r["trigger"]
        self.assertEqual((t["time"], t["bar_start"], t["bar_index"], t["price"]), ("9:44 AM", "09:43", 28, 100.62))
        r = entry.evaluate(c, ist("2026-11-02 09:43:59"), interval="1m")
        self.assertEqual(r["status"], "waiting")
        self.assertEqual(r["forming"]["bar_start"], "09:43")
        self.assertEqual(r["last"]["close"], 100.5)             # the 9:42 bar closed AT the high

    def test_null_bar_tick_and_volume(self):
        c = self.c()
        r = entry.evaluate(c, entry.utc_of(c["data_time"]), interval="1m", min_volume_x=2)
        self.assertEqual((r["trigger"]["time"], r["trigger"]["bar_index"]), ("9:47 AM", 31))
        slots = [b["slot"] for b in r["_bars"]]
        self.assertNotIn(19, slots)                               # 9:34 came as nulls
        self.assertEqual(slots[-1], 35)                           # 9:51 still forming, 9:51:30 tick dropped
        self.assertEqual(r["forming"]["bar_start"], "09:51")

    def test_the_file_and_the_interval_must_agree(self):
        code, _, err = run(["check", "DEMO", "--offline", DEMO])
        self.assertEqual(code, 1)
        self.assertIn("1m bars, not 5m", err)


class Calendar(unittest.TestCase):
    def test_ist_has_no_daylight_time(self):
        for day in (datetime.date(2026, 12, 7), datetime.date(2026, 11, 2),
                    datetime.date(2026, 6, 1), datetime.date(2026, 3, 9)):
            d = shift_to(doc(), day)
            r = entry.evaluate(chart(d), ist("%s 10:25" % day))
            self.assertEqual(r["status"], "triggered", day)
            self.assertEqual(r["trigger"]["time"], "10:25 AM", day)
            self.assertEqual(r["trigger"]["bar_index"], 13, day)
            self.assertEqual(entry.evaluate(chart(d), ist("%s 10:22" % day))["status"], "waiting", day)
        # 10:15 IST is 04:45 UTC in every month
        self.assertEqual(ist("2026-12-07 10:15"), DT(2026, 12, 7, 4, 45))
        self.assertEqual(ist("2026-06-01 10:15"), DT(2026, 6, 1, 4, 45))

    def test_no_half_day_on_the_nse(self):
        self.assertEqual(entry.session(datetime.date(2026, 11, 27)), (datetime.time(9, 15), datetime.time(15, 30)))
        self.assertEqual(entry.session(datetime.date(2026, 12, 24)), (datetime.time(9, 15), datetime.time(15, 30)))

    def test_weekend_holiday_and_empty_data(self):
        r = at("2026-10-31 10:30")                                # a Saturday
        self.assertEqual((r["status"], r["phase"]), ("no-data", "closed"))
        self.assertEqual(r["next_open"], "2026-11-02 09:15")
        r = at("2026-11-10 10:30")
        self.assertIn("NSE is closed today (NSE holiday: Diwali-Balipratipada)", r["reason"])
        self.assertEqual(r["next_open"], "2026-11-11 09:15")
        self.assertEqual(entry.trading_day(datetime.date(2026, 10, 20)), (False, "NSE holiday: Dussehra"))
        self.assertEqual(entry.trading_day(datetime.date(2026, 11, 2)), (True, ""))
        empty = copy.deepcopy(doc())
        res = empty["chart"]["result"][0]
        del res["timestamp"]
        res["indicators"] = {"quote": [{}]}
        r = at("2026-11-02 10:25", empty)
        self.assertEqual((r["status"], r["phase"]), ("no-data", "open"))
        r = at("2026-11-03 10:25")                                # Yahoo sent yesterday's bars only
        self.assertEqual(r["status"], "no-data")
        self.assertTrue(at("2026-11-02 10:30")["calendar_known"])
        self.assertFalse(at("2027-03-01 10:30")["calendar_known"])

    def test_yahoo_errors(self):
        bad = json.dumps({"chart": {"result": None, "error": {"code": "Not Found",
                                                              "description": "No data found, symbol may be delisted"}}})
        with self.assertRaises(entry.EntryError) as cm:
            entry.parse_chart(bad, "ZZZZ")
        self.assertIn("No data found", str(cm.exception))
        with self.assertRaises(entry.EntryError):
            entry.parse_chart("<html>", "RELIANCE")


class Tickers(unittest.TestCase):
    def test_nse_symbols(self):
        self.assertEqual(entry.yahoo_symbol("reliance"), "RELIANCE.NS")
        self.assertEqual(entry.yahoo_symbol("RELIANCE.NS"), "RELIANCE.NS")
        self.assertEqual(entry.yahoo_symbol("tcs.bo"), "TCS.BO")
        self.assertEqual(entry.yahoo_symbol("M&M"), "M&M.NS")
        self.assertEqual(entry.yahoo_symbol("bajaj-auto"), "BAJAJ-AUTO.NS")
        self.assertIn("/chart/M%26M.NS?", entry.chart_path("m&m", "1d", "5m"))
        self.assertIn("/chart/BAJAJ-AUTO.NS?", entry.chart_path("bajaj-auto", "1d", "5m"))
        self.assertIn("/chart/TCS.BO?", entry.chart_path("TCS.BO", "1d", "5m"))


class Network(unittest.TestCase):
    """Yahoo is never called: _open_url and _sleep are swapped for fakes."""

    def setUp(self):
        self.calls, self.sleeps = [], []
        self._open, self._sleep = entry._open_url, entry._sleep
        entry._sleep = lambda s: self.sleeps.append(s)
        with open(SBIN) as fh:
            self.body = fh.read()

    def tearDown(self):
        entry._open_url, entry._sleep = self._open, self._sleep

    def answers(self, *codes):
        seq = list(codes)

        def fake(url, timeout=20):
            self.calls.append(url)
            code = seq.pop(0)
            if code == 200:
                return self.body
            raise urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(b'{"chart":{"result":null,'
                                                                           b'"error":{"description":"No data found"}}}'))
        entry._open_url = fake

    def test_url_and_429_retry_once_after_a_pause(self):
        self.answers(429, 200)
        c = entry.get_chart("SBIN", "5m", datetime.date(2026, 11, 2), today=datetime.date(2026, 11, 2))
        self.assertEqual(len(c["bars"]), 21)
        self.assertEqual(self.calls, ["https://query2.finance.yahoo.com/v8/finance/chart/SBIN.NS?range=1d&interval=5m"] * 2)
        self.assertEqual(self.sleeps, [entry.BACKOFF])

    def test_429_twice_falls_back_to_query1(self):
        self.answers(429, 429, 200)
        entry.get_chart("SBIN", "5m", datetime.date(2026, 11, 2), today=datetime.date(2026, 11, 2))
        self.assertEqual([u.split("/")[2] for u in self.calls],
                         ["query2.finance.yahoo.com", "query2.finance.yahoo.com", "query1.finance.yahoo.com"])

    def test_5xx_falls_back_without_waiting(self):
        self.answers(503, 200)
        entry.get_chart("SBIN", "5m", datetime.date(2026, 11, 2), today=datetime.date(2026, 11, 2))
        self.assertEqual(self.sleeps, [])
        self.assertIn("query1", self.calls[1])

    def test_still_busy_is_one_plain_error(self):
        self.answers(429, 429, 429, 429)
        code, out, err = run(["check", "SBIN", "--now", "2026-11-02 10:25"])
        self.assertEqual(code, 1)
        self.assertIn("HTTP 429", err)
        self.assertNotIn("Traceback", err)

    def test_unknown_ticker_404(self):
        self.answers(404)
        with self.assertRaises(entry.EntryError) as cm:
            entry.get_chart("ZZZZ", "5m", datetime.date(2026, 11, 2), today=datetime.date(2026, 11, 2))
        self.assertIn("No data found", str(cm.exception))

    def test_ranges_for_past_sessions(self):
        today = datetime.date(2026, 11, 3)
        self.assertEqual(entry.chart_range(today, today, "5m"), "1d")
        self.assertEqual(entry.chart_range(datetime.date(2026, 11, 2), today, "5m"), "5d")
        self.assertEqual(entry.chart_range(datetime.date(2026, 10, 15), today, "5m"), "1mo")
        self.assertEqual(entry.chart_range(datetime.date(2026, 9, 14), today, "5m"), "60d")
        with self.assertRaises(entry.EntryError):
            entry.chart_range(datetime.date(2026, 10, 15), today, "1m")


def live_provider(d, lag_until=None, calls=None):
    """Bars the way Yahoo serves them at `now`: closed bars final, the in-progress bar
    showing a spike to 979.50 (above the high, then it closes under), plus a live tick.
    lag_until: before this UTC time Yahoo's last trade lags 30 seconds behind."""
    base = chart(d)

    def provider(now):
        if calls is not None:
            calls.append(now)
        nts = entry.ts_of(now)
        lagging = lag_until is not None and now < lag_until
        data_ts = nts - 30 if lagging else nts
        bars = []
        for b in base["bars"]:
            if b["t"] % 300 or b["t"] > data_ts:
                continue
            b = dict(b)
            if b["t"] + 300 > data_ts:
                b["c"], b["h"] = 979.50, max(b["h"], 979.50)
            bars.append(b)
        if data_ts % 300:
            bars.append({"t": data_ts, "o": 979.5, "h": 979.5, "l": 979.5, "c": 979.5, "v": 0})
        return {"symbol": "SBIN.NS", "meta": {}, "bars": bars, "prev_close": 961.85, "data_time": data_ts}
    return provider


class Watch(unittest.TestCase):
    OPTS = {"setup": "orb", "or_minutes": 15, "interval": "5m", "level": None, "min_volume_x": None, "cfg": None}

    def loop(self, provider, start, **kw):
        clock = entry.SimClock(ist(start))
        lines, fired = [], []
        code, res = entry.watch_loop(provider, clock.now, clock.sleep, lines.append, dict(self.OPTS),
                                     on_trigger=lambda r, now: fired.append((r, now)), **kw)
        return code, res, lines, fired, clock

    def test_fires_on_the_first_closed_bar_not_the_spike_in_progress(self):
        calls = []
        code, res, lines, fired, clock = self.loop(live_provider(doc(), calls=calls), "2026-11-02 10:17", every=60)
        self.assertEqual(code, 0)
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0][0]["trigger"]["time"], "10:25 AM")
        self.assertEqual(fired[0][0]["trigger"]["price"], 978.8)
        # it looked at 10:17 (10:15 bar spiking to 979.50 in progress) and at 10:20:02 (that bar closed 975.45)
        self.assertEqual([entry.to_ist(c).strftime("%H:%M:%S") for c in calls], ["10:17:00", "10:20:02", "10:25:02"])
        text = "\n".join(lines)
        self.assertIn("10:15 bar  closed Rs 975.45  Rs 3.00 under Rs 978.45", text)
        self.assertIn("10:20 bar  closed Rs 978.80  TRIGGERED", text)
        self.assertEqual(text.count("TRIGGERED"), 1)

    def test_waits_for_yahoo_to_catch_up(self):
        lag = ist("2026-11-02 10:25:30")
        calls = []
        code, res, lines, fired, clock = self.loop(live_provider(doc(), lag_until=lag, calls=calls),
                                                   "2026-11-02 10:22", every=30)
        self.assertEqual(code, 0)
        times = [entry.to_ist(c).strftime("%H:%M:%S") for c in calls]
        self.assertEqual(times, ["10:22:00", "10:25:02", "10:25:32"])   # 10:25:02: Yahoo still at 10:24:32
        self.assertEqual(fired[0][0]["trigger"]["time"], "10:25 AM")

    def test_from_before_the_open_prints_the_range_bar_by_bar(self):
        code, res, lines, fired, clock = self.loop(live_provider(doc()), "2026-11-02 09:00", every=30)
        self.assertEqual(code, 0)
        text = "\n".join(lines)
        self.assertIn("not open yet", lines[0])
        self.assertIn(" 9:25 bar  closed Rs 977.15  opening range set: high Rs 978.45, low Rs 968.75", text)
        self.assertEqual(sum(1 for x in lines if " bar  closed " in x), 14)    # 9:15 ... 10:20, one line each

    def test_a_computer_that_dozes_off_catches_up_when_it_wakes(self):
        class Dozing(entry.SimClock):
            naps = 0

            def sleep(self, seconds):
                entry.SimClock.sleep(self, seconds)
                self.naps += 1
                if self.naps == 3:                      # the laptop sleeps for 17 minutes mid-wait
                    self.t += datetime.timedelta(minutes=17)
        clock = Dozing(ist("2026-11-02 09:31"))
        calls, lines = [], []
        code, res = entry.watch_loop(live_provider(doc(), calls=calls), clock.now, clock.sleep, lines.append,
                                     dict(self.OPTS), every=30)
        self.assertEqual(code, 0)
        times = [entry.to_ist(c).strftime("%H:%M:%S") for c in calls]
        self.assertEqual(times[:2], ["09:31:00", "09:49:30"])   # straight after waking, not a long sleep later
        text = "\n".join(lines)
        for start in (" 9:30", " 9:35", " 9:40", " 9:45"):
            self.assertIn(start + " bar  closed", text)          # the bars it slept through, one line each
        self.assertEqual(res["trigger"]["time"], "10:25 AM")

    def test_expires_and_until(self):
        code, res, lines, fired, clock = self.loop(live_provider(no_breakout()), "2026-11-02 14:30", every=300)
        self.assertEqual(code, 1)
        self.assertEqual(res["status"], "expired")
        self.assertEqual(fired, [])
        self.assertEqual(entry.to_ist(clock.now()).strftime("%H:%M"), "15:00")
        until = DT(2026, 11, 2, 11, 0)
        code, res, lines, fired, clock = self.loop(live_provider(no_breakout()), "2026-11-02 10:30", every=300,
                                                   until=until)
        self.assertEqual(code, 1)
        self.assertIn("--until 11:00", lines[-1])

    def test_closed_day_and_repeated_errors(self):
        code, _, lines, _, _ = self.loop(live_provider(doc()), "2026-10-31 10:00")
        self.assertEqual(code, 1)
        self.assertIn("weekend", lines[0])

        def broken(now):
            raise entry.EntryError("Yahoo did not answer")
        code, _, lines, _, _ = self.loop(broken, "2026-11-02 10:00", every=30)
        self.assertEqual(code, 1)
        self.assertIn("Stopping after 5 failed reads", lines[-1])


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def test_check_write_is_the_contract_shape(self):
        code, text, _ = run(["check", "SBIN", "--offline", SBIN, "--now", "2026-11-02 10:25", "--write"])
        self.assertEqual(code, 0)
        self.assertIn("TRIGGERED 10:25 AM at Rs 978.80", text)
        self.assertIn("/trader-exit", text)
        with open(os.path.join("trader", "entry.json")) as fh:
            e = json.load(fh)
        want = {"created_by": "trader-entry", "symbol": "SBIN.NS", "setup": "orb", "side": "buy", "date": "2026-11-02",
                "status": "triggered", "time": "10:25 AM", "bar_start": "10:20", "bar_index": 13, "price": 978.8,
                "level": 978.45, "interval": "5m", "opening_range": {"high": 978.45, "low": 968.75, "minutes": 15},
                "source": "yahoo", "checked_at": "2026-11-02T04:55:00Z"}
        for k, v in want.items():
            self.assertEqual(e[k], v, k)

    def test_check_waiting_json_and_exit_codes(self):
        code, text, _ = run(["check", "SBIN", "--offline", SBIN, "--now", "2026-11-02 10:22", "--json"])
        self.assertEqual(code, 1)
        r = json.loads(text)
        self.assertEqual(r["status"], "waiting")
        self.assertNotIn("_bars", r)
        code, text, _ = run(["check", "SBIN", "--offline", SBIN, "--now", "2026-11-02 10:22", "--write", "e.json"])
        with open("e.json") as fh:
            self.assertEqual(json.load(fh)["status"], "waiting")
        self.assertIn("still forming", text)

    def test_offline_gz_folder_and_mismatch(self):
        os.mkdir("charts")
        with open(SBIN, "rb") as src, gzip.open(os.path.join("charts", "SBIN.json.gz"), "wb") as dst:
            dst.write(src.read())
        code, text, _ = run(["check", "sbin", "--offline", "charts", "--now", "2026-11-02 10:25"])
        self.assertEqual(code, 0)
        code, _, err = run(["check", "RELIANCE", "--offline", SBIN])
        self.assertEqual(code, 1)
        self.assertIn("holds SBIN.NS, not RELIANCE.NS", err)

    def test_longs_only_and_flag_errors(self):
        code, _, err = run(["check", "SBIN", "--offline", SBIN, "--side", "short"])
        self.assertEqual(code, 1)
        self.assertIn("v2 plans longs only", err)
        code, _, err = run(["check", "SBIN", "--offline", SBIN, "--level", "900"])
        self.assertIn("--level is for --setup level", err)
        code, _, err = run(["check", "SBIN", "--offline", SBIN, "--setup", "level"])
        self.assertIn("needs --level", err)

    def test_config_is_read(self):
        os.mkdir("trader")
        with open(os.path.join("trader", "config.json"), "w") as fh:
            json.dump({"no_entries_after": "10:20"}, fh)
        code, text, _ = run(["check", "SBIN", "--offline", SBIN, "--now", "2026-11-02 10:25"])
        self.assertEqual(code, 1)
        self.assertIn("EXPIRED", text)
        with open(os.path.join("trader", "config.json"), "w") as fh:
            fh.write("{nope")
        code, _, err = run(["check", "SBIN", "--offline", SBIN])
        self.assertIn("not valid JSON", err)

    def test_watch_replays_the_file_and_writes_the_entry(self):
        code, text, _ = run(["watch", "SBIN", "--offline", SBIN, "--now", "2026-11-02 09:50", "--every", "30"])
        self.assertEqual(code, 0)
        self.assertIn("10:20 bar  closed Rs 978.80  TRIGGERED", text)
        with open(os.path.join("trader", "entry.json")) as fh:
            self.assertEqual(json.load(fh)["bar_index"], 13)
        code, text, _ = run(["watch", "SBIN", "--offline", SBIN, "--now", "2026-11-02 09:50", "--until", "10:00",
                             "--out", "x.json"])
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists("x.json"))

    def test_watchlist(self):
        os.mkdir("charts")
        shutil.copy(SBIN, os.path.join("charts", "SBIN.json"))
        shutil.copy(DEMO, os.path.join("charts", "DEMO.json"))
        os.mkdir("trader")
        with open(os.path.join("trader", "watchlist.json"), "w") as fh:
            json.dump({"created_by": "trader-scanner", "hits": [
                {"symbol": "SBIN", "setups": ["orb"], "or_high": 978.45, "or_low": 968.75},
                {"symbol": "ZZZZ", "setups": ["orb"]}, {"symbol": "DEMO", "setups": ["orb"]}]}, fh)
        code, text, _ = run(["watchlist", "--offline", "charts", "--now", "2026-11-02 10:25"])
        self.assertEqual(code, 0)
        rows = text.splitlines()
        self.assertEqual(rows[1].split()[:3], ["SBIN", "triggered", "10:25"])
        self.assertIn("Rs 978.80", rows[1])
        self.assertIn("Rs 978.45", rows[1])
        self.assertIn("ZZZZ          error: no offline file", rows[2])
        self.assertIn("DEMO          error: DEMO has 1m bars", rows[3])
        self.assertIn("1 of 3 triggered", text)
        code, text, _ = run(["watchlist", "--offline", "charts", "--now", "2026-11-02 10:22", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(text)[0]["result"]["status"], "waiting")
        code, _, err = run(["watchlist", "--watchlist", "missing.json"])
        self.assertIn("run /trader-scanner first", err)


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-entry", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        with open(os.path.join(ROOT, "trader-risk", "SKILL.md"), encoding="utf-8") as fh:
            risk = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-entry\n"))
        self.assertGreater(len(text.splitlines()), 60)
        self.assertEqual(text[text.index("## Safety"):], risk[risk.index("## Safety"):])
        low = " ".join(text.lower().split())
        for must in ("bar by bar", "can lag", "day trading loses most people money", "/trader-exit", "longs only", "in the background", "/loop", "nothing was placed", "10:25 am", "rs 978.80", "bar 13", "ist", "nse", "reliance.ns"):
            self.assertIn(must, low)
        for never in ("\u2014", "tick " + "by tick", "real " + "time", "pro" + "fit", "nyse", "new york", "tsla"):
            self.assertNotIn(never, low)


if __name__ == "__main__":
    unittest.main()
