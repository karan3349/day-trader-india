"""Angel One option data and picker (webapp/backend/dtapp/options.py), against a stub client. No network."""
import datetime
import json
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "webapp", "backend"))

from dtapp import clock, config, options as O  # noqa: E402
from dtapp.db import Store  # noqa: E402
from dtapp.services import App  # noqa: E402

TODAY = datetime.date(2026, 11, 27)
NOW = clock.parse_ist("2026-11-27 10:05")


def master():
    rows = []
    for exp, tag in (("30DEC2026", "30DEC26"), ("27NOV2026", "27NOV26"), ("28JAN2027", "28JAN27")):
        for strike in (940, 960, 980, 1000, 1020):
            for cp in ("CE", "PE"):
                rows.append({"token": "%s%d%s" % (tag[:2], strike, cp[0]), "symbol": "SBIN%s%d%s" % (tag, strike, cp), "name": "SBIN",
                             "expiry": exp, "strike": "%d.000000" % (strike * 100), "lotsize": "750", "instrumenttype": "OPTSTK", "exch_seg": "NFO"})
    rows.append({"token": "1", "symbol": "SBIN-EQ", "name": "SBIN", "expiry": "", "strike": "-1", "lotsize": "1", "instrumenttype": "", "exch_seg": "NSE"})
    return rows


def tok(exp_tag, strike, cp):
    return "%s%d%s" % (exp_tag, strike, cp[0])


class Client:
    """Answers like the SDK: raw server JSON. Spellings follow what Angel's docs show (unverified here)."""
    def __init__(self, bid=21.0, ask=21.4, oi=5000, vol=900, delta=0.55, time_text="27-Nov-2026 10:04:30", fail=None):
        self.args = dict(bid=bid, ask=ask, oi=oi, vol=vol, delta=delta, time_text=time_text)
        self.fail, self.calls = fail, []

    def getMarketData(self, mode, tokens):
        self.calls.append(("getMarketData", mode))
        if self.fail:
            raise RuntimeError(self.fail)
        a = self.args
        fetched = [{"exchange": "NFO", "tradingSymbol": "X", "symbolToken": t, "ltp": (a["bid"] + a["ask"]) / 2, "opnInterest": a["oi"],
                    "tradeVolume": a["vol"], "exchFeedTime": a["time_text"],
                    "depth": {"buy": [{"price": a["bid"], "quantity": 750}], "sell": [{"price": a["ask"], "quantity": 750}]}}
                   for t in tokens["NFO"]]
        return {"status": True, "message": "SUCCESS", "data": {"fetched": fetched, "unfetched": []}}

    def optionGreek(self, params):
        self.calls.append(("optionGreek", params["name"]))
        d = self.args["delta"]
        rows = [{"name": "SBIN", "expiry": params["expirydate"], "strikePrice": "%d.0" % s, "optionType": cp, "delta": str(d if cp == "CE" else -d),
                 "impliedVolatility": "24.5"} for s in (940, 960, 980, 1000, 1020) for cp in ("CE", "PE")]
        return {"status": True, "message": "SUCCESS", "data": rows}


class Rules(unittest.TestCase):
    def test_expiry_window_20_to_45_days(self):
        ex = [datetime.date(2026, 11, 27), datetime.date(2026, 12, 30), datetime.date(2027, 1, 28)]
        self.assertEqual(O.choose_expiry(ex, TODAY)[0], datetime.date(2026, 12, 30))            # 33 days; the 0-day one is skipped
        d, why = O.choose_expiry([datetime.date(2026, 12, 3), datetime.date(2027, 1, 28)], TODAY)   # 6 and 62 days
        self.assertIsNone(d)
        self.assertIn("beyond", why)
        self.assertIsNone(O.choose_expiry([datetime.date(2026, 12, 3)], TODAY)[0])

    def test_strikes_atm_and_one_itm_in_the_right_direction(self):
        chain = O.load_chain(master(), "SBIN")
        exp = datetime.date(2026, 12, 30)
        ce = [c["strike"] for c in O.candidate_contracts(chain, exp, "CE", 985)]
        pe = [c["strike"] for c in O.candidate_contracts(chain, exp, "PE", 985)]
        self.assertEqual(ce, [980.0, 960.0])      # ITM call is below spot
        self.assertEqual(pe, [980.0, 1000.0])     # ITM put is above spot
        self.assertEqual(O.candidate_contracts(chain, exp, "CE", None), [])

    def test_chain_ignores_other_names_and_cash_rows(self):
        self.assertEqual({c["cp"] for c in O.load_chain(master(), "SBIN")}, {"CE", "PE"})
        self.assertEqual(O.load_chain(master(), "ITC"), [])
        self.assertEqual(O.load_chain(master(), "sbin")[0]["lot"], 750)

    def contract(self):
        return O.load_chain(master(), "SBIN")[0]

    def test_a_good_contract_passes(self):
        q = {"bid": 21.0, "ask": 21.4, "oi": 5000, "volume": 900, "time": "27-Nov-2026 10:04:30"}
        r = O.judge(self.contract(), q, {"delta": 0.55, "iv": 24.5}, NOW, {"budget": 50000, "max_total_capital_inr": 50000})
        self.assertEqual((r["verdict"], r["reasons"]), ("PASS", []))
        self.assertEqual(r["metrics"]["data_status"], "LIVE")
        self.assertAlmostEqual(r["metrics"]["cost"], 21.4 * 750, places=1)

    def judge_with(self, **kw):
        base = {"bid": 21.0, "ask": 21.4, "oi": 5000, "volume": 900, "time": "27-Nov-2026 10:04:30"}
        base.update(kw.pop("q", {}))
        return O.judge(self.contract(), base, kw.pop("g", {"delta": 0.55, "iv": 24}), kw.pop("now", NOW), kw.pop("cfg", {"budget": 50000}))

    def test_each_rule_rejects(self):
        self.assertIn("spread", " ".join(self.judge_with(q={"bid": 18.0, "ask": 21.4})["reasons"]))
        self.assertIn("delta 0.30", " ".join(self.judge_with(g={"delta": 0.30})["reasons"]))
        self.assertIn("delta 0.85", " ".join(self.judge_with(g={"delta": -0.85})["reasons"]))
        self.assertIn("open interest", " ".join(self.judge_with(q={"oi": 10})["reasons"]))
        self.assertIn("volume", " ".join(self.judge_with(q={"volume": 1})["reasons"]))
        self.assertIn("order limit", " ".join(self.judge_with(cfg={"budget": 50000, "max_order_usd": 10000})["reasons"]))
        self.assertIn("two-sided", " ".join(self.judge_with(q={"bid": None})["reasons"]))

    def test_unreadable_or_old_data_fails_safe(self):
        self.assertIn("delta unavailable", " ".join(self.judge_with(g={})["reasons"]))
        r = self.judge_with(q={"time": None})
        self.assertEqual((r["verdict"], r["metrics"]["data_status"]), ("FAIL", "STALE"))
        old = self.judge_with(q={"time": "27-Nov-2026 09:30:00"})
        self.assertEqual((old["verdict"], old["metrics"]["data_status"]), ("FAIL", "STALE"))
        self.assertEqual(O.judge(self.contract(), None, None, NOW)["verdict"], "FAIL")

    def test_choose_takes_the_tightest_passing_spread(self):
        a = {"verdict": "PASS", "metrics": {"spread_pct": 3.0}}
        b = {"verdict": "PASS", "metrics": {"spread_pct": 1.0}}
        c = {"verdict": "FAIL", "metrics": {"spread_pct": 0.1}}
        self.assertIs(O.choose([a, b, c]), b)
        self.assertIsNone(O.choose([c]))


class Parsing(unittest.TestCase):
    def test_alternate_spellings(self):
        q = O.parse_quotes({"data": {"fetched": [{"symboltoken": "5", "lastTradedPrice": "10", "openInterest": "7", "volume": "3",
                                                  "depth": {"buy": [{"price": "9.5"}], "sell": [{"price": "10.5"}]}}]}})
        self.assertEqual((q["5"]["bid"], q["5"]["ask"], q["5"]["oi"], q["5"]["volume"]), (9.5, 10.5, 7.0, 3.0))
        g = O.parse_greeks({"data": [{"strike": 100, "type": "ce", "delta": "0.6", "iv": "20"}]})
        self.assertEqual(g[(100.0, "CE")], {"delta": 0.6, "iv": 20.0})

    def test_unrecognised_shapes_give_nothing_not_a_guess(self):
        self.assertEqual(O.parse_quotes({"weird": 1}), {})
        self.assertEqual(O.parse_quotes(None), {})
        self.assertEqual(O.parse_greeks({"data": "nope"}), {})
        self.assertIsNone(O.parse_exch_time("garbage"))


class Picker(unittest.TestCase):
    def opts(self, **kw):
        return O.AngelOptions(Client(**kw), raw_master=master(), pace=0)

    def test_end_to_end_pick(self):
        cfg = {"budget": 50000, "max_total_capital_inr": 50000, "max_order_usd": 25000}
        res = self.opts().pick_for("SBIN", "CE", 985, TODAY, NOW, cfg)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["expiry"], "2026-12-30")
        self.assertIn(res["chosen"]["strike"], (980.0, 960.0))
        self.assertEqual(res["chosen"]["lot"], 750)
        self.assertEqual(len(res["judged"]), 2)

    def test_all_contracts_rejected_says_why(self):
        res = self.opts(delta=0.3).pick_for("SBIN", "CE", 985, TODAY, NOW, {"budget": 50000})
        self.assertEqual(res["status"], "rejected")
        self.assertIn("delta", res["message"])
        self.assertIsNone(res["chosen"])

    def test_no_contracts_no_expiry(self):
        self.assertEqual(self.opts().pick_for("ITC", "CE", 400, TODAY, NOW)["status"], "no_contracts")
        late = datetime.date(2026, 12, 29)         # the Dec expiry is 1 day away, so the Jan one (30 days) is chosen
        res = self.opts().pick_for("SBIN", "CE", 985, late, clock.parse_ist("2026-12-29 10:05"))
        self.assertEqual(res["expiry"], "2027-01-28")
        self.assertEqual(res["status"], "rejected")        # and the stub's month-old quote timestamp is rejected as stale

    def test_angel_failure_is_an_error_without_secrets(self):
        token = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        with self.assertRaises(O.OptionsError) as cm:
            self.opts(fail="401 bad token " + token).pick_for("SBIN", "CE", 985, TODAY, NOW)
        self.assertNotIn(token, str(cm.exception))
        self.assertIn("Angel call failed", str(cm.exception))

    def test_only_read_only_sdk_calls_are_used(self):
        src = open(os.path.join(ROOT, "webapp", "backend", "dtapp", "options.py"), encoding="utf-8").read()
        calls = set(re.findall(r"client\.(\w+)", src)) | set(re.findall(r"self\.client\.(\w+)", src))
        self.assertLessEqual(calls, {"getMarketData", "optionGreek", "login_info"})
        for bad in ("placeOrder", "modifyOrder", "cancelOrder", "gttCreate", "angel_exec"):
            self.assertNotIn(bad.lower(), src.lower())
        c = Client()
        self.opts().client = c
        O.AngelOptions(c, raw_master=master(), pace=0).pick_for("SBIN", "PE", 985, TODAY, NOW)
        self.assertEqual({k for k, _ in c.calls}, {"getMarketData", "optionGreek"})

    def test_sdk_logging_of_credentials_is_silenced(self):
        import io, logging
        O.quiet_sdk_logs()
        import logzero
        buf = io.StringIO()
        h = logging.StreamHandler(buf)
        logzero.logger.addHandler(h)
        logzero.logger.error("Request: {'password': '1234', 'totp': '999999'}")
        logzero.logger.removeHandler(h)
        self.assertEqual(buf.getvalue(), "")
        self.assertIn("quiet_sdk_logs()", open(os.path.join(ROOT, "webapp", "backend", "dtapp", "options.py"), encoding="utf-8").read())

    def test_configured_needs_all_four_names(self):
        full = {k: "x" for k in ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PIN", "ANGEL_TOTP_SECRET")}
        self.assertTrue(O.configured(full))
        self.assertFalse(O.configured(dict(full, ANGEL_PIN="")))
        self.assertFalse(O.configured({}))


class ForwardTest(unittest.TestCase):
    def test_log_once_mark_at_bid_and_evaluate(self):
        store = Store(":memory:")
        res = {"idea": "CE", "spot": 985.0, "chosen": {"symbol": "SBIN30DEC26980CE", "ask": 20.0, "bid": 19.5, "delta": 0.55, "iv": 24, "lot": 750, "expiry": "2026-12-30"}}
        self.assertTrue(O.log_pick(store, "2026-11-27", "SBIN", 8, res, "x"))
        self.assertFalse(O.log_pick(store, "2026-11-27", "SBIN", 8, res, "x"))       # once per day and symbol
        self.assertFalse(O.log_pick(store, "2026-11-27", "ITC", 8, {"chosen": None}, "x"))
        lid = store.one("SELECT id FROM option_log")["id"]
        store.x("INSERT INTO option_marks(log_id, day, bid, ask, ltp) VALUES(?,?,?,?,?)", (lid, "2026-11-30", 24.0, 24.5, 24.2))
        store.x("INSERT INTO option_marks(log_id, day, bid, ask, ltp) VALUES(?,?,?,?,?)", (lid, "2026-12-01", 18.0, 18.5, 18.2))
        ev = O.evaluate(store)
        self.assertEqual((ev["picks_logged"], ev["picks_marked"]), (1, 1))
        self.assertEqual(ev["rows"][0]["return_pct"], -10.0)                      # in at 20.0 ask, out at 18.0 bid
        self.assertEqual(ev["rows"][0]["best_pct"], 20.0)
        self.assertEqual(ev["win_rate_pct"], 0.0)
        self.assertIn("almost nothing", ev["note"])

    def test_mark_open_reprices_at_the_bid_and_closes_expired(self):
        store = Store(":memory:")
        res = {"idea": "CE", "spot": 985.0, "chosen": {"symbol": "SBIN30DEC26980CE", "ask": 20.0, "bid": 19.5, "delta": 0.5, "iv": 20, "lot": 750, "expiry": "2026-12-30"}}
        O.log_pick(store, "2026-11-27", "SBIN", 7, res, "x")
        n = O.mark_open(store, O.AngelOptions(Client(bid=22.0, ask=22.4), raw_master=master(), pace=0), "2026-11-30", NOW, datetime.date(2026, 11, 30))
        self.assertEqual(n, 1)
        self.assertEqual(store.one("SELECT bid FROM option_marks")["bid"], 22.0)
        O.mark_open(store, O.AngelOptions(Client(), raw_master=master(), pace=0), "2027-01-05", NOW, datetime.date(2027, 1, 5))
        self.assertEqual(store.one("SELECT status FROM option_log")["status"], "closed")


class AppWiring(unittest.TestCase):
    def app_with_picks(self):
        app = App(config.Settings(demo=False, db_path=":memory:"))
        day = app.now().date().isoformat()
        pick = {"symbol": "SBIN", "idea": "CE", "close": 985.0, "score": 8, "decision": "GO"}
        app.store.x("INSERT INTO discovery(created_at, day, gate, data) VALUES('x', ?, 'bull', ?)",
                    (day, json.dumps({"day": day, "picks": [pick], "wait": []})))
        return app

    def test_not_connected_is_stated_not_hidden(self):
        os.environ.pop("ANGEL_API_KEY", None)
        app = self.app_with_picks()
        r = app.run_option_picks(app.now(), "k")
        self.assertEqual(r["status"], "skipped")
        self.assertEqual(app.latest_discovery()["picks"][0]["option"]["status"], "not_connected")
        prov = {p["name"]: p for p in app.store.providers()}
        self.assertEqual(prov["angel-options"]["status"], "UNAVAILABLE")

    def test_connected_attaches_the_judged_contract_and_logs_it(self):
        app = self.app_with_picks()
        app._angel = O.AngelOptions(Client(time_text=clock.now_ist().strftime("%d-%b-%Y %H:%M:%S")), raw_master=master(), pace=0)
        today = clock.now_ist().date()
        # the stub master has fixed 2026 expiries; judge against a real clock by moving the app clock
        app.now = lambda: clock.parse_ist("2026-11-27 10:05")
        app._angel_day = datetime.date(2026, 11, 27)
        app.store.x("UPDATE discovery SET data=replace(data, ?, ?)", (today.isoformat(), "2026-11-27"))
        app._angel.client.args["time_text"] = "27-Nov-2026 10:04:30"
        r = app.run_option_picks(app.now(), "k")
        opt = app.latest_discovery()["picks"][0]["option"]
        self.assertEqual((r["status"], opt["status"]), ("ok", "ok"))
        self.assertEqual(app.store.one("SELECT COUNT(*) n FROM option_log")["n"], 1)
        self.assertIn("option_forward", app.dashboard())

    def test_session_is_renewed_each_day(self):
        app = App(config.Settings(demo=False, db_path=":memory:"))
        os.environ.update({k: "x" for k in ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PIN", "ANGEL_TOTP_SECRET")})
        logins = []
        orig = O.connect
        O.connect = lambda: logins.append(1) or Client()
        try:
            app.now = lambda: clock.parse_ist("2026-11-27 10:00")
            app.angel(); app.angel()
            self.assertEqual(len(logins), 1)                      # same day: one login
            app.now = lambda: clock.parse_ist("2026-11-30 10:00")
            app.angel()
            self.assertEqual(len(logins), 2)                      # next day: a fresh login
        finally:
            O.connect = orig
            for k in ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PIN", "ANGEL_TOTP_SECRET"):
                os.environ.pop(k, None)

    def test_job_slots_are_after_the_open_spread_and_before_the_close(self):
        s = config.Settings(demo=False, db_path=":memory:")
        slots = {j["name"]: j["slot"].strftime("%H:%M") for j in clock.plan_jobs(datetime.date(2026, 11, 3), s, datetime.time(15, 0))
                 if j["name"].startswith("option")}
        self.assertEqual(slots, {"option_picks": "10:00", "option_marks": "15:15"})


if __name__ == "__main__":
    unittest.main()
