"""Market regime definitions (dtapp/regime.py) and the regime study's rules (webapp/research/regime_study.py)."""
import datetime
import json
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "webapp", "backend"))
sys.path.insert(0, os.path.join(ROOT, "webapp", "research"))

from dtapp import config, discovery as D, regime as R  # noqa: E402
from dtapp.services import App  # noqa: E402

try:
    import numpy as np
    import regime_study as S
    HAVE = True
except ImportError:
    HAVE = False


def days(n):
    out, d = [], datetime.date(2024, 1, 1)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


def series(closes, spread=0.004, pad=None):
    """Bars from closes; `pad(i)` can widen the high/low range of bar i."""
    ds, rows = days(len(closes)), []
    for i, c in enumerate(closes):
        w = spread * (pad(i) if pad else 1)
        o = closes[i - 1] if i else c
        rows.append({"d": ds[i], "o": o, "h": max(o, c) * (1 + w), "l": min(o, c) * (1 - w), "c": c, "v": 1_000_000})
    return D.prepare(rows)


def rising(n, step=0.004, base=20000.0):
    return [base * (1 + step) ** i for i in range(n)]


def falling(n, step=0.004, base=30000.0):
    return [base * (1 - step) ** i for i in range(n)]


class Definitions(unittest.TestCase):
    def test_trend_labels(self):
        up, dn = series(rising(300)), series(falling(300))
        self.assertEqual(R.classify(up, 299)["trend"]["label"], "STRONG_BULL")
        self.assertEqual(R.classify(dn, 299)["trend"]["label"], "STRONG_BEAR")
        base = rising(280)
        pullback = series(base + [base[-1] * (0.995 ** i) for i in range(1, 21)])        # rally, then a dip below EMA20 but above EMA50
        self.assertEqual(R.classify(pullback, 299)["trend"]["label"], "SIDEWAYS")
        mild = series(rising(300, 0.0004))
        self.assertEqual(R.classify(mild, 299)["trend"]["label"], "BULL")           # above both EMAs, but the spread is under 1.5%
        self.assertEqual(R.classify(series(falling(300, 0.0004)), 299)["trend"]["label"], "BEAR")

    def test_volatility_ranks_against_the_trailing_year(self):
        calm = [20000 + 30 * ((i % 3) - 1) for i in range(300)]
        wide = series(calm, pad=lambda i: 6 if i >= 290 else 1)
        self.assertEqual(R.classify(wide, 299)["volatility"]["label"], "HIGH")
        shrunk = series(calm, pad=lambda i: 0.2 if i >= 290 else 1.5)
        lowest = R.classify(shrunk, 299)["volatility"]
        self.assertEqual(lowest["label"], "LOW")
        self.assertLessEqual(lowest["values"]["percentile"], R.VOL_LOW)

    def test_trend_and_volatility_are_independent_dimensions(self):
        both = series(rising(300), pad=lambda i: 8 if i >= 285 else 1)
        reg = R.classify(both, 299)
        self.assertIn(reg["trend"]["label"], ("STRONG_BULL", "BULL"))
        self.assertEqual(reg["volatility"]["label"], "HIGH")                       # bullish AND highly volatile on the same day

    def test_unknown_when_history_is_short(self):
        s = series(rising(100))
        self.assertEqual(R.classify(s, 100 - 1)["volatility"]["label"], "UNKNOWN")
        self.assertEqual(R.classify(s, 30)["trend"]["label"], "UNKNOWN")
        self.assertIn("need", " ".join(R.classify(s, 30)["trend"]["reasons"]))

    def test_structure_breakout_and_reversal(self):
        jump = rising(299) + [rising(299)[-1] * 1.03]                                      # a 3% close above the whole prior range
        up = R.classify(series(jump), 299)
        self.assertEqual(up["structure"]["label"], "TREND")
        self.assertEqual(up["breakout"]["label"], "UP")
        self.assertEqual(R.classify(series(rising(300)), 299)["breakout"]["label"], "NONE")   # steady drift just touches the prior high
        drop = falling(299) + [falling(299)[-1] * 0.97]
        self.assertEqual(R.classify(series(drop), 299)["breakout"]["label"], "DOWN")
        chop = series([20000 + 80 * (1 if i % 2 else -1) for i in range(300)])
        self.assertEqual(R.classify(chop, 299)["structure"]["label"], "RANGE")
        self.assertEqual(R.classify(chop, 299)["breakout"]["label"], "NONE")
        turn = series(falling(250) + [falling(250)[-1] * (1.02 ** i) for i in range(1, 51)])
        flags = [R.classify(turn, i)["reversal"]["label"] for i in range(250, 300)]
        self.assertIn("WATCH", flags)
        first = 250 + flags.index("WATCH")
        self.assertIn("bullish", json.dumps(R.classify(turn, first)["reversal"]))
        self.assertEqual(R.classify(turn, 299)["reversal"]["label"], "NONE")             # the cross is more than 10 bars old by then
        self.assertEqual(R.classify(series(rising(300)), 299)["reversal"]["label"], "NONE")

    def test_events_are_never_claimed(self):
        e = R.classify(series(rising(300)), 299)["events"]
        self.assertEqual(e["label"], "NOT ASSESSED")
        self.assertIn("calendar", e["reasons"][0])

    def test_every_answer_explains_itself_with_numbers_and_a_date(self):
        s = series(rising(300))
        reg = R.classify(s, 299)
        self.assertEqual(reg["date"], s["d"][299].isoformat())
        self.assertEqual(reg["bars_used"], 300)
        for k in ("trend", "volatility", "structure", "breakout", "reversal"):
            self.assertTrue(reg[k]["reasons"])
        self.assertTrue(any(ch.isdigit() for ch in " ".join(reg["trend"]["reasons"])))
        self.assertIn("Descriptive only", reg["note"])
        self.assertEqual(set(R.DEFINITIONS), {"trend", "volatility", "structure", "breakout", "reversal", "events"})

    def test_no_future_bars_are_used(self):
        rr = random.Random(3)
        full = series([20000 * (1 + rr.gauss(0.0005, 0.01)) for _ in range(1)] and
                      [20000 * (1 + 0.0003 * i + 0.02 * rr.gauss(0, 1)) for i in range(320)])
        for i in rr.sample(range(R.MIN_BARS - 1, 320), 40):
            cut = D.prepare([{"d": full["d"][j], "o": full["o"][j], "h": full["h"][j], "l": full["l"][j], "c": full["c"][j], "v": full["v"][j]} for j in range(i + 1)])
            a, b = R.classify(full, i), R.classify(cut, i)
            a.pop("definitions"), b.pop("definitions")
            self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True), i)

    def test_it_is_deterministic(self):
        s = series(rising(300))
        self.assertEqual(json.dumps(R.classify(s, 299), sort_keys=True), json.dumps(R.classify(s, 299), sort_keys=True))


class DashboardAndIsolation(unittest.TestCase):
    def test_dashboard_carries_the_regime_with_its_date(self):
        app = App(config.Settings(demo=False, db_path=":memory:"))
        reg = R.classify(series(rising(300)), 299)
        day = app.now().date().isoformat()
        app.store.x("INSERT INTO discovery(created_at, day, gate, data) VALUES('x', ?, 'bull', ?)",
                    (day, json.dumps({"day": day, "gate": "bull", "picks": [], "wait": [], "sectors": [], "regime": reg})))
        d = app.dashboard()["discovery"]["regime"]
        self.assertEqual(d["trend"]["label"], "STRONG_BULL")
        self.assertTrue(d["date"])

    def test_regime_changes_no_signal_stop_entry_or_order(self):
        for name in ("candidates", "scans", "trades", "options", "discovery", "market", "scheduler"):
            with open(os.path.join(ROOT, "webapp", "backend", "dtapp", name + ".py"), encoding="utf-8") as fh:
                self.assertNotIn("regime", fh.read().lower().replace("market regime", ""), name + ".py")
        stocks = {"A%d" % i: D.prepare(series(rising(160, 0.003 + 0.0001 * i), spread=0.01)["d"] and
                  [{"d": d, "o": c, "h": c * 1.01, "l": c * 0.99, "c": c, "v": 3_000_000} for d, c in zip(days(160), rising(160, 0.003 + 0.0001 * i, 100.0))]) for i in range(6)}
        sectors = {k: "S" for k in stocks}
        idx = series(rising(160))
        before = D.discover(stocks, sectors, idx, idx["d"][150])
        R.classify(idx, 150)
        self.assertEqual(json.dumps(before, sort_keys=True), json.dumps(D.discover(stocks, sectors, idx, idx["d"][150]), sort_keys=True))
        self.assertNotIn("regime", before)                 # the discovery score and picks do not carry or read it


@unittest.skipUnless(HAVE, "numpy missing: run webapp/test.sh")
class StudyRules(unittest.TestCase):
    def test_unknown_is_not_a_regime_and_label_never_chosen(self):
        rows = []
        for k in range(100, 400):
            for j in range(4):
                lab = "UNKNOWN" if k < 160 else "LOW" if k % 2 else "NORMAL"
                rows.append({"k": k, "date": "d%d" % k, "reg": {"trend": "BULL", "volatility": lab, "structure": "RANGE"}, "r0": 0.3 if lab == "UNKNOWN" else -0.1, "cr": 0.01})
        net = {c: np.array([r["r0"] - c * r["cr"] for r in rows]) for c in S.M.COST_GRID}
        g = S.gating(rows, net, "volatility", np.random.default_rng(1), 200)
        self.assertNotEqual(g.get("chosen"), "UNKNOWN")

    def test_few_distinct_days_can_never_be_an_edge(self):
        rows = []
        for k in range(100, 500):
            lab = "LOW" if k in (460, 470, 480, 490) else "NORMAL"
            for j in range(40 if lab == "LOW" else 5):
                rows.append({"k": k, "date": "d%d" % k, "reg": {"trend": "BULL", "volatility": lab, "structure": "RANGE"},
                             "r0": 0.9 if (lab == "LOW" and k >= 460) else -0.2, "cr": 0.01})
        # the training period makes LOW look best (it has signals early too), then it lands on only 4 test days
        for k in range(100, 300):
            rows.extend({"k": k, "date": "d%d" % k, "reg": {"trend": "BULL", "volatility": "LOW", "structure": "RANGE"}, "r0": 0.5, "cr": 0.01} for _ in range(2))
        rows.sort(key=lambda r: r["k"])
        net = {c: np.array([r["r0"] - c * r["cr"] for r in rows]) for c in S.M.COST_GRID}
        g = S.gating(rows, net, "volatility", np.random.default_rng(1), 500)
        self.assertEqual(g["chosen"], "LOW")
        self.assertEqual(g["verdict"], "INCONCLUSIVE")
        self.assertLess(g["selected_days"], S.MIN_DAYS)

    def test_train_period_is_strictly_earlier_than_test(self):
        rows = [{"k": k, "date": "d%d" % k, "reg": {"trend": "BULL", "volatility": "LOW" if k % 3 else "NORMAL", "structure": "RANGE"}, "r0": -0.1, "cr": 0.01}
                for k in range(100, 500) for _ in range(3)]
        net = {c: np.array([r["r0"] - c * r["cr"] for r in rows]) for c in S.M.COST_GRID}
        g = S.gating(rows, net, "volatility", np.random.default_rng(1), 200)
        days = np.array([r["k"] for r in rows])
        cut = np.unique(days)[int(len(np.unique(days)) * S.TRAIN_FRACTION)]
        self.assertEqual(g["train_signals"], int((days < cut - S.M.EMBARGO).sum()))
        self.assertEqual(g["test_signals"], int((days >= cut).sum()))

    def test_losing_regime_is_no_edge(self):
        rows = [{"k": k, "date": "d%d" % k, "reg": {"trend": "BULL", "volatility": "LOW", "structure": "RANGE"}, "r0": -0.3, "cr": 0.01}
                for k in range(100, 500) for _ in range(3)]
        net = {c: np.array([r["r0"] - c * r["cr"] for r in rows]) for c in S.M.COST_GRID}
        self.assertEqual(S.gating(rows, net, "volatility", np.random.default_rng(1), 200)["verdict"], "NO EDGE")


class StudyNeverTouchesTheApp(unittest.TestCase):
    def test_study_has_no_network_or_order_code(self):
        with open(os.path.join(ROOT, "webapp", "research", "regime_study.py"), encoding="utf-8") as fh:
            src = fh.read().lower()
        for bad in ("placeorder", "modifyorder", "cancelorder", "angel_exec", "trader-broker", "smartapi", "urlopen", "requests."):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
