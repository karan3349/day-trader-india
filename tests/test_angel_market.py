"""Angel One market data adapter (webapp/backend/dtapp/angel_market.py), against a stub client. No network."""
import datetime
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "webapp", "backend"))

from dtapp import angel_market as A, clock, config, legacy, market as M, options as O  # noqa: E402

DAY = datetime.date(2026, 11, 3)          # a Tuesday
NOW = clock.parse_ist("2026-11-03 10:30")
MASTER = [{"token": "3045", "symbol": "SBIN-EQ", "name": "SBIN", "exch_seg": "NSE"},
          {"token": "9", "symbol": "SBIN-BE", "name": "SBIN", "exch_seg": "NSE"},
          {"token": "500", "symbol": "SBIN26DEC1000CE", "name": "SBIN", "exch_seg": "NFO"}]


def five_min(day, upto="10:30", start=1000.0, step=0.5):
    """[ISO, o, h, l, c, v] rows from 09:15 to the last bar that began before `upto`."""
    rows, t, px = [], datetime.datetime.combine(day, datetime.time(9, 15), clock.IST), start
    stop = datetime.datetime.combine(day, datetime.time.fromisoformat(upto), clock.IST)
    while t < stop:
        rows.append([t.isoformat(), px, px + 1, px - 1, px + step, 1000])
        px += step
        t += datetime.timedelta(minutes=5)
    return rows


class Client:
    def __init__(self, rows=None, fail_first=None, feed_offset_min=0.5, quote_reply=None, now=NOW):
        self.calls, self.rows, self.fail_first = [], rows, fail_first
        self.quote_calls, self.feed_offset_min, self.quote_reply, self.now = [], feed_offset_min, quote_reply, now

    def getCandleData(self, params):
        self.calls.append(params)
        if self.fail_first and len(self.calls) == 1:
            return self.fail_first
        return {"status": True, "message": "SUCCESS", "errorcode": "", "data": self.rows if self.rows is not None else []}

    def getMarketData(self, mode, tokens):
        """Angel's FULL reply: data.fetched rows with exchFeedTime 'dd-Mon-yyyy HH:MM:SS' (IST), `feed_offset_min` before now."""
        self.quote_calls.append((mode, tokens))
        if self.quote_reply is not None:
            return self.quote_reply
        t = (self.now - datetime.timedelta(minutes=self.feed_offset_min)).strftime("%d-%b-%Y %H:%M:%S")
        rows = [{"symbolToken": tok, "ltp": 100.0, "exchFeedTime": t, "tradeVolume": 1000, "opnInterest": 0,
                 "depth": {"buy": [{"price": 99.9, "quantity": 5, "orders": 1}], "sell": [{"price": 100.1, "quantity": 5, "orders": 1}]}}
                for tok in tokens["NSE"]]
        return {"status": True, "message": "SUCCESS", "errorcode": "", "data": {"fetched": rows, "unfetched": []}}


def market(client, **kw):
    n = {"logins": 0}

    def connect():
        n["logins"] += 1
        return client
    f = {"t": 0.0}
    m = A.AngelMarket(connect=connect, pace=0, quote_pace=0, clock=lambda: f["t"], sleep=lambda s: None, **kw)
    extra = A.eq_tokens([{"token": str(1000 + i), "symbol": "%s-EQ" % s, "name": s, "exch_seg": "NSE"} for i, s in enumerate(A.HEALTH_SAMPLE)])
    m._tokens = dict(extra, **A.eq_tokens(MASTER))          # the real SBIN row (3045) wins over the filler one
    m.n = n
    return m


class Parsing(unittest.TestCase):
    def test_candles_follow_the_documented_shape(self):
        rows = A.parse_candles({"status": True, "data": [["2026-11-03T09:20:00+05:30", 2, 3, 1, 2.5, 7], ["2026-11-03T09:15:00+05:30", 1, 2, 1, 1.5, 0]]})
        self.assertEqual([r[0] for r in rows], sorted(r[0] for r in rows))        # oldest first
        self.assertEqual(rows[0][1:], (1.0, 2.0, 1.0, 1.5, 0))
        self.assertEqual(datetime.datetime.fromtimestamp(rows[0][0], clock.IST).strftime("%H:%M"), "09:15")

    def test_junk_rows_are_dropped_and_a_wrong_shape_is_an_error(self):
        rows = A.parse_candles({"data": [["bad", 1, 2, 1, 1, 0], ["2026-11-03T09:15:00+05:30", 0, 0, 0, 0, 0], [1], "x",
                                         ["2026-11-03T09:20:00+05:30", 1, 2, 1, 1.5, None]]})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][5], 0)
        for bad in (None, {}, {"data": None}, {"data": "x"}):
            with self.assertRaises(A.AngelDataError):
                A.parse_candles(bad)

    def test_tokens_take_only_nse_eq_rows(self):
        self.assertEqual(A.eq_tokens(MASTER), {"SBIN": "3045"})


class Intraday(unittest.TestCase):
    def test_chart_has_the_shape_entry_expects(self):
        prev = five_min(DAY - datetime.timedelta(days=1), "15:30")
        c = Client(prev + five_min(DAY))
        res = market(c).intraday("SBIN", NOW)
        self.assertEqual(res["status"], "DELAYED")                          # not called LIVE unless declared
        ch = res["chart"]
        self.assertEqual(ch["symbol"], "SBIN.NS")
        self.assertEqual(ch["prev_close"], prev[-1][4])
        self.assertTrue(all(b["t"] % 300 == 0 for b in ch["bars"]))
        self.assertEqual(clock.iso(res["as_of"]), "2026-11-03T10:30:00+05:30")
        p = c.calls[0]
        self.assertEqual((p["exchange"], p["symboltoken"], p["interval"]), ("NSE", "3045", "FIVE_MINUTE"))
        self.assertRegex(p["fromdate"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertEqual(p["todate"], "2026-11-03 10:30")

    def test_the_repo_entry_check_runs_on_it(self):
        res = market(Client(five_min(DAY))).intraday("SBIN", NOW)
        ev = legacy.entry().evaluate(res["chart"], clock.naive_utc(NOW), "orb", 15, "5m", None, None,
                                     {"no_entries_before": "09:30", "no_entries_after": "15:00"})
        self.assertIn(ev["status"], ("triggered", "waiting"))
        self.assertEqual(ev["opening_range"] is not None, True)

    def test_old_data_is_stale(self):
        rows = five_min(DAY, "09:50")          # newest closed bar ends 09:50, now is 10:30
        self.assertEqual(market(Client(rows)).intraday("SBIN", NOW)["status"], "STALE")

    def test_declaring_realtime_alone_does_not_make_it_live(self):
        m = market(Client(five_min(DAY)), realtime=True)
        self.assertEqual(m.intraday("SBIN", NOW)["status"], "DELAYED")      # no health check has passed yet

    def test_every_failure_is_unavailable_with_a_reason(self):
        self.assertEqual(market(Client([])).intraday("SBIN", NOW)["status"], "UNAVAILABLE")
        r = market(Client([])).intraday("NOPE", NOW)
        self.assertEqual(r["status"], "UNAVAILABLE")
        self.assertIn("scrip master", r["error"])
        bad = market(Client(fail_first={"status": False, "message": "No Data", "errorcode": "AB9019"})).intraday("SBIN", NOW)
        self.assertEqual(bad["status"], "UNAVAILABLE")
        self.assertIn("AB9019", bad["error"])

    def test_a_failure_with_status_as_text_is_still_a_failure(self):
        # Angel's docs show a failed reply as {"status": "false", ...} (text, not a boolean)
        for status in ("false", False):
            bad = market(Client(fail_first={"status": status, "message": "Login Id or password is invalid", "errorcode": "AB1007"})).intraday("SBIN", NOW)
            self.assertEqual(bad["status"], "UNAVAILABLE", status)
            self.assertIn("AB1007", bad["error"])
        self.assertTrue(O.failed({"success": False, "errorCode": "AB4018"}))
        self.assertFalse(O.failed({"status": True, "message": "SUCCESS"}))
        self.assertFalse(O.failed(None))

    def test_options_calls_respect_the_one_request_a_second_limit(self):
        self.assertGreaterEqual(O.PACE, 1.0)

    def test_charts_are_cached_for_a_minute(self):
        c = Client(five_min(DAY))
        m = market(c)
        m.intraday("SBIN", NOW)
        m.intraday("SBIN", NOW)
        self.assertEqual(len(c.calls), 1)

    def test_login_failure_is_unavailable_without_secrets(self):
        def boom():
            raise O.OptionsError("login failed (the secret is not here)")
        m = A.AngelMarket(connect=boom, pace=0, sleep=lambda s: None)
        m._tokens = A.eq_tokens(MASTER)
        r = m.intraday("SBIN", NOW)
        self.assertEqual(r["status"], "UNAVAILABLE")


class Sessions(unittest.TestCase):
    def test_an_expired_token_logs_in_once_more_then_works(self):
        c = Client(five_min(DAY), fail_first={"status": False, "message": "Invalid Token", "errorcode": "AG8001"})
        m = market(c)
        self.assertEqual(m.intraday("SBIN", NOW)["status"], "DELAYED")
        self.assertEqual(m.n["logins"], 2)
        self.assertEqual(len(c.calls), 2)

    def test_a_rate_limit_waits_once_and_retries(self):
        sleeps = []
        c = Client(five_min(DAY), fail_first={"status": False, "message": "Access denied because of exceeding access rate", "errorcode": "AB1004"})
        m = market(c)
        m._sleep = sleeps.append
        self.assertEqual(m.intraday("SBIN", NOW)["status"], "DELAYED")
        self.assertIn(1.5, sleeps)

    def test_logs_in_again_on_a_new_day(self):
        c = Client(five_min(DAY))
        m = market(c)
        m.sdk_client(NOW)
        m.sdk_client(NOW + datetime.timedelta(hours=2))
        self.assertEqual(m.n["logins"], 1)
        m.sdk_client(NOW + datetime.timedelta(days=1))
        self.assertEqual(m.n["logins"], 2)


class Daily(unittest.TestCase):
    def rows(self, n=70):
        out, d, px = [], DAY - datetime.timedelta(days=n * 2), 100.0
        while d < DAY:
            if d.weekday() < 5:
                out.append(["%sT00:00:00+05:30" % d.isoformat(), px, px + 2, px - 2, px + 1, 900000])
                px += 1
            d += datetime.timedelta(days=1)
        return out

    def test_series_feed_the_repo_daily_scan(self):
        m = market(Client(self.rows()))
        data, failed = m.daily(["SBIN", "NOPE"], NOW)
        self.assertEqual(set(data), {"SBIN"})
        self.assertIn("scrip master", failed["NOPE"])
        s = data["SBIN"]
        self.assertEqual(len(s["t"]), len(s["c"]))
        hits, counts, last = legacy.scan().scan_daily(data, ["SBIN"], clock.naive_utc(NOW), 50.0, 500000)
        self.assertEqual(counts["fetched"], 1)
        self.assertEqual(counts["scanned"], 1)
        self.assertIsNotNone(last)

    def test_a_failed_login_fails_every_symbol_fast(self):
        def boom():
            raise O.OptionsError("login failed")
        m = A.AngelMarket(connect=boom, pace=0, sleep=lambda s: None)
        m._tokens = A.eq_tokens(MASTER)
        data, failed = m.daily(["SBIN", "SBIN2"], NOW)
        self.assertEqual(data, {})
        self.assertEqual(set(failed), {"SBIN", "SBIN2"})


class Quotes(unittest.TestCase):
    def test_symbols_go_in_batches_of_fifty_in_full_mode(self):
        c = Client()
        m = market(c)
        m._tokens = {"S%d" % i: str(i) for i in range(120)}
        data, failed = m.quotes(["S%d" % i for i in range(120)] + ["NOPE"], NOW)
        self.assertEqual([len(t["NSE"]) for _, t in c.quote_calls], [50, 50, 20])
        self.assertTrue(all(mode == "FULL" for mode, _ in c.quote_calls))
        self.assertEqual(len(data), 120)
        self.assertIn("scrip master", failed["NOPE"])
        self.assertEqual(clock.iso(data["S0"]["feed_time"]), "2026-11-03T10:29:30+05:30")

    def test_an_unfetched_or_priceless_token_is_a_stated_failure(self):
        reply = {"status": True, "data": {"fetched": [{"symbolToken": "3045", "ltp": None}], "unfetched": []}}
        data, failed = market(Client(quote_reply=reply)).quotes(["SBIN"], NOW)
        self.assertEqual((data, failed), ({}, {"SBIN": "no quote returned"}))

    def test_one_failed_call_does_not_hide_the_other_batches(self):
        c = Client(quote_reply={"status": "false", "message": "boom", "errorcode": "AB1000"})
        m = market(c)
        m._tokens = {"S%d" % i: str(i) for i in range(60)}
        data, failed = m.quotes(["S%d" % i for i in range(60)], NOW)
        self.assertEqual(data, {})
        self.assertEqual(len(failed), 60)
        self.assertEqual(len(c.quote_calls), 2)


class Health(unittest.TestCase):
    def test_fresh_exchange_times_while_open_are_live(self):
        h = market(Client(feed_offset_min=0.5)).check_health(NOW)
        self.assertEqual(h["status"], "LIVE")
        self.assertEqual((h["fresh"], h["sampled"]), (10, 10))

    def test_lagging_times_are_delayed_then_stale(self):
        self.assertEqual(market(Client(feed_offset_min=3.5)).check_health(NOW)["status"], "DELAYED")
        self.assertEqual(market(Client(feed_offset_min=20)).check_health(NOW)["status"], "STALE")

    def test_exchange_time_ahead_of_the_clock_is_unverified_not_live(self):
        h = market(Client(feed_offset_min=-330)).check_health(NOW)         # the classic IST/UTC mix-up
        self.assertEqual(h["status"], "UNVERIFIED")
        self.assertIn("time zone", h["detail"])

    def test_market_closed_is_not_judged_and_makes_no_calls(self):
        c = Client()
        for t in ("2026-11-07 11:00", "2026-11-03 08:30", "2026-11-03 16:00"):       # Saturday, pre-open, after close
            h = market(c).check_health(clock.parse_ist(t))
            self.assertEqual(h["status"], "CLOSED", t)
        self.assertEqual(c.quote_calls, [])

    def test_no_quotes_is_unavailable_and_three_in_a_row_log_in_again(self):
        c = Client(quote_reply={"status": False, "message": "down", "errorcode": "AB1000"})
        m = market(c)
        for i in range(2):
            self.assertEqual(m.check_health(NOW)["status"], "UNAVAILABLE")
        self.assertEqual(m.n["logins"], 1)
        self.assertIn("logging in again", m.check_health(NOW)["detail"])
        m.check_health(NOW)
        self.assertEqual(m.n["logins"], 2)

    def test_quotes_without_a_time_cannot_be_verified(self):
        reply = {"status": True, "data": {"fetched": [{"symbolToken": "1000", "ltp": 5.0}], "unfetched": []}}
        h = market(Client(quote_reply=reply)).check_health(NOW)
        self.assertEqual(h["status"], "UNAVAILABLE")
        self.assertIn("exchange time", h["detail"])

    def test_live_needs_the_declaration_and_a_recent_passing_check(self):
        rows = five_min(DAY)
        undeclared = market(Client(rows))
        undeclared.check_health(NOW)
        self.assertEqual(undeclared.intraday("SBIN", NOW)["status"], "DELAYED")       # healthy, but you never declared it
        m = market(Client(rows), realtime=True)
        m.check_health(NOW)
        self.assertEqual(m.intraday("SBIN", NOW)["status"], "LIVE")
        later = NOW + datetime.timedelta(minutes=A.HEALTH_VALID_MIN + 1)
        m._cache.clear()
        self.assertEqual(m.effective_kind(later), "delayed")                         # the verdict expired
        bad = market(Client(rows, feed_offset_min=20), realtime=True)
        bad.check_health(NOW)
        self.assertEqual(bad.intraday("SBIN", NOW)["status"], "DELAYED")             # a stale feed never reaches LIVE

    def test_the_monitor_job_records_the_feed_card(self):
        from dtapp import services
        from dtapp.db import Store
        s = config.Settings(market_provider="angel", demo_now="2026-11-03 10:30")
        app = services.App(s, store=Store(":memory:"), market=market(Client()))
        app.now = lambda: NOW
        out = app.run_monitor(NOW)
        self.assertEqual(out["feed"], "LIVE")
        card = [p for p in app.store.providers() if p["name"] == "feed"][0]
        self.assertEqual(card["status"], "LIVE")
        self.assertIn("sampled stocks", card["detail"])


class Wiring(unittest.TestCase):
    def test_provider_switch_and_declaration(self):
        s = config.Settings(market_provider="angel")
        self.assertIsInstance(M.make_market(s), A.AngelMarket)
        self.assertEqual(M.make_market(s).kind, "delayed")
        self.assertEqual(M.make_market(config.Settings(market_provider="angel", angel_realtime=True)).kind, "realtime")
        self.assertIsInstance(M.make_market(config.Settings()), M.YahooMarket)

    def test_only_candle_and_login_calls_exist(self):
        with open(os.path.join(ROOT, "webapp", "backend", "dtapp", "angel_market.py"), encoding="utf-8") as fh:
            src = fh.read()
        code = "\n".join(l for l in src.splitlines() if not l.strip().startswith(("#", '"""')))
        for forbidden in ("placeOrder", "modifyOrder", "cancelOrder", "placeOrderFullResponse", "gttCreateRule", "convertPosition"):
            self.assertNotIn(forbidden, code)
        called = set(re.findall(r"_call\(\s*\"(\w+)\"", code))          # every SDK method this file can reach
        self.assertEqual(called, {"getCandleData", "getMarketData"})


if __name__ == "__main__":
    unittest.main()
