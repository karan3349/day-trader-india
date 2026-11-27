"""Priority 7 research (webapp/research/validation_study.py, india_costs.py, long_data.py). Synthetic data only."""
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
    import india_costs as C
    import long_data as LD
    import validation_study as V
    from dtapp import discovery as D
    HAVE = True
except ImportError:
    HAVE = False


def weekdays(n, start=datetime.date(2015, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


@unittest.skipUnless(HAVE, "numpy / scikit-learn missing: run webapp/test.sh")
class CostModel(unittest.TestCase):
    def test_hand_computed_round_trip_on_one_lakh(self):
        buy = 100000 * (0.1 + 0.015 + 0.00307 + 0.0001) / 100         # STT, stamp duty, exchange, SEBI
        sell = 100000 * (0.1 + 0.00307 + 0.0001) / 100
        gst = 0.18 * (100000 * 2 * (0.00307 + 0.0001) / 100)
        self.assertAlmostEqual(C.round_trip_inr(100000), buy + sell + gst + 15.34, places=6)
        self.assertAlmostEqual(C.round_trip_inr(100000), 237.82, places=1)

    def test_small_trades_pay_a_larger_percentage_because_of_the_flat_dp_charge(self):
        self.assertGreater(C.round_trip_pct(5000, 0.0), C.round_trip_pct(25000, 0.0))
        self.assertGreater(C.round_trip_pct(25000, 0.0), C.round_trip_pct(100000, 0.0))

    def test_slippage_is_added_on_both_sides(self):
        self.assertAlmostEqual(C.round_trip_pct(25000, 0.10) - C.round_trip_pct(25000, 0.0), 0.20, places=9)

    def test_rates_file_records_its_sources_and_date(self):
        self.assertEqual(C.RATES["verified_on"], "2026-11-27")
        self.assertTrue(all(u.startswith("https://") for u in C.RATES["sources"]))
        self.assertIn("ASSUMPTION", C.RATES["slippage_note"])

    def test_custom_rates_flow_through(self):
        r = dict(C.RATES, brokerage_per_order_inr=20.0)
        self.assertGreater(C.round_trip_inr(25000, r), C.round_trip_inr(25000) + 39.9)


@unittest.skipUnless(HAVE, "numpy / scikit-learn missing")
class PortfolioAndMonteCarlo(unittest.TestCase):
    def row(self, k, exit_k, r0=2.0, stop_pct=0.02, turn=1e9, sym="A"):
        return {"k": k, "exit_k": exit_k, "r0": r0, "cr": 1.0 / (100.0 * stop_pct), "turn": turn, "sym": sym}

    def test_one_winning_trade_is_sized_capped_and_net_of_costs(self):
        p = V.portfolio([self.row(10, 15)], slip=0.0)
        gross = 2.0 * 25000 * 0.02                     # 2% stop would need Rs 37,500, so the 50% cap (Rs 25,000) binds
        self.assertAlmostEqual(p["final_equity"], round(50000 + gross - C.round_trip_inr(25000), 0), places=0)
        self.assertEqual(p["trades"], 1)

    def test_risk_is_one_and_a_half_percent_when_the_cap_does_not_bind(self):
        p = V.portfolio([self.row(10, 15, r0=-1.0, stop_pct=0.10)], slip=0.0)      # value Rs 7,500, a full stop-out loses Rs 750
        self.assertAlmostEqual(p["final_equity"], round(50000 - 750 - C.round_trip_inr(7500), 0), places=0)

    def test_at_most_two_positions_and_most_liquid_first(self):
        rows = [self.row(10, 20, sym="LOW", turn=1e6), self.row(10, 20, sym="MID", turn=5e6), self.row(10, 20, sym="TOP", turn=9e6)]
        p = V.portfolio(rows, slip=0.0)
        self.assertEqual(p["trades"], 2)
        later = V.portfolio(rows + [self.row(25, 30, sym="NEXT")], slip=0.0)          # slots free again after day 20
        self.assertEqual(later["trades"], 3)

    def test_a_slot_stays_busy_until_the_trade_exits(self):
        rows = [self.row(10, 40, sym="A"), self.row(10, 40, sym="B"), self.row(20, 25, sym="C")]
        self.assertEqual(V.portfolio(rows, slip=0.0)["trades"], 2)                    # C arrives while both slots are held

    def test_compounding_uses_realised_equity(self):
        rows = [self.row(10, 12, sym="A"), self.row(20, 22, sym="B")]
        two = V.portfolio(rows, slip=0.0)["final_equity"]
        one = V.portfolio(rows[:1], slip=0.0)["final_equity"]
        self.assertGreater(two, one)
        self.assertGreater(two - one, (one - 50000) * 0.9)                              # the second trade is sized on the grown equity

    def test_slippage_lowers_the_result(self):
        r = [self.row(10, 15)]
        self.assertLess(V.portfolio(r, slip=0.2)["final_equity"], V.portfolio(r, slip=0.0)["final_equity"])

    def test_monte_carlo_all_winners_never_loses(self):
        mc = V.monte_carlo(np.full(100, 0.01), np.random.default_rng(1), 500)
        self.assertEqual((mc["prob_end_below_start_pct"], mc["prob_lose_half_pct"]), (0.0, 0.0))
        self.assertGreater(mc["final_multiple_p5_p50_p95"][0], 2.0)

    def test_monte_carlo_all_losers_loses_half(self):
        mc = V.monte_carlo(np.full(100, -0.02), np.random.default_rng(1), 500)
        self.assertEqual((mc["prob_end_below_start_pct"], mc["prob_lose_half_pct"]), (100.0, 100.0))

    def test_monte_carlo_is_reproducible_and_refuses_tiny_samples(self):
        f = np.random.default_rng(3).normal(0.001, 0.02, 200)
        a = V.monte_carlo(f, np.random.default_rng(5), 800)
        b = V.monte_carlo(f, np.random.default_rng(5), 800)
        self.assertEqual(json.dumps(a), json.dumps(b))
        self.assertIn("too few", V.monte_carlo(np.array([0.01, -0.01]), np.random.default_rng(1))["note"])


@unittest.skipUnless(HAVE, "numpy / scikit-learn missing")
class Verdicts(unittest.TestCase):
    def good(self):
        yrs = {str(y): {"n": 80, "avg_R": 0.2} for y in range(2016, 2027)}
        return {"all_period": {"n": 3000, "avg_R": 0.15}, "all_period_ci95": [0.05, 0.25], "random_entry_avg_R": -0.1,
                "slippage_sensitivity": {"0.0": 0.2, "0.05": 0.15, "0.1": 0.1, "0.2": 0.0},
                "by_year": yrs, "split": {"holdout_before_2024-11-27": {"n": 2000, "avg_R": 0.15, "ci95": [0.04, 0.26], "days": 400},
                                          "recent_from_2024-11-27": {"n": 1000, "avg_R": 0.15}}}

    def test_edge_only_when_everything_holds(self):
        self.assertEqual(V.verdict(self.good())[0], "EDGE")

    def test_each_missing_condition_blocks_it(self):
        s = self.good(); s["split"]["holdout_before_2024-11-27"]["ci95"] = [-0.05, 0.3]
        self.assertEqual(V.verdict(s)[0], "INCONCLUSIVE")
        s = self.good(); s["split"]["recent_from_2024-11-27"]["avg_R"] = -0.01
        self.assertEqual(V.verdict(s)[0], "INCONCLUSIVE")
        s = self.good(); s["slippage_sensitivity"]["0.1"] = -0.01
        self.assertEqual(V.verdict(s)[0], "INCONCLUSIVE")
        s = self.good(); s["by_year"] = {str(y): {"n": 80, "avg_R": 0.2 if y < 2019 else -0.2} for y in range(2016, 2027)}
        self.assertEqual(V.verdict(s)[0], "INCONCLUSIVE")
        s = self.good(); s["all_period_ci95"] = [-0.2, 0.3]
        self.assertEqual(V.verdict(s)[0], "INCONCLUSIVE")
        s = self.good(); s["split"]["holdout_before_2024-11-27"]["days"] = 5
        self.assertEqual(V.verdict(s)[0], "INCONCLUSIVE")

    def test_losing_money_is_no_edge_and_tiny_samples_are_inconclusive(self):
        s = self.good(); s["all_period"]["avg_R"] = -0.05
        self.assertEqual(V.verdict(s)[0], "NO EDGE")
        s = self.good(); s["all_period"]["n"] = 50
        self.assertEqual(V.verdict(s)[0], "INCONCLUSIVE")


@unittest.skipUnless(HAVE, "numpy / scikit-learn missing")
class Pieces(unittest.TestCase):
    def test_holdout_is_the_start_of_the_data_every_earlier_study_used(self):
        self.assertEqual(V.HOLDOUT_END, datetime.date(2024, 11, 27))

    def test_split_and_year_tables(self):
        rows = [{"k": i, "date": ("2020-06-01" if i < 30 else "2025-06-01"), "r0": 0.5 if i < 30 else -0.5, "cr": 0.0} for i in range(60)]
        R0 = V.net_r(rows, 0.0, value=1e9)
        sp = V.split_stats(rows, R0, np.random.default_rng(1), 100, "2024-11-27")
        self.assertEqual([sp[k]["n"] for k in sorted(sp)], [30, 30])
        self.assertGreater(sp["holdout_before_2024-11-27"]["avg_R"], 0)
        self.assertLess(sp["recent_from_2024-11-27"]["avg_R"], 0)
        yt = V.years_table(rows, R0, np.random.default_rng(1), 100)
        self.assertEqual(sorted(yt), ["2020", "2025"])

    def test_buy_and_hold_on_a_known_series(self):
        ds = weekdays(300)
        up = D.prepare([{"d": d, "o": 100 * 1.001 ** i, "h": 100 * 1.001 ** i, "l": 100 * 1.001 ** i, "c": 100 * 1.001 ** i, "v": 1} for i, d in enumerate(ds)])
        bh = V.buy_and_hold({"X": up}, up, 0)
        self.assertAlmostEqual(bh["nifty"]["total_return_pct"], round(100 * (1.001 ** 299 - 1), 1), places=1)
        self.assertEqual(bh["nifty"]["max_drawdown_pct"], 0.0)
        self.assertIn("survivorship", bh["equal_weight_same_stocks_daily_rebalanced"]["caveat"])

    def test_impossible_moves_are_flagged(self):
        ds = weekdays(5)
        bars = [{"d": d, "o": c, "h": c, "l": c, "c": c, "v": 1.0} for d, c in zip(ds, (100, 101, 55, 56, 57))]
        self.assertGreater(LD.suspicious(bars), LD.MAX_MOVE)
        self.assertLess(LD.suspicious(bars[:2]), LD.MAX_MOVE)

    def test_drawdown_helper(self):
        self.assertAlmostEqual(V.max_drawdown([1, 2, 1, 3, 1.5]), 0.5)


@unittest.skipUnless(HAVE, "numpy / scikit-learn missing")
class WholeStudy(unittest.TestCase):
    def test_reproducible_long_only_and_no_lookahead(self):
        def walk(seed, n=700, drift=0.0004, vol=0.016, base=200.0):
            r = random.Random(seed)
            ds, rows, c = weekdays(n), [], base
            for i in range(n):
                o = c * (1 + r.gauss(0, 0.004))
                c = o * (1 + r.gauss(drift, vol))
                rows.append({"d": ds[i], "o": o, "h": max(o, c) * 1.004, "l": min(o, c) * 0.996, "c": c, "v": 3_000_000 * (1 + abs(r.gauss(0, 0.5)))})
            return D.prepare(rows)
        stocks = {"Z%02d" % i: walk(300 + i, drift=0.0003 + 0.0001 * (i % 5)) for i in range(60)}
        sectors = {k: "S%d" % (i % 4) for i, k in enumerate(stocks)}
        index = walk(11, drift=0.0006, vol=0.008, base=20000.0)
        a = V.study(stocks, sectors, index, {}, datetime.date(2035, 1, 1), boot=150, mc_sims=300, n_random=300)
        b = V.study(stocks, sectors, index, {}, datetime.date(2035, 1, 1), boot=150, mc_sims=300, n_random=300)
        strip = lambda x: json.dumps(x, sort_keys=True, default=str)
        self.assertEqual(strip(a), strip(b))
        self.assertEqual(a["lookahead_check"]["mismatches"], 0)
        self.assertIn(a["verdict"]["overall"], ("EDGE", "INCONCLUSIVE", "NO EDGE"))
        if "strategies" in a:
            for st, s in a["strategies"].items():
                self.assertIn(s["verdict"], ("EDGE", "INCONCLUSIVE", "NO EDGE"))
                self.assertNotIn("EDGE ", s["verdict"])


class Isolation(unittest.TestCase):
    def test_research_files_have_no_order_or_broker_code(self):
        for name in ("validation_study.py", "india_costs.py", "long_data.py"):
            with open(os.path.join(ROOT, "webapp", "research", name), encoding="utf-8") as fh:
                src = fh.read().lower()
            for bad in ("placeorder", "modifyorder", "cancelorder", "angel_exec", "trader-broker", "smartapi"):
                self.assertNotIn(bad, src, name)

    def test_the_live_app_does_not_import_the_research_code(self):
        for f in glob.glob(os.path.join(ROOT, "webapp", "backend", "dtapp", "*.py")):
            with open(f, encoding="utf-8") as fh:
                src = fh.read()
            for bad in ("validation_study", "india_costs", "long_data", "sklearn"):
                self.assertNotIn(bad, src, f)

    def test_the_long_cache_is_separate_from_the_live_cache(self):
        if HAVE:
            self.assertNotEqual(os.path.abspath(LD.CACHE), os.path.abspath(D.CACHE))


if __name__ == "__main__":
    unittest.main()
