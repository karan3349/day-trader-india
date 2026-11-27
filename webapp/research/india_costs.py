"""Indian equity delivery cost model for the research studies. Rates live in india_costs.json (with sources and the date they
were checked); this file only does the arithmetic. Replaces the flat 0.2% used by the earlier studies."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "india_costs.json"), encoding="utf-8") as _fh:
    RATES = json.load(_fh)


def round_trip_inr(value, rates=None):
    """Statutory and broker charges in rupees for buying and then selling `value` rupees of stock (before slippage)."""
    r = rates or RATES
    buy = value * (r["stt_buy_pct"] + r["stamp_duty_buy_pct"] + r["exchange_txn_pct_per_side"] + r["sebi_pct_per_side"]) / 100.0
    sell = value * (r["stt_sell_pct"] + r["exchange_txn_pct_per_side"] + r["sebi_pct_per_side"]) / 100.0
    brokerage = 2 * r["brokerage_per_order_inr"]
    gst = r["gst_pct"] / 100.0 * (brokerage + value * 2 * (r["exchange_txn_pct_per_side"] + r["sebi_pct_per_side"]) / 100.0)
    return buy + sell + brokerage + gst + r["dp_charge_per_sell_inr"]


def round_trip_pct(value, slippage_pct_per_side=None, rates=None):
    """Total round-trip cost as a percent of the trade value, including slippage on both sides."""
    r = rates or RATES
    slip = r["slippage_pct_per_side_default"] if slippage_pct_per_side is None else slippage_pct_per_side
    return 100.0 * round_trip_inr(value, r) / value + 2 * slip
