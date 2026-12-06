"""The live panel (webapp/backend/dtapp/live.py): symbol choice, honest labels, closed-bar breakouts, the shared feed."""
import datetime
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "webapp", "backend"))

from dtapp import clock, config, live  # noqa: E402
from dtapp.services import App  # noqa: E402

IST = clock.IST
NOW = clock.parse_ist("2026-11-03 10:02")          # a trading Tuesday, market open


def ts(hhmm, day="2026-11-03"):
    return int(clock.parse_ist("%s %s" % (day, hhmm)).timestamp())


def bar(hhmm, o, h, l, c, v=1000, day="2026-11-03"):
    return {"t": ts(hhmm, day), "o": o, "h": h, "l": l, "c": c, "v": v}


def chart(*bars, prev=100.0):
    return {"bars": list(bars), "prev_close": prev}


OR = [bar("09:15", 100, 102, 99, 101), bar("09:20", 101, 103, 100, 102), bar("09:25", 102, 102.5, 100.5, 101)]


class Levels(unittest.TestCase):
    def test_opening_range_needs_all_three_closed_bars(self):
        lv = live.levels(chart(*OR), NOW)
        self.assertEqual((lv["or_high"], lv["or_low"], lv["or_mid"]), (103, 99, 101.0))
        early = live.levels(chart(*OR), clock.parse_ist("2026-11-03 09:29"))        # 09:25 bar still forming
        self.assertIsNone(early["or_high"])

    def test_bars_not_yet_closed_are_ignored(self):
        lv = live.levels(chart(*OR, bar("10:00", 101, 110, 101, 109)), NOW)          # 10:00 bar closes at 10:05
        self.assertEqual(lv["last_close"], 101)
        self.assertEqual(lv["high"], 103)

    def test_vwap_is_volume_weighted_typical_price(self):
        lv = live.levels(chart(bar("09:15", 10, 12, 8, 10, 100), bar("09:20", 10, 22, 18, 20, 300)), NOW)
        self.assertAlmostEqual(lv["vwap"], (10 * 100 + 20 * 300) / 400.0)

    def test_before_the_first_bar_the_previous_session_is_shown(self):
        lv = live.levels(chart(bar("15:25", 1, 1, 1, 98, day="2026-11-02")), clock.parse_ist("2026-11-03 09:16"))
        self.assertEqual(lv["last_close"], 98)
        self.assertIsNone(lv["or_high"])


class Breakout(unittest.TestCase):
    def test_a_tick_above_the_high_is_not_a_breakout(self):
        lv = live.levels(chart(*OR), NOW)
        self.assertEqual(live.breakout(lv, 104), "above_wait_close")
        self.assertEqual(live.breakout(lv, 102), "inside")
        self.assertEqual(live.breakout(lv, 98), "below")

    def test_a_closed_bar_above_the_high_is(self):
        lv = live.levels(chart(*OR, bar("09:30", 101, 104, 101, 103.5)), NOW)
        self.assertEqual(live.breakout(lv, 103.2), "closed_above")

    def test_no_range_no_verdict(self):
        self.assertIsNone(live.breakout(live.levels(None, NOW), 100))


class Labels(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(live.label("open", True, "realtime", 1, 25), "DEMO")
        self.assertEqual(live.label("open", False, "realtime", None, 25), "UNAVAILABLE")
        self.assertEqual(live.label("closed", False, "realtime", 1, 25), "CLOSED")
        self.assertEqual(live.label("open", False, "realtime", 26 * 60, 25), "STALE")
        self.assertEqual(live.label("open", False, "realtime", 2, 25), "LIVE")
        self.assertEqual(live.label("open", False, "delayed", 2, 25), "DELAYED")

    def test_row_carries_time_age_and_trade_pnl(self):
        q = {"ltp": 105.0, "feed_time": NOW - datetime.timedelta(seconds=4), "bid": 104.9, "ask": 105.1}
        t = {"id": 1, "entry_price": 100.0, "qty": 10, "stop": 98.0, "target": 106.0}
        r = live.make_row("SBIN", "trade", q, live.levels(chart(*OR), NOW), NOW, "open", False, "realtime", 25, [t])
        self.assertEqual((r["status"], r["age_s"], r["source"], r["change_pct"]), ("LIVE", 4.0, "quote", 5.0))
        self.assertEqual(r["trades"][0]["pnl"], 50.0)
        self.assertEqual(r["breakout"], "above_wait_close")

    def test_without_a_quote_the_bar_close_is_used_and_said(self):
        r = live.make_row("SBIN", "watch", None, live.levels(chart(*OR), NOW), NOW, "open", False, "delayed", 25)
        self.assertEqual((r["source"], r["ltp"]), ("5m bar close", 101))
        self.assertEqual(r["price_time"], "2026-11-03T09:30:00+05:30")    # the 09:25 bar ends at 09:30
        self.assertEqual((r["age_s"], r["status"]), (32 * 60.0, "STALE"))  # 32 min old > the 25 min limit


class FakeAngel:
    """Angel-like provider: quotes plus a 5-minute chart; counts calls."""
    name, kind = "fake angel", "realtime"

    def __init__(self, fail=False):
        self.quote_calls, self.fail, self.health = 0, fail, None

    def quotes(self, symbols, now):
        self.quote_calls += 1
        if self.fail:
            raise RuntimeError("down")
        return {s: {"ltp": 104.0, "feed_time": now - datetime.timedelta(seconds=1)} for s in symbols}, {}

    def effective_kind(self, now):
        return "delayed"                                   # declared real-time, but no passing health check

    def intraday(self, sym, now):
        return {"chart": chart(*OR), "status": "DELAYED", "source": self.name, "as_of": None, "error": None}

    def daily(self, symbols, now):
        return {}, {}


def real_app(market, watch=("SBIN", "INFY")):
    s = config.Settings(demo=False, db_path=":memory:", watchlist=watch)
    app = App(s, market=market)
    app.now = lambda: NOW
    app.discovered_symbols = lambda: []
    return app


class Feed(unittest.TestCase):
    def test_trades_come_first_and_the_list_is_capped(self):
        app = real_app(FakeAngel(), watch=tuple("S%02d" % i for i in range(15)))
        app.store.x("INSERT INTO trades(symbol, entry_price, qty, stop, target, opened_at, note, source) VALUES('ZEEL',1,1,NULL,NULL,'x','','user')")
        picked = live.pick_symbols(app)
        self.assertEqual(picked[0], ("ZEEL", "trade"))
        self.assertEqual(len(picked), live.MAX_SYMBOLS)
        self.assertEqual(len({p[0] for p in picked}), live.MAX_SYMBOLS)

    def test_an_empty_desk_is_filled_with_liquid_stocks_labelled_as_filler(self):
        app = real_app(FakeAngel(), watch=())
        app.watch_symbols = lambda: []
        picked = live.pick_symbols(app)
        self.assertEqual(len(picked), live.MAX_SYMBOLS)
        self.assertEqual({r for _, r in picked}, {"liquid"})

    def test_one_quote_batch_per_tick_shared_by_every_tab(self):
        t = [0.0]
        m = FakeAngel()
        f = live.LiveFeed(real_app(m), clock_fn=lambda: t[0])
        a = f.snapshot()
        f.snapshot()
        self.assertEqual(m.quote_calls, 1)
        self.assertEqual(a["interval_s"], live.TICK_OPEN)
        t[0] += live.TICK_OPEN
        f.snapshot()
        self.assertEqual(m.quote_calls, 2)

    def test_declared_realtime_without_a_passing_check_is_delayed(self):
        snap = live.LiveFeed(real_app(FakeAngel())).snapshot()
        self.assertEqual({r["status"] for r in snap["rows"]}, {"DELAYED"})
        self.assertEqual(snap["rows"][0]["source"], "quote")
        self.assertIn("CLOSE above", snap["note"])

    def test_the_web_process_runs_its_own_health_check_while_open(self):
        m = FakeAngel()
        m.checks = 0

        def check(now):
            m.checks += 1
            m.health = {"status": "LIVE", "detail": "ok", "checked_at": now}
            return m.health
        m.check_health = check
        m.effective_kind = lambda now: "realtime" if m.health and m.health["status"] == "LIVE" else "delayed"
        snap = live.LiveFeed(real_app(m)).snapshot()
        self.assertEqual(m.checks, 1)
        self.assertEqual({r["status"] for r in snap["rows"]}, {"LIVE"})

    def test_a_quote_failure_falls_back_to_bars_and_says_so(self):
        snap = live.LiveFeed(real_app(FakeAngel(fail=True))).snapshot()
        self.assertEqual({r["source"] for r in snap["rows"]}, {"5m bar close"})
        self.assertIn("quotes failed", snap["errors"]["SBIN"])

    def test_outside_market_hours_prices_are_closed(self):
        app = real_app(FakeAngel())
        app.now = lambda: clock.parse_ist("2026-11-03 16:00")
        snap = live.LiveFeed(app).snapshot()
        self.assertEqual(snap["phase"], "after-close")
        self.assertEqual(snap["interval_s"], live.TICK_IDLE)
        self.assertEqual({r["status"] for r in snap["rows"]}, {"CLOSED"})

    def test_the_live_module_never_calls_an_order_api(self):
        with open(os.path.join(ROOT, "webapp", "backend", "dtapp", "live.py"), encoding="utf-8") as fh:
            code = fh.read()
        for bad in ("placeOrder", "modifyOrder", "cancelOrder", "gttCreateRule", "convertPosition"):
            self.assertNotIn(bad, code)


class Chart(unittest.TestCase):
    def test_demo_chart_never_shows_bars_after_the_demo_clock(self):
        app = App(config.Settings(demo=True, db_path=":memory:"))
        sym = app.market.symbols()[0]
        v = live.chart_view(app, sym)
        cutoff = int(app.now().timestamp())
        self.assertTrue(v["bars"])
        self.assertTrue(all(b["t"] + 300 <= cutoff for b in v["bars"]))
        self.assertEqual(len(v["vwap"]), len([b for b in v["bars"] if datetime.datetime.fromtimestamp(b["t"], IST).date() == app.now().date()]))


try:
    from fastapi.testclient import TestClient
    from dtapp import api
    HAVE_API = True
except ImportError:
    HAVE_API = False


@unittest.skipUnless(HAVE_API, "FastAPI not installed: run webapp/test.sh")
class Routes(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(api.create_app(App(config.Settings(demo=True, db_path=":memory:"))))

    def test_live_snapshot_and_stream(self):
        snap = self.client.get("/api/live").json()
        self.assertEqual(snap["mode"], "demo")
        self.assertTrue(all(r["status"] == "DEMO" for r in snap["rows"]))
        with self.client.stream("GET", "/api/stream?limit=2") as s:
            self.assertTrue(s.headers["content-type"].startswith("text/event-stream"))
            self.assertEqual("".join(s.iter_text()).count("event: live"), 2)

    def test_chart_rejects_odd_symbols(self):
        self.assertEqual(self.client.get("/api/chart/a$b").status_code, 422)
        self.assertEqual(self.client.get("/api/chart/SBIN").status_code, 200)


if __name__ == "__main__":
    unittest.main()
