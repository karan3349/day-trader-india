"""Discovery, score and backtest (webapp/backend/dtapp/discovery.py). Synthetic bars test the logic only."""
import datetime
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "webapp", "backend"))

from dtapp import clock, config, discovery as D  # noqa: E402
from dtapp.services import App  # noqa: E402


def days(n, start=datetime.date(2025, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


def bars(closes, vol=1_000_000, spread=0.01, vols=None):
    ds = days(len(closes))
    out = []
    for i, c in enumerate(closes):
        out.append({"d": ds[i], "o": c, "h": c * (1 + spread), "l": c * (1 - spread), "c": c,
                    "v": (vols[i] if vols else vol)})
    return D.prepare(out)


def rising(n=80, step=1.0, base=100.0):
    return [base + step * i for i in range(n)]


class TrendAndScore(unittest.TestCase):
    def test_trend_directions(self):
        self.assertEqual(D.trend_at(bars(rising()), 79), "bull")
        self.assertEqual(D.trend_at(bars([300 - i for i in range(80)]), 79), "bear")
        self.assertEqual(D.trend_at(bars([100.0] * 80), 79), "sideways")
        self.assertEqual(D.trend_at(bars(rising(30)), 29), "sideways")          # too little history

    def test_full_score_for_a_breakout_with_volume_and_strong_sector(self):
        closes = rising(79) + [rising(79)[-1] + 8]
        vols = [2_000_000] * 79 + [6_000_000]
        s = bars(closes, vols=vols)
        total, parts = D.score_at(s, 79, "bull", 3.0)
        self.assertEqual(parts, {"sector": 2, "trend": 2, "breakout": 2, "volume": 1, "liquidity": 1})
        self.assertEqual((total, D.decision(total)), (8, "GO"))
        weak, wp = D.score_at(s, 79, "bull", -2.0)
        self.assertEqual(wp["sector"], 0)
        self.assertEqual(D.score_at(s, 79, "bear", -3.0)[1]["trend"], 0)         # wrong direction scores nothing

    def test_thresholds(self):
        self.assertEqual([D.decision(x) for x in (8, 6, 5, 4, 3, 0)], ["GO", "GO", "WAIT", "WAIT", "SKIP", "SKIP"])

    def test_liquidity_proxy_needs_turnover(self):
        s = bars(rising(), vol=1000)       # about Rs 1.4 lakh a day
        self.assertEqual(D.score_at(s, 79, "bull", 3.0)[1]["liquidity"], 0)

    def test_score_uses_no_future_data(self):
        a = bars(rising(90))
        changed = rising(90)
        for i in range(81, 90):
            changed[i] = 1.0                 # the future crashes
        b = bars(changed)
        self.assertEqual(D.score_at(a, 80, "bull", 2.0), D.score_at(b, 80, "bull", 2.0))
        self.assertEqual(D.trend_at(a, 80), D.trend_at(b, 80))


class DiscoverDay(unittest.TestCase):
    def setUp(self):
        self.index = bars(rising(), spread=0.003)
        self.stocks = {"AAA": bars(rising(79) + [190.0], vols=[1_000_000] * 79 + [3_000_000]),
                       "BBB": bars(rising(80, 0.5)), "CCC": bars(rising(80, 2.0)), "DDD": bars([100.0] * 80)}
        self.sectors = {"AAA": "Banks", "BBB": "Banks", "CCC": "Banks", "DDD": "Banks"}
        self.day = self.index["d"][79]

    def test_sector_needs_three_members(self):
        self.assertEqual(D.sector_relatives({"AAA": self.stocks["AAA"]}, {"AAA": "Banks"}, self.index, self.day), {})
        self.assertIn("Banks", D.sector_relatives(self.stocks, self.sectors, self.index, self.day))

    def test_bull_gate_gives_ce_ideas_only(self):
        r = D.discover(self.stocks, self.sectors, self.index, self.day)
        self.assertEqual(r["gate"], "bull")
        self.assertTrue(r["picks"] or r["wait"])
        for p in r["picks"] + r["wait"]:
            self.assertEqual((p["direction"], p["idea"]), ("bull", "CE"))
        self.assertIn("not chosen", r["note"])             # no invented option contract

    def test_sideways_market_means_wait(self):
        flat = bars([100.0] * 80)
        r = D.discover(self.stocks, self.sectors, flat, flat["d"][79])
        self.assertEqual((r["gate"], r["picks"]), ("sideways", []))
        self.assertIn("wait", r["note"].lower())

    def test_bear_gate_gives_pe_ideas(self):
        idx = bars([300 - i for i in range(80)])
        stocks = {k: bars([300 - 2 * i for i in range(80)]) for k in "AAA BBB CCC".split()}
        r = D.discover(stocks, {k: "Banks" for k in stocks}, idx, idx["d"][79])
        self.assertEqual(r["gate"], "bear")
        self.assertTrue(all(p["idea"] == "PE" for p in r["picks"] + r["wait"]))

    def test_unknown_day(self):
        self.assertEqual(D.discover(self.stocks, self.sectors, self.index, datetime.date(2000, 1, 3))["gate"], "unknown")


def trade_series(extra):
    """60 flat bars (range 2 => ATR 2, so risk 3), then the bars in `extra` as (o, h, l, c)."""
    ds = days(60 + len(extra))
    rows = [{"d": ds[i], "o": 100, "h": 101, "l": 99, "c": 100, "v": 1_000_000} for i in range(60)]
    for k, (o, h, l, c) in enumerate(extra):
        rows.append({"d": ds[60 + k], "o": o, "h": h, "l": l, "c": c, "v": 1_000_000})
    return D.prepare(rows)


class Simulation(unittest.TestCase):
    def test_target_hit(self):
        s = trade_series([(100, 101, 99, 100), (100, 107, 99.5, 106)])
        r, j, why = D.simulate(s, 59, "bull")
        self.assertEqual(why, "target")
        self.assertAlmostEqual(r, (6 - 0.2) / 3.0, places=3)

    def test_stop_hit_and_same_bar_counts_as_stop(self):
        s = trade_series([(100, 107, 96, 100)])       # touches both: the stop wins
        r, j, why = D.simulate(s, 59, "bull")
        self.assertEqual(why, "stop")
        self.assertAlmostEqual(r, (-3 - 0.2) / 3.0, places=3)

    def test_gap_through_the_stop_exits_at_the_open(self):
        s = trade_series([(100, 101, 99.5, 100), (92, 93, 91, 92)])
        r, j, why = D.simulate(s, 59, "bull")
        self.assertEqual(why, "stop (gap)")
        self.assertLess(r, -2.5)

    def test_time_stop_after_ten_bars(self):
        s = trade_series([(100, 101, 99.5, 100.5)] * 12)
        r, j, why = D.simulate(s, 59, "bull")
        self.assertEqual((why, j), ("time", 60 + 9))

    def test_bear_trade_mirrors(self):
        s = trade_series([(100, 100.5, 93, 94)])
        r, j, why = D.simulate(s, 59, "bear")
        self.assertEqual(why, "target")
        self.assertGreater(r, 1.5)

    def test_stats(self):
        st = D.stats([2.0, -1.0, -1.0, 2.0])
        self.assertEqual((st["trades"], st["win_rate_pct"], st["total_R"]), (4, 50.0, 2.0))
        self.assertEqual(D.stats([])["trades"], 0)


class Backtest(unittest.TestCase):
    def test_sideways_index_takes_no_trades(self):
        flat = bars([100.0] * 120)
        stocks = {k: bars(rising(120)) for k in ("A", "B", "C")}
        r = D.backtest(stocks, {k: "S" for k in stocks}, flat)
        self.assertEqual(r["score"]["trades"], 0)

    def test_runs_with_a_trending_market_and_respects_max_open(self):
        idx = bars(rising(160), spread=0.003)
        stocks = {}
        for n, k in enumerate("ABCDEF"):
            closes = rising(160, 1.0 + n * 0.1)
            for i in range(80, 160, 9):
                closes[i] += 6                      # periodic breakouts
            stocks[k] = bars(closes, vols=[1_000_000 + (3_000_000 if i % 9 == 8 else 0) for i in range(160)])
        r = D.backtest(stocks, {k: "S" for k in stocks}, idx, max_open=2)
        self.assertEqual(r["baseline_random_liquid"]["trades"], r["score"]["trades"])
        self.assertIn("first_half", r)
        one = D.backtest(stocks, {k: "S" for k in stocks}, idx, max_open=1)
        self.assertLessEqual(one["score"]["trades"], r["score"]["trades"])


class UniverseAndApp(unittest.TestCase):
    def test_sectors_come_from_the_nse_industry_column(self):
        sec = D.load_universe(os.path.join(ROOT, "tests", "fixtures", "trader-scanner", "symdir", "ind_nifty500list.csv"))
        self.assertEqual(sec["BAJAJ-AUTO"], "Automobile and Auto Components")
        self.assertGreaterEqual(len(sec), 5)

    def test_discovery_runs_first_in_the_day_plan(self):
        s = config.Settings(demo=False, db_path=":memory:")
        jobs = clock.plan_jobs(datetime.date(2026, 11, 3), s, datetime.time(15, 0))
        self.assertEqual([j["name"] for j in jobs[:2]], ["discovery", "daily_scan"])
        self.assertEqual(jobs[0]["slot"].strftime("%H:%M"), "09:15")

    def test_discovered_stocks_feed_the_watchlist_and_scans(self):
        app = App(config.Settings(demo=False, db_path=":memory:"))
        self.assertEqual(app.discovered_symbols(), [])
        day = app.now().date().isoformat()
        app.store.x("INSERT INTO discovery(created_at, day, gate, data) VALUES('x', ?, 'bull', ?)",
                    (day, json.dumps({"day": day, "picks": [{"symbol": "SBIN"}], "wait": [{"symbol": "ITC"}]})))
        self.assertEqual(app.discovered_symbols(), ["SBIN", "ITC"])
        self.assertIn("SBIN", app.watch_symbols())
        self.assertIn("ITC", app.scan_symbols())
        app.store.x("INSERT INTO discovery(created_at, day, gate, data) VALUES('x', '2020-01-01', 'bull', ?)",
                    (json.dumps({"day": "2020-01-01", "picks": [{"symbol": "SBIN"}], "wait": []}),))
        self.assertEqual(app.discovered_symbols(), [])         # an old list is never used as if current

    def test_demo_skips_discovery_honestly(self):
        app = App(config.Settings(demo=True, db_path=":memory:"))
        app.store.claim_job("d", "discovery", "x")
        r = app.run_job("discovery", "d")
        self.assertEqual(r["summary"]["status"], "skipped")
        self.assertEqual(app.dashboard()["discovery"], None)


if __name__ == "__main__":
    unittest.main()
