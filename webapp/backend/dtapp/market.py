"""Market data providers and honest freshness labels: LIVE, DELAYED, STALE, DEMO, UNAVAILABLE.

Yahoo Finance is an unofficial, delayed, rate-limited source. It is never labelled LIVE. LIVE is only
reachable through a provider that declares kind="realtime" (a licensed feed you configure yourself)."""
import datetime
import os
import threading
import time

from . import legacy
from .clock import IST, naive_utc, to_ist

STATUSES = ("LIVE", "DELAYED", "STALE", "DEMO", "UNAVAILABLE")
FIXTURES = os.path.join(legacy.ROOT, "tests", "fixtures", "trader-scanner")


class MarketUnavailable(Exception):
    pass


def classify(kind, as_of, now, max_age_min):
    """The status label for one datum. as_of: aware datetime of the last data point, or None."""
    if as_of is None:
        return "UNAVAILABLE"
    if kind == "demo":
        return "DEMO"
    if (to_ist(now) - to_ist(as_of)).total_seconds() / 60.0 > max_age_min:
        return "STALE"
    return "LIVE" if kind == "realtime" else "DELAYED"


def series_to_chart(sym, series, now):
    """A spark/v8 style series -> the chart dict trader-entry's evaluate() reads. Bars after `now` are kept
    (evaluate ignores bars not yet closed) so a demo replay at 10:30 sees only what existed at 10:30."""
    bars = []
    for i, t in enumerate(series["t"]):
        c = series["c"][i]
        if c is None:
            continue
        g = lambda k: (series.get(k) or [None] * len(series["t"]))[i]
        o, h, l = g("o"), g("h"), g("l")
        bars.append({"t": int(t), "o": float(c if o is None else o), "h": float(c if h is None else h),
                     "l": float(c if l is None else l), "c": float(c), "v": int(g("v") or 0)})
    meta = series.get("meta") or {}
    return {"symbol": legacy.entry().yahoo_symbol(sym), "meta": meta, "bars": bars,
            "prev_close": meta.get("previousClose") or meta.get("chartPreviousClose"),
            "data_time": meta.get("regularMarketTime")}


def last_closed_bar_end(chart, now, step=300):
    """Aware IST end time of the latest 5-minute bar that has closed by `now`, or None."""
    now_ts = int(to_ist(now).timestamp())
    best = None
    for b in chart["bars"]:
        if b["t"] % step == 0 and b["t"] + step <= now_ts:
            best = b["t"] + step if best is None else max(best, b["t"] + step)
    return datetime.datetime.fromtimestamp(best, IST) if best else None


def chart_result(sym, chart, kind, source, now, max_age_min, as_of=None):
    as_of = as_of or last_closed_bar_end(chart, now)
    return {"symbol": sym, "chart": chart, "kind": kind, "source": source, "as_of": as_of, "error": None,
            "status": classify(kind, as_of, now, max_age_min)}


def unavailable(sym, kind, source, error):
    return {"symbol": sym, "chart": None, "kind": kind, "source": source, "as_of": None, "error": str(error)[:300],
            "status": "UNAVAILABLE"}


class DemoMarket:
    kind, name = "demo", "demo fixtures"

    def __init__(self, max_age_min=25):
        self.max_age = max_age_min
        self._intraday = self._daily = None

    def _load(self):
        if self._intraday is None:
            scan = legacy.scan()
            self._intraday, _ = scan.load_offline(os.path.join(FIXTURES, "wall5m-2026-11-03.json.gz"))
            self._daily, _ = scan.load_offline(os.path.join(FIXTURES, "daily-spark-2026-11-03.json"))

    def symbols(self):
        self._load()
        return sorted(self._intraday)

    def intraday(self, sym, now):
        self._load()
        s = self._intraday.get(sym)
        if not s:
            return unavailable(sym, self.kind, self.name, "no demo chart for %s in the fixtures" % sym)
        return chart_result(sym, series_to_chart(sym, s, now), self.kind, self.name, now, self.max_age)

    def daily(self, symbols, now):
        self._load()
        data = {s: self._daily[s] for s in symbols if s in self._daily}
        return data, {s: "no demo daily bars" for s in symbols if s not in data}


class YahooMarket:
    """Unofficial Yahoo Finance chart API: delayed, rate limited, may fail. Cached 60 s per symbol and spaced
    out; the repo's own readers add a polite pause and one back-off retry on HTTP 429."""
    kind, name = "delayed", "Yahoo Finance (unofficial, delayed)"
    TTL = 60
    MIN_GAP = 0.4

    def __init__(self, max_age_min=25):
        self.max_age = max_age_min
        self._cache = {}
        self._last = 0.0
        self._lock = threading.Lock()

    def _throttle(self):
        with self._lock:
            gap = time.time() - self._last
            if gap < self.MIN_GAP:
                time.sleep(self.MIN_GAP - gap)
            self._last = time.time()

    def intraday(self, sym, now):
        hit = self._cache.get(sym)
        if hit and time.time() - hit[0] < self.TTL:
            return hit[1]
        try:
            self._throttle()
            chart = legacy.entry().get_chart(sym, "5m")
        except Exception as e:     # EntryError, network errors: shown as UNAVAILABLE, never as empty data
            return unavailable(sym, self.kind, self.name, e)
        dt = chart.get("data_time")
        as_of = datetime.datetime.fromtimestamp(dt, IST) if dt else last_closed_bar_end(chart, now)
        res = chart_result(sym, chart, self.kind, self.name, now, self.max_age, as_of)
        self._cache[sym] = (time.time(), res)
        return res

    def daily(self, symbols, now):
        scan = legacy.scan()
        return scan.fetch_spark(list(symbols), "3mo", "1d", 0.4, None)


class LicensedMarket:
    """Placeholder for a licensed real-time NSE feed. None is configured, so it is honest about it."""
    kind, name = "realtime", "licensed feed (not configured)"

    def intraday(self, sym, now):
        return unavailable(sym, self.kind, self.name, "no licensed real-time provider is configured")

    def daily(self, symbols, now):
        return {}, {s: "no licensed real-time provider is configured" for s in symbols}


def make_market(settings):
    if settings.demo:
        return DemoMarket(settings.max_data_age_min)
    if settings.market_provider == "licensed":
        return LicensedMarket()
    if settings.market_provider == "angel":
        from .angel_market import AngelMarket      # imported here: angel_market itself imports this module
        return AngelMarket(settings.max_data_age_min, realtime=settings.angel_realtime)
    return YahooMarket(settings.max_data_age_min)


def reaction(res, news_time, now):
    """Has the market reacted? From timestamped bars only: move since the news and volume against the
    opening range. Returns {reacted: yes|no|unknown, ...}. Nothing here comes from the AI."""
    base = {"reacted": "unknown", "basis": "", "data_status": res["status"], "source": res["source"],
            "as_of": res["as_of"].isoformat() if res["as_of"] else None}
    if not res.get("chart") or not res["chart"]["bars"]:
        base["basis"] = "no price data (%s)" % (res.get("error") or "none")
        return base
    now_ts = int(to_ist(now).timestamp())
    bars = [b for b in res["chart"]["bars"] if b["t"] % 300 == 0 and b["t"] + 300 <= now_ts]
    if not bars:
        base["basis"] = "no closed bars yet"
        return base
    last = bars[-1]
    ref_ts = int(to_ist(news_time).timestamp()) if news_time else None
    before = [b for b in bars if ref_ts and b["t"] + 300 <= ref_ts]
    prev = res["chart"].get("prev_close")
    if before:
        ref_price, ref_txt = before[-1]["c"], "close of the last bar before the news"
        after = [b for b in bars if b["t"] >= before[-1]["t"] + 300]
        pre_vol = sum(b["v"] for b in before) / float(len(before)) if before else 0
    elif prev:
        ref_price, ref_txt = float(prev), "previous close (news came before today's bars)"
        after, pre_vol = bars, 0
        first = bars[:3]
        pre_vol = sum(b["v"] for b in first) / float(len(first)) if first else 0
    else:
        base["basis"] = "no reference price"
        return base
    move = 100.0 * (last["c"] / ref_price - 1)
    after_vol = sum(b["v"] for b in after) / float(len(after)) if after else 0
    vol_x = (after_vol / pre_vol) if pre_vol else None
    reacted = abs(move) >= 0.5 or (vol_x is not None and vol_x >= 1.5)
    base.update(reacted="yes" if reacted else "no", move_pct=round(move, 2),
                volume_x=round(vol_x, 2) if vol_x is not None else None,
                basis="%+.2f%% from the %s; average volume %s of the earlier bars" % (
                    move, ref_txt, ("%.2fx" % vol_x) if vol_x is not None else "n/a"))
    return base
