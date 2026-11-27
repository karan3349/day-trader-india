import datetime
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from _load import FIX, load

news = load("trader-news", "news")
DIR = os.path.join(FIX, "trader-news")
# 2026-11-03 17:30 IST is 12:00 UTC; the fixtures were read that day (Yahoo RSS, NSE announcements)
NOW = "2026-11-03T17:30:00+05:30"


def raw(name):
    with open(os.path.join(DIR, name), "rb") as fh:
        return fh.read()


def run(args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = news.main(args)
    return code, out.getvalue(), err.getvalue()


class Feeds(unittest.TestCase):
    def test_yahoo_rss(self):
        items = news.parse_rss(raw("yahoo-TCS.xml"), "TCS")
        self.assertEqual(len(items), 14)
        first = items[0]
        self.assertTrue(first["title"])
        self.assertIsNotNone(first["time"])
        self.assertTrue(first["link"].startswith("https://"))
        self.assertTrue(first["id"].startswith("rss:"))
        self.assertEqual(news.parse_rss(raw("yahoo-RELIANCE.xml"), "RELIANCE"), [])  # Yahoo had none

    def test_nse_announcements(self):
        items = news.parse_nse_announcements(raw("nse-announcements-INFY.json"), "INFY")
        self.assertEqual(len(items), 15)  # 18 rows, 3 are newspaper copies and a certificate
        board = next(i for i in items if i["form"] == "Outcome of Board Meeting")
        self.assertTrue(board["important"])
        self.assertEqual(board["source"], "NSE")
        self.assertEqual(board["title"], "Infosys Limited: Outcome of Board Meeting")
        self.assertTrue(board["link"].startswith("https://nsearchives.nseindia.com/"))
        # 23-Oct-2026 16:08:26 IST is 10:38:26 UTC
        self.assertEqual(board["time"].isoformat(), "2026-10-23T10:38:26+00:00")
        self.assertTrue(board["id"].startswith("nse:"))
        generic = next(i for i in items if i["form"] == "Updates")
        self.assertIn(" - ", generic["title"])  # a bare "Updates" borrows the start of its text

    def test_routine_paperwork_is_dropped(self):
        rows = [{"desc": "Loss of Share Certificates", "an_dt": "01-Nov-2026 10:00:00", "seq_id": "1"},
                {"desc": "Copy of Newspaper Publication", "an_dt": "01-Nov-2026 10:00:00", "seq_id": "2"},
                {"desc": "Dividend", "an_dt": "01-Nov-2026 10:00:00", "seq_id": "3", "sm_name": "X Ltd"}]
        items = news.parse_nse_announcements(json.dumps(rows).encode(), "X")
        self.assertEqual([i["form"] for i in items], ["Dividend"])
        with self.assertRaises(news.NewsError):
            news.parse_nse_announcements(b"<html>blocked</html>", "X")

    def test_times(self):
        self.assertEqual(news.parse_time("Tue, 13 Oct 2026 20:02:03 +0000").hour, 20)
        self.assertEqual(news.parse_time("2026-09-01T16:30:35-04:00").hour, 20)
        self.assertIsNone(news.parse_time("soon"))
        self.assertEqual(news.parse_nse_time("01-Nov-2026 23:09:22").isoformat(), "2026-11-01T17:39:22+00:00")
        self.assertIsNone(news.parse_nse_time("later"))

    def test_symbols(self):
        self.assertEqual(news.yahoo_symbol("reliance"), "RELIANCE.NS")
        self.assertEqual(news.yahoo_symbol("TCS.NS"), "TCS.NS")
        self.assertEqual(news.yahoo_symbol("500325.BO"), "500325.BO")
        self.assertEqual(news.yahoo_symbol("BAJAJ-AUTO"), "BAJAJ-AUTO.NS")  # the dash and dot stay
        self.assertEqual(news.plain_symbol("m&m.ns"), "M&M")
        self.assertEqual(news._q(news.yahoo_symbol("M&M")), "M%26M.NS")


class Tagging(unittest.TestCase):
    def test_touches_and_tags(self):
        items = [{"id": "a", "source": "Yahoo Finance", "kind": "headline", "ticker": "TCS",
                  "title": "TCS vs Infosys: who pays the bigger dividend? (INFY)", "summary": "",
                  "link": "", "time": None}]
        watch = {"TCS": "Tata Consultancy Services", "INFY": "Infosys", "RELIANCE": "Reliance Industries"}
        news.tag(items, watch)
        self.assertEqual(items[0]["touches"], ["INFY", "TCS"])
        self.assertIn("capital", items[0]["tags"])  # dividend

    def test_nse_categories_map_to_tags(self):
        rows = [("Outcome of Board Meeting", ["board"]), ("Dividend", ["capital"]),
                ("Acquisition", ["deal"]), ("Disclosure under Insider Trading Regulation", ["insider"]),
                ("Disclosure under SEBI Takeover Regulations", ["sast"]),
                ("Trading Window", ["trading window"]), ("Change in Director(s)", ["people"]),
                ("Financial Result Updates", ["earnings"])]
        for desc, want in rows:
            items = news.parse_nse_announcements(json.dumps(
                [{"desc": desc, "an_dt": "01-Nov-2026 10:00:00", "seq_id": desc}]).encode(), "X")
            tags = news.tag(items, {"X": None})[0]["tags"]
            for t in want:
                self.assertIn(t, tags, desc)

    def test_important_categories(self):
        def imp(desc):
            return news.parse_nse_announcements(json.dumps(
                [{"desc": desc, "an_dt": "01-Nov-2026 10:00:00", "seq_id": "1"}]).encode(), "X")[0]["important"]
        for desc in ("Outcome of Board Meeting", "Financial Result Updates", "Acquisition",
                     "Change in Director(s)", "Buyback", "Credit Rating"):
            self.assertTrue(imp(desc), desc)
        for desc in ("Trading Window", "Press Release", "Record Date"):
            self.assertFalse(imp(desc), desc)

    def test_dedupe_merges_the_same_story(self):
        a = news.parse_rss(raw("yahoo-TCS.xml"), "TCS")
        b = news.parse_rss(raw("yahoo-TCS.xml"), "INFY")
        items = news.dedupe(news.tag(a + b, {"TCS": None, "INFY": None}))
        self.assertEqual(len(items), 14)
        self.assertEqual(items[0]["touches"], ["INFY", "TCS"])

    def test_day_trading_tags(self):
        items = [{"id": "x", "source": "Yahoo Finance", "kind": "headline", "ticker": "TCS",
                  "title": "ASM stage 2 for XYZ, price band cut to 5%; SEBI order; Nifty falls as RBI policy nears",
                  "summary": "", "link": "", "time": None}]
        tags = news.tag(items, {"TCS": None})[0]["tags"]
        for t in ("halt", "regulatory", "macro"):
            self.assertIn(t, tags)


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state", "news.json")
        self.base = ["--offline", DIR, "--state", self.state, "--now", NOW,
                     "--portfolio", os.path.join(self.tmp.name, "none.json"),
                     "--watchlist", os.path.join(self.tmp.name, "none.json"),
                     "--plan", os.path.join(self.tmp.name, "none.json")]

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_items_once_newest_first(self):
        code, out, err = run(["--tickers", "TCS", "INFY", "--hours", "2400", "--json"] + self.base)
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        times = [i["time"] for i in data["items"] if i["time"]]
        self.assertEqual(times, sorted(times, reverse=True))
        self.assertTrue(any(i["source"] == "NSE" for i in data["items"]))
        self.assertTrue(any(i["source"] == "Yahoo Finance" for i in data["items"]))
        code, out, _ = run(["--tickers", "TCS", "INFY", "--hours", "2400"] + self.base)
        self.assertEqual(code, 1)
        self.assertIn("Nothing new.", out)

    def test_announcements_show_in_ist(self):
        code, out, err = run(["--tickers", "INFY", "--hours", "2400", "--no-moves"] + self.base)
        self.assertEqual(code, 0, err)
        self.assertIn("! 2026-10-23 16:08 IST  INFY", out)  # the board meeting, IST wall clock
        self.assertIn("Infosys Limited: Outcome of Board Meeting", out)
        self.assertIn("tags: board, earnings", out)
        self.assertIn("Checked 2026-11-03 17:30 IST", out)
        self.assertIn("Not financial advice", out)
        self.assertNotIn(chr(0x2014), out)
        self.assertNotIn(" ET", out)

    def test_ticker_forms_are_the_same_stock(self):
        code, out, err = run(["--tickers", "tcs.ns", "--hours", "2400", "--json", "--dry-run"] + self.base)
        self.assertEqual(code, 0, err)
        self.assertEqual({t for i in json.loads(out)["items"] for t in i["touches"]}, {"TCS"})

    def test_tickers_from_watchlist_and_plan(self):
        wl = os.path.join(self.tmp.name, "watchlist.json")
        with open(wl, "w") as fh:
            json.dump({"created_by": "trader-scanner",
                       "hits": [{"symbol": "INFY.NS", "setups": ["orb"]}]}, fh)
        plan = os.path.join(self.tmp.name, "plan.json")
        with open(plan, "w") as fh:
            json.dump({"created_by": "trader-exit", "symbol": "TCS"}, fh)
        self.assertEqual(sorted(news.watch_from_files("/nonexistent.json", wl, plan)), ["INFY", "TCS"])
        args = list(self.base)
        args[args.index("--watchlist") + 1] = wl
        args[args.index("--plan") + 1] = plan
        code, out, err = run(["--json", "--dry-run", "--hours", "2400"] + args)
        self.assertEqual(code, 0, err)
        tickers = {t for i in json.loads(out)["items"] for t in i["touches"]}
        self.assertEqual(tickers, {"INFY", "TCS"})
        self.assertFalse(os.path.exists(self.state))

    def test_no_tickers_is_an_error(self):
        code, _, err = run(self.base)
        self.assertEqual(code, 2)
        self.assertIn("no tickers", err)

    def test_headlines_only(self):
        code, out, err = run(["--tickers", "INFY", "--hours", "2400", "--no-filings", "--no-moves",
                              "--dry-run", "--json"] + self.base)
        data = json.loads(out)
        self.assertTrue(data["items"])
        self.assertEqual({i["source"] for i in data["items"]}, {"Yahoo Finance"})
        self.assertEqual(data["notes"], [])

    def test_nse_down_is_one_note_and_headlines_still_run(self):
        class Down(news.Fetcher):
            def nse(self, url, name):
                raise news.NewsError("HTTP 403 from NSE (NSE often refuses scripts)")

        errors = []
        items = news.collect(Down(offline=DIR), {"TCS": None, "INFY": None},
                             news.parse_now(NOW), hours=2400, errors=errors)
        self.assertTrue(items)  # the Yahoo headlines
        self.assertEqual(len([e for e in errors if e.startswith("NSE announcements for")]), 1)
        self.assertTrue(any("skipped for the rest" in e for e in errors))

    def test_nse_window_is_built_in_ist(self):
        seen = []

        class Spy(news.Fetcher):
            def nse(self, url, name):
                seen.append(url)
                return b"[]"

            def get(self, url, name):
                raise news.NewsError("offline: no file x")

        # 00:30 IST on the 4th is still the 3rd in UTC
        news.collect(Spy(offline=DIR), {"M&M": None}, news.parse_now("2026-11-04T00:30:00+05:30"),
                     hours=24, errors=[])
        self.assertEqual(len(seen), 1)
        self.assertIn("symbol=M%26M&from_date=01-11-2026&to_date=04-11-2026", seen[0])

    def test_the_tcs_price_line(self):
        code, out, err = run(["--tickers", "TCS", "--hours", "2400", "--no-filings",
                              "--dry-run", "--move-pct", "0.05"] + self.base)
        self.assertRegex(out, r"TCS\s+2,499\.10 -0\.10% vs yesterday's close 2,501\.70 at 1[5-6]:\d\d IST\s+MOVING")
        code, out, err = run(["--tickers", "TCS", "--hours", "2400", "--no-filings", "--dry-run"] + self.base)
        self.assertNotIn("MOVING", out)

    def test_moves(self):
        m = news.parse_chart(raw("chart-TCS.json"), "TCS")
        self.assertEqual(m["prev_close"], 2501.7)
        self.assertEqual(m["price"], 2499.1)
        self.assertEqual(m["pct"], -0.1)
        self.assertEqual(news.to_ist(m["time"]).strftime("%H:%M"), "15:29")  # 1793699978 s, IST close
        quiet = dict(m, pct=1.2)
        self.assertNotIn("MOVING", news.render_moves([quiet])[0])
        self.assertIn("MOVING", news.render_moves([quiet], move_pct=1.0)[0])
        with self.assertRaises(news.NewsError):
            news.parse_chart(b'{"chart": {"result": null}}', "ZZZZ")
        # no chart file offline: no move line, no error note
        code, out, _ = run(["--tickers", "INFY", "--hours", "2400", "--dry-run"] + self.base)
        self.assertNotIn("vs yesterday's close", out)
        self.assertNotIn("note:", out)

    def test_ist_has_no_daylight_saving(self):
        for month in (1, 7):
            utc = datetime.datetime(2026, month, 15, 3, 45, tzinfo=datetime.timezone.utc)
            ist = news.to_ist(utc)
            self.assertEqual((ist.hour, ist.minute), (9, 15))  # the NSE open, all year
        self.assertEqual(news.parse_now("2026-11-03 09:15").isoformat(), "2026-11-03T03:45:00+00:00")
        self.assertEqual(news.parse_now("2026-11-03T09:15:00Z").hour, 9)
        with self.assertRaises(news.NewsError):
            news.parse_now("soon")

    def test_state_forgets_after_30_days(self):
        state = {"seen": {"old": "2026-08-01T00:00:00+00:00"}}
        now = news.parse_now(NOW)
        news.remember([], state, now)
        self.assertNotIn("old", state["seen"])
        self.assertEqual(state["last_check"], now.isoformat())


if __name__ == "__main__":
    unittest.main()
