"""Check the research cost model against Angel One's own charge estimate (READ ONLY: it computes, it places nothing).

Angel's Brokerage Calculator (`estimateCharges`) returns the charges for a buy and a sell: brokerage, exchange transaction
charges, stamp duty, SEBI fees, STT and GST. Brokerage and the demat (DP) fee are specific to a broker (you trade on
Zerodha; Angel's figures for those are Angel's), but the statutory and exchange lines are the same at every broker, so
those are compared with webapp/research/india_costs.json, whose rates came from search results and had conflicts.

This changes no rate and no signal: it prints a comparison and says which lines match. DELIVERY compares with india_costs.json and INTRADAY with
india_costs_intraday.json (STT on the sell only, lower stamp duty).

    python charges_check.py SBIN --price 800 --qty 25 [--product INTRADAY]     # run from webapp/research, ANGEL_* in the environment"""
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))

from dtapp import angel_market as am  # noqa: E402
from dtapp import legacy  # noqa: E402
from dtapp import options as opt  # noqa: E402

TOLERANCE_PCT = 1.0          # a line within 1% of the model (or Rs 0.05) counts as a match: Angel rounds to paise
TOLERANCE_INR = 0.05
LINES = ("Exchange Transaction Charges", "Stamp Duty", "SEBI Fees", "Security Transaction Tax", "GST")


class ChargesError(Exception):
    pass


def model():
    """The research cost module (webapp/research/india_costs.py, not a package)."""
    path = os.path.join(legacy.ROOT, "webapp", "research", "india_costs.py")
    spec = importlib.util.spec_from_file_location("india_costs_check", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def flatten(breakup, out=None):
    """Angel's nested breakup [{name, amount, breakup: [...]}] -> {name: amount}, summing a name that appears twice."""
    out = {} if out is None else out
    for b in breakup if isinstance(breakup, list) else []:
        if not isinstance(b, dict):
            continue
        name, amt = str(b.get("name") or ""), opt.num(b.get("amount"))
        if name and amt is not None and not b.get("breakup"):
            out[name] = round(out.get(name, 0.0) + amt, 6)
        flatten(b.get("breakup"), out)
    return out


def parse(resp):
    """estimateCharges reply -> {lines: {name: amount}, total, trade_value}. Raises ChargesError on an unreadable shape."""
    if opt.failed(resp):
        raise ChargesError("Angel said: %s" % str(resp.get("message") or resp.get("errorcode") or "no reason")[:120])
    summ = ((resp or {}).get("data") or {}).get("summary") if isinstance(resp, dict) else None
    if not isinstance(summ, dict):
        raise ChargesError("the reply had no data.summary")
    lines = flatten(summ.get("breakup"))
    total, value = opt.num(summ.get("total_charges")), opt.num(summ.get("trade_value"))
    if not lines or total is None or value is None:
        raise ChargesError("the summary had no readable breakup, total or trade value")
    return {"lines": lines, "total": total, "trade_value": value}


def model_lines(value, brokerage, rates=None, product="DELIVERY"):
    """The research model's round-trip charges in Angel's line names, for a buy then a sell of `value` rupees.
    GST is applied to the brokerage Angel actually charged, so a different brokerage cannot show up as a GST mismatch.
    INTRADAY uses india_costs_intraday.json: STT on the sell only and a lower stamp duty."""
    intraday = product == "INTRADAY"
    r = rates or (model().INTRADAY if intraday else model().RATES)
    exch = 2 * value * r["exchange_txn_pct_per_side"] / 100.0
    sebi = 2 * value * r["sebi_pct_per_side"] / 100.0
    stt = value * (r["stt_sell_pct"] if intraday else r["stt_buy_pct"] + r["stt_sell_pct"]) / 100.0
    return {"Exchange Transaction Charges": exch, "Stamp Duty": value * r["stamp_duty_buy_pct"] / 100.0,
            "SEBI Fees": sebi, "Security Transaction Tax": stt,
            "GST": r["gst_pct"] / 100.0 * (brokerage + exch + sebi)}


def compare(angel, rates=None, product="DELIVERY"):
    """-> {rows: [{line, angel, model, diff, verdict}], all_match, brokerage, note}. verdict: MATCH, DIFFERENT or MISSING."""
    value = angel["trade_value"] / 2.0          # the summary covers the buy AND the sell, so each side is half
    brokerage = sum(v for k, v in angel["lines"].items() if "brokerage" in k.lower())
    mine = model_lines(value, brokerage, rates, product)
    rows = []
    for name in LINES:
        a, m = angel["lines"].get(name), mine[name]
        if a is None:
            rows.append({"line": name, "angel": None, "model": round(m, 4), "diff": None, "verdict": "MISSING"})
            continue
        diff = a - m
        ok = abs(diff) <= TOLERANCE_INR or (m and abs(diff) / abs(m) * 100.0 <= TOLERANCE_PCT)
        rows.append({"line": name, "angel": round(a, 4), "model": round(m, 4), "diff": round(diff, 4), "verdict": "MATCH" if ok else "DIFFERENT"})
    return {"rows": rows, "all_match": all(r["verdict"] == "MATCH" for r in rows), "brokerage": round(brokerage, 4),
            "note": "Brokerage and the demat fee are broker-specific and not compared. Angel's total (%s) includes Angel's brokerage." % angel["total"]}


def orders(sym, token, price, qty, product):
    row = {"product_type": product, "quantity": str(int(qty)), "price": str(price), "exchange": "NSE",
           "symbol_name": "%s-EQ" % sym.upper(), "token": str(token)}
    return {"orders": [dict(row, transaction_type="BUY"), dict(row, transaction_type="SELL")]}


def estimate(client, sym, price, qty, product="DELIVERY", tokens=None):
    """Ask Angel for the charges on buying then selling `qty` shares at `price`. -> parsed reply."""
    if tokens is None:
        with open(opt.MASTER, encoding="utf-8") as fh:
            tokens = am.eq_tokens(json.load(fh))
    tok = tokens.get(sym.upper())
    if not tok:
        raise ChargesError("%s is not in the scrip master as an NSE -EQ stock" % sym)
    if price <= 0 or qty <= 0:
        raise ChargesError("price and quantity must be positive")
    try:
        resp = client.estimateCharges(orders(sym, tok, price, qty, product))
    except Exception as e:
        import re
        raise ChargesError("Angel call failed: %s" % re.sub(r"[A-Za-z0-9_\-]{24,}", "***", str(e))[:160])
    return parse(resp)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="charges_check.py", description=__doc__.split("\n")[0])
    ap.add_argument("symbol")
    ap.add_argument("--price", type=float, required=True)
    ap.add_argument("--qty", type=int, required=True)
    ap.add_argument("--product", default="DELIVERY", choices=["DELIVERY", "INTRADAY"])
    a = ap.parse_args(argv)
    if not opt.configured():
        print("Set ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_PIN, ANGEL_TOTP_SECRET in webapp/.env (values only there, never in chat).")
        return 1
    try:
        got = estimate(opt.connect(), a.symbol, a.price, a.qty, a.product)
    except (ChargesError, opt.OptionsError) as e:
        print("FAILED:", e)
        return 1
    print("Angel's charges for buying then selling %d x %s at Rs %.2f (%s), trade value Rs %.2f each way:" % (a.qty, a.symbol.upper(), a.price, a.product, got["trade_value"] / 2.0))
    for k, v in got["lines"].items():
        print("  %-32s Rs %10.4f" % (k, v))
    print("  %-32s Rs %10.4f" % ("TOTAL", got["total"]))
    cmp = compare(got, product=a.product)
    print("\nAgainst webapp/research/%s (statutory lines only):" % ("india_costs_intraday.json" if a.product == "INTRADAY" else "india_costs.json"))
    for r in cmp["rows"]:
        print("  %-32s Angel %s  model %s  %s" % (r["line"], r["angel"], r["model"], r["verdict"]))
    print(cmp["note"])
    print("RESULT:", "every statutory line matches the model" if cmp["all_match"] else "at least one line differs: review the cost file")
    return 0


if __name__ == "__main__":
    sys.exit(main())
