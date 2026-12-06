"""Angel brokerage-calculator comparison (webapp/research/charges_check.py), against a stub client. No network."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "webapp", "backend"))
sys.path.insert(0, os.path.join(ROOT, "webapp", "research"))

import charges_check as C  # noqa: E402

PRICE, QTY = 800.0, 25
V = PRICE * QTY                      # Rs 20,000 each way
TOKENS = {"SBIN": "3045"}


def node(name, amount, kids=None):
    return {"name": name, "amount": amount, "msg": "", "breakup": kids or []}


def reply(scale=None, brokerage=0.0, total=99.0, value=2 * V):
    """An Angel-shaped answer built from the model's own numbers, optionally with one line scaled."""
    mine = C.model_lines(V, brokerage)
    scale = scale or {}
    g = lambda k: round(mine[k] * scale.get(k, 1.0), 4)
    return {"status": True, "message": "SUCCESS", "errorcode": "", "data": {"summary": {
        "total_charges": total, "trade_value": value, "breakup": [
            node("Angel One Brokerage", brokerage),
            node("External Charges", 0, [node("Exchange Transaction Charges", g("Exchange Transaction Charges")),
                                         node("Stamp Duty", g("Stamp Duty")), node("SEBI Fees", g("SEBI Fees"))]),
            node("Taxes", 0, [node("Security Transaction Tax", g("Security Transaction Tax")), node("GST", g("GST"))])]}}}


class Client:
    def __init__(self, resp):
        self.resp, self.sent = resp, []

    def estimateCharges(self, params):
        self.sent.append(params)
        return self.resp


class Reading(unittest.TestCase):
    def test_nested_breakup_is_flattened(self):
        got = C.parse(reply())
        self.assertEqual(set(got["lines"]), {"Angel One Brokerage", *C.LINES})
        self.assertEqual(got["trade_value"], 2 * V)

    def test_a_failed_or_odd_reply_is_an_error_not_a_guess(self):
        for bad in ({"status": "false", "message": "nope", "errorcode": "AB1"}, {"status": True, "data": {}}, None,
                    {"status": True, "data": {"summary": {"total_charges": 1, "trade_value": 2, "breakup": []}}}):
            with self.assertRaises(C.ChargesError):
                C.parse(bad)


class Comparing(unittest.TestCase):
    def test_a_matching_answer_matches_every_statutory_line(self):
        cmp = C.compare(C.parse(reply()))
        self.assertTrue(cmp["all_match"], cmp)
        self.assertEqual([r["verdict"] for r in cmp["rows"]], ["MATCH"] * 5)

    def test_a_different_rate_is_flagged_on_that_line_only(self):
        cmp = C.compare(C.parse(reply(scale={"Exchange Transaction Charges": 1.10})))     # 10% off: the old 0.00297 vs 0.00307 kind of gap
        by = {r["line"]: r["verdict"] for r in cmp["rows"]}
        self.assertEqual(by["Exchange Transaction Charges"], "DIFFERENT")
        self.assertEqual(by["Security Transaction Tax"], "MATCH")
        self.assertFalse(cmp["all_match"])

    def test_a_missing_line_is_missing_not_a_match(self):
        r = reply()
        r["data"]["summary"]["breakup"][2]["breakup"] = [r["data"]["summary"]["breakup"][2]["breakup"][0]]    # drop GST
        cmp = C.compare(C.parse(r))
        self.assertEqual({x["line"]: x["verdict"] for x in cmp["rows"]}["GST"], "MISSING")
        self.assertFalse(cmp["all_match"])

    def test_another_brokerage_does_not_cause_a_gst_mismatch(self):
        cmp = C.compare(C.parse(reply(brokerage=40.0)))          # GST on Angel's own brokerage is part of Angel's GST
        self.assertTrue(cmp["all_match"], cmp)
        self.assertEqual(cmp["brokerage"], 40.0)

    def test_paise_rounding_is_tolerated(self):
        r = reply()
        r["data"]["summary"]["breakup"][2]["breakup"][0]["amount"] += 0.03     # STT off by 3 paise
        self.assertTrue(C.compare(C.parse(r))["all_match"])


class Asking(unittest.TestCase):
    def test_the_request_is_a_buy_and_a_sell_in_the_documented_shape(self):
        c = Client(reply())
        C.estimate(c, "sbin", PRICE, QTY, "DELIVERY", TOKENS)
        buy, sell = c.sent[0]["orders"]
        self.assertEqual((buy["transaction_type"], sell["transaction_type"]), ("BUY", "SELL"))
        for o in (buy, sell):
            self.assertEqual((o["exchange"], o["symbol_name"], o["token"], o["product_type"]), ("NSE", "SBIN-EQ", "3045", "DELIVERY"))
            self.assertEqual((o["quantity"], o["price"]), ("25", "800.0"))

    def test_bad_input_and_unknown_symbols_are_stated_errors(self):
        for args in (("NOPE", PRICE, QTY), ("SBIN", 0, QTY), ("SBIN", PRICE, 0)):
            with self.assertRaises(C.ChargesError):
                C.estimate(Client(reply()), args[0], args[1], args[2], "DELIVERY", TOKENS)

    def test_an_sdk_error_is_scrubbed(self):
        class Boom:
            def estimateCharges(self, p):
                raise RuntimeError("bad token " + "A" * 40)
        with self.assertRaises(C.ChargesError) as cm:
            C.estimate(Boom(), "SBIN", PRICE, QTY, "DELIVERY", TOKENS)
        self.assertNotIn("A" * 30, str(cm.exception))

    def test_it_only_calls_the_calculator(self):
        with open(os.path.join(ROOT, "webapp", "research", "charges_check.py"), encoding="utf-8") as fh:
            code = fh.read()
        for forbidden in ("placeOrder", "modifyOrder", "cancelOrder", "gttCreateRule", "convertPosition"):
            self.assertNotIn(forbidden, code)
        self.assertEqual(code.count("client.estimateCharges("), 1)


if __name__ == "__main__":
    unittest.main()
