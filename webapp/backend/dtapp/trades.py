"""Active trades are entered by the user. Prices come from the market provider; nothing is inferred as a fill."""
import json

from . import legacy
from .clock import iso, to_ist


def monitor(store, market, s, now):
    """Refresh every open trade: latest price, distance to stop and target, P&L, alerts. Returns the views."""
    out = []
    for t in store.q("SELECT * FROM trades WHERE status='open' ORDER BY id"):
        res = market.intraday(t["symbol"], now)
        v = dict(t, price=None, data_status=res["status"], source=res["source"], error=res.get("error"),
                 as_of=iso(res["as_of"]) if res["as_of"] else None, pnl=None, pnl_pct=None, to_stop_pct=None,
                 to_target_pct=None, warnings=[])
        bars = [b for b in (res["chart"] or {}).get("bars", []) if b["t"] % 300 == 0 and b["t"] + 300 <= int(to_ist(now).timestamp())]
        if res["status"] in ("STALE", "UNAVAILABLE") or not bars:
            v["warnings"].append("price data %s: do not rely on this row (%s)" % (res["status"], res.get("error") or "last data %s" % v["as_of"]))
            if res["status"] == "UNAVAILABLE":
                store.add_alert("stale:%d:%s" % (t["id"], to_ist(now).strftime("%Y-%m-%d%H")), "warn", t["symbol"], "data",
                                "%s: price feed unavailable, stop/target not being watched" % t["symbol"], iso(now))
        if bars:
            px = bars[-1]["c"]
            v["price"] = px
            v["pnl"] = round((px - t["entry_price"]) * t["qty"], 2)
            v["pnl_pct"] = round(100.0 * (px / t["entry_price"] - 1), 2)
            if t["stop"]:
                v["to_stop_pct"] = round(100.0 * (px / t["stop"] - 1), 2)
                if px <= t["stop"] and res["status"] in ("DELAYED", "LIVE", "DEMO"):
                    store.add_alert("stop:%d" % t["id"], "high", t["symbol"], "stop",
                                    "%s last bar close Rs %.2f is at or under your stop Rs %.2f (%s data as of %s). "
                                    "This is a price alert, not a confirmed fill." % (t["symbol"], px, t["stop"], res["status"], v["as_of"]), iso(now))
            if t["target"]:
                v["to_target_pct"] = round(100.0 * (t["target"] / px - 1), 2)
                if px >= t["target"] and res["status"] in ("DELAYED", "LIVE", "DEMO"):
                    store.add_alert("target:%d" % t["id"], "info", t["symbol"], "target",
                                    "%s last bar close Rs %.2f reached your target Rs %.2f (%s data as of %s). Not a confirmed fill."
                                    % (t["symbol"], px, t["target"], res["status"], v["as_of"]), iso(now))
        v["news"] = news_for(store, t["symbol"])
        out.append(v)
    return out


def news_for(store, symbol, limit=5):
    from .newsflow import item_view
    rows = store.q("SELECT * FROM news_items WHERE symbols LIKE ? ORDER BY priority, published_at DESC LIMIT ?",
                   ('%"' + symbol + '"%', limit))
    return [item_view(store, r) for r in rows]


def validate_trade(doc):
    """Validate user input for POST /api/trades. Raises ValueError."""
    if not isinstance(doc, dict) or set(doc) - {"symbol", "entry_price", "qty", "stop", "target", "note", "opened_at"}:
        raise ValueError("unexpected fields")
    sym = str(doc.get("symbol", "")).strip().upper()
    if not sym or len(sym) > 20 or not sym.replace("&", "").replace("-", "").isalnum():
        raise ValueError("symbol must be an NSE symbol such as RELIANCE or M&M")

    def num(k, required=False):
        v = doc.get(k)
        if v in (None, ""):
            if required:
                raise ValueError("%s is required" % k)
            return None
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise ValueError("%s must be a number" % k)
        if not (0 < f < 10_000_000):
            raise ValueError("%s must be a positive number" % k)
        return f
    entry, stop, target = num("entry_price", True), num("stop"), num("target")
    try:
        qty = int(doc.get("qty"))
    except (TypeError, ValueError):
        raise ValueError("qty must be a whole number")
    if not 0 < qty <= 1_000_000:
        raise ValueError("qty must be a positive whole number")
    if stop is not None and stop >= entry:
        raise ValueError("stop must be under the entry for a long trade")
    if target is not None and target <= entry:
        raise ValueError("target must be above the entry for a long trade")
    from .safety import clean_text
    return {"symbol": sym, "entry_price": entry, "qty": qty, "stop": stop, "target": target,
            "note": clean_text(doc.get("note"), 200), "opened_at": clean_text(doc.get("opened_at"), 40) or None}
