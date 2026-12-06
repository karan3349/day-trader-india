"""The live panel (READ ONLY): up to 10 symbols, fast quotes, opening-range levels and a 5-minute chart view.

Which symbols: your open trades first, then candidates, the latest ORB scan hits, discovery ideas and the watchlist.
Prices: the Angel provider's batch quotes (one request for all 10, at most every TICK_OPEN seconds while the market is
open). Other providers have no quote call, so the price is the close of the last CLOSED 5-minute bar, labelled as such.

Honesty rules kept here:
  * every price carries its own time and age; LIVE only when the provider's effective kind is real-time, otherwise
    DELAYED, STALE past the age limit, CLOSED outside market hours, DEMO in demo mode.
  * a price above the range high is NOT a breakout: the rule needs a 5-minute bar to CLOSE above it. `breakout` says
    which of the two it is.
  * the chart shows closed bars only, so a demo replay never leaks the rest of the day.
"""
import datetime
import json
import threading
import time

from . import clock
from .clock import IST, to_ist

MAX_SYMBOLS = 10
TICK_OPEN = 3.0          # seconds between quote batches while open (Angel allows 1 request a second, 50 symbols each)
TICK_IDLE = 30.0         # market closed, or no quote call: nothing changes faster than this
LEVELS_TTL = 60          # seconds the opening range, VWAP and sparkline are reused (the 5-minute chart is cached 60 s too)
SPARK = 40
HEALTH_EVERY = 300       # seconds between feed-health checks run by the web process itself (LIVE needs a passing one)
OR_BARS = 3              # 15-minute opening range = the first three 5-minute bars
STEP = 300
NOTE = "A price above the range high is not a signal: the rule needs a 5-minute bar to CLOSE above it."
ROLE_ORDER = ("trade", "candidate", "orb", "pick", "watch", "liquid")
LIQUID = ("RELIANCE", "HDFCBANK", "ICICIBANK", "SBIN", "INFY", "TCS", "BHARTIARTL", "AXISBANK", "LT", "ITC")


# ------------------------------------------------------------------ which symbols
def pick_symbols(app, n=MAX_SYMBOLS):
    """-> [(symbol, role)], at most n, no repeats, in priority order."""
    out, seen = [], set()

    def add(sym, role):
        sym = str(sym or "").upper().strip()
        if sym and sym not in seen and len(out) < n:
            seen.add(sym)
            out.append((sym, role))
    for s in app.trade_symbols():
        add(s, "trade")
    for c in app.candidates():
        if c.get("state") != "NO TRADE":
            add(c.get("symbol"), "candidate")
    run = app.store.one("SELECT id FROM scan_runs WHERE kind='orb' ORDER BY id DESC LIMIT 1")
    if run:
        for h in app.store.q("SELECT symbol FROM scan_hits WHERE run_id=?", (run["id"],)):
            add(h["symbol"], "orb")
    for s in app.discovered_symbols():
        add(s, "pick")
    for c in app.candidates():
        add(c.get("symbol"), "candidate")
    for s in app.watch_symbols():
        add(s, "watch")
    if not app.settings.demo:              # still short of n: the most liquid F&O stocks, labelled as filler, never as ideas
        for s in LIQUID:
            add(s, "liquid")
    return out


# ------------------------------------------------------------------ levels from the 5-minute chart (pure)
def _day(t):
    return datetime.datetime.fromtimestamp(t, IST).date()


def closed_bars(chart, now):
    now_ts = int(to_ist(now).timestamp())
    return [b for b in (chart or {}).get("bars", []) if b["t"] % STEP == 0 and b["t"] + STEP <= now_ts]


def levels(chart, now):
    """Opening range, VWAP, day range and a sparkline from CLOSED bars of today's session. Missing pieces are None."""
    today = to_ist(now).date()
    bars = closed_bars(chart, now)
    day = [b for b in bars if _day(b["t"]) == today]
    out = {"prev_close": (chart or {}).get("prev_close"), "or_high": None, "or_low": None, "or_mid": None, "vwap": None,
           "open": None, "high": None, "low": None, "last_close": None, "last_bar_end": None, "volume": None, "spark": []}
    if not day:
        if bars:                                   # before today's first bar closes: show the previous session's end
            out["last_close"], out["last_bar_end"] = bars[-1]["c"], bars[-1]["t"] + STEP
        return out
    first = day[:OR_BARS]
    if len(first) == OR_BARS and first[-1]["t"] - first[0]["t"] == STEP * (OR_BARS - 1):
        hi, lo = max(b["h"] for b in first), min(b["l"] for b in first)
        out.update(or_high=hi, or_low=lo, or_mid=round((hi + lo) / 2.0, 4))
    vol = sum(b["v"] for b in day)
    if vol:
        out["vwap"] = round(sum((b["h"] + b["l"] + b["c"]) / 3.0 * b["v"] for b in day) / vol, 4)
    out.update(open=day[0]["o"], high=max(b["h"] for b in day), low=min(b["l"] for b in day), volume=vol,
               last_close=day[-1]["c"], last_bar_end=day[-1]["t"] + STEP, spark=[b["c"] for b in day[-SPARK:]])
    return out


def breakout(lv, price):
    """closed_above: the last closed bar closed over the range high (the rule's trigger condition).
    above_wait_close: only the live price is over it. inside / below: under the high / under the low. None: no range yet."""
    hi, lo = lv.get("or_high"), lv.get("or_low")
    if hi is None:
        return None
    if lv.get("last_close") is not None and lv["last_close"] > hi:
        return "closed_above"
    if price is not None and price > hi:
        return "above_wait_close"
    if price is not None and lo is not None and price < lo:
        return "below"
    return "inside"


# ------------------------------------------------------------------ one row
def label(phase, demo, kind, age_s, max_age_min):
    if demo:
        return "DEMO"
    if age_s is None:
        return "UNAVAILABLE"
    if phase != "open":
        return "CLOSED"
    if age_s > max_age_min * 60:
        return "STALE"
    return "LIVE" if kind == "realtime" else "DELAYED"


def make_row(sym, role, quote, lv, now, phase, demo, kind, max_age_min, trades=()):
    now = to_ist(now)
    price = when = None
    source = None
    if quote and quote.get("ltp") is not None:
        price, when, source = quote["ltp"], quote.get("feed_time"), "quote"
    elif lv.get("last_close") is not None:
        price, source = lv["last_close"], "5m bar close"
        when = datetime.datetime.fromtimestamp(lv["last_bar_end"], IST)
    age = max((now - to_ist(when)).total_seconds(), 0.0) if when else None
    prev = lv.get("prev_close")
    chg = round(100.0 * (price / prev - 1), 2) if price is not None and prev else None
    row = {"symbol": sym, "role": role, "ltp": price, "prev_close": prev, "change_pct": chg, "source": source,
           "price_time": clock.iso(when) if when else None, "age_s": round(age, 1) if age is not None else None,
           "status": label(phase, demo, kind, age, max_age_min),
           "bid": (quote or {}).get("bid"), "ask": (quote or {}).get("ask"),
           "volume": (quote or {}).get("volume") or lv.get("volume"),
           "open": lv.get("open"), "high": lv.get("high"), "low": lv.get("low"),
           "or_high": lv.get("or_high"), "or_low": lv.get("or_low"), "or_mid": lv.get("or_mid"), "vwap": lv.get("vwap"),
           "last_close": lv.get("last_close"),
           "last_bar_end": clock.iso(datetime.datetime.fromtimestamp(lv["last_bar_end"], IST)) if lv.get("last_bar_end") else None,
           "breakout": breakout(lv, price), "spark": lv.get("spark") or [], "trades": []}
    for t in trades:
        pnl = (price - t["entry_price"]) * t["qty"] if price is not None else None
        row["trades"].append({"id": t["id"], "entry": t["entry_price"], "qty": t["qty"], "stop": t["stop"], "target": t["target"],
                              "pnl": round(pnl, 2) if pnl is not None else None,
                              "pnl_pct": round(100.0 * (price / t["entry_price"] - 1), 2) if price is not None else None})
    return row


# ------------------------------------------------------------------ the shared feed
class LiveFeed:
    """One snapshot shared by every open browser tab: the provider is asked at most once per tick."""

    def __init__(self, app, clock_fn=time.time):
        self.app = app
        self._clock = clock_fn
        self._lock = threading.Lock()
        self._snap, self._snap_at = None, -1e9
        self._levels = {}
        self._last_quote = {}

    def interval(self, phase):
        return TICK_OPEN if phase == "open" and hasattr(self.app.market, "quotes") and not self.app.settings.demo else TICK_IDLE

    def _levels_for(self, sym, now):
        hit = self._levels.get(sym)
        if hit and self._clock() - hit[0] < LEVELS_TTL:
            return hit[1], hit[2]
        res = self.app.market.intraday(sym, now)
        lv = levels(res.get("chart"), now) if res.get("chart") else levels(None, now)
        err = res.get("error")
        self._levels[sym] = (self._clock(), lv, err)
        return lv, err

    def snapshot(self):
        with self._lock:
            now = self.app.now()
            phase = clock.market_status(now)["phase"]
            tick = self.interval(phase)
            if self._snap is not None and self._clock() - self._snap_at < tick * 0.8:
                return self._snap
            self._snap = self._build(now, phase, tick)
            self._snap_at = self._clock()
            return self._snap

    def _build(self, now, phase, tick):
        app, s = self.app, self.app.settings
        picked = pick_symbols(app)
        syms = [p[0] for p in picked]
        errors = {}
        quotes = {}
        market = app.market
        if hasattr(market, "quotes") and syms and not s.demo:
            try:
                quotes, failed = market.quotes(syms, now)
                errors.update(failed)
            except Exception as e:          # a quote failure must never break the panel: fall back to bars, say why
                errors.update({x: "quotes failed: %s" % type(e).__name__ for x in syms})
        for sym, q in quotes.items():
            self._last_quote[sym] = q
        if hasattr(market, "check_health") and phase == "open" and not s.demo:
            h = getattr(market, "health", None)          # the worker process checks too, but its verdict lives in that process
            if not h or (to_ist(now) - h["checked_at"]).total_seconds() > HEALTH_EVERY:
                try:
                    market.check_health(now)
                except Exception:                        # a failed check leaves the feed DELAYED, never LIVE
                    pass
        kind = market.effective_kind(now) if hasattr(market, "effective_kind") else getattr(market, "kind", "delayed")
        open_trades = {}
        for t in app.store.q("SELECT id, symbol, entry_price, qty, stop, target FROM trades WHERE status='open'"):
            open_trades.setdefault(t["symbol"], []).append(t)
        rows = []
        for sym, role in picked:
            try:
                lv, err = self._levels_for(sym, now)
            except Exception as e:
                lv, err = levels(None, now), type(e).__name__
            if err and sym not in quotes:
                errors.setdefault(sym, err)
            q = quotes.get(sym) or self._last_quote.get(sym)       # an old quote keeps its old time, so it ages to STALE
            rows.append(make_row(sym, role, q, lv, now, phase, s.demo, kind, s.max_data_age_min, open_trades.get(sym, ())))
        health = getattr(market, "health", None)
        return {"now_ist": clock.iso(now), "phase": phase, "mode": "demo" if s.demo else "real",
                "source": getattr(market, "name", "unknown"), "kind": kind, "interval_s": tick,
                "has_quotes": hasattr(market, "quotes") and not s.demo,
                "feed": {"status": health["status"], "detail": health["detail"]} if health else None,
                "rows": rows, "errors": errors, "note": NOTE}


# ------------------------------------------------------------------ the chart view
def chart_view(app, sym, now=None):
    """Closed 5-minute bars of the last two sessions plus the opening range, VWAP line and your trade levels."""
    now = now or app.now()
    res = app.market.intraday(sym, now)
    out = {"symbol": sym, "status": res.get("status"), "source": res.get("source"), "error": res.get("error"),
           "as_of": clock.iso(res["as_of"]) if res.get("as_of") else None, "bars": [], "vwap": [], "levels": None, "trades": []}
    if not res.get("chart"):
        return out
    bars = closed_bars(res["chart"], now)
    days = sorted({_day(b["t"]) for b in bars})[-2:]
    bars = [b for b in bars if _day(b["t"]) in days]
    out["bars"] = [{"t": b["t"], "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b["v"]} for b in bars]
    lv = levels(res["chart"], now)
    lv.pop("spark", None)
    out["levels"] = lv
    today = [b for b in bars if _day(b["t"]) == to_ist(now).date()]
    pv = vol = 0.0
    for b in today:
        pv += (b["h"] + b["l"] + b["c"]) / 3.0 * b["v"]
        vol += b["v"]
        if vol:
            out["vwap"].append({"t": b["t"], "v": round(pv / vol, 4)})
    out["trades"] = app.store.q("SELECT id, entry_price, qty, stop, target FROM trades WHERE status='open' AND symbol=?", (sym,))
    return out


def sse(snap):
    return "event: live\ndata: %s\n\n" % json.dumps(snap, default=str)
