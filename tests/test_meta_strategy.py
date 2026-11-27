"""Priority 6 research (webapp/research/meta_strategy_study.py): strategies, past-success causality, decisions, verdict rules."""
import datetime
import glob
import json
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "webapp", "backend"))
sys.path.insert(0, os.path.join(ROOT, "webapp", "research"))

try:
    import numpy as np
    import meta_strategy_study as S
    import ml_meta_label as M
    import regime_study as RS
    from dtapp import discovery as D
    HAVE = True
except ImportError:
    HAVE = False


def weekdays(n):
    out, d = [], datetime.date(2024, 1, 1)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


def walk(seed, n=420, drift=0.0005, vol=0.016, base=200.0):
    r = random.Random(seed)
    ds, rows, c = weekdays(n), [], base
    for i in range(n):
        o = c * (1 + r.gauss(0, 0.004))
        c = o * (1 + r.gauss(drift, vol))
        h, l = max(o, c) * (1 + abs(r.gauss(0, 0.004))), min(o, c) * (1 - abs(r.gauss(0, 0.004)))
        rows.append({"d": ds[i], "o": o, "h": h, "l": l, "c": c, "v": 3_000_000 * (1 + abs(r.gauss(0, 0.5)))})
    return D.prepare(rows)


def world(n_stocks=40):
    stocks = {"T%02d" % i: walk(200 + i, drift=0.0003 + 0.0001 * (i % 5)) for i in range(n_stocks)}
    return stocks, {k: "Sector%d" % (i % 4) for i, k in enumerate(stocks)}, walk(9, drift=0.0007, vol=0.008, base=20000.0)


@unittest.skipUnless(HAVE, "numpy / scikit-learn missing: run webapp/test.sh")
class Pieces(unittest.TestCase):
    def test_rsi_matches_a_hand_computed_value(self):
        up = S.rsi_array([float(i) for i in range(1, 40)])
        self.assertEqual(up[14], 100.0)                                  # only gains
        flat_then_drop = S.rsi_array([100.0] * 20 + [90.0] * 5)
        self.assertLess(flat_then_drop[-1], 50)
        self.assertIsNone(S.rsi_array([1.0] * 10)[5])

    def test_decide_uses_the_margin(self):
        d = S.decide(np.array([0.60, 0.47, 0.30]), 0.45)
        self.assertEqual(list(d), ["TRADE", "WAIT", "REJECT"])

    def test_selection_verdict_needs_an_interval_above_zero(self):
        self.assertEqual(S.selection_verdict(-0.1, 100, [-0.2, 0.0], -0.2, 0.001)[0], "NO EDGE")
        self.assertEqual(S.selection_verdict(0.03, 254, [-0.09, 0.165], 0.0, 0.0005)[0], "INCONCLUSIVE")      # the first-run case
        self.assertEqual(S.selection_verdict(0.2, 10, [0.1, 0.3], 0.1, 0.001)[0], "INCONCLUSIVE")              # too few days
        self.assertEqual(S.selection_verdict(0.2, 80, [0.1, 0.3], -0.01, 0.001)[0], "INCONCLUSIVE")            # dies at 0.4% costs
        self.assertTrue(S.selection_verdict(0.2, 80, [0.1, 0.3], 0.1, 0.001)[0].startswith("EDGE"))


@unittest.skipUnless(HAVE, "numpy / scikit-learn missing: run webapp/test.sh")
class Causality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stocks, cls.sectors, cls.index = world()
        cls.regs = RS.regimes_for(cls.index)
        cls.rsis = {s: S.rsi_array(v["c"]) for s, v in cls.stocks.items()}
        cls.rows = S.build_rows(cls.stocks, cls.sectors, cls.index, cls.rsis, cls.regs)
        S.add_features(cls.rows, cls.stocks, cls.rsis, cls.index)

    def test_all_five_strategies_can_fire_and_orb_is_not_claimed(self):
        fired = {r["strat"] for r in self.rows}
        self.assertTrue({"BREAKOUT20", "MOMENTUM", "OVERSOLD_BOUNCE"} <= fired, fired)
        self.assertNotIn("ORB", S.STRATEGIES)
        src = open(os.path.join(ROOT, "webapp", "research", "meta_strategy_study.py"), encoding="utf-8").read()
        self.assertIn("ORB needs intraday history", src)

    def test_signals_use_no_future_bars(self):
        rr = random.Random(2)
        for k in rr.sample(range(70, 400), 12):
            day = self.index["d"][k]
            full = S.signals_for_day(self.stocks, self.rsis, self.sectors, self.index, k, D.sector_relatives(self.stocks, self.sectors, self.index, day))
            cut_stocks = {}
            for sym, s in self.stocks.items():
                p = s["pos"].get(day)
                if p is not None:
                    cut_stocks[sym] = D.prepare([{"d": s["d"][j], "o": s["o"][j], "h": s["h"][j], "l": s["l"][j], "c": s["c"][j], "v": s["v"][j]} for j in range(p + 1)])
            cut_index = D.prepare([{"d": self.index["d"][j], "o": self.index["o"][j], "h": self.index["h"][j], "l": self.index["l"][j], "c": self.index["c"][j], "v": self.index["v"][j]} for j in range(k + 1)])
            cut_rsis = {sym: S.rsi_array(s["c"]) for sym, s in cut_stocks.items()}
            part = S.signals_for_day(cut_stocks, cut_rsis, self.sectors, cut_index, k, D.sector_relatives(cut_stocks, self.sectors, cut_index, day))
            key = lambda sig: (sig[0], sig[1], sig[2])
            self.assertEqual(sorted(map(key, full)), sorted(map(key, part)), "signals on bar %d changed when future bars were removed" % k)

    def test_past_success_uses_only_trades_that_had_already_exited(self):
        check = S.verify_past_success(self.rows, n=200)
        self.assertLess(check["max_abs_diff"], 1e-9)
        early = [r for r in self.rows if r["past_n"] < S.MIN_PAST]
        self.assertTrue(early)
        self.assertTrue(all(r["past_success"] == 0.0 for r in early))     # too little history: neutral, never a guess

    def test_a_tampered_past_success_is_caught(self):
        rows = [dict(r) for r in self.rows]
        victim = next(r for r in rows if r["past_n"] >= S.MIN_PAST)
        victim["past_success"] += 0.5
        with self.assertRaises(AssertionError):
            S.verify_past_success(rows, n=len(rows))

    def test_exit_is_never_before_entry(self):
        for r in self.rows:
            self.assertGreaterEqual(r["exit_k"], r["k"] + 1)

    def test_features_have_a_fixed_width_and_no_nan(self):
        widths = {len(r["x"]) for r in self.rows}
        self.assertEqual(len(widths), 1)
        self.assertFalse(any(np.isnan(v) for r in self.rows[:500] for v in r["x"]))

    def test_study_is_reproducible_and_states_verdicts(self):
        a = S.study(self.stocks, self.sectors, self.index, datetime.date(2030, 1, 1), boot=200, perm=200)
        b = S.study(self.stocks, self.sectors, self.index, datetime.date(2030, 1, 1), boot=200, perm=200)
        self.assertEqual(json.dumps(a, sort_keys=True, default=str), json.dumps(b, sort_keys=True, default=str))
        self.assertIn(a["verdict"]["overall"], ("EDGE", "INCONCLUSIVE", "NO EDGE"))
        self.assertIn("ORB", a["not_tested"])
        self.assertLess(a["past_success_check"]["max_abs_diff"], 1e-9)


class Isolation(unittest.TestCase):
    def test_no_order_broker_or_network_code(self):
        src = open(os.path.join(ROOT, "webapp", "research", "meta_strategy_study.py"), encoding="utf-8").read().lower()
        for bad in ("placeorder", "modifyorder", "cancelorder", "angel_exec", "trader-broker", "smartapi", "urlopen", "requests."):
            self.assertNotIn(bad, src)

    def test_the_live_app_does_not_import_it(self):
        for f in glob.glob(os.path.join(ROOT, "webapp", "backend", "dtapp", "*.py")):
            src = open(f, encoding="utf-8").read()
            self.assertNotIn("meta_strategy_study", src, f)
            self.assertNotIn("sklearn", src, f)


if __name__ == "__main__":
    unittest.main()
