import datetime
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from _load import FIX, ROOT, load

facts = load("trader-analyst", "facts")
DIR = os.path.join(FIX, "trader-analyst")


def run(args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = facts.main(args)
    return code, out.getvalue(), err.getvalue()


def tcs(quarters=8):
    recs, entity, basis, bank, errors = facts.records_from_nse(
        "TCS", facts.Fetcher(offline=DIR), quarters)
    return facts.analyse(recs, entity, quarters, basis, bank), errors


class Tcs(unittest.TestCase):
    def setUp(self):
        self.r, self.errors = tcs(4)

    def test_latest_quarter(self):
        q = self.r["rows"][0]
        self.assertEqual(q["end"], "2024-12-31")
        self.assertEqual(q["fiscal"], "Q3 FY25")
        self.assertEqual(q["revenue"], 639730000000)
        self.assertEqual(q["net_income"], 123800000000)   # owners of the parent
        self.assertEqual(q["eps_diluted"], 34.21)
        self.assertEqual(q["revenue_yoy"], 5.6)
        self.assertEqual(q["eps_yoy"], 12.9)
        self.assertEqual(q["operating_margin"], 24.5)    # PBT + finance costs - other income
        self.assertEqual(q["net_margin"], 19.4)
        self.assertEqual(self.r["basis"], "Consolidated")
        self.assertEqual(self.r["entity"], "Tata Consultancy Services Limited")

    def test_the_march_quarter_is_reported_not_derived(self):
        q = [r for r in self.r["rows"] if r["end"] == "2024-03-31"][0]
        self.assertEqual(q["fiscal"], "Q4 FY24")
        self.assertEqual(q["revenue"], 612370000000)

    def test_a_zero_diluted_eps_falls_back_to_basic(self):
        # the March 2023 filing has 0.00 in the diluted lines and 31.14 in basic
        recs, _, _, _, _ = facts.records_from_nse("TCS", facts.Fetcher(offline=DIR), 4)
        self.assertEqual(recs["2023-03-31"]["eps"], 31.14)
        q4 = [r for r in self.r["rows"] if r["end"] == "2024-03-31"][0]
        self.assertEqual(q4["eps_yoy"], 10.4)            # 34.37 vs 31.14

    def test_trailing_four_quarters(self):
        t = self.r["ttm"]
        self.assertEqual(round(t["revenue"] / facts.CRORE), 252082)
        self.assertEqual(t["eps_diluted"], 134.78)

    def test_what_changed_in_words(self):
        text = " ".join(facts.changes(self.r))
        self.assertIn("Rs 63,973 crore", text)
        self.assertIn("+5.6% vs a year earlier", text)
        self.assertIn("Operating margin 24.5%", text)
        self.assertIn("(Q3 FY25)", text)

    def test_the_oldest_quarters_that_do_not_parse_are_reported_not_hidden(self):
        r, errors = tcs(6)
        self.assertEqual(len(r["rows"]), 6)
        self.assertTrue(any("2022-12-31" in e for e in errors))


class Bank(unittest.TestCase):
    def test_total_income_and_pre_provision_profit(self):
        recs, entity, basis, bank, _ = facts.records_from_nse("HDFCBANK", facts.Fetcher(offline=DIR), 2)
        self.assertTrue(bank)
        r = facts.analyse(recs, entity, 2, basis, bank)
        q = r["rows"][0]
        self.assertEqual(q["end"], "2024-12-31")
        self.assertEqual(q["revenue"], 1121939400000)     # Income
        self.assertEqual(q["operating_margin"], 24.9)     # operating profit before provisions
        self.assertEqual(q["eps_diluted"], 23.0)
        self.assertIn("Bank format", facts.render("HDFCBANK", r))


class Filings(unittest.TestCase):
    def row(self, to, cons, stamp, bank="N"):
        return {"period": "Quarterly", "toDate": to, "consolidated": cons,
                "broadCastDate": stamp, "bank": bank, "xbrl": "https://x/%s.xml" % stamp}

    def test_consolidated_wins_and_the_latest_filing_of_a_quarter_is_used(self):
        rows = [self.row("31-Dec-2024", "Non-Consolidated", "09-Jan-2025 10:00:00"),
                self.row("31-Dec-2024", "Consolidated", "09-Jan-2025 10:00:01"),
                self.row("31-Dec-2024", "Consolidated", "20-Jan-2025 10:00:00"),   # a restated filing
                self.row("30-Sep-2024", "Consolidated", "10-Oct-2024 10:00:00")]
        basis, bank, out = facts.pick_filings(rows)
        self.assertEqual(basis, "Consolidated")
        self.assertEqual([r["toDate"] for r in out], ["31-Dec-2024", "30-Sep-2024"])
        self.assertEqual(out[0]["broadCastDate"], "20-Jan-2025 10:00:00")

    def test_standalone_when_asked_or_when_there_is_no_consolidated_quarter(self):
        rows = [self.row("31-Dec-2024", "Non-Consolidated", "09-Jan-2025 10:00:00"),
                self.row("30-Sep-2024", "Consolidated", "10-Oct-2024 10:00:00")]
        self.assertEqual(facts.pick_filings(rows)[0], "Standalone")
        rows.append(self.row("31-Dec-2024", "Consolidated", "09-Jan-2025 10:00:05"))
        self.assertEqual(facts.pick_filings(rows)[0], "Consolidated")
        self.assertEqual(facts.pick_filings(rows, standalone=True)[0], "Standalone")

    def test_bank_flag_and_nothing_listed(self):
        self.assertTrue(facts.pick_filings([self.row("31-Dec-2024", "Consolidated", "09-Jan-2025", "B")])[1])
        with self.assertRaises(facts.FactsError):
            facts.pick_filings([])

    def test_xbrl_without_the_quarter_is_an_error(self):
        with open(os.path.join(DIR, "INDAS_117182_1341298_09012025093940.xml"), "rb") as fh:
            data = fh.read()
        self.assertIn("RevenueFromOperations", facts.parse_xbrl(data, "2024-12-31"))
        with self.assertRaises(facts.FactsError):
            facts.parse_xbrl(data, "2023-12-31")


class Helpers(unittest.TestCase):
    def test_lakh_and_crore_grouping(self):
        self.assertEqual(facts.indian(999), "999")
        self.assertEqual(facts.indian(252082), "2,52,082")
        self.assertEqual(facts.indian(12345678), "1,23,45,678")
        self.assertEqual(facts.indian(-63973.4), "-63,973")
        self.assertEqual(facts.indian(1234.56, 1), "1,234.6")
        self.assertEqual(facts.indian(None), "-")

    def test_indian_fiscal_labels(self):
        self.assertEqual(facts.fiscal_label("2024-12-31"), "Q3 FY25")
        self.assertEqual(facts.fiscal_label("2025-03-31"), "Q4 FY25")
        self.assertEqual(facts.fiscal_label("2025-06-30"), "Q1 FY26")
        self.assertEqual(facts.fiscal_label("2025-09-30"), "Q2 FY26")

    def test_symbols_as_typed(self):
        self.assertEqual(facts.symbol_of("reliance.ns"), "RELIANCE")
        self.assertEqual(facts.symbol_of("M&M"), "M&M")
        self.assertEqual(facts.symbol_of("infy.bo"), "INFY")

    def test_nse_dates(self):
        self.assertEqual(facts.nse_date("27-Oct-2026 19:20:14"), datetime.date(2026, 10, 27))
        self.assertIsNone(facts.nse_date("-"))

    def test_no_us_sources_are_left(self):
        with open(os.path.join(ROOT, "trader-analyst", "facts.py"), encoding="utf-8") as fh:
            src = fh.read().lower()
        for gone in ("sec.gov", "edgar", "us-gaap", "10-q"):
            self.assertNotIn(gone, src)


class LaggingData(unittest.TestCase):
    def test_says_when_the_newest_quarter_looks_old(self):
        r, _ = tcs(4)
        self.assertIsNone(facts.stale_note(r, datetime.date(2025, 1, 20)))
        note = facts.stale_note(r, datetime.date(2026, 11, 4))
        self.assertIn("2024-12-31", note)
        self.assertIn("nseindia.com", note)

    def test_an_exceptional_item_is_flagged(self):
        recs = {"2025-03-31": {"revenue": 1e10, "operating_income": 2e9, "net_income": 1e9, "eps": 1.0,
                               "exceptional": -3e8, "filed": None, "audited": "Audited"},
                "2024-03-31": {"revenue": 9e9, "operating_income": 1e9, "net_income": 8e8, "eps": 0.8,
                               "exceptional": None, "filed": None, "audited": "Audited"}}
        text = " ".join(facts.changes(facts.analyse(recs, "Co", 2)))
        self.assertIn("exceptional item of Rs -30.0 crore", text)


class ResultsDate(unittest.TestCase):
    def test_reports_this_week(self):
        res = facts.next_results("RELIANCE", facts.Fetcher(offline=DIR), datetime.date(2026, 10, 28))
        self.assertEqual(res["next"]["date"], "2026-10-30")
        self.assertEqual(res["next"]["days"], 2)
        self.assertTrue(res["this_week"])
        self.assertIn("REPORTS THIS WEEK", facts.render_results(res))

    def test_nothing_announced_after_the_meeting(self):
        res = facts.next_results("RELIANCE", facts.Fetcher(offline=DIR), datetime.date(2026, 11, 4))
        self.assertIsNone(res["next"])
        self.assertEqual(res["last"]["date"], "2026-10-30")
        self.assertIn("no upcoming results meeting", facts.render_results(res))

    def test_a_missing_list_is_a_note_not_a_crash(self):
        res = facts.next_results("TCS", facts.Fetcher(offline=DIR), datetime.date(2026, 11, 4))
        self.assertIsNone(res["next"])
        self.assertTrue(res["errors"])


class Cli(unittest.TestCase):
    def test_full_report(self):
        code, out, err = run(["tcs.ns", "--offline", DIR, "--today", "2025-01-20", "--quarters", "4",
                              "--no-calendar"])
        self.assertEqual(code, 0, err)
        self.assertIn("Tata Consultancy Services Limited (TCS), consolidated", out)
        self.assertIn("Q3 FY25", out)
        self.assertIn("2,52,082", out)

    def test_results_date_command(self):
        code, out, _ = run(["RELIANCE", "--results-date", "--offline", DIR, "--today", "2026-10-28"])
        self.assertEqual(code, 0)
        self.assertIn("REPORTS THIS WEEK", out)

    def test_metrics_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "metrics.json")
            code, _, err = run(["TCS", "--offline", DIR, "--today", "2025-01-20", "--quarters", "4",
                                "--no-calendar", "--metrics", path])
            self.assertEqual(code, 0, err)
            with open(path) as fh:
                data = json.load(fh)
        row = data["companies"][0]
        self.assertEqual(row["ticker"], "TCS")
        self.assertEqual(row["period_end"], "2024-12-31")
        self.assertEqual(row["eps_ttm"], 134.78)
        self.assertEqual(row["source"], "NSE results XBRL")

    def test_unknown_symbol(self):
        code, _, err = run(["ZZZZ", "--offline", DIR])
        self.assertEqual(code, 2)
        self.assertIn("ZZZZ", err)

    def test_json_output(self):
        code, out, _ = run(["TCS", "--offline", DIR, "--today", "2025-01-20", "--quarters", "4",
                            "--no-calendar", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data[0]["ticker"], "TCS")
        self.assertEqual(data[0]["result"]["rows"][0]["fiscal"], "Q3 FY25")

    def test_numbers_typed_in_by_hand(self):
        lines = ["quarter_end,revenue,operating_profit,net_profit,eps",
                 "2025-03-31,1200,300,150,15.0", "2024-12-31,1100,280,140,14.0",
                 "2024-09-30,1000,250,120,12.0", "2024-06-30,950,240,110,11.0",
                 "2024-03-31,1000,250,125,12.5"]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "q.csv")
            with open(path, "w") as fh:
                fh.write("\n".join(lines) + "\n")
            code, out, err = run(["--csv", path, "--name", "My Co", "--today", "2025-04-10"])
        self.assertEqual(code, 0, err)
        self.assertIn("My Co", out)
        self.assertIn("+20.0%", out)       # 1,200 vs 1,000 a year earlier
        self.assertIn("Q4 FY25", out)

    def test_bad_csv_is_a_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "q.csv")
            with open(path, "w") as fh:
                fh.write("quarter_end,revenue\nlast spring,12\n")
            code, _, err = run(["--csv", path])
        self.assertEqual(code, 2)
        self.assertIn("not a date", err)


if __name__ == "__main__":
    unittest.main()
