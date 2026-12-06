"""ORB study and its data downloader (webapp/research/orb_study.py, orb_data.py), on synthetic bars. No network."""
import datetime
import json
import os
import random
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "webapp", "research"))
sys.path.insert(0, os.path.join(ROOT, "webapp", "backend"))

import numpy as np  # noqa: E402
import orb_data as D  # noqa: E402
import orb_study as S  # noqa: E402
from dtapp import angel_market as A  # noqa: E402
from dtapp import clock  # noqa: E402

IST = clock.IST


def day(overrides=None, flat=100.0, n=75):
    """A quiet day: three range bars (high 100.4, low 99.8, midpoint 100.1) then flat bars; `overrides` = {slot: (o,h,l,c,v)}."""
    bars = {0: (100.0, 100.2, 99.8, 100.0, 1000), 1: (100.0, 100.4, 100.0, 100.2, 1000), 2: (100.2, 100.4, 99.9, 100.1, 1000)}
    for s in range(3, n):
        bars[s] = (flat, flat + 0.1, flat - 0.1, flat, 1000)
    bars.update(overrides or {})
    return bars


BREAK = {3: (100.2, 100.7, 100.2, 100.6, 5000)}      # closes at 100.6 over the range high 100.4: entry 100.6, stop 100.10, target 101.60


def go(extra, **kw):
    bars = dict(BREAK)
    bars.update(extra)
    return S.trade(day(bars, **kw))


class Rule(unittest.TestCase):
    def test_load_days_keeps_the_grid_and_session_only(self):
        d = datetime.date(2025, 1, 6)
        base = datetime.datetime.combine(d, datetime.time(9, 15), IST)
        t = lambda m: int((base + datetime.timedelta(minutes=m)).timestamp())
        rows = [[t(0), 1, 2, 1, 1.5, 9], [t(5), 1, 2, 1, 1.5, 9], [t(7), 1, 2, 1, 1.5, 9], [t(-15), 1, 2, 1, 1.5, 9], [t(375), 1, 2, 1, 1.5, 9]]
        got = S.load_days(rows)
        self.assertEqual(sorted(got[d]), [0, 1])          # 09:22 is off the grid, 09:00 is before the open, 15:30 is after the last bar

    def test_the_range_needs_all_three_bars(self):
        self.assertEqual(S.opening_range(day()), (100.4, 99.8))
        d = day()
        del d[1]
        self.assertIsNone(S.opening_range(d))
        self.assertEqual(S.trade(d), (None, "opening range incomplete"))

    def test_trigger_is_the_first_close_above_the_range_high(self):
        self.assertIsNone(S.find_trigger(day()))                                            # nothing breaks out
        self.assertIsNone(S.find_trigger(day({3: (100.2, 101.0, 100.2, 100.3, 1)})))        # a high above is not a close above
        self.assertEqual(S.find_trigger(day({4: (100.3, 100.9, 100.3, 100.8, 1), 6: (100.3, 100.9, 100.3, 100.8, 1)})), 4)
        late = day({S.LAST_ENTRY_SLOT + 1: (100.3, 100.9, 100.3, 100.8, 1)})
        self.assertIsNone(S.find_trigger(late))                                             # after the 15:00 cutoff
        self.assertEqual(S.find_trigger(day({S.LAST_ENTRY_SLOT: (100.3, 100.9, 100.3, 100.8, 1)})), S.LAST_ENTRY_SLOT)
        missing = day({5: (100.3, 100.9, 100.3, 100.8, 1)})
        del missing[3], missing[4]
        self.assertEqual(S.find_trigger(missing), 5)                                        # missing bars are skipped, not guessed

    def test_target_first_is_two_r(self):
        t, _ = go({4: (100.6, 101.0, 100.4, 101.0, 1), 5: (101.0, 102.0, 100.8, 101.8, 1)})
        self.assertEqual((t["reason"], t["slot"], t["exit_slot"]), ("target", 3, 5))
        self.assertAlmostEqual(t["entry"], 100.6)
        self.assertAlmostEqual(t["stop"], 100.10)
        self.assertAlmostEqual(t["r0"], 2.0, places=6)

    def test_stop_first_is_minus_one_r(self):
        t, _ = go({4: (100.6, 100.7, 99.8, 100.0, 1)})
        self.assertEqual(t["reason"], "stop")
        self.assertAlmostEqual(t["r0"], -1.0, places=6)

    def test_a_bar_touching_both_counts_as_the_stop(self):
        t, _ = go({4: (100.6, 101.9, 99.9, 100.8, 1)})
        self.assertEqual(t["reason"], "stop")

    def test_a_gap_through_the_stop_exits_at_the_open_not_the_stop(self):
        t, _ = go({4: (99.0, 99.5, 98.8, 99.2, 1)})
        self.assertEqual(t["reason"], "stop")
        self.assertAlmostEqual(t["exit"], 99.0)
        self.assertLess(t["r0"], -1.0)

    def test_with_neither_it_exits_at_the_1515_close(self):
        t, _ = go({}, flat=100.7)
        self.assertEqual((t["reason"], t["exit_slot"]), ("time", S.LAST_EXIT_SLOT))
        self.assertAlmostEqual(t["r0"], (100.7 - 100.6) / 0.5, places=6)

    def test_nothing_after_the_entry_is_skipped_and_odd_plans_are_stated(self):
        d = {s: v for s, v in day(BREAK).items() if s <= 3}
        self.assertEqual(S.trade(d), (None, "no bars after the entry"))
        self.assertEqual(S.trade(day()), (None, "no breakout"))

    def test_costs_make_a_zero_trade_a_loss(self):
        rows = [{"r0": 0.0, "cr": 200.0}]               # stop 0.5% from the entry
        self.assertLess(S.net_r(rows, 0.05)[0], 0)
        self.assertGreater(S.net_r(rows, 0.0)[0], S.net_r(rows, 0.2)[0])

    def test_costs_are_the_intraday_model(self):
        import india_costs as C
        self.assertLess(C.round_trip_pct_intraday(20000, 0.0), C.round_trip_pct(20000, 0.0))      # cheaper than delivery before slippage
        self.assertAlmostEqual(C.round_trip_inr_intraday(20000), 21.26, places=1)


class Verdicts(unittest.TestCase):
    def summary(self, avg, n=800, days=300, lo=0.01, h1=0.1, h2=0.1, s01=0.05, yrs=(0.1, 0.1, 0.1), rnd=-0.1):
        mk = lambda a: {"n": n, "days": days, "avg_R": a, "ci95": [lo, a + 0.05], "win_pct": 50.0}
        return {"all_period": mk(avg), "halves": {"first": mk(h1), "second": mk(h2)}, "slippage_sensitivity": {"0.1": s01},
                "by_year": {str(2023 + i): mk(a) for i, a in enumerate(yrs)}, "random_entry": {"avg_R": rnd}}

    def test_losing_money_is_no_edge(self):
        self.assertEqual(S.verdict(self.summary(-0.05))[0], "NO EDGE")

    def test_a_small_sample_is_inconclusive(self):
        self.assertEqual(S.verdict(self.summary(0.2, n=100))[0], "INCONCLUSIVE")

    def test_a_clean_positive_result_is_an_edge_and_each_failure_blocks_it(self):
        self.assertEqual(S.verdict(self.summary(0.1))[0], "EDGE")
        for bad in (dict(lo=-0.01), dict(h2=-0.01), dict(s01=-0.01), dict(yrs=(0.1, -0.1, -0.1)), dict(rnd=0.5)):
            self.assertEqual(S.verdict(self.summary(0.1, **bad))[0], "INCONCLUSIVE", bad)


def synthetic(n_stocks=30, n_days=24, seed=3):
    rng = random.Random(seed)
    out = {}
    for i in range(n_stocks):
        days, px = {}, 100.0 + i
        d = datetime.date(2025, 1, 6)
        while len(days) < n_days:
            if d.weekday() < 5:
                bars, prev = {}, px
                for s in range(75):
                    c = prev * (1 + rng.gauss(0.0, 0.0012))
                    h, l = max(prev, c) * (1 + abs(rng.gauss(0, 0.0006))), min(prev, c) * (1 - abs(rng.gauss(0, 0.0006)))
                    bars[s] = (round(prev, 2), round(h, 2), round(l, 2), round(c, 2), 1000 + rng.randint(0, 500))
                    prev = c
                days[d] = bars
                px = prev
            d += datetime.timedelta(days=1)
        out["S%d" % i] = days
    return out


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stocks = synthetic()
        cls.res = S.study(cls.stocks, boot=200)

    def test_it_agrees_with_the_apps_own_entry_tool_and_has_no_lookahead(self):
        self.assertEqual(self.res["checks"]["look_ahead"]["mismatches"], 0)
        c = self.res["checks"]["against_trader_entry"]
        self.assertGreaterEqual(c["checked"], 50)
        self.assertEqual(c["mismatches"], 0, c["examples"])

    def test_result_shape_and_a_small_sample_is_not_called_an_edge(self):
        r = self.res
        self.assertGreater(r["trades"], 100)
        for k in ("all_period", "halves", "by_year", "slippage_sensitivity", "random_entry", "exits", "info", "costs", "verdict"):
            self.assertIn(k, r)
        self.assertNotEqual(r["verdict"][0], "EDGE")                     # 700-odd synthetic trades on 24 days cannot clear the bar
        self.assertEqual(sum(r["exits"].values()), r["trades"])
        self.assertLess(r["slippage_sensitivity"]["0.2"], r["slippage_sensitivity"]["0"])

    def test_it_is_reproducible(self):
        again = S.study(self.stocks, boot=200)
        self.assertEqual(again["all_period"], self.res["all_period"])
        self.assertEqual(again["random_entry"], self.res["random_entry"])

    def test_the_report_is_written(self):
        with tempfile.TemporaryDirectory() as d:
            md, js = os.path.join(d, "r.md"), os.path.join(d, "r.json")
            S.write_report(self.res, md, js)
            with open(md, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("**Verdict:", text)
            self.assertIn("agreement with the app's own trader-entry", text)
            with open(js, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh)["trades"], self.res["trades"])

    def test_no_data_is_stated(self):
        res = S.study({})
        self.assertEqual(res["verdict"][0], "INCONCLUSIVE")


class Downloader(unittest.TestCase):
    def test_windows_cover_the_period_in_90_day_steps(self):
        w = D.windows(datetime.date(2025, 1, 1), datetime.date(2025, 12, 31))
        self.assertEqual(w[0][0], datetime.date(2025, 1, 1))
        self.assertEqual(w[-1][1], datetime.date(2025, 12, 31))
        self.assertTrue(all((b - a).days <= 89 for a, b in w))
        self.assertTrue(all(w[i][1] + datetime.timedelta(days=1) == w[i + 1][0] for i in range(len(w) - 1)))

    def test_universe_is_stocks_with_options_and_a_cash_token(self):
        master = [{"exch_seg": "NFO", "instrumenttype": "OPTSTK", "name": "SBIN"}, {"exch_seg": "NFO", "instrumenttype": "OPTIDX", "name": "NIFTY"},
                  {"exch_seg": "NFO", "instrumenttype": "OPTSTK", "name": "NOCASH"},
                  {"exch_seg": "NSE", "symbol": "SBIN-EQ", "name": "SBIN", "token": "3045"}, {"exch_seg": "NSE", "symbol": "NIFTY-EQ", "name": "NIFTY", "token": "1"}]
        self.assertEqual(D.fno_universe(master), ["SBIN"])

    def test_run_is_resumable_and_stops_after_repeated_failures(self):
        class Market:
            def __init__(self, fail=()):
                self.calls, self.fail = [], set(fail)

            def candles(self, sym, interval, start, end, now=None):
                self.calls.append(sym)
                if sym in self.fail:
                    raise A.AngelDataError("down")
                return [(int(start.timestamp()), 1.0, 2.0, 1.0, 1.5, 10)]
        old = D.CACHE
        with tempfile.TemporaryDirectory() as tmp:
            D.CACHE = tmp
            try:
                end = datetime.date(2025, 6, 30)
                start = end - datetime.timedelta(days=100)
                m = Market()
                out = D.run(m, ["AAA", "BBB"], start, end, log=lambda s: None)
                self.assertEqual((out["done"], out["skipped"]), (2, 0))
                with open(D.path("AAA"), encoding="utf-8") as fh:
                    self.assertEqual(json.load(fh)["rows"][0][4], 1.5)
                m2 = Market()
                out = D.run(m2, ["AAA", "BBB"], start, end, log=lambda s: None)
                self.assertEqual((out["done"], out["skipped"], m2.calls), (0, 2, []))          # nothing downloaded twice
                bad = Market(fail=["F%d" % i for i in range(20)])
                out = D.run(bad, ["F%d" % i for i in range(20)], start, end, log=lambda s: None)
                self.assertTrue(out["stopped"])
                self.assertEqual(len(out["failed"]), D.MAX_FAILS_IN_A_ROW)
            finally:
                D.CACHE = old

    def test_only_candle_calls_are_made(self):
        with open(os.path.join(ROOT, "webapp", "research", "orb_data.py"), encoding="utf-8") as fh:
            code = fh.read()
        for forbidden in ("placeOrder", "modifyOrder", "cancelOrder", "gttCreateRule", "convertPosition"):
            self.assertNotIn(forbidden, code)


if __name__ == "__main__":
    unittest.main()
