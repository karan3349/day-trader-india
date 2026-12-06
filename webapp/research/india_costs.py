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


# ------------------------------------------------------------------ intraday (MIS): same-day buy then sell
with open(os.path.join(HERE, "india_costs_intraday.json"), encoding="utf-8") as _fh2:
    INTRADAY = json.load(_fh2)


def round_trip_inr_intraday(value, rates=None):
    """Charges in rupees for buying and selling `value` rupees of stock the same day (before slippage): brokerage per order is
    the lower of a percentage and a cap, STT on the sell only, stamp duty on the buy only, no demat charge."""
    r = rates or INTRADAY
    brokerage = 2 * min(value * r["brokerage_pct_per_order"] / 100.0, r["brokerage_cap_inr_per_order"])
    exch = 2 * value * r["exchange_txn_pct_per_side"] / 100.0
    sebi = 2 * value * r["sebi_pct_per_side"] / 100.0
    gst = r["gst_pct"] / 100.0 * (brokerage + exch + sebi)
    return brokerage + value * r["stt_sell_pct"] / 100.0 + value * r["stamp_duty_buy_pct"] / 100.0 + exch + sebi + gst


def round_trip_pct_intraday(value, slippage_pct_per_side=None, rates=None):
    """Total same-day round-trip cost as a percent of the trade value, including slippage on both sides."""
    r = rates or INTRADAY
    slip = r["slippage_pct_per_side_default"] if slippage_pct_per_side is None else slippage_pct_per_side
    return 100.0 * round_trip_inr_intraday(value, r) / value + 2 * slip
