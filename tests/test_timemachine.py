import copy
import gzip
import hashlib
import io
import json
import os
import random
import shutil
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX

tm = load("trader-timemachine", "timemachine")

DIR = os.path.join(FIX, "trader-timemachine")
REL = os.path.join(DIR, "RELIANCE-60d5m.json.gz")   # Yahoo v8 chart for RELIANCE.NS, range=60d interval=5m, fetched 2026-11-03 after the close
with gzip.open(REL, "rt", encoding="utf-8") as _fh:
    TEXT = _fh.read()
NOW = "2026-11-02 09:50"
NOW_UTC = tm.parse_now(NOW)

# a plan as trader-exit writes it: RELIANCE, Monday 2026-11-02, opening-range breakout (the 09:30 bar closed
# 1234.50, above the 15-minute range high 1231.60), stop at the range midpoint, 1R target
PLAN = {"created_by": "trader-exit", "symbol": "RELIANCE", "side": "buy", "date": "2026-11-02", "setup": "orb",
        "entry": 1234.5, "entry_time": "09:35 AM", "entry_bar": 3, "interval": "5m",
        "opening_range": {"high": 1231.6, "low": 1214.6, "minutes": 15},
        "stop": 1223.1, "stop_rule": "or_mid", "stop_label": "opening-range midpoint",
        "target": 1245.9, "target_r": 1.0, "target_label": "1R (one times the risk)",
        "risk_per_share": 11.4, "reward_risk": 1.0, "flat_by": "15:15"}

# regression fingerprints of this implementation on the fixture (seed 19): the same plan, data and seed
# must give the same draws on every machine
SIM_BANDS = "ab82f83c8e14675f"
SIM_PATHS = "ffb32a0f342b5474"
SIM_TRADES = "16341978f8a41a23"
SIM_HIST = {"lo": 1203.59, "hi": 1261.34,
            "bins": [81, 94, 119, 142, 259, 297, 397, 480, 626, 678, 750, 817, 804, 750, 744, 621, 569, 444,
                     377, 277, 192, 140, 104, 69]}


def sha(x):
    return hashlib.sha256(json.dumps(x).encode("utf-8")).hexdigest()[:16]


def plan(**kw):
    raw = dict(PLAN)
    raw.update(kw)
    return tm.normalize_plan(raw)


def machine(p=None, text=TEXT, now=NOW_UTC, **kw):
    return tm.time_machine(text, p or plan(), now, **kw)


def edited(fn):
    """The fixture's chart JSON, changed by fn(result), back as text."""
    doc = json.loads(TEXT)
    fn(doc["chart"]["result"][0])
    return json.dumps(doc)


def keep_bars(result, keep):
    """Keep only the bars where keep(ts) is true."""
    q = result["indicators"]["quote"][0]
    idx = [i for i, ts in enumerate(result["timestamp"]) if keep(ts)]
    result["timestamp"] = [result["timestamp"][i] for i in idx]
    for k in q:
        q[k] = [q[k][i] for i in idx]


def ist(ts):
    return tm.to_ist(tm.utc_of(ts))


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = tm.main(argv)
    return code, out.getvalue(), err.getvalue()


class Reel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = machine()

    def test_the_odds(self):
        m = self.doc["mc"]
        self.assertEqual((m["replays"], m["seed"], m["window"], m["until"]), (10000, 19, 2, "15:30"))
        self.assertEqual(m["pool_sessions"], 58)
        self.assertEqual(m["bars_left"], 71)
        self.assertEqual((m["pool_from"], m["pool_to"]), ("2026-08-07", "2026-10-30"))
        self.assertEqual(m["p_target"], 0.297)
        self.assertEqual(m["p_stop"], 0.3491)
        self.assertEqual(m["p_neither"], 0.3539)
        self.assertEqual(m["p_green"], 0.4704)
        self.assertEqual(m["median_close"], 1233.03)
        self.assertEqual(m["p5_close"], 1213.15)
        self.assertEqual(m["p95_close"], 1252.9)
        self.assertEqual(m["avg_R"], -0.058)
        self.assertEqual(m["r_at_target"], 1.0)

    def test_the_draws_are_pinned(self):
        m = self.doc["mc"]
        self.assertEqual(sha(m["bands"]), SIM_BANDS)
        self.assertEqual(len(m["sample_paths"]), 160)
        self.assertEqual(sha(m["sample_paths"]), SIM_PATHS)
        self.assertEqual(m["hist"], SIM_HIST)
        self.assertEqual(m["bands"][-1], [1212.2, 1224.82, 1232.84, 1240.87, 1251.97])

    def test_the_history_replay(self):
        h = self.doc["history"]
        self.assertEqual((h["sessions"], h["triggered"]), (58, 30))
        self.assertEqual((h["target"], h["stop"], h["close"], h["green"]), (13, 12, 5, 14))
        self.assertEqual(h["avg_R"], 0.001)
        self.assertEqual(h["rule"], {"setup": "orb", "or_minutes": 15, "stop_rule": "or_mid", "target_r": 1.0})
        slim = [{"date": t["date"], "entry": t["entry"], "outcome": t["outcome"], "R": t["R"]} for t in h["trades"]]
        self.assertEqual(sha(slim), SIM_TRADES)
        first = h["trades"][0]
        self.assertEqual((first["date"], first["entry"], first["stop"], first["target"], first["outcome"]),
                         ("2026-08-07", 1331.8, 1325.85, 1337.75, "stop"))

    def test_the_verdict_says_coin_flip(self):
        self.assertEqual(self.doc["verdict"], "Close to a coin flip: target first 29.7 % vs stop first 34.9 %.")
        # 1R breaks even at 50 % of the replays that hit one side; this target got 46.0 %
        gap, share, even = tm.lean(self.doc["mc"])
        self.assertEqual((round(share, 3), even), (0.46, 0.5))
        self.assertEqual(self.doc["verdict_notes"], [])          # only 35.4 % hit neither: no note

    def test_bands_start_at_the_entry(self):
        m = self.doc["mc"]
        self.assertEqual(m["bands"][0], [1234.5] * 5)
        self.assertEqual(len(m["bands"]), 72)
        self.assertEqual((m["band_times"][0], m["band_times"][-1], len(m["band_times"])), ("09:35", "15:30", 72))
        self.assertTrue(all(p[0] == 1234.5 and len(p) == 72 for p in m["sample_paths"]))

    def test_the_plan_is_carried_through(self):
        p = self.doc["plan"]
        self.assertEqual((p["symbol"], p["entry"], p["stop"], p["target"], p["entry_bar"], p["entry_time"]),
                         ("RELIANCE", 1234.5, 1223.1, 1245.9, 3, "9:35 AM"))
        self.assertEqual((p["risk_per_share"], p["target_r"], p["flat_by"]), (11.4, 1.0, "15:15"))
        self.assertEqual(self.doc["warnings"], [])

    def test_missing_bars_are_filled_flat(self):
        # Yahoo's NSE feed has no price for most 15:20 and 15:25 bars: those gaps are filled, not dropped
        self.assertEqual(self.doc["data"]["filled_bars"], 110)
        self.assertEqual(self.doc["data"]["dropped"]["no_price"], 112)
        self.assertEqual(self.doc["data"]["short_sessions_left_out"], [])

    def test_the_text_report(self):
        text = "\n".join(tm.report(self.doc))
        for line in ("RELIANCE buy, Monday 2026-11-02: entry 1234.50 at 9:35 AM (bar 3), stop 1223.10, target 1245.90",
                     "10,000 replays", "71 five-minute bars", "seed 19", "58 full sessions",
                     "target first   29.7 %", "stop first     34.9 %", "neither        35.4 %   still open at 3:30 PM",
                     "green          47.0 %", "median 1233.03, 90 % of replays between 1213.15 and 1252.90",
                     "Average R: -0.058", "fired 30 times: 13 target, 12 stop, 5 neither. Average R +0.001",
                     "Close to a coin flip: target first 29.7 % vs stop first 34.9 %.",
                     "Filled 110 missing 5-minute bar(s) flat at the previous close", "not a prediction", "--seed 19"):
            self.assertIn(line, text)
        for word in ("profit", "P&L", "guarantee", "real time", "tick by tick", "New York", " ET"):
            self.assertNotIn(word, text)


class Seeds(unittest.TestCase):
    def test_same_seed_same_numbers(self):
        a = machine(replays=2000, seed=5)["mc"]
        b = machine(replays=2000, seed=5)["mc"]
        self.assertEqual(a, b)

    def test_another_seed_gives_other_numbers(self):
        m = machine(seed=7)["mc"]
        self.assertNotEqual((m["p_target"], m["p_stop"], m["median_close"]), (0.297, 0.3491, 1233.03))
        self.assertAlmostEqual(m["p_target"] + m["p_stop"] + m["p_neither"], 1.0, places=6)
        self.assertNotEqual(sha(m["bands"]), SIM_BANDS)

    def test_the_draws_are_stable_across_pythons(self):
        # random.Random(seed), randint and choice are stable since Python 3.2; the pinned numbers above
        # are the real proof, this pins the first draws so a failure points at the RNG
        r = random.Random(19)
        self.assertEqual([r.randint(-2, 2) for _ in range(8)], [-2, 2, -2, 2, -1, 1, 0, 2])
        self.assertEqual(r.choice(range(58)), 18)

    def test_window_and_replays(self):
        a = machine(replays=500, window=0)["mc"]
        self.assertEqual((a["replays"], a["window"]), (500, 0))
        self.assertNotEqual(a["bands"], machine(replays=500)["mc"]["bands"])
        with self.assertRaises(tm.TMError):
            machine(replays=0)
        with self.assertRaises(tm.TMError):
            machine(window=11)


class Bars(unittest.TestCase):
    def setUp(self):
        self.result = tm.chart_result(TEXT, "RELIANCE")

    def test_bars_not_complete_at_now_are_dropped(self):
        meta, bars, dropped = tm.parse_bars(self.result, NOW_UTC)
        self.assertEqual(dropped, {"no_price": 112, "off_grid": 0, "not_complete": 141, "outside_hours": 0})
        last = bars[-1]
        self.assertEqual((last["date"], last["start"], last["slot"]), ("2026-11-02", "09:45", 6))
        # with the real clock every bar of the saved data is long complete (the data is from 2026-11-03)
        self.assertEqual(tm.parse_bars(self.result, tm.parse_now(None))[1][-1]["date"], "2026-11-03")
        entry = [b for b in bars if b["date"] == "2026-11-02" and b["slot"] == 3][0]
        self.assertEqual((entry["start"], entry["c"]), ("09:30", 1234.5))

    def test_now_pins_the_clock(self):
        bars = tm.parse_bars(self.result, tm.parse_now("2026-11-02 09:37"))[1]
        today = [b for b in bars if b["date"] == "2026-11-02"]
        self.assertEqual(len(today), 4)
        with self.assertRaises(tm.TMError) as cm:
            machine(now=tm.parse_now("2026-11-02 09:33"))
        self.assertIn("not in the data", str(cm.exception))
        self.assertIn("09:25 bar", str(cm.exception))
        self.assertEqual(machine(now=tm.parse_now("2026-11-02 09:35"), replays=200)["mc"]["pool_sessions"], 58)

    def test_ist_has_no_daylight_saving(self):
        stamps = [1793331900,   # 2026-10-30 03:45Z = 09:15 IST
                  1793504700,   # 2026-11-01 03:45Z = 09:15 IST (a Sunday: the clock does not care)
                  1793591100,   # 2026-11-02 03:45Z = 09:15 IST
                  1793589300,   # 2026-11-02 03:15Z = 08:45 IST, before the open
                  1793613300,   # 2026-11-02 09:55Z = 15:25 IST, the last bar
                  1793613600]   # 2026-11-02 10:00Z = 15:30 IST, after the close
        res = {"meta": {"symbol": "X"}, "timestamp": stamps,
               "indicators": {"quote": [{"open": [1] * 6, "high": [1] * 6, "low": [1] * 6, "close": [1] * 6,
                                         "volume": [0] * 6}]}}
        meta, bars, dropped = tm.parse_bars(res, tm.parse_now("2026-11-03T00:00Z"))
        self.assertEqual([(b["date"], b["start"], b["slot"]) for b in bars],
                         [("2026-10-30", "09:15", 0), ("2026-11-01", "09:15", 0), ("2026-11-02", "09:15", 0),
                          ("2026-11-02", "15:25", 74)])
        self.assertEqual(dropped["outside_hours"], 2)
        self.assertEqual(tm.to_ist(tm.utc_of(1793591100)).strftime("%Y-%m-%d %H:%M"), "2026-11-02 09:15")
        self.assertEqual(tm.parse_now("2026-11-02 09:15"), tm.utc_of(1793591100))     # a bare time is IST

    def test_a_short_day_is_left_out(self):
        def cut(res):  # 2026-09-04 stops at 1:00 PM, like the Diwali Muhurat hour does: 45 bars (one more is missing in the data)
            keep_bars(res, lambda ts: not (ist(ts).date().isoformat() == "2026-09-04" and ist(ts).hour >= 13))
        doc = machine(text=edited(cut), replays=300)
        self.assertEqual(doc["mc"]["pool_sessions"], 57)
        self.assertEqual(doc["data"]["short_sessions_left_out"], [{"date": "2026-09-04", "bars": 45}])
        self.assertEqual(doc["history"]["sessions"], 57)
        self.assertNotIn("2026-09-04", [t["date"] for t in doc["history"]["trades"]])
        self.assertIn("Left out 1 short session", "\n".join(tm.report(doc)))

    def test_too_many_gaps_leave_a_day_out(self):
        def holes(res):  # six bars missing from 2026-09-04 (73 -> 67 bars): over the limit of five
            def slot(ts):
                return (ist(ts).hour * 60 + ist(ts).minute - 555) // 5
            keep_bars(res, lambda ts: not (ist(ts).date().isoformat() == "2026-09-04" and 10 <= slot(ts) <= 15))
        doc = machine(text=edited(holes), replays=200)
        self.assertEqual(doc["data"]["short_sessions_left_out"], [{"date": "2026-09-04", "bars": 67}])
        self.assertEqual(doc["mc"]["pool_sessions"], 57)

    def test_today_is_not_in_the_pool(self):
        doc = machine(replays=200)
        self.assertEqual(doc["mc"]["pool_to"], "2026-10-30")
        self.assertNotIn("2026-11-02", [t["date"] for t in doc["history"]["trades"]])

    def test_a_missing_price_is_dropped(self):
        def hole(res):
            res["indicators"]["quote"][0]["close"][5] = None
        doc = machine(text=edited(hole), replays=200)
        self.assertEqual(doc["data"]["dropped"]["no_price"], 113)
        self.assertEqual(doc["data"]["filled_bars"], 111)     # the gap is filled flat: the day still counts
        self.assertEqual(doc["mc"]["pool_sessions"], 58)

    def test_empty_and_broken_data(self):
        empty = json.dumps({"chart": {"result": [{"meta": {"symbol": "RELIANCE.NS"}, "timestamp": [],
                                                  "indicators": {"quote": [{}]}}], "error": None}})
        with self.assertRaises(tm.TMError) as cm:
            machine(text=empty)
        self.assertIn("no complete 5-minute bars", str(cm.exception))
        gone = json.dumps({"chart": {"result": None, "error": {"code": "Not Found",
                                                               "description": "No data found, symbol may be delisted"}}})
        with self.assertRaises(tm.TMError) as cm:
            machine(text=gone)
        self.assertIn("No data found", str(cm.exception))
        with self.assertRaises(tm.TMError):
            machine(text="<html>rate limited</html>")

    def test_fewer_than_20_sessions_is_refused(self):
        def trim(res):
            keep_bars(res, lambda ts: ist(ts).date().isoformat() >= "2026-10-05")
        with self.assertRaises(tm.TMError) as cm:
            machine(text=edited(trim))
        self.assertIn("only 19 full session(s)", str(cm.exception))
        self.assertIn("at least 20", str(cm.exception))

        def twenty(res):
            keep_bars(res, lambda ts: ist(ts).date().isoformat() >= "2026-10-01")
        self.assertEqual(machine(text=edited(twenty), replays=200)["mc"]["pool_sessions"], 20)

    def test_there_is_no_early_close(self):
        # the NSE has no half days: --until may not go past 3:30 PM, and the default replay runs to it
        with self.assertRaises(tm.TMError) as cm:
            machine(until="15:35", replays=10)
        self.assertIn("no later than 3:30 PM", str(cm.exception))
        self.assertEqual(machine(until="15:30", replays=100)["mc"]["until"], "15:30")

    def test_the_data_must_be_the_plans_ticker(self):
        with self.assertRaises(tm.TMError) as cm:
            machine(plan(symbol="TCS"))
        self.assertIn("data is for RELIANCE.NS", str(cm.exception))
        self.assertEqual(machine(plan(symbol="reliance.ns"), replays=100)["data"]["symbol"], "RELIANCE.NS")


class Plans(unittest.TestCase):
    def test_an_entry_not_in_the_data_is_refused(self):
        with self.assertRaises(tm.TMError) as cm:
            machine(plan(date="2026-10-20"))      # Dussehra: the NSE was shut
        self.assertIn("not in the data", str(cm.exception))
        self.assertIn("no bars for that day", str(cm.exception))
        with self.assertRaises(tm.TMError) as cm:      # 09:50 has not happened in this data yet
            machine(plan(entry_time="09:55 AM", entry_bar=None))
        self.assertIn("not in the data", str(cm.exception))

    def test_plan_checks(self):
        cases = [
            (dict(entry_time="09:37 AM", entry_bar=None), "5-minute grid"),
            (dict(entry_time="3:30 PM", entry_bar=None), "between 9:20 AM and 3:25 PM"),
            (dict(entry_bar=4), "disagrees with itself"),
            (dict(entry_time=None, entry_bar=None), "entry_time"),
            (dict(interval="1m"), "7 days of 1-min bars"),
            (dict(stop=1240.0), "stop < entry < target"),
            (dict(side="short"), "buy or sell"),
            (dict(symbol=""), "ticker"),
            (dict(entry="abc"), "number for entry"),
            (dict(date="Nov 2"), "date like"),
            (dict(opening_range={"minutes": 7}), "multiple of 5"),
        ]
        for change, words in cases:
            with self.assertRaises(tm.TMError, msg=change) as cm:
                plan(**change)
            self.assertIn(words, str(cm.exception), change)

    def test_entry_bar_or_entry_time_alone(self):
        self.assertEqual(plan(entry_time=None)["entry_time"], "9:35 AM")
        self.assertEqual(plan(entry_bar=None)["entry_bar"], 3)
        self.assertEqual(plan(entry_time="09:35", entry_bar=None)["entry_bar"], 3)
        self.assertEqual(plan(entry_time="9:35am", entry_bar=None)["entry_bar"], 3)
        self.assertEqual(plan(entry_time="3:25 PM", entry_bar=None)["entry_bar"], 73)

    def test_until_cuts_the_replay(self):
        doc = machine(until="15:15", replays=500)
        m = doc["mc"]
        self.assertEqual((m["until"], m["bars_left"], m["band_times"][-1]), ("15:15", 68, "15:15"))
        self.assertIn("still open at 3:15 PM", "\n".join(tm.report(doc)))
        self.assertEqual(machine(until="3:15 PM", replays=500)["mc"], m)
        for bad, words in (("09:35 AM", "nothing to replay"), ("15:35", "no later than 3:30 PM"),
                           ("15:17", "5-minute grid"), ("noon", "IST time")):
            with self.assertRaises(tm.TMError) as cm:
                machine(until=bad, replays=10)
            self.assertIn(words, str(cm.exception), bad)

    def test_an_entry_outside_its_bar_is_flagged(self):
        doc = machine(plan(entry=1260.0, stop=1240.0, target=1280.0), replays=200)
        self.assertIn("outside that bar's range", doc["warnings"][0])

    def test_stop_rounds_away_from_the_entry_on_the_tick(self):
        self.assertEqual(tm.tick_away(1223.075, True), 1223.05)
        self.assertEqual(tm.tick_away(1223.075, False), 1223.1)
        self.assertEqual(tm.tick_away(1223.0999755859375, True), 1223.1)     # Yahoo's float32 noise
        self.assertEqual(tm.tick_away(1214.6000366210938, True), 1214.6)
        self.assertEqual(tm.tick_away(1214.6000366210938, False), 1214.6)

    def test_the_stop_rule_is_worked_out_when_not_given(self):
        rule = machine(plan(stop_rule=None), replays=100)["history"]["rule"]
        self.assertEqual(rule["stop_rule"], "or_mid")
        rule = machine(plan(stop_rule=None, stop=1214.6, target=1274.3), replays=100)["history"]["rule"]
        self.assertEqual((rule["stop_rule"], rule["target_r"]), ("or_low", 2.0))
        rule = machine(plan(stop_rule="atr", stop=1220.0, target=1263.5), replays=100)["history"]["rule"]
        self.assertEqual((rule["stop_rule"], rule["stop_pct"], rule["target_r"]), ("pct", 1.1746, 2.0))

    def test_a_setup_other_than_orb_skips_the_history(self):
        doc = machine(plan(setup="flag"), replays=200)
        self.assertIsNone(doc["history"]["rule"])
        self.assertIn("orb", doc["history"]["note"])
        self.assertEqual(doc["mc"]["pool_sessions"], 58)
        self.assertIn("History: skipped", "\n".join(tm.report(doc)))

    def test_a_sell_plan_mirrors_the_rules(self):
        doc = machine(plan(side="sell", stop=1245.9, target=1223.1, stop_rule="or_high"), replays=2000)
        m = doc["mc"]
        self.assertAlmostEqual(m["p_target"] + m["p_stop"] + m["p_neither"], 1.0, places=6)
        self.assertEqual(m["r_at_target"], 1.0)
        self.assertEqual(doc["history"]["rule"]["stop_rule"], "or_high")
        for t in doc["history"]["trades"]:
            self.assertTrue(t["target"] < t["entry"] < t["stop"], t)
        self.assertIn("below the entry", "\n".join(tm.report(doc)))

    def test_the_verdict_thresholds_at_1r(self):
        # 1R: the target's share of the replays that hit one side against 50 %
        self.assertTrue(tm.verdict({"p_target": 0.30, "p_stop": 0.26}).startswith("Close to a coin flip"))
        self.assertTrue(tm.verdict({"p_target": 0.40, "p_stop": 0.30}).startswith("Leans toward the target"))
        self.assertTrue(tm.verdict({"p_target": 0.20, "p_stop": 0.30}).startswith("Leans toward the stop"))
        self.assertTrue(tm.verdict({"p_target": 0.60, "p_stop": 0.30}).startswith("Strongly toward the target"))
        self.assertEqual(tm.verdict({"p_target": 0.10, "p_stop": 0.60, "r_at_target": 1.0}),
                         "Strongly toward the stop: target first 10.0 % vs stop first 60.0 %.")
        self.assertEqual(tm.verdict({"p_target": 0.0, "p_stop": 0.0, "until": "15:15"}),
                         "No replay reached the target or the stop by 3:15 PM: the price at 3:15 PM decides every one.")

    def test_a_2r_target_is_judged_against_its_break_even(self):
        # a 2R target needs a third of the replays that hit one side; this made-up run got 32 %
        mc = {"p_target": 0.241, "p_stop": 0.505, "p_neither": 0.254, "r_at_target": 2.0, "avg_R": 0.095}
        self.assertEqual(tm.verdict(mc), "Close to break-even: at 2R the target has to come first in 33 % of the "
                                         "replays that hit one side; it did in 32 % (target first 24.1 % vs stop "
                                         "first 50.5 %).")
        self.assertEqual(tm.verdict_notes(mc), [])
        lean = dict(mc, p_target=0.15, p_stop=0.55)
        self.assertTrue(tm.verdict(lean).startswith("Leans toward the stop: at 2R the target has to come first in "
                                                    "33 % of the replays that hit one side; it did in 21 %"))
        self.assertEqual(tm.verdict_notes(lean), ["Average R is +0.095 all the same: the replays that hit neither "
                                                  "pull it the other way."])
        self.assertTrue(tm.verdict(dict(mc, p_target=0.30, p_stop=0.40)).startswith("Leans toward the target"))
        self.assertTrue(tm.verdict(dict(mc, p_target=0.40, p_stop=0.40)).startswith("Strongly toward the target"))
        self.assertIn("at 1.5R the target has to come first in 40 %", tm.verdict(dict(mc, r_at_target=1.5)))

    def test_2r_on_the_fixture_a_clear_lean(self):
        # the same entry and stop with a 2R target 1257.30: the target first only 4.4 % vs stop first 35.7 %
        doc = machine(plan(target=1257.3))
        m = doc["mc"]
        self.assertEqual((m["r_at_target"], m["p_target"], m["p_stop"], m["p_neither"], m["avg_R"]),
                         (2.0, 0.0438, 0.3566, 0.5996, -0.082))
        self.assertEqual(doc["verdict"], "Strongly toward the stop: at 2R the target has to come first in 33 % of "
                                         "the replays that hit one side; it did in 11 % (target first 4.4 % vs stop "
                                         "first 35.7 %).")
        self.assertEqual(doc["verdict_notes"],
                         ["60.0 % of the replays hit neither by 3:30 PM; the price at 3:30 PM decides those."])
        text = "\n".join(tm.report(doc))
        self.assertIn(doc["verdict"] + "\n" + doc["verdict_notes"][0], text)


class Network(unittest.TestCase):
    def setUp(self):
        self.calls, self.sleeps = [], []
        self._get, self._sleep = tm._get, tm._sleep
        tm._sleep = self.sleeps.append

    def tearDown(self):
        tm._get, tm._sleep = self._get, self._sleep

    def answer(self, codes):
        codes = list(codes)

        def fake(url, timeout=20):
            self.calls.append(url.split(".finance")[0].split("//")[1])
            code = codes.pop(0)
            if code != 200:
                raise urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(b""))
            return TEXT
        tm._get = fake

    def test_url_and_user_agent(self):
        self.assertEqual(tm.chart_url("reliance"),
                         "https://query2.finance.yahoo.com/v8/finance/chart/RELIANCE.NS?range=60d&interval=5m")
        self.assertIn("/chart/M%26M.NS?", tm.chart_url("m&m", "query1"))
        self.assertIn("/chart/BAJAJ-AUTO.NS?", tm.chart_url("bajaj-auto"))
        self.assertIn("/chart/TCS.BO?", tm.chart_url("tcs.bo"))
        self.assertEqual((tm.yahoo_symbol("infy.ns"), tm.base_symbol("INFY.NS"), tm.base_symbol("infy")),
                         ("INFY.NS", "INFY", "INFY"))
        self.assertEqual(tm.UA, "Mozilla/5.0 (compatible; day-trader-skill/2.0; "
                                "+https://github.com/Jakeschincariol/day-trader-skill)")

    def test_429_waits_retries_then_falls_back_to_query1(self):
        self.answer([429, 429, 200])
        self.assertEqual(tm.fetch_chart("RELIANCE"), TEXT)
        self.assertEqual(self.calls, ["query2", "query2", "query1"])
        self.assertEqual(self.sleeps, [tm.BACKOFF, tm.PAUSE])

    def test_one_429_then_ok(self):
        self.answer([429, 200])
        self.assertEqual(tm.fetch_chart("RELIANCE"), TEXT)
        self.assertEqual(self.calls, ["query2", "query2"])

    def test_5xx_falls_back(self):
        self.answer([503, 200])
        self.assertEqual(tm.fetch_chart("RELIANCE"), TEXT)
        self.assertEqual(self.calls, ["query2", "query1"])

    def test_rate_limited_everywhere_is_one_plain_line(self):
        self.answer([429, 429, 429, 429])
        with self.assertRaises(tm.TMError) as cm:
            tm.fetch_chart("RELIANCE")
        self.assertIn("rate limiting", str(cm.exception))

    def test_404(self):
        self.answer([404])
        with self.assertRaises(tm.TMError) as cm:
            tm.fetch_chart("ZZZZ")
        self.assertIn("check the ticker", str(cm.exception))

    def test_run_over_the_network_path(self):
        self.answer([200])
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "plan.json")
            with open(p, "w") as fh:
                json.dump(PLAN, fh)
            code, text, _ = run(["run", "--plan", p, "--now", NOW, "--replays", "300"])
            self.assertEqual(code, 0)
            self.assertEqual(self.calls, ["query2"])
        finally:
            shutil.rmtree(d)


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.plan = os.path.join(self.d, "trader", "plan.json")
        os.makedirs(os.path.dirname(self.plan))
        with open(self.plan, "w") as fh:
            json.dump(PLAN, fh, indent=2)
        self.out = os.path.join(self.d, "trader", "timemachine.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_run_with_the_plan_end_to_end(self):
        code, text, err = run(["run", "--plan", self.plan, "--offline", REL, "--now", NOW, "--write", self.out])
        self.assertEqual(code, 0, err)
        self.assertIn("target first   29.7 %", text)
        self.assertIn("Close to a coin flip: target first 29.7 % vs stop first 34.9 %.", text)
        self.assertIn("Wrote %s." % self.out, text)
        self.assertIn("/trader-budget", text)
        with open(self.out) as fh:
            doc = json.load(fh)
        self.assertEqual(sorted(k for k in ("plan", "mc", "history") if k in doc), ["history", "mc", "plan"])
        self.assertEqual(doc["created_by"], "trader-timemachine")
        self.assertEqual(doc["source"], "offline")
        self.assertEqual((doc["mc"]["p_target"], doc["mc"]["avg_R"]), (0.297, -0.058))
        self.assertEqual(sha(doc["mc"]["sample_paths"]), SIM_PATHS)
        self.assertEqual((doc["history"]["triggered"], doc["history"]["avg_R"]), (30, 0.001))
        self.assertEqual(doc["plan"]["from"], self.plan)

    def test_json_output(self):
        code, text, _ = run(["run", "--plan", self.plan, "--offline", REL, "--now", NOW, "--json"])
        self.assertEqual(code, 0)
        doc = json.loads(text)
        self.assertEqual(doc["mc"]["p_stop"], 0.3491)
        self.assertNotIn("sample_paths", doc["mc"])
        self.assertEqual(doc["verdict"][:20], "Close to a coin flip")
        self.assertFalse(os.path.exists(self.out))

    def test_the_plan_as_flags_matches_the_file(self):
        code, text, err = run(["run", "--symbol", "reliance", "--date", "2026-11-02", "--entry", "1234.5",
                               "--stop", "1223.1", "--target", "1245.9", "--entry-time", "09:35 AM",
                               "--offline", REL, "--now", NOW, "--json"])
        self.assertEqual(code, 0, err)
        doc = json.loads(text)
        self.assertEqual((doc["mc"]["p_target"], doc["mc"]["p_green"]), (0.297, 0.4704))
        self.assertEqual(doc["plan"]["stop_rule"], "or_mid")
        self.assertEqual((doc["history"]["target"], doc["history"]["stop"], doc["history"]["avg_R"]), (13, 12, 0.001))
        code, _, err = run(["run", "--symbol", "RELIANCE", "--entry", "1234.5", "--offline", REL])
        self.assertEqual(code, 1)
        self.assertIn("--stop", err)

    def test_offline_folder_and_default_paths(self):
        shutil.copy(REL, self.d)
        cwd = os.getcwd()
        os.chdir(self.d)
        try:
            code, text, err = run(["run", "--offline", ".", "--now", NOW, "--replays", "500", "--write"])
            self.assertEqual(code, 0, err)
            self.assertTrue(os.path.exists(os.path.join("trader", "timemachine.json")))
            code, text, err = run(["chart", "--from"])
            self.assertEqual(code, 0, err)
            self.assertIn("* median", text)
            with open(os.path.join("trader", "timemachine.json")) as fh:
                self.assertEqual(json.load(fh)["mc"]["replays"], 500)
        finally:
            os.chdir(cwd)

    def test_errors_are_one_plain_line(self):
        for argv in (["run", "--plan", os.path.join(self.d, "nope.json")],
                     ["run", "--plan", self.plan, "--offline", os.path.join(self.d, "missing.json.gz")],
                     ["run", "--plan", self.plan, "--offline", REL, "--until", "9:00"],
                     ["chart", "--from", os.path.join(self.d, "nope.json")]):
            code, text, err = run(argv)
            self.assertEqual(code, 1, argv)
            self.assertEqual(len(err.strip().splitlines()), 1, err)
            self.assertTrue(err.startswith("timemachine.py: "), err)
            self.assertNotIn("Traceback", err)
        self.assertEqual(run([])[0], 1)

    def test_chart(self):
        run(["run", "--plan", self.plan, "--offline", REL, "--now", NOW, "--write", self.out])
        code, text, _ = run(["chart", "--from", self.out])
        self.assertEqual(code, 0)
        lines = text.splitlines()
        self.assertIn("2,000 replay paths from the 9:35 AM entry (seed 19)", lines[0])
        self.assertTrue(any(l.startswith("  1245.90 |") and l.endswith("  target") for l in lines))
        self.assertTrue(any(l.startswith("  1223.10 |") and l.endswith("  stop") for l in lines))
        self.assertTrue(any(l.startswith("  1234.50 |*") and l.endswith("  entry") for l in lines))
        self.assertIn("9:35", text)
        self.assertIn("3:30", text)
        self.assertEqual(lines[-1], "Close to a coin flip: target first 29.7 % vs stop first 34.9 %.")
        code, again, _ = run(["chart", "--plan", self.plan, "--offline", REL, "--now", NOW])
        self.assertEqual(again, text)


if __name__ == "__main__":
    unittest.main()
