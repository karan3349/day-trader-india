import datetime
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX, ROOT as ROOT_DIR

check = load("trader-risk", "check")
ticket = load("trader-broker", "ticket")

RELIANCE_PATH = os.path.join(FIX, "trader-risk", "orders-reliance.json")
MASTER_PATH = os.path.join(FIX, "trader-budget", "scripmaster-sample.json")
V1_ORDERS_PATH = os.path.join(FIX, "trader-risk", "orders-reel.json")
NOW = "2026-11-02 10:15"
TODAY = "2026-11-02"
V1_TODAY = "2026-11-03"
PRICES = {"RELIANCE": 1307.9, "TCS": 2499.1, "ITC": 273.9, "HDFCBANK": 725.5, "INFY": 1500.0}
QUOTE_TIME = datetime.datetime(2026, 11, 2, 5, 22, 13)   # a RELIANCE quote of 1294.65, 10:52:13 IST
# the rules the reliance order fixture was sized to (a Rs 5,00,000 paper account)
CFG = {"budget": 500000, "cash_buffer_pct": 10, "max_position_pct": 75, "max_order_usd": 200000,
       "min_order_usd": 500, "max_loss_per_trade_usd": 1000, "max_daily_loss_usd": 3000, "max_trades_per_day": 3,
       "max_orders_per_day": 10, "min_reward_risk": 1.0, "require_stop": True, "no_entries_before": "09:30",
       "no_entries_after": "15:00", "flat_by": "15:15", "paper": True, "blocked": [], "allow_options": False,
       "allow_margin": False, "allow_short": False, "max_total_capital_inr": 0}   # 0 = the Rs 50,000 cap is off
# the same account with every day-trade check switched off: the long-term checks still hold
V1 = {"budget": 500000, "cash_buffer_pct": 10, "max_position_pct": 25, "max_order_usd": 200000, "min_order_usd": 500,
      "max_orders_per_day": 10, "require_stop": False, "no_entries_before": None, "no_entries_after": None,
      "max_trades_per_day": 0, "max_daily_loss_usd": 0, "max_loss_per_trade_usd": 0, "min_reward_risk": 0,
      "max_total_capital_inr": 0}


MASTER = check.load_master(MASTER_PATH)


def at(text):
    return check.parse_now(text)


def cfg(**over):
    c = dict(CFG)
    c.update(over)
    return c


def v1(**over):
    c = dict(V1)
    c.update(over)
    return c


def reliance(**over):
    with open(RELIANCE_PATH) as fh:
        o = json.load(fh)["orders"][0]
    o.update(over)
    return o


def bracket(sym, qty, entry, stop, target):
    return {"symbol": sym, "side": "buy", "qty": str(qty), "type": "market", "time_in_force": "day",
            "order_class": "bracket", "take_profit_limit_price": "%.2f" % target,
            "stop_loss_stop_price": "%.2f" % stop,
            "plan": {"entry": entry, "stop": stop, "target": target}}


def v1_orders():
    with open(V1_ORDERS_PATH) as fh:
        return json.load(fh)["orders"]


def buy(sym, qty):
    return {"symbol": sym, "side": "buy", "qty": str(qty), "type": "market", "time_in_force": "day"}


def placed(sym, side="buy", day=TODAY, max_loss=994.5, kind=None, status="placed"):
    r = {"symbol": sym, "side": side, "status": status, "date": day, "at": day + "T10:20:00+05:30"}
    if max_loss is not None:
        r["max_loss"] = max_loss
    if kind:
        r["kind"] = kind
    return r


def verdicts(res):
    return [r["verdict"] for r in res["results"]]


def reasons(res, i=0):
    return " | ".join(res["results"][i]["reasons"])


def warnings(res, i=0):
    return " | ".join(res["results"][i]["warnings"])


class Money(unittest.TestCase):
    def test_rupees_with_indian_grouping(self):
        self.assertEqual(check.money(0), "Rs 0")
        self.assertEqual(check.money(994.5), "Rs 994.50")
        self.assertEqual(check.money(1000), "Rs 1,000")
        self.assertEqual(check.money(150930), "Rs 1,50,930")
        self.assertEqual(check.money(12345678.5), "Rs 1,23,45,678.50")
        self.assertEqual(check.money(-2500), "-Rs 2,500")

    def test_prices_round_to_the_five_paise_tick(self):
        self.assertEqual(round(check._tick(1294.65), 2), 1294.65)
        self.assertEqual(round(check._tick(1294.67), 2), 1294.65)
        self.assertEqual(round(check._tick(1294.68), 2), 1294.7)
        self.assertEqual(round(check._tick(1307.475), 2), 1307.5)


class TheReliance(unittest.TestCase):
    def test_the_reliance_bracket_passes_every_check(self):
        res = check.check([reliance()], cfg(), now=at(NOW))
        r = res["results"][0]
        self.assertEqual(r["verdict"], "PASS", r["reasons"])
        self.assertEqual(r["reasons"], [])
        self.assertEqual(r["warnings"], [])
        self.assertEqual((r["kind"], r["entry_ref"], r["stop"], r["target"]), ("entry", 1290.0, 1281.5, 1298.5))
        self.assertEqual((r["risk_per_share"], r["max_loss"], r["reward_risk"]), (8.5, 994.5, 1.0))
        self.assertEqual(r["value_inr"], 150930.0)
        self.assertEqual(res["cash_after"], 349070.0)
        self.assertEqual(res["date"], TODAY)
        self.assertEqual(res["now_ist"], "2026-11-02 10:15")
        self.assertIs(res["paper"], True)

    def test_118_shares_is_blocked_by_the_max_loss_only(self):
        res = check.check([reliance(qty="118")], cfg(), now=at(NOW))
        self.assertEqual(verdicts(res), ["BLOCK"])
        self.assertEqual(res["results"][0]["reasons"],
                         ["loss: 118 shares x 8.50 risk a share = Rs 1,003 at the stop, over your Rs 1,000 max loss per trade"])

    def test_fingerprint_is_shared_with_the_broker(self):
        o = reliance()
        self.assertEqual(check.fingerprint(o), ticket.fingerprint(o))
        self.assertEqual(check.fingerprint(dict(o, why="anything", plan={})), check.fingerprint(o))
        self.assertNotEqual(check.fingerprint(dict(o, qty="118")), check.fingerprint(o))
        self.assertNotEqual(check.fingerprint(dict(o, stop_loss_stop_price="1281.00")), check.fingerprint(o))

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "state", "risk.json")
            none = os.path.join(d, "none")
            conf = os.path.join(d, "config.json")
            with open(conf, "w") as fh:
                json.dump(CFG, fh)
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = check.main(["--orders", RELIANCE_PATH, "--config", conf, "--portfolio", none,
                                   "--prices", none, "--state", none, "--now", NOW, "--out", out])
            text = buf.getvalue()
            self.assertEqual(code, 0)
            self.assertIn("PASS  #1 buy RELIANCE 117 shares, entry", text)
            self.assertIn("entry 1290.00 (the plan's entry), stop 1281.50, target 1298.50: risk 8.50 a share", text)
            self.assertIn("max loss Rs 994.50 (limit Rs 1,000), reward:risk 1.00 (min 1)", text)
            self.assertIn("1 passed, 0 blocked at 2026-11-02 10:15 IST", text)
            self.assertIn("not financial advice", text)
            with open(out) as fh:
                rec = json.load(fh)
            self.assertEqual(rec["date"], TODAY)
            self.assertEqual(rec["results"][0]["kind"], "entry")
            self.assertEqual(rec["results"][0]["fingerprint"], check.fingerprint(reliance()))


class DayTradeChecks(unittest.TestCase):
    def one(self, order, now=NOW, **over):
        return check.check([order], cfg(**over), now=at(now))

    def test_a_stop_is_required(self):
        o = reliance()
        for k in ("order_class", "take_profit_limit_price", "stop_loss_stop_price", "plan"):
            o.pop(k)
        o["plan"] = {"entry": 1290.0}
        res = self.one(o)
        self.assertIn("stop: no stop", reasons(res))
        res = self.one(o, require_stop=False, min_reward_risk=0)
        self.assertEqual(verdicts(res), ["PASS"])
        self.assertIn("no stop", warnings(res))

    def test_a_plan_stop_counts_but_warns(self):
        o = reliance()
        for k in ("order_class", "take_profit_limit_price", "stop_loss_stop_price"):
            o.pop(k)
        res = self.one(o)
        self.assertEqual(verdicts(res), ["PASS"])
        self.assertIn("in the plan only", warnings(res))
        self.assertEqual(res["results"][0]["max_loss"], 994.5)

    def test_stop_and_target_on_the_right_side(self):
        self.assertIn("must be below the entry 1290.00", reasons(self.one(reliance(stop_loss_stop_price="1291.00"))))
        res = self.one(reliance(take_profit_limit_price="1289.50"))
        self.assertIn("target: the target 1289.50 must be above the entry 1290.00", reasons(res))

    def test_reward_risk(self):
        res = self.one(reliance(take_profit_limit_price="1295.00"))
        self.assertIn("reward:risk: 0.59", reasons(res))
        self.assertEqual(verdicts(self.one(reliance(take_profit_limit_price="1295.00"), min_reward_risk=0.5)), ["PASS"])

    def test_a_fresh_higher_price_is_the_entry(self):
        later = at("2026-11-02 10:55")
        res = check.check([reliance()], cfg(), prices={"RELIANCE": 1294.65}, now=later,
                          price_times={"RELIANCE": QUOTE_TIME})
        r = res["results"][0]
        self.assertEqual((r["entry_ref"], r["entry_ref_from"], r["risk_per_share"]), (1294.65, "price", 13.15))
        self.assertIn("loss: 117 shares x 13.15 risk a share = Rs 1,538.55", reasons(res))

    def test_a_stale_or_future_price_is_not_used(self):
        for now in ("2026-11-02 11:30", "2026-11-02 10:15"):
            res = check.check([reliance()], cfg(), prices={"RELIANCE": 1294.65}, now=at(now),
                              price_times={"RELIANCE": QUOTE_TIME})
            self.assertEqual(verdicts(res), ["PASS"], now)
            self.assertEqual(res["results"][0]["entry_ref"], 1290.0)
            self.assertIn("older than 15 minutes", warnings(res))

    def test_a_lower_price_does_not_shrink_the_risk(self):
        res = check.check([reliance()], cfg(), prices={"RELIANCE": 1285.00}, now=at(NOW))
        self.assertEqual(res["results"][0]["entry_ref"], 1290.0)

    def test_a_limit_order_uses_its_limit_price(self):
        o = reliance(type="limit", limit_price="1289.00")
        res = check.check([o], cfg(), prices={"RELIANCE": 1294.65}, now=at(NOW))
        r = res["results"][0]
        self.assertEqual((r["entry_ref"], r["max_loss"], r["verdict"]), (1289.0, 877.5, "PASS"))

    def test_daily_loss_and_trades_per_day(self):
        two = {"orders": [placed("ITC"), placed("TCS")]}
        res = check.check([reliance()], cfg(), state=two, now=at(NOW))
        self.assertEqual(verdicts(res), ["PASS"])
        self.assertIn("today before this: 2 of 3 trades, Rs 1,989 of Rs 3,000 daily loss", res["results"][0]["info"][-1])
        three = {"orders": [placed("ITC"), placed("TCS"), placed("INFY")]}
        res = check.check([reliance()], cfg(), state=three, now=at(NOW))
        why = reasons(res)
        self.assertIn("trades: 3 entries placed today", why)
        self.assertIn("daily loss: Rs 2,983.50 already at risk today plus Rs 994.50 for this one = Rs 3,978, "
                      "over your Rs 3,000", why)
        yesterday = {"orders": [placed(s, day="2026-10-30") for s in ("ITC", "TCS", "INFY")]}
        self.assertEqual(verdicts(check.check([reliance()], cfg(), state=yesterday, now=at(NOW))), ["PASS"])

    def test_exits_and_declines_do_not_count_as_trades(self):
        st = {"orders": [placed("ITC"), placed("ITC", side="sell", kind="exit", max_loss=None),
                         placed("TCS", status="declined"), placed("INFY", status="failed")]}
        res = check.check([reliance()], cfg(), state=st, now=at(NOW))
        self.assertEqual(verdicts(res), ["PASS"])
        self.assertEqual(res["today"]["entries_placed"], 1)

    def test_the_batch_counts_toward_the_daily_limits(self):
        orders = [bracket(s, 10, 500.0, 400.0, 600.0) for s in ("AAA", "BBB", "CCC", "DDD")]
        res = check.check(orders, cfg(), now=at(NOW))
        self.assertEqual(verdicts(res), ["PASS", "PASS", "PASS", "BLOCK"])
        why = reasons(res, 3)
        self.assertIn("trades: 0 entries placed today plus 3 passed earlier", why)
        self.assertIn("daily loss: Rs 3,000 already at risk today plus Rs 1,000 for this one = Rs 4,000", why)

    def test_entry_window_ist(self):
        cases = [("2026-11-02 09:29", "no new entries before 09:30 IST (it is 09:29)"),
                 ("2026-11-02 15:01", "no new entries after 15:00 IST (it is 15:01)"),
                 ("2026-11-02 08:00", "the market is closed (Mon 2026-11-02 08:00"),
                 ("2026-11-02 15:35", "the market is closed"),
                 ("2026-11-02 09:10", "the market is closed (Mon 2026-11-02 09:10 IST; the session is 09:15 to 15:30)"),
                 ("2026-11-07 10:15", "the market is closed today (weekend"),
                 ("2026-11-10 10:15", "the market is closed today (NSE holiday: Diwali-Balipratipada"),
                 ("2026-12-25 10:15", "the market is closed today (NSE holiday: Christmas"),
                 ("2026-11-02T03:55:00Z", "no new entries before 09:30 IST (it is 09:25)")]
        for now, want in cases:
            res = self.one(reliance(), now=now)
            self.assertIn("window: " + want, reasons(res), now)
        for now in ("2026-11-02 09:30", "2026-11-02 15:00", "2026-11-02T04:00:00Z", "2026-11-02T09:30:00Z",
                    "2026-12-24 14:00"):
            self.assertEqual(verdicts(self.one(reliance(), now=now)), ["PASS"], now)
        res = self.one(reliance(), now="2027-01-05 10:15")
        self.assertEqual(verdicts(res), ["PASS"])
        self.assertIn("covers 2026 only", " ".join(res["warnings"]))
        res = self.one(reliance(), now="2026-11-07 10:15", no_entries_before=None, no_entries_after=None)
        self.assertEqual(verdicts(res), ["PASS"])
        with self.assertRaises(check.RiskError):
            self.one(reliance(), no_entries_before="9.30am")

    def test_the_window_uses_ist_not_the_machine(self):
        self.assertEqual(check.to_ist(at("2026-11-02 10:15")), datetime.datetime(2026, 11, 2, 10, 15))
        self.assertEqual(at("2026-11-02 10:15"), datetime.datetime(2026, 11, 2, 4, 45))
        self.assertEqual(at("2026-12-01 10:15"), datetime.datetime(2026, 12, 1, 4, 45))

    def test_a_short_entry_when_allowed(self):
        short = {"symbol": "RELIANCE", "side": "sell", "qty": "117", "type": "market", "time_in_force": "day",
                 "order_class": "bracket", "take_profit_limit_price": "1281.50", "stop_loss_stop_price": "1298.50",
                 "plan": {"entry": 1290.0}}
        res = self.one(short)
        self.assertIn("short: selling more RELIANCE than you hold", reasons(res))
        res = self.one(short, allow_short=True)
        r = res["results"][0]
        self.assertEqual((r["verdict"], r["kind"], r["max_loss"], r["reward_risk"]), ("PASS", "entry", 994.5, 1.0))
        res = self.one(dict(short, stop_loss_stop_price="1285.00"), allow_short=True)
        self.assertIn("must be above the entry 1290.00 for a sell", reasons(res))

    def test_bracket_format(self):
        self.assertIn("whole-share qty", reasons(self.one(dict(reliance(qty=None), notional="150000"))))
        self.assertIn("qty must be whole shares", reasons(self.one(reliance(qty="8.5"))))
        self.assertIn("time_in_force day or gtc", reasons(self.one(reliance(time_in_force="ioc"))))
        self.assertEqual(verdicts(self.one(reliance(time_in_force="gtc"))), ["PASS"])
        o = reliance()
        o.pop("take_profit_limit_price")
        self.assertIn("needs both take_profit_limit_price and stop_loss_stop_price", reasons(self.one(o)))
        self.assertIn("needs a stop_loss_stop_price", reasons(self.one(dict(reliance(), stop_loss_stop_price=None,
                                                                            stop_loss_limit_price="1280.00"))))

    def test_no_notional_and_no_extended_hours_in_india(self):
        self.assertIn("not a rupee amount", reasons(self.one(dict(buy("RELIANCE", 1), qty=None, notional="150000"))))
        lim = {"symbol": "ITC", "side": "buy", "qty": "10", "type": "limit", "limit_price": "270",
               "time_in_force": "day", "extended_hours": True}
        res = check.check([lim], v1(), prices=PRICES, today=V1_TODAY)
        self.assertIn("no extended-hours trading on the NSE", reasons(res))
        res = check.check([dict(lim, extended_hours=False)], v1(), prices=PRICES, today=V1_TODAY)
        self.assertEqual(verdicts(res), ["PASS"])


class Exits(unittest.TestCase):
    PF = {"cash": 349070.0, "positions": [{"ticker": "RELIANCE", "shares": 117,
                                            "lots": [{"date": TODAY, "shares": 117, "cost": 150930.0}]}]}
    SELL = {"symbol": "RELIANCE", "side": "sell", "qty": "117", "type": "market", "time_in_force": "day"}

    def test_getting_out_is_never_blocked_by_the_day_limits(self):
        full = {"orders": [placed("RELIANCE"), placed("ITC"), placed("TCS")] +
                          [placed("T%d" % i, max_loss=1) for i in range(6)] +
                          [placed("RELIANCE", side="sell", kind="exit", max_loss=None)]}
        c = cfg(blocked=["RELIANCE"], max_order_usd=100, max_daily_loss_usd=50)
        res = check.check([self.SELL], c, portfolio=self.PF, state=full, now=at("2026-11-02 15:20"))
        r = res["results"][0]
        self.assertEqual((r["verdict"], r["kind"]), ("PASS", "exit"), r["reasons"])
        why = warnings(res)
        for word in ("blocked:", "duplicate:", "daily limit:"):
            self.assertIn("exit, not blocked: " + word, why)
        self.assertNotIn("price", why)
        res = check.check([self.SELL], cfg(), portfolio=self.PF, now=at("2026-11-07 12:00"))
        self.assertEqual(verdicts(res), ["PASS"])

    def test_a_partial_exit_and_the_rest(self):
        half = dict(self.SELL, qty="58")
        res = check.check([half, half], cfg(), portfolio=self.PF, prices={"RELIANCE": 1294.0}, now=at(NOW))
        self.assertEqual(verdicts(res), ["PASS", "PASS"])
        self.assertEqual([r["kind"] for r in res["results"]], ["exit", "exit"])
        self.assertIn("exit, not blocked: duplicate", warnings(res, 1))
        res = check.check([half, half, half], cfg(), portfolio=self.PF, prices={"RELIANCE": 1294.0}, now=at(NOW))
        self.assertEqual(verdicts(res), ["PASS", "PASS", "BLOCK"])
        self.assertIn("short:", reasons(res, 2))

    def test_format_asset_and_short_still_apply_to_a_sell(self):
        res = check.check([dict(self.SELL, type="limit")], cfg(), portfolio=self.PF, now=at(NOW))
        self.assertIn("needs a limit_price", reasons(res))
        res = check.check([dict(self.SELL, qty="118")], cfg(), portfolio=self.PF, now=at(NOW))
        self.assertIn("short: selling more RELIANCE than you hold (117 shares)", reasons(res))
        res = check.check([self.SELL], cfg(), now=at(NOW))
        self.assertIn("record the fill first", reasons(res))

    def test_buy_then_sell_in_one_batch(self):
        res = check.check([reliance(), self.SELL], cfg(), now=at(NOW))
        self.assertEqual(verdicts(res), ["PASS", "PASS"])
        self.assertEqual(res["results"][1]["kind"], "exit")


class LongTermChecks(unittest.TestCase):
    """The account checks still hold with the day-trade checks off."""

    def one(self, order, **over):
        return check.check([order], v1(**over), prices=PRICES, today=V1_TODAY)["results"][0]

    def test_the_five_buys_pass_on_a_fresh_5_lakh_paper_account(self):
        res = check.check(v1_orders(), v1(), prices=PRICES, today=V1_TODAY)
        self.assertEqual(verdicts(res), ["PASS"] * 5)
        self.assertAlmostEqual(res["cash_after"], 116833.0)
        self.assertAlmostEqual(res["results"][0]["value_inr"], 78474.0)
        self.assertEqual(res["results"][0]["amount"], "60 shares")

    def test_a_sixth_buy_is_blocked_three_ways(self):
        res = check.check(v1_orders() + [buy("RELIANCE", 100)], v1(), prices=PRICES, today=V1_TODAY)
        self.assertEqual(verdicts(res), ["PASS"] * 5 + ["BLOCK"])
        why = reasons(res, 5)
        self.assertIn("cash:", why)
        self.assertIn("position:", why)
        self.assertIn("duplicate:", why)

    def test_the_day_trade_config_blocks_buys_without_a_stop(self):
        res = check.check(v1_orders(), cfg(), prices=PRICES, now=at(NOW))
        self.assertEqual(verdicts(res)[0], "BLOCK")
        self.assertIn("stop: no stop", reasons(res))

    def test_max_and_min_order(self):
        self.assertIn("over your Rs 2,00,000 max order",
                      " ".join(self.one(buy("TCS", 100), max_position_pct=100)["reasons"]))
        self.assertIn("under your Rs 500 minimum", " ".join(self.one(buy("ITC", 1))["reasons"]))

    def test_blocked_list(self):
        r = self.one(buy("ITC", 10), blocked=["ITC"])
        self.assertEqual(r["verdict"], "BLOCK")
        self.assertIn("blocked list", r["reasons"][0])

    def test_futures_and_options_off_unless_allowed(self):
        for sym in ("RELIANCE29DEC262500CE", "RELIANCE29DEC26FUT", "RELIANCE29DEC26PE"):
            opt = {"symbol": sym, "side": "buy", "qty": "500", "type": "limit", "limit_price": "12.50",
                   "time_in_force": "day", "exchange": "NFO"}
            r = self.one(opt)
            self.assertEqual(r["verdict"], "BLOCK", sym)
            self.assertIn("F&O is off", " ".join(r["reasons"]))

    def test_indian_symbols_and_junk(self):
        for sym in ("M&M", "BAJAJ-AUTO", "TCS.NS", "INFY.BO"):
            self.assertNotIn("asset:", " ".join(self.one(buy(sym, 1), min_order_usd=0)["reasons"]), sym)
        for sym in ("BTC/USD", "AAPL!", "RELIANCE INDUSTRIES LIMITED OF INDIA"):
            self.assertIn("NSE / BSE stock or ETF symbol", " ".join(self.one(buy(sym, 1))["reasons"]), sym)

    def test_format_rules(self):
        both = dict(buy("ITC", 10), notional="100")
        self.assertIn("not a rupee amount", " ".join(self.one(both)["reasons"]))
        neither = {"symbol": "ITC", "side": "buy", "type": "market", "time_in_force": "day"}
        self.assertIn("give a whole-share qty", " ".join(self.one(neither)["reasons"]))
        nolimit = {"symbol": "ITC", "side": "buy", "qty": "1", "type": "limit", "time_in_force": "day"}
        self.assertIn("needs a limit_price", " ".join(self.one(nolimit)["reasons"]))
        bad = {"symbol": "ITC", "side": "hold", "qty": "100"}
        self.assertIn("side must be buy or sell", " ".join(self.one(bad)["reasons"]))
        self.assertIn("qty must be whole shares", " ".join(self.one(buy("ITC", 2.5))["reasons"]))

    def test_share_orders_need_a_price(self):
        q = buy("ZZZZ", 2)
        self.assertIn("no price for ZZZZ", " ".join(self.one(q)["reasons"]))
        q["symbol"] = "ITC"
        r = self.one(q)
        self.assertEqual(r["verdict"], "PASS")
        self.assertAlmostEqual(r["value_inr"], 547.8)

    def test_margin(self):
        r = check.check([buy("RELIANCE", 100)], v1(cash_buffer_pct=0, max_position_pct=100),
                        portfolio={"cash": 100000, "positions": []}, prices=PRICES, today=V1_TODAY)["results"][0]
        self.assertIn("margin", " ".join(r["reasons"]))

    PF = {"cash": 5000.0, "positions": [{"ticker": "RELIANCE", "shares": 100,
                                          "lots": [{"date": "2026-11-02", "shares": 100, "cost": 129000.0}]}]}

    def test_short_sales_are_blocked(self):
        sell = {"symbol": "RELIANCE", "side": "sell", "qty": "150", "type": "market", "time_in_force": "day"}
        r = check.check([sell], v1(), portfolio=self.PF, prices=PRICES, today=V1_TODAY)["results"][0]
        self.assertIn("short:", " ".join(r["reasons"]))
        sell["qty"] = "30"
        r = check.check([sell], v1(), portfolio=self.PF, prices=PRICES, today=V1_TODAY)["results"][0]
        self.assertEqual(r["verdict"], "PASS")

    def test_a_sell_frees_cash_for_a_later_buy(self):
        orders = [{"symbol": "RELIANCE", "side": "sell", "qty": "50", "type": "market", "time_in_force": "day"},
                  buy("TCS", 20)]
        res = check.check(orders, v1(max_position_pct=100, cash_buffer_pct=0), portfolio=self.PF, prices=PRICES,
                          today=V1_TODAY)
        self.assertEqual(verdicts(res), ["PASS", "PASS"])
        res = check.check([buy("TCS", 20)], v1(max_position_pct=100, cash_buffer_pct=0), portfolio=self.PF,
                          prices=PRICES, today=V1_TODAY)
        self.assertEqual(verdicts(res), ["BLOCK"])

    def test_daily_limit_and_already_placed_today(self):
        st = {"orders": [{"symbol": "T%d" % i, "side": "buy", "status": "placed", "at": V1_TODAY + "T10:00:00"}
                         for i in range(10)]}
        res = check.check([buy("ITC", 10)], v1(), prices=PRICES, state=st, today=V1_TODAY)
        self.assertIn("daily limit", reasons(res))
        res = check.check([buy("ITC", 10)], v1(), prices=PRICES, state=st, today="2026-11-04")
        self.assertEqual(verdicts(res), ["PASS"])
        itc = {"orders": [{"symbol": "ITC", "side": "buy", "status": "placed", "at": V1_TODAY + "T10:00:00"}]}
        res = check.check([buy("ITC", 10)], v1(), prices=PRICES, state=itc, today=V1_TODAY)
        self.assertIn("already placed today", reasons(res))
        declined = {"orders": [{"symbol": "ITC", "side": "buy", "status": "declined", "at": V1_TODAY + "T10:00:00"}]}
        self.assertEqual(verdicts(check.check([buy("ITC", 10)], v1(), prices=PRICES, state=declined,
                                              today=V1_TODAY)), ["PASS"])

    def test_live_account_warns(self):
        res = check.check([buy("ITC", 10)], v1(paper=False), prices=PRICES, today=V1_TODAY)
        self.assertIn("LIVE", res["warnings"][0])


class Cli(unittest.TestCase):
    def test_prices_file_freshness(self):
        with tempfile.TemporaryDirectory() as d:
            pp = os.path.join(d, "prices.json")
            with open(pp, "w") as fh:
                json.dump({"as_of": "2026-11-02T05:25:00Z", "prices": {"RELIANCE": 1294.65},
                           "detail": {"RELIANCE": {"time": "2026-11-02T05:22:13Z",
                                                   "fetched": "2026-11-02T05:25:00Z"}}}, fh)
            conf = os.path.join(d, "config.json")
            with open(conf, "w") as fh:
                json.dump(CFG, fh)
            none = os.path.join(d, "none")
            base = ["--orders", RELIANCE_PATH, "--config", conf, "--portfolio", none, "--prices", pp,
                    "--state", none, "--no-write"]
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(check.main(base + ["--now", "2026-11-02 10:55"]), 1)
            self.assertIn("117 shares x 13.15 risk a share = Rs 1,538.55", buf.getvalue())
            with redirect_stdout(io.StringIO()):
                self.assertEqual(check.main(base + ["--now", "2026-11-02 11:30"]), 0)

    def test_long_term_orders_with_a_config_file(self):
        with tempfile.TemporaryDirectory() as d:
            c = os.path.join(d, "config.json")
            with open(c, "w") as fh:
                json.dump(v1(), fh)
            pp = os.path.join(d, "prices.json")
            with open(pp, "w") as fh:
                json.dump({"prices": PRICES}, fh)
            none = os.path.join(d, "none")
            out = os.path.join(d, "state", "risk.json")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = check.main(["--orders", V1_ORDERS_PATH, "--config", c, "--portfolio", none, "--prices", pp,
                                   "--state", none, "--today", V1_TODAY, "--out", out])
            self.assertEqual(code, 0)
            self.assertIn("5 passed, 0 blocked", buf.getvalue())
            with open(out) as fh:
                rec = json.load(fh)
            self.assertEqual(rec["date"], V1_TODAY)
            self.assertTrue(all(len(r["fingerprint"]) == 16 for r in rec["results"]))
            bad = os.path.join(d, "orders.json")
            with open(bad, "w") as fh:
                json.dump({"orders": v1_orders() + [buy("RELIANCE", 100)]}, fh)
            with redirect_stdout(io.StringIO()):
                code = check.main(["--orders", bad, "--config", c, "--portfolio", none, "--prices", pp,
                                   "--state", none, "--today", V1_TODAY, "--no-write"])
            self.assertEqual(code, 1)

    def test_errors_are_one_line(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(check.main(["--orders", "/nonexistent.json", "--no-write"]), 1)
        self.assertIn("no orders file", err.getvalue())
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(check.main(["--orders", RELIANCE_PATH, "--now", "noon", "--no-write"]), 1)
        self.assertIn("--now wants", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(check.main(["--orders", RELIANCE_PATH, "--today", "monday", "--no-write"]), 1)
        self.assertIn("--today wants", err.getvalue())


class StockFnoAnd50kCap(unittest.TestCase):
    """The Rs 50,000 profile: a hard capital cap, and stock F&O on monthly expiries only.
    The scrip master is a sample in Angel One's documented schema (tests/fixtures/trader-budget)."""
    DAY = "2026-11-02 10:15"

    def cfg50(self, **over):
        c = cfg(budget=50000, max_order_usd=25000, max_position_pct=50, max_loss_per_trade_usd=750,
                max_daily_loss_usd=1500, max_total_capital_inr=50000, allow_stock_fno=True, allow_options=True)
        c.update(over)
        return c

    def fno(self, sym, qty, price, stop, target, now=None, c=None, master=MASTER, **kw):
        o = {"symbol": sym, "side": "buy", "qty": str(qty), "type": "limit", "limit_price": "%.2f" % price,
             "time_in_force": "day", "exchange": "NFO", "order_class": "bracket",
             "take_profit_limit_price": "%.2f" % target, "stop_loss_stop_price": "%.2f" % stop,
             "plan": {"entry": price, "stop": stop, "target": target}}
        o.update(kw)
        return check.check([o], c or self.cfg50(), now=at(now or self.DAY), master=master, **{})["results"][0]

    def test_the_master_loads_only_nfo_derivatives(self):
        self.assertIn("RELIANCE29DEC26FUT", MASTER["rows"])
        self.assertNotIn("RELIANCE-EQ", MASTER["rows"])
        self.assertEqual(MASTER["rows"]["RELIANCE29DEC26FUT"]["lot"], 500)
        self.assertEqual(MASTER["last"][("RELIANCE", 2026, 11)], datetime.date(2026, 11, 23))
        self.assertIsNone(check.load_master("/nonexistent/scripmaster.json"))

    def test_contract_symbols(self):
        c = check.parse_contract("RELIANCE29DEC262500CE")
        self.assertEqual((c["name"], c["expiry"], c["kind"], c["strike"]),
                         ("RELIANCE", datetime.date(2026, 12, 29), "CE", 2500.0))
        self.assertEqual(check.parse_contract("M&M29DEC26FUT")["name"], "M&M")
        self.assertIsNone(check.parse_contract("NIFTY2611724000CE"))     # a weekly form
        self.assertIsNone(check.parse_contract("RELIANCE31FEB26FUT"))    # not a date

    def test_a_cheap_monthly_stock_option_passes(self):
        r = self.fno("RELIANCE29DEC261300CE", 500, 25.0, 23.5, 28.0)
        self.assertEqual(r["verdict"], "PASS", r["reasons"])
        self.assertEqual(r["deployed_inr"], 12500.0)
        self.assertTrue(r["warnings"])

    def test_options_need_both_switches_futures_need_one(self):
        r = self.fno("RELIANCE29DEC261300CE", 500, 25.0, 23.5, 28.0, c=self.cfg50(allow_options=False))
        self.assertIn("bought options are off", " ".join(r["reasons"]))
        r = self.fno("RELIANCE29DEC261300CE", 500, 25.0, 23.5, 28.0, c=self.cfg50(allow_stock_fno=False))
        self.assertIn("\"allow_stock_fno\": false", " ".join(r["reasons"]))
        r = self.fno("RELIANCE29DEC26FUT", 500, 1300.0, 1290.0, 1320.0, c=self.cfg50(allow_options=False))
        self.assertNotIn("asset:", " ".join(r["reasons"]))

    def test_index_contracts_are_blocked_with_or_without_the_master(self):
        for master in (MASTER, None):
            r = self.fno("NIFTY24NOV26FUT", 75, 24000.0, 23900.0, 24200.0, master=master)
            self.assertEqual(r["verdict"], "BLOCK")
            self.assertIn("index contract", " ".join(r["reasons"]))
        r = self.fno("BANKNIFTY24NOV26FUT", 30, 52000.0, 51900.0, 52300.0)
        self.assertIn("index contract", " ".join(r["reasons"]))

    def test_weekly_and_oddly_named_contracts_are_blocked(self):
        r = self.fno("NIFTY2611724000CE", 75, 100.0, 90.0, 120.0)
        self.assertIn("not a monthly stock contract", " ".join(r["reasons"]))
        for master in (MASTER, None):   # a mid-month expiry is not the monthly one
            r = self.fno("RELIANCE10NOV261300CE", 500, 25.0, 23.5, 28.0, master=master)
            self.assertIn("not the monthly expiry", " ".join(r["reasons"]), master is None)

    def test_no_new_entry_within_two_trading_days_of_expiry(self):
        sym = "RELIANCE23NOV261300CE"   # the monthly expiry, a Monday (Tuesday the 24th is an NSE holiday)
        for now, ok in (("2026-11-17 10:15", True), ("2026-11-18 10:15", True),
                        ("2026-11-19 10:15", False), ("2026-11-20 10:15", False), ("2026-11-23 10:15", False)):
            r = self.fno(sym, 500, 25.0, 23.5, 28.0, now=now)
            self.assertEqual(r["verdict"], "PASS" if ok else "BLOCK", (now, r["reasons"]))
            if not ok:
                self.assertIn("trading day", " ".join(r["reasons"]))
                self.assertIn("theta and settlement risk", " ".join(r["reasons"]))
        r = self.fno(sym, 500, 25.0, 23.5, 28.0, now="2026-11-20 10:15", c=self.cfg50(fno_no_entry_within_days=0))
        self.assertEqual(r["verdict"], "PASS", r["reasons"])

    def test_whole_lots_only(self):
        r = self.fno("RELIANCE29DEC261300CE", 100, 25.0, 23.5, 28.0)
        self.assertIn("whole number of lots; one RELIANCE29DEC261300CE lot is 500", " ".join(r["reasons"]))
        r = self.fno("RELIANCE29DEC261300CE", 100, 25.0, 23.5, 28.0, master=None,
                     plan={"entry": 25.0, "stop": 23.5, "target": 28.0, "lot_size": 500})
        self.assertIn("lot size", " ".join(r["reasons"]))
        r = self.fno("RELIANCE29DEC261300CE", 500, 25.0, 23.5, 28.0, master=None)
        self.assertTrue(any("no lot size" in w for w in r["warnings"]))

    def test_the_exchange_must_be_nfo_for_a_contract(self):
        r = self.fno("RELIANCE29DEC261300CE", 500, 25.0, 23.5, 28.0, exchange="NSE")
        self.assertIn("trades on NFO", " ".join(r["reasons"]))
        r = self.fno("SENSEX29DEC2680000CE", 20, 100.0, 90.0, 120.0, exchange="BFO")
        self.assertIn("BFO", " ".join(r["reasons"]))
        o = dict(buy("RELIANCE", 1), exchange="NFO")
        self.assertIn("not a contract", " ".join(check.check([o], self.cfg50(), prices=PRICES,
                                                             now=at(self.DAY))["results"][0]["reasons"]))

    def test_short_options_and_short_futures_stay_off(self):
        o = {"symbol": "RELIANCE29DEC261300CE", "side": "sell", "qty": "500", "type": "limit",
             "limit_price": "25.00", "time_in_force": "day", "exchange": "NFO"}
        r = check.check([o], self.cfg50(), now=at(self.DAY), master=MASTER)["results"][0]
        self.assertIn("short:", " ".join(r["reasons"]))

    def test_the_50k_cap_is_a_hard_limit_for_shares(self):
        res = check.check([reliance()], cfg(max_total_capital_inr=50000), now=at(NOW))   # Rs 1,50,930 of RELIANCE
        self.assertEqual(res["results"][0]["verdict"], "BLOCK")
        self.assertIn("over your Rs 50,000 total capital limit", " ".join(res["results"][0]["reasons"]))
        res = check.check([reliance()], cfg(max_total_capital_inr=0), now=at(NOW))
        self.assertEqual(res["results"][0]["verdict"], "PASS", res["results"][0]["reasons"])

    def test_the_cap_counts_earlier_orders_in_the_batch(self):
        c = self.cfg50(max_total_capital_inr=30000, cash_buffer_pct=0)
        orders = [dict(self._opt("RELIANCE29DEC26%dCE" % k)) for k in (1300, 1320, 1340)]
        res = check.check(orders, c, now=at(self.DAY), master=MASTER)
        self.assertEqual(verdicts(res), ["PASS", "PASS", "BLOCK"])
        self.assertIn("capital: Rs 25,000 already deployed plus Rs 12,500", reasons(res, 2))

    def _opt(self, sym):
        return {"symbol": sym, "side": "buy", "qty": "500", "type": "limit", "limit_price": "25.00",
                "time_in_force": "day", "exchange": "NFO", "order_class": "bracket",
                "take_profit_limit_price": "28.00", "stop_loss_stop_price": "23.50",
                "plan": {"entry": 25.0, "stop": 23.5, "target": 28.0}}

    def test_the_cap_counts_the_portfolio_and_entries_placed_today(self):
        pf = {"cash": 20000.0, "positions": [{"ticker": "ITC", "shares": 100,
                                              "lots": [{"shares": 100, "cost": 27000.0}]}]}
        r = check.check([self._opt("RELIANCE29DEC261300CE")], self.cfg50(max_total_capital_inr=35000), pf,
                        prices={"ITC": 273.9}, now=at(self.DAY), master=MASTER)["results"][0]
        self.assertIn("capital: Rs 27,390 already deployed", " ".join(r["reasons"]))
        state = {"orders": [{"symbol": "TCS", "side": "buy", "status": "placed", "date": TODAY, "qty": "10",
                             "kind": "entry", "max_loss": 300.0}]}
        r = check.check([self._opt("RELIANCE29DEC261300CE")], self.cfg50(max_total_capital_inr=30000), prices=PRICES,
                        state=state, now=at(self.DAY), master=MASTER)["results"][0]
        self.assertIn("capital: Rs 24,991 already deployed", " ".join(r["reasons"]))

    def test_a_future_ties_up_margin_not_its_value(self):
        c = self.cfg50(futures_margin_pct=5, max_order_usd=40000, max_position_pct=75)
        r = self.fno("RELIANCE29DEC26FUT", 500, 1300.0, 1290.0, 1320.0, c=c)
        self.assertEqual(r["value_inr"], 650000.0)
        self.assertEqual(r["deployed_inr"], 32500.0)
        self.assertIn("estimated at 5% of Rs 6,50,000 = Rs 32,500", " ".join(r["info"]))
        self.assertIn("margin calculator", " ".join(r["info"]))
        r = self.fno("RELIANCE29DEC26FUT", 500, 1300.0, 1290.0, 1320.0)   # the default 20% is Rs 1,30,000
        self.assertEqual(r["verdict"], "BLOCK")
        self.assertIn("over your Rs 50,000 total capital limit", " ".join(r["reasons"]))
        self.assertIn("over your Rs 25,000 max order", " ".join(r["reasons"]))

    def test_getting_out_of_a_near_expiry_option_is_never_blocked(self):
        pf = {"cash": 30000.0, "positions": [{"ticker": "RELIANCE23NOV261300CE", "shares": 500,
                                              "lots": [{"shares": 500, "cost": 12500.0}]}]}
        o = {"symbol": "RELIANCE23NOV261300CE", "side": "sell", "qty": "500", "type": "limit",
             "limit_price": "25.00", "time_in_force": "day", "exchange": "NFO"}
        r = check.check([o], self.cfg50(), pf, now=at("2026-11-20 10:15"), master=MASTER)["results"][0]
        self.assertEqual((r["kind"], r["verdict"]), ("exit", "PASS"), r["reasons"])
        self.assertIn("expiry:", " ".join(r["warnings"]))

    def test_the_cli_reads_the_master(self):
        with tempfile.TemporaryDirectory() as d:
            orders = os.path.join(d, "orders.json")
            conf = os.path.join(d, "config.json")
            with open(orders, "w") as fh:
                json.dump({"orders": [self._opt("RELIANCE29DEC261300CE")]}, fh)
            with open(conf, "w") as fh:
                json.dump(self.cfg50(), fh)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = check.main(["--orders", orders, "--config", conf, "--portfolio", os.path.join(d, "none"),
                                   "--prices", os.path.join(d, "none"), "--state", os.path.join(d, "none"),
                                   "--master", MASTER_PATH, "--now", self.DAY, "--no-write"])
            self.assertEqual(code, 0, out.getvalue() + err.getvalue())
            self.assertIn("PASS  #1 buy RELIANCE29DEC261300CE 500 shares", out.getvalue())

    def test_the_shipped_example_config_is_the_50k_profile(self):
        with open(os.path.join(ROOT_DIR, "trader-budget", "config.example.json")) as fh:
            c = json.load(fh)
        self.assertEqual((c["budget"], c["max_total_capital_inr"], c["max_order_usd"],
                          c["max_loss_per_trade_usd"], c["max_daily_loss_usd"]), (50000, 50000, 25000, 750, 1500))
        self.assertIs(c["allow_stock_fno"], False)
        self.assertIs(c["allow_options"], False)
        for k, v in c.items():
            if k in check.DEFAULTS and k != "budget":
                self.assertEqual(check.DEFAULTS[k], v, k)


if __name__ == "__main__":
    unittest.main()
