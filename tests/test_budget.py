import datetime
import io
import json
import os
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout, redirect_stderr

from _load import load, ROOT, FIX

size = load("trader-budget", "size")

CFG = os.path.join(FIX, "trader-budget", "config-reel.json")   # the Rs 1,00,000 reel account, capital cap off
EXAMPLE = os.path.join(ROOT, "trader-budget", "config.example.json")   # the shipped Rs 50,000 profile
MASTER = os.path.join(FIX, "trader-budget", "scripmaster-sample.json")
PLAN = os.path.join(FIX, "trader-budget", "plan-reliance.json")
TARGETS = os.path.join(ROOT, "trader-budget", "targets.example.json")
TOP5 = os.path.join(FIX, "trader-budget", "nifty-top5-raw.json")
NOW = "2026-11-02 09:45"
TODAY = "2026-11-02"
REEL_V1 = {"HDFCBANK": 25000, "RELIANCE": 22363, "ICICIBANK": 16465, "INFY": 14169, "TCS": 12003}
PRICES = {"HDFCBANK": 965.40, "RELIANCE": 1310.40, "ICICIBANK": 1402.15, "INFY": 1498.30, "TCS": 3215.75}
# the shipped config.example.json, key for key: a Rs 50,000 account
CONTRACT_CFG = {
    "budget": 50000, "max_total_capital_inr": 50000, "cash_buffer_pct": 10, "max_position_pct": 50,
    "max_order_usd": 25000, "min_order_usd": 500, "max_loss_per_trade_usd": 750, "max_daily_loss_usd": 1500,
    "max_trades_per_day": 3, "max_orders_per_day": 10, "min_reward_risk": 1.0, "require_stop": True,
    "no_entries_before": "09:30", "no_entries_after": "15:00", "flat_by": "15:15",
    "fractional": False, "broker": "angelone", "paper": True, "blocked": [],
    "allow_options": False, "allow_stock_fno": False, "futures_margin_pct": 20, "fno_no_entry_within_days": 2,
    "allow_margin": False, "allow_short": False, "pdt_guard": False,
}
# v1's rules, for the weights mode tests
V1 = {"budget": 100000, "cash_buffer_pct": 10, "max_position_pct": 25, "max_order_usd": 40000, "min_order_usd": 100,
      "fractional": True, "paper": True, "blocked": []}


def cfg(**over):
    with open(CFG) as fh:
        c = json.load(fh)
    c.update(over)
    return c


def v1(**over):
    c = dict(V1)
    c.update(over)
    return c


def plan(**over):
    with open(PLAN) as fh:
        p = json.load(fh)
    p.update(over)
    return p


def rows(path):
    with open(path) as fh:
        return size.parse_weights(json.load(fh))


def dollars(result):
    return {p["ticker"]: p["dollars"] for p in result["positions"]}


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = size.main(argv)
    return code, out.getvalue(), err.getvalue()


def prices_doc(price, quote_time="2026-11-02T04:22:13Z"):
    return {"as_of": quote_time, "source": "yahoo", "prices": {"RELIANCE": price},
            "detail": {"RELIANCE": {"prev_close": 1301.9, "time": quote_time, "source": "yahoo"}}}


class TheReel(unittest.TestCase):
    """Rs 1,00,000, 10% buffer, Rs 400 max loss, RELIANCE risk 8.15 -> 49 shares, Rs 64,209.60, max loss Rs 399.35."""

    def test_config_example_is_the_contract(self):
        with open(EXAMPLE) as fh:
            self.assertEqual(json.load(fh), CONTRACT_CFG)

    def test_reliance_is_49_shares_bound_by_the_max_loss(self):
        s = size.size_trade(plan(), cfg(), today=TODAY)
        self.assertEqual(s["qty"], 49)
        self.assertEqual(s["bound_by"], "max loss")
        self.assertEqual(s["risk_per_share"], 8.15)
        self.assertEqual(s["cost"], 64209.6)
        self.assertEqual(s["max_loss"], 399.35)
        self.assertEqual(s["reward_risk"], 1.0)
        self.assertEqual(s["cash_buffer"], 10000)
        self.assertEqual([(l["name"], l["shares"]) for l in s["limits"]],
                         [("max loss", 49), ("position cap", 57), ("max order", 61), ("cash", 68)])
        self.assertEqual([l["name"] for l in s["limits"] if l["binds"]], ["max loss"])
        self.assertIsNone(s["refusal"])

    def test_the_bracket_order(self):
        o = size.bracket_order(size.size_trade(plan(), cfg(), today=TODAY))
        why = o.pop("why")
        self.assertEqual(o, {
            "symbol": "RELIANCE", "side": "buy", "qty": "49", "type": "market", "time_in_force": "day",
            "exchange": "NSE", "product": "MIS", "order_class": "bracket",
            "entry": "1310.40", "stop": "1302.25", "target": "1318.55",
            "take_profit_limit_price": "1318.55", "stop_loss_stop_price": "1302.25",
            "plan": {"entry": 1310.4, "stop": 1302.25, "target": 1318.55, "risk_per_share": 8.15,
                     "max_loss": 399.35, "setup": "orb", "entry_time": "09:45 AM", "flat_by": "15:15"}})
        self.assertIn("bound by your Rs 400 max loss", why)
        self.assertIn("Rs 399.35", why)

    def test_a_limit_order(self):
        o = size.bracket_order(size.size_trade(plan(), cfg(), limit=1310.40, today=TODAY))
        self.assertEqual((o["type"], o["limit_price"], o["qty"]), ("limit", "1310.40", "49"))
        s = size.size_trade(plan(), cfg(), limit=1310.00, today=TODAY)
        self.assertEqual((s["risk_per_share"], s["qty"], s["max_loss"]), (7.75, 51, 395.25))
        self.assertEqual(size.bracket_order(s)["limit_price"], "1310.00")

    def test_prices_sit_on_the_nse_tick(self):
        self.assertEqual([size.round_tick(x) for x in (1314.475, 1314.47, 1314.43, 1314.425, 100.02)],
                         [1314.5, 1314.45, 1314.45, 1314.45, 100.0])
        self.assertEqual([size.floor_tick(x) for x in (1302.29, 1302.25, 1302.24)], [1302.25, 1302.25, 1302.2])
        s = size.size_trade(plan(stop=1302.29, target=1318.59), cfg(), today=TODAY)
        self.assertEqual((s["stop"], s["target"]), (1302.25, 1318.55))

    def test_money_uses_indian_grouping(self):
        self.assertEqual([size.money(x) for x in (400, 64209.6, 100000, 1234567.5, 999)],
                         ["Rs 400", "Rs 64,209.60", "Rs 1,00,000", "Rs 12,34,567.50", "Rs 999"])

    def test_cli_writes_one_bracket_order(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "trader", "orders.json")
            code, text, _ = run(["--plan", PLAN, "--config", CFG, "--portfolio", os.path.join(d, "none"),
                                 "--now", NOW, "--write", out])
            self.assertEqual(code, 0)
            self.assertIn("Size: 49 shares of RELIANCE = Rs 64,209.60 at 1310.40", text)
            self.assertIn("49 x 8.15 = Rs 399.35", text)
            self.assertIn("<- binds", text)
            self.assertIn("not financial advice", text)
            with open(out) as fh:
                doc = json.load(fh)
            self.assertEqual(doc["status"], "proposed")
            self.assertIs(doc["paper"], True)
            self.assertEqual(doc["created_at"], "2026-11-02T04:15:00Z")
            self.assertEqual(len(doc["orders"]), 1)
            self.assertEqual(doc["orders"][0]["plan"]["max_loss"], 399.35)
            self.assertEqual((doc["orders"][0]["exchange"], doc["orders"][0]["product"]), ("NSE", "MIS"))

    def test_cli_json_and_limit(self):
        code, text, _ = run(["--plan", PLAN, "--config", CFG, "--portfolio", "/nonexistent", "--now", NOW,
                             "--limit", "--json"])
        self.assertEqual(code, 0)
        out = json.loads(text)
        self.assertEqual(out["sizing"]["qty"], 49)
        self.assertEqual(out["orders"][0]["limit_price"], "1310.40")


class PlanRules(unittest.TestCase):
    def test_zero_shares_is_a_plain_refusal(self):
        s = size.size_trade(plan(stop=500.0), cfg(), today=TODAY)
        self.assertEqual(s["qty"], 0)
        self.assertIn("more than your Rs 400 max loss per trade", s["refusal"])
        self.assertIsNone(size.bracket_order(s))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "plan.json")
            with open(p, "w") as fh:
                json.dump(plan(stop=500.0), fh)
            out = os.path.join(d, "orders.json")
            code, text, _ = run(["--plan", p, "--config", CFG, "--portfolio", os.path.join(d, "none"),
                                 "--now", NOW, "--write", out])
            self.assertEqual(code, 1)
            self.assertIn("No order:", text)
            self.assertFalse(os.path.exists(out))

    def test_each_limit_can_bind(self):
        s = size.size_trade(plan(), cfg(max_order_usd=10000), today=TODAY)
        self.assertEqual((s["qty"], s["bound_by"]), (7, "max order"))
        s = size.size_trade(plan(), cfg(max_position_pct=20), today=TODAY)
        self.assertEqual((s["qty"], s["bound_by"]), (15, "position cap"))
        s = size.size_trade(plan(), cfg(), cash=12000, today=TODAY)
        self.assertEqual((s["qty"], s["bound_by"], s["cash_available"]), (1, "cash", 2000))
        s = size.size_trade(plan(), cfg(max_loss_per_trade_usd=800), today=TODAY)
        self.assertEqual((s["qty"], s["bound_by"]), (57, "position cap"))

    def test_a_fresh_higher_price_means_a_bigger_risk(self):
        s = size.size_trade(plan(), cfg(min_reward_risk=0), price=1314.475, today=TODAY)
        self.assertEqual((s["entry"], s["entry_from"], s["risk_per_share"]), (1314.5, "price", 12.25))
        self.assertEqual((s["qty"], s["max_loss"], s["reward_risk"]), (32, 392.0, 0.33))
        self.assertIsNone(s["refusal"])
        s = size.size_trade(plan(), cfg(), price=1314.475, today=TODAY)
        self.assertIn("reward:risk 0.33 (target 1318.55, entry 1314.50, stop 1302.25) is under your minimum 1",
                      s["refusal"])
        self.assertIsNone(size.bracket_order(s))
        lower = size.size_trade(plan(), cfg(), price=1305.00, today=TODAY)
        self.assertEqual((lower["entry"], lower["qty"]), (1310.4, 49))

    def test_prices_file_is_used_only_when_fresh(self):
        with tempfile.TemporaryDirectory() as d:
            pp = os.path.join(d, "prices.json")
            with open(pp, "w") as fh:
                json.dump(prices_doc(1314.475), fh)
            base = ["--plan", PLAN, "--config", CFG, "--portfolio", os.path.join(d, "none"), "--prices", pp, "--json"]
            code, text, _ = run(base + ["--now", "2026-11-02 09:55"])
            out = json.loads(text)
            self.assertEqual((code, out["sizing"]["qty"], out["orders"]), (1, 32, []))
            self.assertIn("above the plan's entry", out["notes"][0])
            out = json.loads(run(base + ["--now", "2026-11-02 11:30"])[1])
            self.assertEqual(out["sizing"]["qty"], 49)
            self.assertIn("not used", out["notes"][0])

    def test_the_portfolio_cash_caps_the_size(self):
        with tempfile.TemporaryDirectory() as d:
            pf = os.path.join(d, "portfolio.json")
            with open(pf, "w") as fh:
                json.dump({"cash": 12000, "positions": []}, fh)
            out = json.loads(run(["--plan", PLAN, "--config", CFG, "--portfolio", pf, "--now", NOW, "--json"])[1])
            self.assertEqual((out["sizing"]["qty"], out["sizing"]["bound_by"]), (1, "cash"))

    def test_bad_plans(self):
        for p, word in ((plan(stop=1315.0), "not below the entry"),
                        (plan(target=1300.0), "already happened"),
                        (plan(target=None), "positive target"),
                        (plan(side="sell"), "long (buy) day trades only"),
                        (plan(symbol=""), "no symbol")):
            with self.assertRaises(size.SizeError) as e:
                size.size_trade(p, cfg(), today=TODAY)
            self.assertIn(word, str(e.exception))
        with self.assertRaises(size.SizeError) as e:
            size.size_trade(plan(), cfg(), price=1320.00, today=TODAY)
        self.assertIn("already happened", str(e.exception))
        with self.assertRaises(size.SizeError) as e:
            size.size_trade(plan(), cfg(blocked=["reliance"]), today=TODAY)
        self.assertIn("blocked list", str(e.exception))
        with self.assertRaises(size.SizeError) as e:
            size.size_trade(plan(), cfg(), today="2026-11-03")
        self.assertIn("make a new plan", str(e.exception))

    def test_under_the_minimum_order(self):
        cheap = plan(symbol="ABC", entry=4.0, stop=3.0, target=5.0)
        s = size.size_trade(cheap, cfg(max_loss_per_trade_usd=20), today=TODAY)
        self.assertEqual(s["qty"], 20)
        self.assertIn("under your Rs 100 minimum order", s["refusal"])
        self.assertIsNone(size.bracket_order(s))

    def test_missing_plan_and_weights_only_flags(self):
        code, _, err = run(["--plan", "/nonexistent/plan.json", "--config", CFG, "--now", NOW])
        self.assertEqual(code, 1)
        self.assertIn("no plan", err)
        code, _, err = run(["--plan", PLAN, "--config", CFG, "--now", NOW, "--top", "2"])
        self.assertEqual(code, 1)
        self.assertIn("--weights", err)
        code, _, err = run(["--plan", PLAN, "--config", CFG, "--now", "tomorrow"])
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)


def example(**over):
    with open(EXAMPLE) as fh:
        c = json.load(fh)
    c.update(over)
    return c


def master():
    return size.load_master(MASTER)


class FiftyKProfile(unittest.TestCase):
    """The shipped Rs 50,000 profile: a hard total-capital cap on top of the four limits."""

    def test_reliance_on_50k_is_19_shares_bound_by_the_position_cap(self):
        s = size.size_trade(plan(), example(), today=TODAY)
        self.assertEqual((s["qty"], s["bound_by"], s["cost"]), (19, "position cap", 24897.6))
        names = [(l["name"], l["shares"]) for l in s["limits"]]
        self.assertEqual(names, [("max loss", 92), ("position cap", 19), ("max order", 19), ("capital cap", 38),
                                 ("cash", 34)])

    def test_deployed_money_shrinks_the_room(self):
        s = size.size_trade(plan(), example(), today=TODAY, deployed=40000)
        self.assertEqual((s["qty"], s["bound_by"]), (7, "capital cap"))
        self.assertIn("Rs 50,000 total capital limit minus Rs 40,000 deployed = Rs 10,000",
                      [l for l in s["limits"] if l["name"] == "capital cap"][0]["how"])
        self.assertIn("total capital limit", size.bracket_order(s)["why"])
        s = size.size_trade(plan(), example(), today=TODAY, deployed=49990)
        self.assertEqual(s["qty"], 0)
        self.assertIn("more than your capital cap", s["refusal"])

    def test_cap_zero_turns_it_off(self):
        s = size.size_trade(plan(), example(max_total_capital_inr=0), today=TODAY)
        self.assertNotIn("capital cap", [l["name"] for l in s["limits"]])

    def test_the_cli_reads_the_portfolio_for_what_is_deployed(self):
        with tempfile.TemporaryDirectory() as d:
            pf = os.path.join(d, "portfolio.json")
            with open(pf, "w") as fh:
                json.dump({"cash": 40000, "positions": [{"ticker": "ITC", "shares": 100,
                                                         "lots": [{"shares": 100, "cost": 27000}]}]}, fh)
            out = json.loads(run(["--plan", PLAN, "--config", EXAMPLE, "--portfolio", pf, "--now", NOW,
                                  "--json"])[1])
            self.assertEqual((out["sizing"]["qty"], out["sizing"]["bound_by"]), (17, "capital cap"))

    def test_weights_mode_never_invests_more_than_the_cap(self):
        r = size.size(rows(TOP5), v1(budget=100000, max_total_capital_inr=50000), prices=PRICES)
        self.assertTrue(r["capital_capped"])
        self.assertEqual(r["investable"], 50000)
        self.assertLessEqual(r["invested"], 50000)
        text = size.report(r, size.orders_from(r))
        self.assertIn("Capped at your Rs 50,000 total capital limit", text)
        r = size.size(rows(TOP5), v1(budget=100000, max_total_capital_inr=0), prices=PRICES)
        self.assertFalse(r["capital_capped"])


class StockFno(unittest.TestCase):
    """Long stock options and futures, monthly expiries only, from a sample scrip master in Angel One's schema."""
    T = datetime.date(2026, 11, 2)

    def req(self, **over):
        r = {"name": "RELIANCE", "kind": "call", "strike": 1300, "entry": 25.0, "stop": 23.5, "target": 28.0}
        r.update(over)
        return r

    def fno(self, req=None, cfg=None, today=None, **kw):
        return size.size_fno(req or self.req(), cfg or example(), master(), today or self.T, **kw)

    def test_the_master_keeps_only_nfo_derivatives(self):
        m = master()
        self.assertIn("RELIANCE29DEC26FUT", m["rows"])
        self.assertNotIn("RELIANCE-EQ", m["rows"])
        self.assertEqual(size.monthly_expiries(m, "SBIN"),
                         [datetime.date(2026, 11, 23), datetime.date(2026, 12, 29), datetime.date(2027, 1, 25)])
        self.assertIsNone(size.load_master("/nonexistent/scripmaster.json"))

    def test_one_reliance_call_lot(self):
        s = self.fno()
        self.assertEqual((s["symbol"], s["expiry"], s["lot_size"]), ("RELIANCE23NOV261300CE", "2026-11-23", 500))
        self.assertEqual((s["lots"], s["qty"], s["deployed_inr"], s["max_loss"]), (1, 500, 12500.0, 750.0))
        self.assertEqual((s["bound_by"], s["reward_risk"]), ("max loss", 2.0))
        self.assertEqual([(l["name"], l["lots"]) for l in s["limits"]],
                         [("max loss", 1), ("capital cap", 4), ("max order", 2), ("position cap", 2), ("cash", 3)])
        self.assertIsNone(s["refusal"])

    def test_the_order_shape(self):
        o = size.fno_order(self.fno(cfg=example(allow_stock_fno=True, allow_options=True)))
        why = o.pop("why")
        self.assertEqual(o, {
            "symbol": "RELIANCE23NOV261300CE", "side": "buy", "qty": "500", "type": "limit", "limit_price": "25.00",
            "time_in_force": "day", "exchange": "NFO", "product": "MIS", "order_class": "bracket",
            "entry": "25.00", "stop": "23.50", "target": "28.00",
            "take_profit_limit_price": "28.00", "stop_loss_stop_price": "23.50",
            "plan": {"entry": 25.0, "stop": 23.5, "target": 28.0, "risk_per_share": 1.5, "max_loss": 750.0,
                     "setup": "stock call option", "entry_time": "", "flat_by": "15:15",
                     "instrument": "OPTSTK", "underlying": "RELIANCE", "lots": 1, "lot_size": 500,
                     "expiry": "2026-11-23", "strike": 1300.0, "option_type": "CE",
                     "exposure_inr": 12500.0, "margin_estimate": False}})
        self.assertIn("1 lot of 500 = 500", why)

    def test_the_order_has_no_new_top_level_fields(self):
        o = size.fno_order(self.fno())
        risk = load("trader-risk", "check")
        known = set(risk.ORDER_FIELDS) | {"exchange", "product", "entry", "stop", "target", "why", "plan"}
        self.assertEqual(set(o) - known, set())

    def test_the_default_expiry_skips_one_too_close(self):
        self.assertEqual(self.fno(today=datetime.date(2026, 11, 17))["expiry"], "2026-11-23")   # 4 trading days
        s = self.fno(today=datetime.date(2026, 11, 18))                                          # 3 trading days
        self.assertEqual(s["expiry"], "2026-11-23")
        s = self.fno(today=datetime.date(2026, 11, 19))                                          # 2: too close
        self.assertEqual((s["expiry"], s["symbol"]), ("2026-12-29", "RELIANCE29DEC261300CE"))
        self.assertTrue(any("nearest monthly expiry" in n for n in s["notes"]))

    def test_an_explicit_expiry_must_be_monthly_and_not_too_close(self):
        with self.assertRaises(size.SizeError) as e:
            self.fno(self.req(expiry=datetime.date(2026, 11, 10)))
        self.assertIn("not a monthly expiry of RELIANCE", str(e.exception))
        self.assertIn("2026-11-23, 2026-12-29, 2027-01-25", str(e.exception))
        with self.assertRaises(size.SizeError) as e:
            self.fno(self.req(expiry=datetime.date(2026, 11, 23)), today=datetime.date(2026, 11, 20))
        self.assertIn("no new entries within 2 trading days of expiry", str(e.exception))
        self.assertIn("Next: 2026-12-29", str(e.exception))

    def test_index_and_non_fno_stocks_are_refused(self):
        for name in ("NIFTY", "banknifty", "FINNIFTY", "MIDCPNIFTY", "SENSEX"):
            with self.assertRaises(size.SizeError) as e:
                self.fno(self.req(name=name))
            self.assertIn("is an index", str(e.exception))
        with self.assertRaises(size.SizeError) as e:
            self.fno(self.req(name="ITC"))
        self.assertIn("not an F&O stock", str(e.exception))

    def test_a_missing_strike_lists_the_ones_there(self):
        with self.assertRaises(size.SizeError) as e:
            self.fno(self.req(strike=1310))
        self.assertIn("strikes there: 1300, 1320, 1340", str(e.exception))

    def test_one_lot_that_does_not_fit_is_a_plain_refusal(self):
        s = self.fno(self.req(name="TCS", strike=3000, entry=150.0, stop=149.0, target=152.0))   # 175 x 150
        self.assertEqual(s["lots"], 0)
        self.assertIn("one lot of TCS23NOV263000CE needs about Rs 26,250", s["refusal"])
        s = self.fno(self.req(name="TCS", strike=3000, entry=140.0, stop=130.0, target=170.0))   # fits, but risky
        self.assertIn("risks Rs 1,750 at your stop", s["refusal"])
        s = self.fno(self.req(name="TATASTEEL", strike=170, entry=6.0, stop=5.0, target=9.0))    # 5,500 x 6
        self.assertIn("needs about Rs 33,000", s["refusal"])
        self.assertIn("over your Rs 25,000 max order limit", s["refusal"])
        self.assertIn("nearer-the-money option with a lower premium", s["refusal"])
        self.assertIsNone(size.fno_order(s))

    def test_a_future_ties_up_estimated_margin_not_its_value(self):
        r = self.req(kind="future", strike=None, entry=1300.0, stop=1290.0, target=1320.0)
        s = self.fno(r)    # 20% of Rs 6,50,000 = Rs 1,30,000 a lot
        self.assertEqual((s["lots"], s["tied_per_lot"]), (0, 130000.0))
        self.assertIn("one lot of RELIANCE23NOV26FUT needs about Rs 1,30,000", s["refusal"])
        self.assertIn("over your Rs 50,000 limit", s["refusal"])
        self.assertIn("buy an option instead", s["refusal"])
        c = example(futures_margin_pct=5, max_order_usd=40000, max_position_pct=80, max_loss_per_trade_usd=6000)
        s = self.fno(r, c)
        self.assertEqual((s["lots"], s["qty"], s["deployed_inr"], s["max_loss"]), (1, 500, 32500.0, 5000.0))
        self.assertTrue(s["margin_estimate"])
        self.assertEqual(s["notional_per_lot"], 650000.0)
        o = size.fno_order(s)
        self.assertEqual((o["symbol"], o["plan"]["instrument"], o["plan"]["margin_estimate"]),
                         ("RELIANCE23NOV26FUT", "FUTSTK", True))
        self.assertIn("ESTIMATE", size.fno_report(s, o))
        self.assertIn("margin calculator", size.fno_report(s, o))

    def test_lots_asks_for_fewer_and_carry_is_nrml(self):
        c = example(max_loss_per_trade_usd=5000, max_order_usd=50000, max_position_pct=100, cash_buffer_pct=0)
        self.assertEqual(self.fno(cfg=c)["lots"], 4)
        s = self.fno(self.req(lots=2), c)
        self.assertEqual((s["lots"], s["bound_by"]), (2, "your --lots"))
        s = self.fno(self.req(carry=True), c)
        self.assertEqual((s["product"], s["flat_by"]), ("NRML", None))
        self.assertEqual(size.fno_order(s)["product"], "NRML")
        self.assertIn("stays open overnight", size.fno_report(s, size.fno_order(s)))

    def test_deployed_money_counts(self):
        s = self.fno(deployed=40000)    # Rs 10,000 left: not even one Rs 12,500 lot
        self.assertEqual(s["lots"], 0)
        self.assertIn("Rs 50,000 limit", s["refusal"])
        self.assertIn("minus Rs 40,000 deployed", s["refusal"])

    def test_the_risk_switches_are_called_out(self):
        notes = " ".join(self.fno()["notes"])
        self.assertIn("\"allow_stock_fno\" is false", notes)
        s = self.fno(cfg=example(allow_stock_fno=True))
        self.assertIn("\"allow_options\" is false", " ".join(s["notes"]))
        s = self.fno(cfg=example(allow_stock_fno=True, allow_options=True))
        self.assertNotIn("is false", " ".join(s["notes"]))

    def test_bad_inputs(self):
        for over, word in ((dict(kind="short"), "--kind must be"), (dict(strike=None), "needs --strike"),
                           (dict(stop=25.0), "not below the entry"), (dict(target=24.0), "not above the entry"),
                           (dict(entry=None), "must be a positive"), (dict(name=""), "give the stock")):
            with self.assertRaises(size.SizeError) as e:
                self.fno(self.req(**over))
            self.assertIn(word, str(e.exception))
        with self.assertRaises(size.SizeError) as e:
            self.fno(cfg=example(blocked=["reliance"]))
        self.assertIn("blocked list", str(e.exception))

    def test_without_a_master_the_contract_is_unverified(self):
        r = self.req(expiry=datetime.date(2026, 12, 29), lot_size=500)
        s = size.size_fno(r, example(), None, self.T)
        self.assertEqual(s["symbol"], "RELIANCE29DEC261300CE")
        self.assertFalse(s["verified_in_master"])
        self.assertIn("NOT verified", " ".join(s["notes"]))
        for bad, word in ((dict(expiry=None), "no scrip master"), (dict(lot_size=0), "no scrip master"),
                          (dict(expiry=datetime.date(2026, 12, 10)), "monthly expiry")):
            with self.assertRaises(size.SizeError) as e:
                size.size_fno(dict(r, **bad), example(), None, self.T)
            self.assertIn(word, str(e.exception))

    def test_trading_days_skip_weekends_and_nse_holidays(self):
        d = datetime.date
        self.assertEqual(size.trading_days_left(d(2026, 11, 20), d(2026, 11, 23)), 1)
        self.assertEqual(size.trading_days_left(d(2026, 11, 23), d(2026, 11, 25)), 1)   # the 24th is a holiday
        self.assertEqual(size.trading_days_left(d(2026, 11, 23), d(2026, 11, 23)), 0)
        self.assertEqual(size.build_symbol("SBIN", d(2026, 12, 29), "CE", 920.0), "SBIN29DEC26920CE")
        self.assertEqual(size.build_symbol("SBIN", d(2026, 12, 29), "FUT"), "SBIN29DEC26FUT")

    def test_premium_sits_on_the_tick(self):
        s = self.fno(self.req(entry=25.02, stop=23.57, target=28.09))
        self.assertEqual((s["entry"], s["stop"], s["target"]), (25.0, 23.55, 28.05))

    def test_refresh_keeps_only_nfo_derivatives(self):
        with open(MASTER) as fh:
            rows = json.load(fh)
        junk = [{"token": "1", "symbol": "ABC-EQ", "name": "ABC", "expiry": "", "strike": "-1", "lotsize": "1",
                 "instrumenttype": "", "exch_seg": "NSE"}, {"token": "2", "symbol": "GOLDM", "name": "GOLDM",
                 "expiry": "05DEC2026", "strike": "-1", "lotsize": "10", "instrumenttype": "FUTCOM",
                 "exch_seg": "MCX"}]
        seen = []
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "trader", "scripmaster.json")

            def fetch(url):
                seen.append(url)
                return json.dumps(rows + junk).encode()
            n = size.refresh_master(path, fetch)
            self.assertEqual(n, len(rows) - 1)   # the sample's own cash row is dropped too
            self.assertEqual(seen, [size.MASTER_URL])
            self.assertEqual(len(size.load_master(path)["rows"]), n)

            def broken(url):
                raise urllib.error.URLError("blocked by a firewall")
            with self.assertRaises(size.SizeError) as e:
                size.refresh_master(path, broken)
            self.assertIn("--master", str(e.exception))
            with self.assertRaises(size.SizeError) as e:
                size.refresh_master(path, lambda url: b"<html>Web Filter Violation</html>")
            self.assertIn("not JSON", str(e.exception))

    def test_cli_writes_the_order_and_trader_risk_passes_it(self):
        risk = load("trader-risk", "check")
        with tempfile.TemporaryDirectory() as d:
            conf = os.path.join(d, "config.json")
            with open(conf, "w") as fh:
                json.dump(example(allow_stock_fno=True, allow_options=True), fh)
            out = os.path.join(d, "trader", "orders.json")
            code, text, _ = run(["--fno", "RELIANCE", "--kind", "call", "--strike", "1300", "--premium", "25",
                                 "--stop", "23.5", "--target", "28", "--master", MASTER, "--config", conf,
                                 "--portfolio", os.path.join(d, "none"), "--now", NOW, "--write", out])
            self.assertEqual(code, 0, text)
            self.assertIn("Size: 1 lot of 500 = 500 units of RELIANCE23NOV261300CE, ties up Rs 12,500", text)
            self.assertIn("not financial advice", text)
            with open(out) as fh:
                doc = json.load(fh)
            self.assertEqual(doc["status"], "proposed")
            o = doc["orders"][0]
            self.assertEqual((o["exchange"], o["product"], o["qty"]), ("NFO", "MIS", "500"))
            res = risk.check(doc["orders"], example(allow_stock_fno=True, allow_options=True),
                             now=risk.parse_now("2026-11-02 10:15"), master=risk.load_master(MASTER))
            self.assertEqual(res["results"][0]["verdict"], "PASS", res["results"][0]["reasons"])

    def test_cli_refusals_exit_1_and_json(self):
        code, text, _ = run(["--fno", "RELIANCE", "--kind", "future", "--price", "1300", "--stop", "1290",
                             "--target", "1320", "--master", MASTER, "--config", EXAMPLE, "--portfolio", "/none",
                             "--now", NOW])
        self.assertEqual(code, 1)
        self.assertIn("No order: one lot of RELIANCE23NOV26FUT needs about Rs 1,30,000", text)
        code, text, _ = run(["--fno", "NIFTY", "--kind", "future", "--price", "1", "--stop", "0.5", "--target", "2",
                             "--master", MASTER, "--config", EXAMPLE])
        self.assertEqual(code, 1)
        code, _, err = run(["--fno", "SBIN", "--master", MASTER, "--config", EXAMPLE])
        self.assertIn("--kind", err)
        code, _, err = run(["--fno", "SBIN", "--kind", "put", "--weights", "A=1", "--config", EXAMPLE])
        self.assertIn("on its own", err)
        code, text, _ = run(["--fno", "SBIN", "--kind", "put", "--strike", "900", "--premium", "10", "--stop", "9",
                             "--target", "13", "--master", MASTER, "--config", EXAMPLE, "--portfolio", "/none",
                             "--now", NOW, "--json"])
        self.assertEqual(json.loads(text)["sizing"]["symbol"], "SBIN23NOV26900PE")

    def test_cli_refresh_alone_downloads_and_stops(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "scripmaster.json")
            orig = size.refresh_master
            size.refresh_master = lambda p, fetch=None: 7
            try:
                code, text, _ = run(["--refresh", "--master", path, "--config", EXAMPLE])
            finally:
                size.refresh_master = orig
            self.assertEqual(code, 0)
            self.assertIn("Saved 7 NFO futures and options rows", text)


class WeightsMode(unittest.TestCase):
    """v1's split, kept behind --weights / --targets: Rs 1,00,000, 10% cash, 25% cap."""

    def check_reel(self, r):
        self.assertEqual(dollars(r), REEL_V1)
        self.assertEqual(r["cash_buffer"], 10000)
        self.assertEqual(r["invested"], 90000)
        self.assertEqual(r["idle"], 0)
        self.assertEqual(r["cap"], 25000)
        self.assertEqual([p["ticker"] for p in r["positions"] if p["capped"]], ["HDFCBANK"])

    def test_from_the_raw_weights(self):
        self.check_reel(size.size(rows(TOP5), v1()))

    def test_from_the_renormalised_weights_file(self):
        r = size.size(rows(TARGETS), v1())      # two-decimal weights: within Rs 30 a stock at this budget
        self.assertEqual(r["invested"], 90000)
        self.assertEqual(dollars(r)["HDFCBANK"], 25000)
        for t, v in dollars(r).items():
            self.assertLessEqual(abs(v - REEL_V1[t]), 30.0, t)

    def test_from_inline_weights(self):
        w = size.parse_weights(size.weights_from_arg("HDFCBANK=22.04,RELIANCE=17.14,ICICIBANK=12.62,INFY=10.86,TCS=9.20"))
        self.check_reel(size.size(w, v1()))

    def test_renormalised_weights(self):
        r = size.size(rows(TOP5), v1())
        shown = {p["ticker"]: round(p["weight"], 1) for p in r["positions"]}
        self.assertEqual(shown, {"HDFCBANK": 30.7, "RELIANCE": 23.9, "ICICIBANK": 17.6, "INFY": 15.1, "TCS": 12.8})

    def test_rounded_weights_stay_within_a_few_rupees(self):
        w = size.parse_weights({"HDFCBANK": 30.7, "RELIANCE": 23.9, "ICICIBANK": 17.6, "INFY": 15.1, "TCS": 12.8})
        r = size.size(w, v1())
        self.assertEqual(r["invested"], 90000)
        self.assertEqual(dollars(r)["HDFCBANK"], 25000)
        for t, v in dollars(r).items():
            self.assertLessEqual(abs(v - REEL_V1[t]), 30.0, t)

    def test_orders_are_place_stock_order_shaped(self):
        r = size.size(rows(TOP5), v1())
        orders = size.orders_from(r, "a 13F")
        self.assertEqual(orders[0], {"symbol": "HDFCBANK", "side": "buy", "notional": "25000", "type": "market",
                                     "time_in_force": "day", "exchange": "NSE", "product": "MIS", "why": orders[0]["why"]})
        self.assertIn("capped at 25%", orders[0]["why"])
        for o in orders:
            self.assertIsInstance(o["notional"], str)
            self.assertNotIn("qty", o)
        self.assertEqual([o["notional"] for o in orders], ["25000", "22363", "16465", "14169", "12003"])

    def test_cents_mode_keeps_the_total(self):
        r = size.size(rows(TOP5), v1(), cents=True)
        d = dollars(r)
        self.assertEqual(d["HDFCBANK"], 25000)
        self.assertAlmostEqual(sum(d.values()), 90000, places=2)
        self.assertAlmostEqual(d["RELIANCE"], 22362.51, places=2)
        self.assertEqual(size.orders_from(r)[1]["notional"], "22362.51")

    def test_cap_redistributes_until_nobody_is_over(self):
        w = size.parse_weights({"A": 60, "B": 30, "C": 10})
        r = size.size(w, {"budget": 1000, "cash_buffer_pct": 0, "max_position_pct": 40, "min_order_usd": 1, "fractional": True})
        self.assertEqual(dollars(r), {"A": 400, "B": 400, "C": 200})
        self.assertEqual(sorted(p["ticker"] for p in r["positions"] if p["capped"]), ["A", "B"])

    def test_everything_capped_leaves_money_idle(self):
        w = size.parse_weights({"HDFCBANK": 50, "INFY": 50})
        r = size.size(w, v1())
        self.assertEqual(dollars(r), {"HDFCBANK": 25000, "INFY": 25000})
        self.assertEqual(r["idle"], 40000)
        self.assertIn("every stock is at its cap", size.report(r, size.orders_from(r)))

    def test_slices_under_the_minimum_are_dropped_and_shared_out(self):
        w = size.parse_weights({"A": 90, "B": 7, "C": 3})
        r = size.size(w, {"budget": 100, "cash_buffer_pct": 10, "max_position_pct": 100, "min_order_usd": 5, "fractional": True})
        self.assertNotIn("C", dollars(r))
        self.assertEqual(sum(dollars(r).values()), 90)
        self.assertTrue(all(v >= 5 for v in dollars(r).values()))
        self.assertEqual(r["dropped"][0]["ticker"], "C")

    def test_blocked_tickers_are_dropped_first(self):
        r = size.size(rows(TOP5), v1(blocked=["infy"]))
        self.assertNotIn("INFY", dollars(r))
        self.assertEqual(r["invested"], 90000)
        self.assertIn("blocked", r["dropped"][0]["reason"])

    def test_top_n(self):
        r = size.size(rows(TOP5), v1(max_position_pct=100), top=2)
        self.assertEqual(sorted(dollars(r)), ["HDFCBANK", "RELIANCE"])

    def test_whole_shares_need_prices(self):
        with self.assertRaises(size.SizeError):
            size.size(rows(TOP5), v1(fractional=False))
        with self.assertRaises(size.SizeError):
            size.size(rows(TOP5), cfg())          # the v2 example config is whole shares

    def test_whole_shares_with_prices(self):
        r = size.size(rows(TOP5), v1(fractional=False), prices=PRICES)
        self.assertTrue(r["whole_shares"])
        for p in r["positions"]:
            self.assertEqual(p["shares"], int(p["shares"]))
            self.assertAlmostEqual(p["dollars"], p["shares"] * PRICES[p["ticker"]], places=2)
            self.assertLessEqual(p["dollars"], 25000)
        self.assertAlmostEqual(r["invested"] + r["idle"], 90000, places=2)
        self.assertLess(r["idle"], min(PRICES.values()) * 2)
        orders = size.orders_from(r)
        self.assertTrue(all("qty" in o and "notional" not in o for o in orders))

    def test_no_budget_and_duplicates_are_errors(self):
        with self.assertRaises(size.SizeError):
            size.size(rows(TOP5), {"cash_buffer_pct": 10})
        with self.assertRaises(size.SizeError):
            size.size([{"ticker": "INFY", "name": "", "weight": 1}, {"ticker": "INFY", "name": "", "weight": 2}], v1())

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            c = os.path.join(d, "config.json")
            with open(c, "w") as fh:
                json.dump(v1(), fh)
            out = os.path.join(d, "trader", "orders.json")
            code, text, _ = run(["--targets", TARGETS, "--config", c, "--write", out])
            self.assertEqual(code, 0)
            self.assertIn("left idle", text)
            self.assertIn("require_stop", text)
            with open(out) as fh:
                doc = json.load(fh)
            self.assertEqual([o["symbol"] for o in doc["orders"]], ["HDFCBANK", "RELIANCE", "ICICIBANK", "INFY", "TCS"])
            code, text, _ = run(["--targets", TARGETS, "--config", c, "--json"])
            self.assertEqual(json.loads(text)["result"]["idle"], 0)
            code, _, err = run(["--targets", "/nonexistent/targets.json", "--config", c])
            self.assertEqual(code, 1)
            self.assertIn("no weights file", err)


if __name__ == "__main__":
    unittest.main()
