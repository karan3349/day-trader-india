import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, ROOT, FIX

ticket = load("trader-broker", "ticket")
aexec = load("trader-broker", "angel_exec")
check = load("trader-risk", "check")

ORDERS_PATH = os.path.join(FIX, "trader-broker", "orders-reliance.json")
PLAN_PATH = os.path.join(FIX, "trader-broker", "plan-reliance.json")
MASTER = os.path.join(FIX, "trader-broker", "scrip-master-sample.json")
CFG = {"scrip_master": MASTER}
NOW = "2026-11-02 10:15"
TODAY = "2026-11-02"
INFY = {"symbol": "INFY", "side": "buy", "qty": "10", "type": "market", "time_in_force": "day"}
BATCH = ["INFY", "TCS", "HDFCBANK", "ITC", "M&M"]
REL_PLAIN = ("BUY 117 RELIANCE, market, good for today / stop-loss 1281.50 / target 1298.50 / max loss about "
             "Rs 994.50 if the stop fills at 1281.50 (it can fill worse in a fast market)")
ORDER_ID = "240115000012345"


def reliance(**over):
    with open(ORDERS_PATH) as fh:
        o = json.load(fh)["orders"][0]
    o.update(over)
    return o


def base_call(**over):
    out = {"variety": "NORMAL", "tradingsymbol": "RELIANCE-EQ", "symboltoken": "2885", "transactiontype": "BUY",
           "exchange": "NSE", "ordertype": "MARKET", "producttype": "INTRADAY", "duration": "DAY", "price": "0",
           "squareoff": "0", "stoploss": "0", "quantity": "117"}
    out.update(over)
    return out


def entry_call(**over):
    """The expected SmartApi orderparams for the reel's RELIANCE entry."""
    return base_call(**over)


def stop_call(qty="117", **over):
    return base_call(variety="STOPLOSS", transactiontype="SELL", ordertype="STOPLOSS_MARKET", quantity=qty,
                     triggerprice="1281.50", **over)


def target_call(qty="117", **over):
    return base_call(transactiontype="SELL", ordertype="LIMIT", price="1298.50", quantity=qty, **over)


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ticket.main(argv)
    return code, out.getvalue(), err.getvalue()


class ExplicitYes(unittest.TestCase):
    def yes(self, reply, order=INFY, batch=BATCH):
        return ticket.parse_yes(reply, order, batch)[0]

    def test_plain_yes_counts(self):
        for r in ("yes", "Yes.", "YES", "y", "yes place it", "Yes, buy it", "yes INFY", "yes 10 INFY",
                  "yes 10", "yes INFY.NS"):
            self.assertTrue(self.yes(r), r)

    def test_anything_else_does_not(self):
        for r in ("", "sure", "ok", "okay", "go", "do it", "yeah", "yep", "absolutely", "send it",
                  "yes to all", "yes, all of them", "yes to the rest", "yes both",
                  "yes TCS", "yes 1000", "yes but make it 20", "yes?", "no", "not yes",
                  "yes, wait", "yes if it is under 1500", "yes HDFCBANK", "yes M&M"):
            self.assertFalse(self.yes(r), r)

    def test_amount_must_match_this_order(self):
        sell = {"symbol": "ITC", "side": "sell", "qty": "30", "type": "market", "time_in_force": "day"}
        self.assertTrue(self.yes("yes sell 30 ITC", sell))
        self.assertFalse(self.yes("yes sell 40", sell))

    def test_long_symbols_and_suffixes_are_recognised(self):
        o = {"symbol": "BAJAJ-AUTO.NS", "side": "buy", "qty": "2", "type": "market", "time_in_force": "day"}
        self.assertTrue(self.yes("yes 2 BAJAJ-AUTO", o, ["BAJAJ-AUTO.NS", "TCS"]))
        self.assertFalse(self.yes("yes 2 TCS", o, ["BAJAJ-AUTO.NS", "TCS"]))
        self.assertFalse(self.yes("yes", o, ["BAJAJ-AUTO.NS", "M&M"]) is False and self.yes("yes M&M", o, ["BAJAJ-AUTO.NS", "M&M"]))

    def test_a_bracket_yes(self):
        o = reliance()
        for r in ("yes", "yes 117 RELIANCE", "yes 1281.50", "yes max loss 994.50", "yes target 1298.5"):
            self.assertTrue(self.yes(r, o, ["RELIANCE"]), r)
        for r in ("yes 118", "yes 100 RELIANCE", "yes but stop at 1270", "yes, stop 1281.5", "yes TCS", "sure"):
            self.assertFalse(self.yes(r, o, ["RELIANCE", "TCS"]), r)


class TicketShape(unittest.TestCase):
    def test_entry_call_is_the_angel_orderparams(self):
        o = dict(INFY, why="from a list")
        self.assertEqual(ticket.tool_input(o, CFG), base_call(tradingsymbol="INFY-EQ", symboltoken="1594",
                                                              quantity="10"))
        lim = {"symbol": "ITC.NS", "side": "buy", "qty": 3, "type": "limit", "limit_price": "412.50",
               "time_in_force": "day"}
        call = ticket.tool_input(lim, CFG)
        self.assertEqual((call["tradingsymbol"], call["ordertype"], call["price"], call["variety"]),
                         ("ITC-EQ", "LIMIT", "412.50", "NORMAL"))
        self.assertNotIn("triggerprice", call)
        stop = dict(lim, type="stop", stop_price="400")
        call = ticket.tool_input(stop, CFG)
        self.assertEqual((call["variety"], call["ordertype"], call["triggerprice"], call["price"]),
                         ("STOPLOSS", "STOPLOSS_MARKET", "400.00", "0"))
        sl = dict(lim, type="stop_limit", stop_price="400")
        call = ticket.tool_input(sl, CFG)
        self.assertEqual((call["variety"], call["ordertype"], call["price"], call["triggerprice"]),
                         ("STOPLOSS", "STOPLOSS_LIMIT", "412.50", "400.00"))
        self.assertEqual(ticket.tool_input(dict(lim, time_in_force="ioc"), CFG)["duration"], "IOC")

    def test_the_bracket_is_an_entry_plus_a_stop_and_a_target_and_leaves_out_why_and_plan(self):
        self.assertEqual(ticket.tool_input(reliance(), CFG), entry_call())
        self.assertEqual(ticket.leg_inputs(reliance(), CFG),
                         [(ticket.LEG_STOP, stop_call()), (ticket.LEG_TARGET, target_call())])
        self.assertEqual(ticket.leg_inputs(INFY, CFG), [])
        self.assertNotIn("why", ticket.tool_input(reliance(), CFG))
        self.assertNotIn("plan", ticket.tool_input(reliance(), CFG))

    def test_the_legs_are_sized_to_what_filled(self):
        self.assertEqual(ticket.leg_inputs(reliance(), CFG, qty=60),
                         [(ticket.LEG_STOP, stop_call("60")), (ticket.LEG_TARGET, target_call("60"))])

    def test_a_short_bracket_flips_the_legs_to_buys(self):
        legs = dict(ticket.leg_inputs(reliance(side="sell"), CFG))
        self.assertEqual({legs[ticket.LEG_STOP]["transactiontype"], legs[ticket.LEG_TARGET]["transactiontype"]},
                         {"BUY"})

    def test_product_exchange_and_symbol_handling(self):
        call = ticket.tool_input(reliance(symbol="RELIANCE.BO"), dict(CFG, product="CNC"))
        self.assertEqual((call["exchange"], call["tradingsymbol"], call["symboltoken"], call["producttype"]),
                         ("BSE", "RELIANCE-EQ", "500325", "DELIVERY"))
        o = reliance(exchange="NSE", product="MIS")
        self.assertEqual(ticket.tool_input(o, dict(CFG, product="CNC"))["producttype"], "INTRADAY")
        call = ticket.tool_input(reliance(symbol="M&M", qty="3"), CFG)
        self.assertEqual((call["tradingsymbol"], call["symboltoken"]), ("M&M-EQ", "2031"))
        call = ticket.tool_input(reliance(symbol="BAJAJ-AUTO.NS", qty="3"), CFG)
        self.assertEqual(call["tradingsymbol"], "BAJAJ-AUTO-EQ")

    def test_the_stop_limit_leg_rounds_to_the_tick(self):
        legs = dict(ticket.leg_inputs(reliance(), dict(CFG, stop_order_type="SL")))
        sl = legs[ticket.LEG_STOP]
        self.assertEqual((sl["ordertype"], sl["price"], sl["triggerprice"]), ("STOPLOSS_LIMIT", "1275.05", "1281.50"))
        legs = dict(ticket.leg_inputs(reliance(stop_loss_limit_price="1280.00"), CFG))
        self.assertEqual((legs[ticket.LEG_STOP]["ordertype"], legs[ticket.LEG_STOP]["price"]),
                         ("STOPLOSS_LIMIT", "1280.00"))
        legs = dict(ticket.leg_inputs(reliance(), dict(CFG, stop_order_type="SL-M")))
        self.assertEqual(legs[ticket.LEG_STOP]["ordertype"], "STOPLOSS_MARKET")

    def test_what_angel_one_cannot_take_is_refused(self):
        for bad in (dict(qty="1.5"), dict(qty="0"), dict(time_in_force="gtc"), dict(time_in_force="opg"),
                    dict(notional="5000"), dict(type="trailing_stop"), dict(type="limit"), dict(exchange="NFO"),
                    dict(product="MTF"), dict(product="NRML"), dict(side="short"), dict(symbol="NOSUCHCO")):
            with self.assertRaises(ticket.TicketError, msg=str(bad)):
                ticket.tool_input(reliance(**bad), CFG)

    def test_a_bracket_needs_both_legs(self):
        for bad in (dict(take_profit_limit_price=None), dict(stop_loss_stop_price=None)):
            with self.assertRaises(ticket.TicketError, msg=str(bad)):
                ticket.leg_inputs(reliance(**bad), CFG)
        # a delivery entry is a DELIVERY order
        self.assertEqual(ticket.tool_input(reliance(product="CNC"), CFG)["producttype"], "DELIVERY")

    def test_without_a_master_the_call_cannot_be_built(self):
        with self.assertRaises(ticket.TicketError) as cm:
            ticket.tool_input(reliance(), {"scrip_master": os.path.join(FIX, "trader-broker", "nope.json")})
        self.assertIn("angel_exec.py master", str(cm.exception))

    def test_fingerprint_ignores_why_and_plan_and_matches_trader_risk(self):
        o = reliance()
        self.assertEqual(ticket.fingerprint(o), ticket.fingerprint({k: v for k, v in o.items()
                                                                   if k not in ("why", "plan")}))
        self.assertEqual(ticket.fingerprint(o), check.fingerprint(o))
        self.assertEqual(ticket.ORDER_FIELDS, check.ORDER_FIELDS)

    def test_plain_english(self):
        self.assertEqual(ticket.plain(INFY), "BUY 10 shares of INFY, market order, good for today")
        self.assertEqual(ticket.plain({"symbol": "ITC", "side": "sell", "qty": "1", "type": "limit",
                                       "limit_price": "412.5", "time_in_force": "ioc"}),
                         "SELL 1 share of ITC, limit order at Rs 412.50, immediate or cancel")
        self.assertEqual(ticket.plain(reliance()), REL_PLAIN)
        lim = reliance(type="limit", limit_price="1290.00")
        self.assertEqual(ticket.plain(lim).split(" / ")[0], "BUY 117 RELIANCE, limit 1290.00, good for today")
        self.assertEqual(ticket.max_loss(lim), (994.5, 1281.5))
        self.assertEqual(ticket.max_loss({k: v for k, v in reliance().items() if k != "plan"}), (None, 1281.5))

    def test_ist_clock(self):
        utc = ticket.parse_now(NOW)
        self.assertEqual(utc.isoformat(), "2026-11-02T04:45:00")
        self.assertEqual(ticket.ist_iso(utc), "2026-11-02T10:15:00+05:30")
        self.assertEqual(ticket.parse_now("2026-11-02T04:45:00Z"), utc)

    def test_the_python_snippet_uses_smartapi_and_env_credentials(self):
        code = ticket.angel_snippet(ticket.tool_input(reliance(), CFG))
        for want in ("from SmartApi import SmartConnect", "smart.placeOrderFullResponse(orderparams)",
                     '"tradingsymbol": "RELIANCE-EQ"', '"symboltoken": "2885"', '"producttype": "INTRADAY"',
                     'os.environ["ANGEL_API_KEY"]', 'os.environ["ANGEL_CLIENT_CODE"]', 'os.environ["ANGEL_PIN"]',
                     'os.environ["ANGEL_TOTP_SECRET"]'):
            self.assertIn(want, code)
        stop = ticket.angel_snippet(ticket.leg_inputs(reliance(), CFG)[0][1], note="stop-loss order")
        self.assertIn('"variety": "STOPLOSS"', stop)
        self.assertIn('"triggerprice": "1281.50"', stop)
        compile(code, "snippet", "exec")
        compile(stop, "snippet", "exec")


class Derivatives(unittest.TestCase):
    def fno(self, **over):
        o = {"symbol": "RELIANCE23NOV261300CE", "side": "buy", "qty": "500", "type": "limit", "limit_price": "42.50",
             "time_in_force": "day", "plan": {"lots": 1, "lot_size": 500}}
        o.update(over)
        return o

    def test_an_option_goes_to_nfo_with_its_token_and_lots(self):
        call = ticket.tool_input(self.fno(), CFG)
        self.assertEqual(call, base_call(tradingsymbol="RELIANCE23NOV261300CE", symboltoken="52002", exchange="NFO",
                                         ordertype="LIMIT", price="42.50", quantity="500"))
        inst = ticket.resolve(self.fno(), CFG)
        self.assertEqual((inst["lotsize"], inst["derivative"], inst["expiry"]), (500, True, "23NOV2026"))
        self.assertEqual(ticket.instrument_line(self.fno(), CFG),
                         "F&O on NFO: 1 lot x 500 = 500 units of RELIANCE23NOV261300CE (expiry 23NOV2026), "
                         "product INTRADAY")
        self.assertIn("2 lots x 500 = 1000 units", ticket.instrument_line(self.fno(qty="1000"), CFG))

    def test_the_compact_symbol_finds_the_same_contract(self):
        for sym in ("RELIANCE23NOV261300CE", "RELIANCE23NOV1300CE", "RELIANCE29DEC1300CE"):
            want = "RELIANCE29DEC261300CE" if "DEC" in sym else "RELIANCE23NOV261300CE"
            self.assertEqual(ticket.resolve(self.fno(symbol=sym), CFG)["tradingsymbol"], want, sym)
        self.assertEqual(ticket.resolve(self.fno(symbol="RELIANCE23NOV1300PE"), CFG)["tradingsymbol"],
                         "RELIANCE23NOV261300PE")
        for sym in ("RELIANCE23NOV26FUT", "RELIANCE23NOVFUT"):
            self.assertEqual(ticket.resolve(self.fno(symbol=sym), CFG)["symboltoken"], "52001", sym)
        with self.assertRaises(ticket.TicketError):
            ticket.resolve(self.fno(symbol="RELIANCE23NOV1400CE"), CFG)

    def test_the_qty_must_be_whole_lots(self):
        for q in ("117", "250", "501"):
            with self.assertRaises(ticket.TicketError, msg=q) as cm:
                ticket.tool_input(self.fno(qty=q), CFG)
            self.assertIn("lots of 500", str(cm.exception))
        self.assertEqual(ticket.tool_input(self.fno(symbol="SBIN23NOV26FUT", qty="1500"), CFG)["quantity"], "1500")

    def test_f_and_o_products(self):
        self.assertEqual(ticket.tool_input(self.fno(), dict(CFG, product="NRML"))["producttype"], "CARRYFORWARD")
        self.assertEqual(ticket.tool_input(self.fno(product="CNC"), CFG)["producttype"], "CARRYFORWARD")
        self.assertEqual(ticket.tool_input(self.fno(product="MIS"), CFG)["producttype"], "INTRADAY")
        with self.assertRaises(ticket.TicketError):
            ticket.tool_input(self.fno(product="MTF"), CFG)

    def test_an_option_bracket_has_both_legs_on_nfo(self):
        o = self.fno(order_class="bracket", stop_loss_stop_price="30.00", take_profit_limit_price="60.00")
        legs = dict(ticket.leg_inputs(o, CFG))
        self.assertEqual({v["exchange"] for v in legs.values()}, {"NFO"})
        self.assertEqual((legs[ticket.LEG_STOP]["triggerprice"], legs[ticket.LEG_TARGET]["price"],
                          legs[ticket.LEG_STOP]["quantity"]), ("30.00", "60.00", "500"))

    def test_show_json_carries_the_lots(self):
        t = ticket.ticket_json(self.fno(), 1, dict(CFG, paper=False), None, {"orders": []}, TODAY)
        self.assertEqual((t["instrument"]["lots"], t["instrument"]["lotsize"], t["tool_input"]["exchange"]),
                         (1, 500, "NFO"))


class EnvExample(unittest.TestCase):
    def test_the_example_lists_the_names_and_holds_no_values(self):
        with open(os.path.join(ROOT, "trader-broker", "angel.env.example")) as fh:
            lines = [l.strip() for l in fh if l.strip() and not l.startswith("#")]
        pairs = dict(l.split("=", 1) for l in lines)
        self.assertEqual(sorted(pairs), ["ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PIN", "ANGEL_TOTP_SECRET"])
        self.assertEqual(set(pairs.values()), {""})
        for gone in ("claude_desktop_config.example.json", "groww.env.example", "groww_exec.py"):
            self.assertFalse(os.path.exists(os.path.join(ROOT, "trader-broker", gone)), gone)


class Flow(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.orders = os.path.join(self.d, "orders.json")
        shutil.copy(ORDERS_PATH, self.orders)
        self.cfg = os.path.join(self.d, "config.json")
        self.set_cfg(broker="angel", paper=False, budget=200000)
        self.risk = os.path.join(self.d, "state", "risk.json")
        self.state = os.path.join(self.d, "state", "broker.json")
        self.pf = os.path.join(self.d, "portfolio.json")
        self.none = os.path.join(self.d, "none")

    def tearDown(self):
        shutil.rmtree(self.d)

    def set_cfg(self, **kw):
        with open(self.cfg, "w") as fh:
            json.dump(dict(kw, scrip_master=MASTER), fh)

    def args(self, *extra, **kw):
        return list(extra) + ["--orders", self.orders, "--config", self.cfg, "--risk", self.risk,
                              "--state", self.state, "--now", kw.get("now", NOW)]

    def run_risk(self, date=TODAY, verdict="PASS", kind="entry", reasons=()):
        """A risk verdict for every order in the file, keyed by the real fingerprint."""
        with open(self.orders) as fh:
            orders = json.load(fh)["orders"]
        res = [{"fingerprint": ticket.fingerprint(o), "verdict": verdict, "kind": kind,
                "reasons": list(reasons)} for o in orders]
        os.makedirs(os.path.dirname(self.risk), exist_ok=True)
        with open(self.risk, "w") as fh:
            json.dump({"date": date, "results": res}, fh)

    def state_doc(self):
        with open(self.state) as fh:
            return json.load(fh)

    def test_nothing_is_ready_before_the_risk_check(self):
        code, text, _ = run(self.args("show"))
        self.assertEqual(code, 1)
        self.assertIn("NOT READY", text)
        self.assertNotIn("Reply \"yes\"", text)
        code, _, err = run(self.args("approve", "--index", "1", "--reply", "yes"))
        self.assertEqual(code, 1)
        self.assertIn("not ready", err)

    def test_the_full_two_yes_flow_live_on_angel_one(self):
        self.run_risk()
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertEqual(code, 0)
        self.assertIn("ORDER 1 of 1, LIVE ACCOUNT, REAL MONEY, Angel One", text)
        for part in REL_PLAIN.split(" / "):
            self.assertIn("  " + part + "\n", text)
        self.assertIn("READY: trader-risk PASS", text)
        self.assertIn("NSE RELIANCE-EQ, symbol token 2885, product INTRADAY", text)
        self.assertIn("SmartConnect.placeOrderFullResponse", text)
        self.assertIn('"ordertype": "STOPLOSS_MARKET"', text)
        self.assertIn('"triggerprice": "1281.50"', text)
        self.assertIn("stop-loss order:", text)
        self.assertIn("target order:", text)
        self.assertIn("do NOT cancel each other", text)
        self.assertNotIn('"plan"', text)
        self.assertNotIn('"why"', text)
        self.assertIn("Allow once", text)

        code, text, _ = run(self.args("approve", "--index", "1", "--reply", "sure"))
        self.assertEqual(code, 1)
        self.assertIn("Not recorded", text)
        self.assertFalse(os.path.exists(self.state))

        code, text, _ = run(self.args("approve", "--index", "1", "--reply", "yes"))
        self.assertEqual(code, 0)
        self.assertIn("SmartConnect.placeOrderFullResponse", text)
        self.assertEqual(json.loads(text[text.index("{"):text.index("}") + 1]), entry_call())
        fp = ticket.fingerprint(reliance())
        self.assertIn("angel_exec.py place --index 1 --yes-order %s --live" % fp, text)
        self.assertIn("angel_exec.py protect --index 1 --yes-order %s --live" % fp, text)
        self.assertIn("do NOT cancel each other", text)
        code, _, err = run(self.args("approve", "--index", "1", "--reply", "yes"))
        self.assertEqual(code, 1)
        self.assertIn("APPROVED", err)

        code, text, _ = run(self.args("result", "--index", "1", "--status", "placed", "--broker-id", ORDER_ID,
                                      "--filled-qty", "117", "--filled-price", "1290.40", "--portfolio", self.pf,
                                      now="2026-11-02 10:16"))
        self.assertEqual(code, 0)
        self.assertIn("place the stop-loss and the target", text)
        st = self.state_doc()
        self.assertEqual([r["status"] for r in st["orders"]], ["approved", "placed", "filled"])
        appr, plc = st["orders"][0], st["orders"][1]
        self.assertEqual((appr["reply"], appr["kind"], appr["max_loss"], appr["date"]), ("yes", "entry", 994.5, TODAY))
        self.assertEqual(appr["at"], "2026-11-02T10:15:00+05:30")
        self.assertEqual((plc["broker_order_id"], plc["max_loss"], plc["kind"]), (ORDER_ID, 994.5, "entry"))
        self.assertEqual(appr["broker"], "angel")
        with open(self.pf) as fh:
            pf = json.load(fh)
        self.assertEqual(pf["cash"], 49023.2)
        self.assertEqual(pf["positions"][0]["shares"], 117)

        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertIn("DONE: placed", text)
        code, text, _ = run(["log", "--state", self.state, "--now", NOW])
        self.assertIn("1 placed today", text)
        self.assertIn("max loss Rs 994.50", text)

        # trader-risk counts the logged entry: a second RELIANCE buy today is a duplicate
        res = check.check([reliance()], {"budget": 200000}, state=st, now=check.parse_now(TODAY + " 10:30"))
        self.assertIn("already placed today", " ".join(res["results"][0]["reasons"]))

    def test_the_angel_subcommand_prints_the_call_and_never_runs_it(self):
        self.run_risk()
        code, _, err = run(self.args("angel", "--index", "1"))
        self.assertEqual(code, 1)
        self.assertIn("not approved yet", err)
        run(self.args("approve", "--index", "1", "--reply", "yes"))
        code, text, _ = run(self.args("angel", "--index", "1"))
        self.assertEqual(code, 0)
        self.assertIn("smart.placeOrderFullResponse(orderparams)", text)
        self.assertIn('"symboltoken": "2885"', text)
        self.assertIn("Printed only", text)
        code, _, err = run(self.args("angel", "--index", "1", "--step", "protect"))
        self.assertEqual(code, 1)
        self.assertIn("not placed yet", err)
        run(self.args("result", "--index", "1", "--status", "placed", "--broker-id", ORDER_ID))
        code, text, _ = run(self.args("angel", "--index", "1", "--step", "protect"))
        self.assertEqual(code, 0)
        self.assertIn('"variety": "STOPLOSS"', text)
        self.assertIn('"ordertype": "LIMIT"', text)
        self.assertEqual(text.count("smart.placeOrderFullResponse(orderparams)"), 2)
        self.set_cfg(broker="zerodha", paper=False)
        self.assertEqual(run(self.args("angel", "--index", "1"))[0], 1)

    def test_paper_is_a_dry_run_that_sends_nothing(self):
        self.set_cfg(broker="angel", paper=True, budget=200000)
        self.run_risk()
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertIn("DRY RUN (paper)", text)
        self.assertNotIn("angel_exec.py will call", text)
        self.assertNotIn('"tradingsymbol"', text)
        code, text, _ = run(self.args("approve", "--index", "1", "--reply", "yes"))
        self.assertEqual(code, 0)
        self.assertIn("Dry run: nothing is sent", text)
        self.assertNotIn('"tradingsymbol"', text)
        self.assertNotIn("angel_exec.py place", text)

    def test_other_brokers_get_a_ticket_only(self):
        for name in ("groww", "upstox", "kite", "zerodha"):
            self.set_cfg(broker=name, paper=False, budget=200000)
            self.run_risk()
            code, text, _ = run(self.args("show", "--index", "1"))
            self.assertIn("LIVE ACCOUNT, REAL MONEY, your broker's own app", text)
            self.assertIn("Place this one yourself", text)
            self.assertNotIn("placeOrder", text)
            code, text, _ = run(self.args("approve", "--index", "1", "--reply", "yes"))
            self.assertIn("Place it yourself", text)
            if os.path.exists(self.state):
                os.remove(self.state)

    def test_show_json_has_the_calls(self):
        self.run_risk()
        code, text, _ = run(self.args("show", "--index", "1", "--json"))
        t = json.loads(text)
        self.assertEqual((t["tool"], t["tool_input"], t["bracket"], t["max_loss"]),
                         ("angel.placeOrderFullResponse", entry_call(), True, 994.5))
        self.assertEqual([(l["name"], l["tool"], l["tool_input"]) for l in t["after_fill"]],
                         [(ticket.LEG_STOP, "angel.placeOrderFullResponse", stop_call()),
                          (ticket.LEG_TARGET, "angel.placeOrderFullResponse", target_call())])
        self.assertEqual(t["fingerprint"], ticket.fingerprint(reliance()))
        self.assertEqual((t["instrument"]["symboltoken"], t["instrument"]["lots"]), ("2885", 117))

    def test_an_order_angel_one_cannot_take_is_not_ready(self):
        with open(self.orders) as fh:
            doc = json.load(fh)
        doc["orders"][0]["qty"] = "117.5"
        with open(self.orders, "w") as fh:
            json.dump(doc, fh)
        self.run_risk()
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertEqual(code, 1)
        self.assertIn("cannot build the broker call", text)
        self.assertEqual(run(self.args("approve", "--index", "1", "--reply", "yes"))[0], 1)

    def test_flatten_by_the_close(self):
        self.run_risk()
        run(self.args("approve", "--index", "1", "--reply", "yes"))
        run(self.args("result", "--index", "1", "--status", "placed", "--broker-id", "abc",
                      "--filled-qty", "117", "--filled-price", "1290.40", "--portfolio", self.pf))
        late = "2026-11-02 15:15"
        code, text, _ = run(["flatten", "--symbol", "RELIANCE", "--orders", self.orders, "--portfolio", self.pf,
                             "--plan", PLAN_PATH, "--config", self.cfg, "--now", late])
        self.assertEqual(code, 0)
        self.assertIn("SELL 117 shares of RELIANCE, market order, good for today (flat by 15:15 IST)", text)
        self.assertIn("replaced 1 earlier proposal", text)
        self.assertIn("angel_exec.py orders", text)
        self.assertIn("15:20 IST", text)
        with open(self.orders) as fh:
            doc = json.load(fh)
        self.assertEqual(ticket.tool_input(doc["orders"][0], CFG), entry_call(transactiontype="SELL"))
        self.run_risk(kind="exit")
        code, text, _ = run(self.args("show", now=late))
        self.assertEqual(code, 0)
        self.assertIn("READY", text)
        self.assertEqual(run(self.args("approve", "--index", "1", "--reply", "yes sell 117 RELIANCE", now=late))[0], 0)
        code, _, _ = run(self.args("result", "--index", "1", "--status", "placed", "--filled-qty", "117",
                                   "--filled-price", "1296.10", "--portfolio", self.pf, now="2026-11-02 15:16"))
        self.assertEqual(code, 0)
        with open(self.pf) as fh:
            pf = json.load(fh)
        self.assertEqual((pf["cash"], pf["positions"]), (200000 + round(117 * 5.7, 2), []))
        self.assertEqual([(r["side"], r["status"]) for r in self.state_doc()["orders"] if r["status"] == "filled"],
                         [("buy", "filled"), ("sell", "filled")])
        code, _, err = run(["flatten", "--symbol", "RELIANCE", "--orders", self.orders, "--portfolio", self.pf,
                            "--now", late])
        self.assertEqual(code, 1)
        self.assertIn("nothing to flatten", err)

    def test_flatten_with_the_broker_qty(self):
        code, text, _ = run(["flatten", "--symbol", "reliance", "--qty", "117", "--orders", self.orders,
                             "--portfolio", self.none, "--plan", self.none, "--config", self.cfg, "--now", NOW])
        self.assertEqual(code, 0)
        self.assertNotIn("Check it against angel_exec.py positions", text)
        self.assertIn("flat by 15:15 IST", text)
        self.assertEqual(run(["flatten", "--symbol", "RELIANCE", "--qty", "0", "--orders", self.orders])[0], 1)

    def test_an_edited_order_is_not_ready(self):
        self.run_risk()
        with open(self.orders) as fh:
            doc = json.load(fh)
        doc["orders"][0]["qty"] = "118"
        with open(self.orders, "w") as fh:
            json.dump(doc, fh)
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertEqual(code, 1)
        self.assertIn("was not in the last risk check", text)

    def test_yesterdays_check_does_not_count(self):
        self.run_risk(date="2026-10-30")
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertIn("not today", text)

    def test_blocked_orders_are_never_ready(self):
        self.run_risk(verdict="BLOCK", reasons=["window: no new entries before 09:30"])
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertIn("BLOCKED by trader-risk: window: no new entries before 09:30", text)
        code, _, _ = run(self.args("approve", "--index", "1", "--reply", "yes"))
        self.assertEqual(code, 1)

    def test_result_needs_an_approval_and_decline_is_logged(self):
        self.run_risk()
        code, _, err = run(self.args("result", "--index", "1", "--status", "placed"))
        self.assertEqual(code, 1)
        self.assertIn("no yes recorded", err)
        code, text, _ = run(self.args("decline", "--index", "1", "--reply", "no thanks"))
        self.assertEqual(code, 0)
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertIn("DONE: declined", text)

    def test_fill_sell_relieves_the_oldest_lot(self):
        pf = {"cash": 0, "positions": [{"ticker": "ITC", "shares": 30, "lots": [
            {"id": "ITC-1", "date": "2025-01-02", "shares": 20, "cost": 8000.0},
            {"id": "ITC-2", "date": "2026-01-02", "shares": 10, "cost": 4200.0}]}]}
        with open(self.pf, "w") as fh:
            json.dump(pf, fh)
        code, text, _ = run(["fill", "--symbol", "ITC", "--side", "sell", "--qty", "25", "--price", "420",
                             "--date", TODAY, "--portfolio", self.pf, "--config", self.cfg, "--state", self.state])
        self.assertEqual(code, 0)
        self.assertIn("Rs 420", text)
        with open(self.pf) as fh:
            pf = json.load(fh)
        self.assertEqual(pf["cash"], 10500.0)
        lots = pf["positions"][0]["lots"]
        self.assertEqual([l["id"] for l in lots], ["ITC-2"])
        self.assertEqual(lots[0]["shares"], 5)
        self.assertEqual(lots[0]["cost"], 2100.0)
        self.assertEqual(self.state_doc()["orders"][-1]["status"], "filled")
        code, _, err = run(["fill", "--symbol", "ITC", "--side", "sell", "--qty", "50", "--price", "420",
                            "--portfolio", self.pf, "--config", self.cfg, "--state", self.state])
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)



class FakePyotp:
    class TOTP:
        def __init__(self, secret):
            pass

        def now(self):
            return "123456"


class FakeSmart:
    """Stands in for SmartApi.SmartConnect: records every call, sends nothing."""
    logins = []
    last = None
    filled = 117
    reject = False

    def __init__(self, api_key):
        self.api_key = api_key
        self.calls = []
        FakeSmart.last = self

    def generateSession(self, client, pin, totp):
        FakeSmart.logins.append((client, totp))
        return {"status": True, "message": "SUCCESS", "data": {"clientcode": client, "jwtToken": "Bearer not-real"}}

    def placeOrderFullResponse(self, params):
        self.calls.append(("placeOrderFullResponse", dict(params)))
        if FakeSmart.reject:
            return {"status": False, "message": "RMS:Margin Exceeds", "errorcode": "AB1007", "data": None}
        n = sum(1 for c in self.calls if c[0] == "placeOrderFullResponse")
        oid = ORDER_ID if n == 1 else ORDER_ID[:-1] + str(n)
        return {"status": True, "message": "SUCCESS", "errorcode": "",
                "data": {"script": params["tradingsymbol"], "orderid": oid, "uniqueorderid": "u-%d" % n}}

    def orderBook(self):
        self.calls.append(("orderBook", None))
        return {"status": True, "data": [{"orderid": ORDER_ID, "orderstatus": "complete",
                                          "filledshares": str(FakeSmart.filled)}]}

    def cancelOrder(self, order_id, variety):
        self.calls.append(("cancelOrder", (order_id, variety)))
        return {"status": True, "message": "SUCCESS", "data": {"orderid": order_id}}

    def position(self):
        self.calls.append(("position", None))
        return {"status": True, "data": []}


class FakeSDK:
    SmartConnect = FakeSmart


ENV = {"ANGEL_API_KEY": "key-not-a-secret", "ANGEL_CLIENT_CODE": "A12345", "ANGEL_PIN": "pin-not-a-secret",
       "ANGEL_TOTP_SECRET": "totp-not-a-secret"}
SECRETS = ("key-not-a-secret", "pin-not-a-secret", "totp-not-a-secret")


class AngelExec(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.orders = os.path.join(self.d, "orders.json")
        shutil.copy(ORDERS_PATH, self.orders)
        self.cfg = os.path.join(self.d, "config.json")
        self.risk = os.path.join(self.d, "state", "risk.json")
        self.state = os.path.join(self.d, "state", "broker.json")
        self.fp = ticket.fingerprint(reliance())
        self.set_cfg(broker="angel", paper=False, budget=200000)
        FakeSmart.logins, FakeSmart.last, FakeSmart.filled, FakeSmart.reject = [], None, 117, False
        self.saved_pyotp = sys.modules.get("pyotp", "absent")
        sys.modules["pyotp"] = FakePyotp

    def tearDown(self):
        shutil.rmtree(self.d)
        if self.saved_pyotp == "absent":
            sys.modules.pop("pyotp", None)
        else:
            sys.modules["pyotp"] = self.saved_pyotp

    def set_cfg(self, **kw):
        with open(self.cfg, "w") as fh:
            json.dump(dict(kw, scrip_master=MASTER), fh)

    def common(self):
        return ["--orders", self.orders, "--config", self.cfg, "--risk", self.risk, "--state", self.state,
                "--now", NOW]

    def risk_pass(self, verdict="PASS", reasons=()):
        os.makedirs(os.path.dirname(self.risk), exist_ok=True)
        with open(self.risk, "w") as fh:
            json.dump({"date": TODAY, "results": [{"fingerprint": self.fp, "verdict": verdict, "kind": "entry",
                                                  "reasons": list(reasons)}]}, fh)

    def tk(self, *argv):
        return run(list(argv) + self.common())

    def ex(self, cmd, *extra, env=ENV, sdk=FakeSDK):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = aexec.main([cmd] + list(extra), env=env, sdk=sdk)
        return code, out.getvalue(), err.getvalue()

    def place(self, *extra, **kw):
        return self.ex("place", "--index", "1", "--yes-order", kw.pop("fp", self.fp), *(self.common() + list(extra)), **kw)

    def protect(self, *extra, **kw):
        return self.ex("protect", "--index", "1", "--yes-order", self.fp, *(self.common() + list(extra)), **kw)

    def approve(self):
        self.risk_pass()
        self.assertEqual(self.tk("approve", "--index", "1", "--reply", "yes")[0], 0)

    def statuses(self):
        with open(self.state) as fh:
            return [r["status"] for r in json.load(fh)["orders"]]

    def test_nothing_is_sent_without_the_gates(self):
        code, _, err = self.place("--live")
        self.assertEqual(code, 1)
        self.assertIn("no risk PASS", err)
        self.assertIsNone(FakeSmart.last)
        self.risk_pass()
        code, _, err = self.place("--live")
        self.assertEqual(code, 1)
        self.assertIn("needs it approved", err)
        self.risk_pass(verdict="BLOCK", reasons=["window: closed"])
        code, _, err = self.place("--live")
        self.assertIn("BLOCKED", err)
        self.assertIsNone(FakeSmart.last)
        self.assertEqual(FakeSmart.logins, [])

    def test_a_wrong_or_stale_fingerprint_is_refused(self):
        self.approve()
        code, _, err = self.place("--live", fp="0" * 16)
        self.assertEqual(code, 1)
        self.assertIn("does not match", err)
        self.assertIsNone(FakeSmart.last)
        with open(self.orders) as fh:  # the order changed after the yes: its fingerprint moved
            doc = json.load(fh)
        doc["orders"][0]["qty"] = "118"
        with open(self.orders, "w") as fh:
            json.dump(doc, fh)
        code, _, err = self.place("--live")
        self.assertEqual(code, 1)
        self.assertIsNone(FakeSmart.last)

    def test_default_is_a_dry_run_that_never_loads_the_sdk_or_the_credentials(self):
        self.approve()
        sys.modules["pyotp"] = None  # not even pyotp is needed for a dry run
        code, text, _ = self.place(env={}, sdk=None)
        self.assertEqual(code, 0)
        self.assertIn("DRY RUN", text)
        self.assertEqual(json.loads(text[text.index("{"):text.rindex("}") + 1]), entry_call())
        self.set_cfg(broker="angel", paper=True)
        code, _, err = self.place("--live")
        self.assertEqual(code, 1)
        self.assertIn('"paper" is true', err)
        self.assertIsNone(FakeSmart.last)
        self.set_cfg(broker="angel", paper=False)
        code, text, _ = self.place()
        self.assertIn("DRY RUN", text)
        self.assertIsNone(FakeSmart.last)
        self.assertEqual(self.statuses(), ["approved"])

    def test_live_place_sends_one_order_and_records_it_as_sent(self):
        self.approve()
        code, text, _ = self.place("--live")
        self.assertEqual(code, 0)
        self.assertEqual(FakeSmart.logins, [("A12345", "123456")])
        self.assertEqual(FakeSmart.last.api_key, "key-not-a-secret")
        self.assertEqual(FakeSmart.last.calls, [("placeOrderFullResponse", entry_call())])
        self.assertIn(ORDER_ID, text)
        for s in SECRETS:
            self.assertNotIn(s, text)
        self.assertEqual(self.statuses(), ["approved", "sent"])
        # Angel One has no idempotency key, so the same ticket cannot be sent twice
        FakeSmart.last = None
        code, _, err = self.place("--live")
        self.assertEqual(code, 1)
        self.assertIn("needs it approved", err)
        self.assertIsNone(FakeSmart.last)
        # the result carries the broker id forward
        code, _, _ = self.tk("result", "--index", "1", "--status", "placed", "--filled-qty", "117",
                             "--filled-price", "1290.40", "--portfolio", os.path.join(self.d, "pf.json"))
        self.assertEqual(code, 0)
        with open(self.state) as fh:
            recs = json.load(fh)["orders"]
        self.assertEqual((recs[-2]["status"], recs[-2]["broker_order_id"]), ("placed", ORDER_ID))

    def test_a_rejected_order_is_recorded_as_failed_and_not_retried(self):
        self.approve()
        FakeSmart.reject = True
        code, _, err = self.place("--live")
        self.assertEqual(code, 1)
        self.assertIn("RMS:Margin Exceeds", err)
        self.assertIn("AB1007", err)
        self.assertEqual(self.statuses(), ["approved", "failed"])
        FakeSmart.reject = False
        FakeSmart.last = None
        self.assertEqual(self.place("--live")[0], 1)
        self.assertIsNone(FakeSmart.last)

    def test_missing_credentials_or_sdk_are_a_clear_message_and_a_secret_never_prints(self):
        self.approve()
        code, _, err = self.place("--live", env={})
        self.assertEqual(code, 1)
        for n in aexec.ENV_NAMES:
            self.assertIn(n, err)
        self.assertIsNone(FakeSmart.last)
        saved = sys.modules.get("SmartApi", "absent")
        sys.modules["SmartApi"] = None  # makes "import SmartApi" raise ImportError
        try:
            code, _, err = self.place("--live", sdk=None)
        finally:
            if saved == "absent":
                del sys.modules["SmartApi"]
            else:
                sys.modules["SmartApi"] = saved
        self.assertEqual(code, 1)
        self.assertIn("pip install smartapi-python pyotp", err)
        for s in SECRETS:
            self.assertNotIn(s, err)
        sys.modules["pyotp"] = None
        code, _, err = self.place("--live")
        self.assertEqual(code, 1)
        self.assertIn("pip install pyotp", err)

    def test_a_refused_login_prints_the_reason_and_no_secret(self):
        class Refuse(FakeSmart):
            def generateSession(self, client, pin, totp):
                return {"status": False, "message": "Invalid Token", "errorcode": "AB1050", "data": None}

        class RefuseSDK:
            SmartConnect = Refuse
        self.approve()
        code, _, err = self.place("--live", sdk=RefuseSDK)
        self.assertEqual(code, 1)
        self.assertIn("login was refused: Invalid Token", err)
        for s in SECRETS:
            self.assertNotIn(s, err)
        self.assertEqual(Refuse.last.calls, [])
        self.assertEqual(self.statuses(), ["approved"])

    def test_another_broker_is_refused(self):
        self.approve()
        self.set_cfg(broker="groww", paper=False)
        code, _, err = self.place("--live")
        self.assertEqual(code, 1)
        self.assertIn("not angel", err)

    def test_protect_places_a_stop_and_a_target_sized_to_the_fill_and_only_once(self):
        self.approve()
        code, _, err = self.protect("--live")
        self.assertEqual(code, 1)
        self.assertIn("approved", err)  # the entry was not sent yet
        self.assertEqual(self.place("--live")[0], 0)
        # a dry run needs no broker at all and shows both legs
        sys.modules["pyotp"] = None
        code, text, _ = self.protect(env={}, sdk=None)
        self.assertEqual(code, 0)
        self.assertIn("DRY RUN", text)
        self.assertIn("(stop-loss order)", text)
        self.assertIn("(target order)", text)
        sys.modules["pyotp"] = FakePyotp
        # nothing filled yet: no legs
        FakeSmart.filled = 0
        code, _, err = self.protect("--live")
        self.assertEqual(code, 1)
        self.assertIn("no filled quantity", err)
        self.assertEqual([c[0] for c in FakeSmart.last.calls], ["orderBook"])
        # a partial fill sizes both legs to what filled
        FakeSmart.filled = 60
        code, text, _ = self.protect("--live")
        self.assertEqual(code, 0)
        self.assertEqual(FakeSmart.last.calls, [("orderBook", None), ("placeOrderFullResponse", stop_call("60")),
                                                ("placeOrderFullResponse", target_call("60"))])
        self.assertIn("SEPARATE orders", text)
        self.assertIn("angel_exec.py cancel --order-id %s --variety STOPLOSS --live" % ORDER_ID, text)
        self.assertIn("--variety NORMAL --live", text)
        self.assertEqual(self.statuses()[-1], "protected")
        FakeSmart.last = None
        code, _, err = self.protect("--live")  # one protect per ticket
        self.assertEqual(code, 1)
        self.assertIsNone(FakeSmart.last)

    def test_a_rejected_leg_is_reported_loudly(self):
        self.approve()
        self.place("--live")

        class SecondRejected(FakeSmart):
            def placeOrderFullResponse(self, params):
                n = sum(1 for c in self.calls if c[0] == "placeOrderFullResponse")
                if n >= 1:
                    self.calls.append(("placeOrderFullResponse", dict(params)))
                    return {"status": False, "message": "Trigger price invalid", "errorcode": "AB1010", "data": None}
                return super().placeOrderFullResponse(params)

        class SDK2:
            SmartConnect = SecondRejected
        code, text, err = self.protect("--live", sdk=SDK2)
        self.assertEqual(code, 1)
        self.assertIn("target order was not accepted: Trigger price invalid", err)
        self.assertIn("only partly", err)
        self.assertEqual(self.statuses()[-1], "protected")

    def test_cancel_orders_and_positions(self):
        code, text, _ = self.ex("cancel", "--order-id", ORDER_ID, "--variety", "STOPLOSS", "--config", self.cfg)
        self.assertIn("DRY RUN", text)
        self.assertIsNone(FakeSmart.last)
        code, text, _ = self.ex("cancel", "--order-id", ORDER_ID, "--variety", "STOPLOSS", "--config", self.cfg,
                                "--live")
        self.assertEqual(code, 0)
        self.assertEqual(FakeSmart.last.calls, [("cancelOrder", (ORDER_ID, "STOPLOSS"))])
        self.set_cfg(broker="angel", paper=True)
        code, _, err = self.ex("cancel", "--order-id", "x", "--variety", "NORMAL", "--config", self.cfg, "--live")
        self.assertEqual(code, 1)
        self.assertEqual(self.ex("orders")[0], 0)
        self.assertEqual(FakeSmart.last.calls, [("orderBook", None)])
        code, text, _ = self.ex("positions")
        self.assertEqual(code, 0)
        self.assertEqual(FakeSmart.last.calls, [("position", None)])

    def test_the_master_download_saves_the_file(self):
        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                with open(MASTER, "rb") as fh:
                    return fh.read()
        real = aexec.urllib.request.urlopen
        aexec.urllib.request.urlopen = lambda req, timeout=None: Resp()
        try:
            out = os.path.join(self.d, "state", "master.json")
            code, text, _ = self.ex("master", "--out", out)
        finally:
            aexec.urllib.request.urlopen = real
        self.assertEqual(code, 0)
        self.assertIn("Saved 16 instruments", text)
        self.assertEqual(ticket.resolve(reliance(), {"scrip_master": out})["symboltoken"], "2885")

    def test_the_two_scripts_never_read_a_key_file_or_print_a_key(self):
        for name in ("ticket.py", "angel_exec.py"):
            with open(os.path.join(ROOT, "trader-broker", name), encoding="utf-8") as fh:
                src = fh.read()
            self.assertNotIn("open(\".env", src)
            self.assertNotIn("print(key", src)
            self.assertNotIn("print(pin", src)
            self.assertNotIn("roww", src, name)
        with open(os.path.join(ROOT, "trader-broker", "ticket.py"), encoding="utf-8") as fh:
            self.assertNotIn("os.environ", fh.read().replace('os.environ[\\"ANGEL', ""))


if __name__ == "__main__":
    unittest.main()
