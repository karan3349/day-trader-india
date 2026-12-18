import datetime
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "trader-dashboard"))
import track_record as tr  # noqa: E402

REC = {"date": "2026-12-01", "symbol": "X", "time": "09:35", "entry": 100.0, "stop": 98.0, "target": 104.0}


def bars(*rows):
    return [("2026-12-01", t, h, l, c) for t, h, l, c in rows]


class Replay(unittest.TestCase):
    def test_target_first(self):
        self.assertEqual(tr.replay(REC, bars(("09:35", 101, 99.5, 100.5), ("09:40", 104.2, 100, 104))), ("target", 2.0))

    def test_stop_first(self):
        self.assertEqual(tr.replay(REC, bars(("09:35", 101, 97.9, 98), ("09:40", 105, 98, 104))), ("stop", -1.0))

    def test_same_bar_counts_as_stop(self):
        self.assertEqual(tr.replay(REC, bars(("09:35", 105, 97, 100)))[0], "stop")

    def test_close_at_end_of_day(self):
        self.assertEqual(tr.replay(REC, bars(("09:35", 101, 99, 100), ("15:25", 101, 99, 101))), ("eod", 0.5))

    def test_bars_before_entry_are_ignored(self):
        self.assertEqual(tr.replay(REC, bars(("09:30", 110, 90, 100), ("09:35", 101, 99, 100)))[0], "eod")

    def test_no_bars(self):
        self.assertIsNone(tr.replay(REC, []))


class Journal(unittest.TestCase):
    def test_record_plans_parses_and_does_not_duplicate(self):
        plan = {"symbol": "ACE", "entry_px": "Entry         Rs 1,322.15 at 9:55 AM (bar 7)",
                "stop": "Stop          Rs 1,300.65", "target": "Target        Rs 1,365.15", "history": "h"}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "j.json")
            self.assertEqual(tr.record_plans([plan], "2026-11-27", path), 1)
            self.assertEqual(tr.record_plans([plan], "2026-11-27", path), 0)
            row = tr.load(path)[0]
            self.assertEqual((row["time"], row["entry"], row["stop"], row["target"], row["rank"]),
                             ("09:55", 1322.15, 1300.65, 1365.15, 1))

    def test_resolve_waits_for_the_close(self):
        rows = [dict(REC)]
        early = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=tr.IST)
        self.assertEqual(tr.resolve(rows, early, lambda s: bars(("09:35", 101, 99, 100))), 0)
        late = datetime.datetime(2026, 12, 1, 15, 31, tzinfo=tr.IST)
        self.assertEqual(tr.resolve(rows, late, lambda s: bars(("09:35", 101, 99, 100))), 1)
        self.assertEqual(rows[0]["outcome"], "eod")

    def test_summary_and_report_handle_open_plans(self):
        rows = [dict(REC, rank=1, outcome="target", r=2.0), dict(REC, symbol="Y", rank=2)]
        self.assertIn("n=1", tr.summary("All", rows))
        self.assertIn("open", tr.report(rows))


if __name__ == "__main__":
    unittest.main()
