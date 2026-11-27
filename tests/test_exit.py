"""trader-exit tests. Bars for the ATR stop reuse tests/fixtures/trader-entry/
(SBIN.NS's real Nov 2 2026 five-minute bars, see test_entry.py)."""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from decimal import Decimal

from _load import load, FIX, ROOT

exitp = load("trader-exit", "exit")
entry = load("trader-entry", "entry")

SBIN = os.path.join(FIX, "trader-entry", "SBIN-2026-11-02-5m.json")

# trader/plan.json for the SBIN session, exactly as the contract writes it
SBIN_PLAN = {"created_by": "trader-exit", "symbol": "SBIN.NS", "currency": "INR", "exchange": "NSE", "side": "buy",
             "date": "2026-11-02", "setup": "orb",
             "entry": 978.8, "entry_time": "10:25 AM", "entry_bar": 13, "interval": "5m",
             "opening_range": {"high": 978.45, "low": 968.75, "minutes": 15},
             "stop": 973.6, "stop_rule": "or_mid", "stop_label": "opening-range midpoint",
             "target": 984.0, "target_r": 1.0, "target_label": "1R (one times the risk)",
             "risk_per_share": 5.2, "reward_risk": 1.0, "flat_by": "15:15"}
SBIN_ENTRY = {"created_by": "trader-entry", "symbol": "SBIN.NS", "setup": "orb", "side": "buy", "date": "2026-11-02",
              "status": "triggered", "time": "10:25 AM", "bar_start": "10:20", "bar_index": 13, "price": 978.8,
              "level": 978.45, "interval": "5m", "opening_range": {"high": 978.45, "low": 968.75, "minutes": 15},
              "source": "yahoo", "checked_at": "2026-11-02T04:55:00Z"}


def run(mod, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = mod.main(argv)
    return code, out.getvalue(), err.getvalue()


def c(entry_px, stop, target="2R", oh=978.45, ol=968.75, atr=None, n=None):
    sr, sp = exitp.parse_stop(stop)
    tr, tp = exitp.parse_target(target)
    return exitp.compute(entry_px, sr, sp, tr, tp, oh, ol, atr, n)


class Math(unittest.TestCase):
    def test_sbin_or_mid_1r(self):
        p = c(978.80, "or-mid", "1R")
        self.assertEqual(p["stop"], Decimal("973.60"))           # (978.45 + 968.75) / 2, already on the tick
        self.assertEqual(p["risk"], Decimal("5.20"))
        self.assertEqual(p["target"], Decimal("984.00"))
        self.assertEqual(p["reward_risk"], Decimal("1.00"))
        self.assertEqual(p["target_label"], "1R (one times the risk)")
        self.assertNotIn("rounded down", p["stop_detail"])

    def test_the_midpoint_rounds_down_to_the_tick(self):
        p = c(978.80, "or-mid", "1R", 978.45, 968.70)             # midpoint 973.575
        self.assertEqual(p["stop"], Decimal("973.55"))
        self.assertIn("rounded down to the 0.05 tick", p["stop_detail"])
        self.assertEqual(p["target"], Decimal("984.05"))          # 978.80 + 5.25

    def test_the_default_2r(self):
        p = c(978.80, "or-mid")
        self.assertEqual(p["target"], Decimal("989.20"))
        self.assertEqual(p["target_label"], "2R (two times the risk)")

    def test_raw_yahoo_floats_give_the_same_paise(self):
        p = c(978.7999877929688, "or-mid", "1R", 978.4500122070312, 968.75)
        self.assertEqual((p["entry"], p["stop"], p["target"]), (Decimal("978.80"), Decimal("973.60"), Decimal("984.00")))

    def test_other_stops(self):
        p = c(978.80, "or-low")
        self.assertEqual((p["stop"], p["risk"], p["target"]), (Decimal("968.75"), Decimal("10.05"), Decimal("998.90")))
        p = c(978.80, "price:973.629")
        self.assertEqual(p["stop"], Decimal("973.60"))              # rounds away from the entry
        p = c(978.80, "pct:1")
        self.assertEqual((p["stop"], p["risk"], p["target"]), (Decimal("969.00"), Decimal("9.80"), Decimal("998.40")))
        p = c(978.80, "atr:1.5", atr=2.5036, n=14)
        self.assertEqual(p["stop"], Decimal("975.00"))              # 978.80 - 3.7554 = 975.0446
        self.assertEqual(p["stop_label"], "1.5 x ATR(14) under the entry")

    def test_targets_round_down_to_the_tick_and_price_targets(self):
        p = c(100, "price:99", "1.37R", None, None)
        self.assertEqual(p["target"], Decimal("101.35"))            # 100 + 1.37, down to the tick
        self.assertEqual(p["target_label"], "1.37R (1.37 times the risk)")
        p = c(978.80, "or-mid", "price:990")
        self.assertEqual(p["reward_risk"], Decimal("2.15"))
        self.assertEqual(p["target_label"], "your price (2.15R)")
        self.assertEqual(p["target_r"], Decimal("2.15"))
        self.assertEqual(c(978.80, "or-mid", "price:990.02")["target"], Decimal("990.00"))   # nearest tick
        self.assertEqual(c(978.80, "or-mid", "price:990.03")["target"], Decimal("990.05"))

    def test_rupee_prices_parse(self):
        self.assertEqual(exitp.D("Rs 1,302.50"), Decimal("1302.50"))
        self.assertEqual(exitp.D("\u20b9978.80"), Decimal("978.80"))
        self.assertEqual(exitp.parse_stop("price:Rs 973.60"), ("price", Decimal("973.60")))
        self.assertEqual(exitp.parse_target("price:\u20b9990"), ("price", Decimal("990")))
        self.assertEqual(exitp.money("1302.5"), "Rs 1,302.50")

    def test_refusals_say_why(self):
        cases = [("price:978.80", "2R", "at or above the entry"),
                 ("price:980", "2R", "at or above the entry"),
                 ("or-mid", "price:978", "at or below the entry"),
                 ("price:978.55", "2R", "too tight to survive the spread"),
                 ("pct:0.04", "2R", "too tight to survive the spread")]
        for stop, target, why in cases:
            with self.assertRaises(exitp.PlanError) as cm:
                c(978.80, stop, target)
            self.assertIn(why, str(cm.exception), stop)
        # 0.05% of 978.80 is 0.489: a Rs 0.50 risk is allowed, Rs 0.45 is not
        self.assertEqual(c(978.80, "price:978.30")["risk"], Decimal("0.50"))
        with self.assertRaises(exitp.PlanError):
            c(978.80, "price:978.35")
        # on a cheap share the floor is one tick (0.05): the stop floors to the tick first
        self.assertEqual(c(20.00, "price:19.97", "2R", None, None)["risk"], Decimal("0.05"))
        with self.assertRaises(exitp.PlanError) as cm:
            c(20.02, "price:20.00", "2R", None, None)
        self.assertIn("one tick", str(cm.exception))
        with self.assertRaises(exitp.PlanError):
            c(973.00, "or-mid")                                     # the midpoint is above this entry
        for bad in ("mid-ish", "pct:100", "price:0", "atr:-1"):
            with self.assertRaises(exitp.PlanError):
                exitp.parse_stop(bad)
        for bad in ("0R", "R", "lots", "price:x"):
            with self.assertRaises(exitp.PlanError):
                exitp.parse_target(bad)
        with self.assertRaises(exitp.PlanError):
            c(978.80, "or-mid", oh=None, ol=None)
        with self.assertRaises(exitp.PlanError):
            c(978.80, "or-mid", oh=968.75, ol=978.45)

    def test_atr_on_the_session_bars(self):
        ch = exitp.load_chart("SBIN", "5m", None, SBIN)
        day = exitp.datetime.date(2026, 11, 2)
        bars = exitp.session_bars(ch, day, "5m", upto_slot=13)
        self.assertEqual(len(bars), 14)                             # 9:15 ... the 10:20 entry bar
        # by hand: the true range of each bar, the first one without the overnight gap
        trs, prev = [], None
        for b in bars:
            r = b["h"] - b["l"]
            if prev is not None:
                r = max(r, abs(b["h"] - prev), abs(b["l"] - prev))
            trs.append(r)
            prev = b["c"]
        self.assertAlmostEqual(trs[0], 976.4000244140625 - 968.75, places=4)
        atr, n = exitp.atr_of(bars)
        self.assertEqual(n, 14)
        self.assertAlmostEqual(atr, sum(trs) / 14, places=9)
        self.assertAlmostEqual(atr, 2.5036, places=4)
        # fewer than 14 bars by the entry: it averages what there is
        atr9, n9 = exitp.atr_of(exitp.session_bars(ch, day, "5m", upto_slot=8))
        self.assertEqual(n9, 9)
        self.assertAlmostEqual(atr9, 2.8556, places=4)
        # later in the day it uses the last 14 bars; the file's in-progress 10:50 bar and tick never count
        all_bars = exitp.session_bars(ch, day, "5m")
        self.assertEqual(len(all_bars), 19)
        self.assertEqual(exitp.atr_of(all_bars)[1], 14)

    def test_symbols_and_the_calendar(self):
        self.assertEqual(exitp.yahoo_symbol("reliance"), "RELIANCE.NS")
        self.assertEqual(exitp.yahoo_symbol("M&M"), "M&M.NS")
        self.assertEqual(exitp.yahoo_symbol("TCS.BO"), "TCS.BO")
        self.assertEqual(exitp.session(exitp.datetime.date(2026, 11, 2)), (exitp.datetime.time(9, 15), exitp.datetime.time(15, 30)))
        self.assertEqual(exitp.session(exitp.datetime.date(2026, 11, 27)), (exitp.datetime.time(9, 15), exitp.datetime.time(15, 30)))
        self.assertIsNone(exitp.session(exitp.datetime.date(2026, 11, 10)))     # Diwali-Balipratipada
        self.assertIsNone(exitp.session(exitp.datetime.date(2026, 11, 1)))      # a Sunday
        self.assertEqual(exitp.to_ist(exitp.parse_now("2026-11-02 10:25")).strftime("%H:%M"), "10:25")
        self.assertEqual(exitp.parse_now("2026-11-02 10:25"), exitp.datetime.datetime(2026, 11, 2, 4, 55))


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("trader")

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def write(self, path, doc):
        with open(path, "w") as fh:
            json.dump(doc, fh)

    def plan(self, *args):
        return run(exitp, ["plan", "--now", "2026-11-02 10:26"] + list(args))

    def read_plan(self):
        with open(os.path.join("trader", "plan.json")) as fh:
            return json.load(fh)

    def test_entry_to_plan_end_to_end(self):
        code, _, _ = run(entry, ["check", "SBIN", "--offline", SBIN, "--now", "2026-11-02 10:25", "--write"])
        self.assertEqual(code, 0)
        code, text, err = self.plan("--stop", "or-mid", "--target", "1R", "--write")
        self.assertEqual(code, 0, err)
        p = self.read_plan()
        for k, v in SBIN_PLAN.items():
            self.assertEqual(p[k], v, k)
        self.assertIn("Stop          Rs 973.60  opening-range midpoint", text)
        self.assertIn("Target        Rs 984.00  1R (one times the risk)", text)
        self.assertIn("Risk a share  Rs 5.20 (0.53% of the entry)", text)
        self.assertIn("Reward:risk   1.0", text)
        self.assertIn("Flat by       15:15 IST", text)
        self.assertIn("not a guarantee", text)
        self.assertIn("/trader-timemachine", text)
        self.assertNotIn("$", text)
        self.assertNotIn("pro" + "fit", text.lower())   # never on screen
        code, text, _ = self.plan("--write")                       # the defaults: or-mid, 2R
        self.assertEqual(self.read_plan()["target"], 989.20)
        self.assertEqual(self.read_plan()["target_r"], 2.0)
        code, text, _ = run(exitp, ["show", "--now", "2026-11-02 10:30"])
        self.assertEqual(code, 0)
        self.assertIn("Rs 989.20", text)
        self.assertNotIn("not today", text)
        code, text, _ = run(exitp, ["show", "--now", "2026-11-03 10:30"])
        self.assertIn("not today", text)

    def test_manual_flags_and_json(self):
        code, text, _ = self.plan("--symbol", "sbin", "--entry", "978.80", "--or-high", "978.45", "--or-low", "968.75",
                                  "--time", "10:25", "--entry-bar", "13", "--date", "2026-11-02", "--target", "1R",
                                  "--json")
        self.assertEqual(code, 0)
        p = json.loads(text)
        for k, v in SBIN_PLAN.items():
            self.assertEqual(p[k], v, k)
        self.assertEqual(p["warnings"], [])

    def test_atr_stop_reads_bars(self):
        self.write(os.path.join("trader", "entry.json"), SBIN_ENTRY)
        code, text, err = self.plan("--stop", "atr:1.5", "--offline", SBIN, "--json")
        self.assertEqual(code, 0, err)
        p = json.loads(text)
        self.assertEqual((p["stop"], p["risk_per_share"], p["target"]), (975.0, 3.8, 986.4))
        self.assertEqual((p["stop_rule"], p["atr_bars"]), ("atr", 14))
        self.assertAlmostEqual(p["atr"], 2.5036, places=4)
        code, text, err = self.plan("--stop", "atr:1.5", "--offline", SBIN, "--entry-bar", "8", "--json")
        p = json.loads(text)
        self.assertEqual((p["stop"], p["risk_per_share"], p["atr_bars"]), (974.5, 4.3, 9))
        self.assertIn("fewer than 14 so far", p["stop_detail"])
        code, _, err = self.plan("--stop", "atr:1.5", "--offline", SBIN, "--entry-bar", "1")
        self.assertEqual(code, 1)
        self.assertIn("at least 3 closed", err)

    def test_refusals_from_the_cli(self):
        self.write(os.path.join("trader", "entry.json"), dict(SBIN_ENTRY, status="waiting", time=None, price=None,
                                                              bar_index=None, bar_start=None))
        code, _, err = self.plan()
        self.assertEqual(code, 1)
        self.assertIn("SBIN.NS is waiting, not triggered", err)
        code, text, _ = self.plan("--entry", "978.46", "--json")    # plan ahead at the level
        self.assertEqual(code, 0)
        p = json.loads(text)
        self.assertEqual((p["entry"], p["stop"], p["entry_time"]), (978.46, 973.6, None))

        self.write(os.path.join("trader", "entry.json"), dict(SBIN_ENTRY, setup="level", level=978.0))
        code, _, err = self.plan()
        self.assertIn("level setup has no opening-range stop", err)
        self.assertEqual(self.plan("--stop", "pct:1")[0], 0)

        code, _, err = self.plan("--side", "sell")
        self.assertIn("v2 plans longs only", err)
        self.write(os.path.join("trader", "entry.json"), dict(SBIN_ENTRY, side="sell"))
        code, _, err = self.plan()
        self.assertIn("longs only", err)
        code, _, err = self.plan("--stop", "price:978.40")
        self.assertIn("longs only", err)
        os.remove(os.path.join("trader", "entry.json"))
        code, _, err = self.plan()
        self.assertIn("no entry", err)
        code, _, err = self.plan("--symbol", "SBIN")
        self.assertIn("needs --entry", err)
        code, _, err = self.plan("--symbol", "SBIN", "--from", "x.json", "--entry", "1")
        self.assertIn("not both", err)
        code, _, err = self.plan("--symbol", "SBIN", "--entry", "978.80", "--or-high", "978.45")
        self.assertIn("both --or-high and --or-low", err)
        self.assertNotIn("Traceback", err)

    def test_flat_by_config_and_late_entries(self):
        self.write(os.path.join("trader", "entry.json"), SBIN_ENTRY)
        self.write(os.path.join("trader", "config.json"), {"flat_by": "15:10", "min_reward_risk": 1.5})
        code, text, _ = self.plan("--target", "1R", "--json")
        p = json.loads(text)
        self.assertEqual(p["flat_by"], "15:10")
        self.assertIn("under your min_reward_risk 1.5", p["warnings"][0])
        self.write(os.path.join("trader", "config.json"), {"flat_by": "16:00"})
        code, _, err = self.plan()
        self.assertEqual(code, 1)
        self.assertIn("flat_by 16:00 in the config is at or after the close", err)
        os.remove(os.path.join("trader", "config.json"))

        # the NSE has no half days: 2026-11-27 keeps the 15:15 default
        self.write(os.path.join("trader", "entry.json"), dict(SBIN_ENTRY, date="2026-11-27"))
        code, text, _ = run(exitp, ["plan", "--now", "2026-11-27 10:26"])
        self.assertEqual(code, 0)
        self.assertIn("Flat by       15:15 IST", text)
        self.assertNotIn("early close", text)

        self.write(os.path.join("trader", "entry.json"), SBIN_ENTRY)
        code, _, err = self.plan("--flat-by", "15:45")
        self.assertEqual(code, 1)
        self.assertIn("after the 3:30 PM close", err)
        self.write(os.path.join("trader", "entry.json"), dict(SBIN_ENTRY, time="3:20 PM"))
        code, _, err = self.plan()
        self.assertEqual(code, 1)
        self.assertIn("no time left to hold it", err)

    def test_show_without_a_plan(self):
        code, text, _ = run(exitp, ["show"])
        self.assertEqual(code, 1)
        self.assertIn("No plan", text)


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-exit", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        with open(os.path.join(ROOT, "trader-risk", "SKILL.md"), encoding="utf-8") as fh:
            risk = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-exit\n"))
        self.assertGreater(len(text.splitlines()), 60)
        self.assertEqual(text[text.index("## Safety"):], risk[risk.index("## Safety"):])
        low = " ".join(text.lower().split())
        for must in ("before the entry", "a stop is a plan, not a guarantee", "day trading loses most people money", "/trader-timemachine", "/trader-budget", "longs only", "rs 973.60", "rs 984.00", "rs 5.20", "989.20", "0.05 tick", "ist", "nse", "too tight to survive the spread"):
            self.assertIn(must, low)
        for never in ("\u2014", "tick " + "by tick", "real " + "time", "pro" + "fit", "nyse", "new york", "tsla"):
            self.assertNotIn(never, low)


if __name__ == "__main__":
    unittest.main()
