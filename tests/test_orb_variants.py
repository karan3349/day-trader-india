"""ORB variants and the Module 7 pullback (webapp/research/orb_variants.py) on hand-made days. No network, no data files."""
import datetime
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "webapp", "research"))

try:
    import orb_variants as V
    HAVE = True
except ImportError:          # numpy missing: run with webapp/.venv
    HAVE = False

D = datetime.date(2026, 11, 3)


def flat_day(price=100.0, vol=1000, n=75):
    return {s: (price, price + 0.1, price - 0.1, price, vol) for s in range(n)}


@unittest.skipUnless(HAVE, "numpy not installed")
class Rules(unittest.TestCase):
    def test_or_low_stop_is_wider_than_or_mid(self):
        day = flat_day()
        day.update({0: (100, 102, 98, 101, 1000), 1: (101, 102, 99, 101, 1000), 2: (101, 102, 99, 101, 1000), 3: (101, 103, 101, 102.5, 1000)})
        mid, _ = V.breakout(day, "or_mid")
        low, _ = V.breakout(day, "or_low")
        self.assertEqual(mid[0], low[0])
        self.assertLess(low[2], mid[2])
        self.assertAlmostEqual(low[3] - low[1], 2 * (low[1] - low[2]), places=2)

    def test_nifty_filter_uses_only_yesterday(self):
        closes = [100.0] * 60 + [200.0]               # a jump on the last day must not count for that same day
        base = int(datetime.datetime(2026, 1, 1, 3, 45, tzinfo=datetime.timezone.utc).timestamp())
        doc = {"chart": {"result": [{"timestamp": [base + 86400 * i for i in range(61)], "indicators": {"quote": [{"close": closes}]}}]}}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(doc, fh)
        try:
            up = V.nifty_uptrend(fh.name)
        finally:
            os.unlink(fh.name)
        last = max(up)
        self.assertFalse(up[last])

    def test_relative_volume_needs_20_prior_days(self):
        days = {D - datetime.timedelta(days=i): flat_day(vol=1000) for i in range(40)}
        days = {d: v for d, v in days.items() if d.weekday() < 5}
        ctx = V.StockCtx(days)
        first, last = ctx.dates[0], ctx.dates[-1]
        self.assertIsNone(ctx.rvol(first, 10))
        self.assertAlmostEqual(ctx.rvol(last, 10), 1.0)

    def test_module7_enters_on_the_bar_after_a_vwap_pullback(self):
        days = {}
        d0 = D - datetime.timedelta(days=30)
        p = 100.0
        for i in range(30):                             # a steady uptrend so the 15-minute EMA is rising
            d = d0 + datetime.timedelta(days=i)
            if d.weekday() >= 5:
                continue
            day = {}
            for s in range(75):
                p += 0.02
                day[s] = (p, p + 0.05, p - 0.05, p + 0.01, 1000)
            days[d] = day
        d = max(days)
        day = days[d]
        o, h, l, c, v = day[10]
        day[10] = (o, h, l - 3.0, c, v)                 # a pullback bar: its low dips under VWAP, it closes above
        day[11] = (c, c + 2.0, c, c + 1.5, v)           # the next bar closes above the pullback bar's high
        for s in range(12, 75):
            day[s] = (c + 1.5, c + 1.6, c + 1.4, c + 1.5, v)
        ctx = V.StockCtx(days)
        sig, why = V.module7(day, d, ctx)
        self.assertIsNotNone(sig, why)
        s, entry, stop, target = sig
        self.assertEqual(s, 11)
        self.assertEqual(entry, c + 1.5)
        self.assertLessEqual(stop, l - 3.0)
        self.assertAlmostEqual(target - entry, 2 * (entry - stop), places=2)
        cut = {k: x for k, x in day.items() if k <= s}
        self.assertEqual(V.module7(cut, d, ctx)[0], sig)

    def test_research_only(self):
        with open(os.path.join(ROOT, "webapp", "research", "orb_variants.py"), encoding="utf-8") as fh:
            code = fh.read()
        for bad in ("placeOrder", "modifyOrder", "cancelOrder", "getCandleData"):
            self.assertNotIn(bad, code)


if __name__ == "__main__":
    unittest.main()
