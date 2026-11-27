"""Tests for the isolated ML meta-labeling experiment (webapp/research/ml_meta_label.py). Synthetic data only."""
import datetime
import glob
import json
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "webapp", "research"))

try:
    import numpy as np
    import ml_meta_label as M
    from dtapp import discovery as D
    HAVE = True
except ImportError:
    HAVE = False


def weekdays(n, start=datetime.date(2024, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


def walk(seed, n=420, drift=0.0006, vol=0.015, base=200.0):
    r = random.Random(seed)
    ds, rows, c = weekdays(n), [], base
    for i in range(n):
        o = c * (1 + r.gauss(0, 0.004))
        c = o * (1 + r.gauss(drift, vol))
        h, l = max(o, c) * (1 + abs(r.gauss(0, 0.004))), min(o, c) * (1 - abs(r.gauss(0, 0.004)))
        rows.append({"d": ds[i], "o": o, "h": h, "l": l, "c": c, "v": 2_000_000 * (1 + abs(r.gauss(0, 0.5)))})
    return D.prepare(rows)


def world(n_stocks=18):
    stocks = {"S%02d" % i: walk(100 + i, drift=0.0004 + 0.0001 * (i % 4)) for i in range(n_stocks)}
    sectors = {k: "Sector%d" % (i % 3) for i, k in enumerate(stocks)}
    return stocks, sectors, walk(7, drift=0.0008, vol=0.008, base=20000.0)


@unittest.skipUnless(HAVE, "numpy / scikit-learn missing: run webapp/test.sh")
class Experiment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stocks, cls.sectors, cls.index = world()
        cls.rows = M.build_dataset(cls.stocks, cls.sectors, cls.index, min_score=3)

    def test_there_is_enough_synthetic_signal_data(self):
        self.assertGreater(len(self.rows), 300)

    def test_features_use_no_future_bars(self):
        r = M.check_no_lookahead(self.stocks, self.index, self.rows, n=60)
        self.assertEqual(r["max_abs_diff"], 0.0)

    def test_lookahead_check_would_catch_a_leaky_feature(self):
        orig = M.features_at
        def leaky(s, p, index, k, gate, parts, total, rel):
            v = orig(s, p, index, k, gate, parts, total, rel)
            v[7] = s["c"][min(p + 5, s["n"] - 1)] / s["c"][p]           # peeks 5 bars ahead
            return v
        rows = [dict(r) for r in self.rows]
        for r in rows:
            s = self.stocks[r["sym"]]
            p = s["pos"][datetime.date.fromisoformat(r["date"])]
            r["x"] = leaky(s, p, self.index, r["k"], r["dir"], {"sector": 0, "trend": 0, "breakout": 0, "volume": 0, "liquidity": 0}, r["score"], r["rel"])
        M_features, M.features_at = M.features_at, leaky
        try:
            with self.assertRaises(AssertionError):
                M.check_no_lookahead(self.stocks, self.index, rows, n=60)
        finally:
            M.features_at = M_features

    def test_signals_need_ten_full_bars_after_entry(self):
        for r in self.rows:
            s = self.stocks[r["sym"]]
            p = s["pos"][datetime.date.fromisoformat(r["date"])]
            self.assertLessEqual(p + D.HOLD_DAYS, s["n"] - 1)

    def test_label_matches_the_live_simulation(self):
        for r in random.Random(1).sample(self.rows, 25):
            s = self.stocks[r["sym"]]
            p = s["pos"][datetime.date.fromisoformat(r["date"])]
            live = D.simulate(s, p, r["dir"])[0]            # the app's own function at its default 0.2% cost
            self.assertAlmostEqual(r["r0"] - 0.2 * r["cr"], live, places=9)

    def test_folds_are_chronological_with_an_embargo_and_no_overlap(self):
        folds = M.make_folds(self.rows)
        self.assertGreaterEqual(len(folds), 3)
        days = np.array([r["k"] for r in self.rows])
        last_test_end = -1
        for tr, te in folds:
            self.assertLess(days[tr].max() + M.EMBARGO, days[te].min() + 1)      # embargo respected
            self.assertLess(days[tr].max(), days[te].min())                       # train strictly earlier
            self.assertGreater(days[te].min(), last_test_end)                     # test folds ascend, no overlap
            self.assertTrue(np.all(np.diff(days[te]) >= 0))                       # rows stay in time order: nothing shuffled
            last_test_end = days[te].max()

    def test_metrics_and_confidence_interval(self):
        R = np.array([2.0, -1.0, -1.0, 2.0, -1.0, -1.0])
        days = np.array([1, 1, 2, 3, 4, 5])
        m = M.metrics(R, days)
        self.assertEqual((m["n"], m["win_pct"], m["total_R"]), (6, 33.3, 0.0))
        lo, hi = M.cluster_ci(R, days, np.random.default_rng(1), 500)
        self.assertLess(lo, hi)
        self.assertEqual(M.metrics(np.array([]), np.array([])), {"n": 0})

    def test_data_verification_catches_bad_dates(self):
        s = self.stocks["S00"]
        bad = dict(s, d=list(reversed(s["d"])))
        with self.assertRaises(AssertionError):
            M.verify_data({"S00": bad}, self.index, datetime.date(2030, 1, 1))
        with self.assertRaises(AssertionError):
            M.verify_data({"S00": s}, self.index, datetime.date(2024, 1, 2))      # bars dated after "today"
        ok = M.verify_data({"S00": s}, self.index, datetime.date(2030, 1, 1))
        self.assertEqual(ok["bad_ohlc"], 0)

    def test_report_is_reproducible_and_states_a_verdict(self):
        a = M.experiment(self.stocks, self.sectors, self.index, datetime.date(2030, 1, 1), min_score=3, boot=200, perm=200)
        b = M.experiment(self.stocks, self.sectors, self.index, datetime.date(2030, 1, 1), min_score=3, boot=200, perm=200)
        strip = lambda x: json.dumps({k: v for k, v in x.items() if k != "seconds"}, sort_keys=True, default=str)
        self.assertEqual(strip(a), strip(b))
        self.assertIn(a["verdict"]["overall"], ("EDGE", "INCONCLUSIVE", "NO EDGE"))
        self.assertEqual(a["lookahead_check"]["max_abs_diff"], 0.0)
        for name in a["models"]:
            self.assertIn(a["models"][name]["verdict"], ("EDGE", "INCONCLUSIVE", "NO EDGE"))


@unittest.skipUnless(HAVE, "numpy / scikit-learn missing")
class VerdictRules(unittest.TestCase):
    def result(self, n=500, avg=0.2, rand=0.0, p=0.001, folds=((60, 0.3, 0.0),) * 4, c2=0.2, c4=0.1):
        return {"selected": {"n": n, "avg_R": avg}, "random_mean_avg_R": rand, "p_perm": p,
                "folds": [{"n": a, "avg_R": b, "random_mean_avg_R": c} for a, b, c in folds],
                "cost_sensitivity": {"0.2": {"ml": c2}, "0.4": {"ml": c4}}}

    def test_edge_needs_everything(self):
        self.assertEqual(M.verdict(self.result())[0], "EDGE")
        self.assertNotEqual(M.verdict(self.result(p=0.2))[0], "EDGE")                    # not significant
        self.assertNotEqual(M.verdict(self.result(c4=-0.05))[0], "EDGE")                 # dies at 0.4% costs
        self.assertNotEqual(M.verdict(self.result(folds=((60, 0.3, 0.0), (60, 0.3, 0.0), (60, -0.3, 0.0), (60, -0.3, 0.0))))[0], "EDGE")

    def test_losing_money_is_always_no_edge(self):
        self.assertEqual(M.verdict(self.result(avg=-0.3, rand=-0.33, p=0.1))[0], "NO EDGE")          # slightly better than random, still loses
        self.assertEqual(M.verdict(self.result(avg=-0.1, rand=-0.3, p=0.001))[0], "NO EDGE")

    def test_too_few_trades_is_inconclusive(self):
        self.assertEqual(M.verdict(self.result(n=40))[0], "INCONCLUSIVE")

    def test_positive_but_not_significant_is_inconclusive(self):
        v = M.verdict(self.result(avg=0.05, rand=0.0, p=0.2, folds=((60, 0.1, 0.0), (60, -0.1, 0.0), (60, 0.1, 0.0), (60, 0.1, 0.0))))
        self.assertEqual(v[0], "INCONCLUSIVE")


class Isolation(unittest.TestCase):
    def test_the_live_app_never_imports_the_research_code(self):
        for f in glob.glob(os.path.join(ROOT, "webapp", "backend", "dtapp", "*.py")):
            with open(f, encoding="utf-8") as fh:
                src = fh.read()
            self.assertNotIn("ml_meta_label", src, f)
            self.assertNotIn("sklearn", src, f)

    def test_the_experiment_has_no_order_or_broker_code(self):
        with open(os.path.join(ROOT, "webapp", "research", "ml_meta_label.py"), encoding="utf-8") as fh:
            src = fh.read().lower()
        for bad in ("placeorder", "modifyorder", "cancelorder", "angel_exec", "trader-broker", "smartapi", "urlopen", "requests."):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
