"""Angel One SmartAPI market data (READ ONLY): 5-minute and daily candles from the Historical API.

Uses only generateSession (login, through dtapp.options.connect) and getCandleData. There is no order call here.
Request and reply shapes come from Angel's Historical API page: fromdate and todate are "yyyy-MM-dd HH:mm" (IST), the
reply is data = [[ISO time with +05:30, open, high, low, close, volume], ...], FIVE_MINUTE allows up to 100 days per
request, ONE_DAY up to 2000.

Honest limits:
  * A candle's timestamp is the bar's START (09:15 is the first 5-minute bar); seen in the real reply on 6 Dec 2026.
  * Nothing here is called LIVE unless you set DT_ANGEL_REALTIME=1 AND the feed-health check passes: while the market is
    open, the exchange's own timestamps on a sample of liquid stocks must be fresh (check_health). A LIVE verdict is
    trusted for 10 minutes; otherwise, or when you did not declare it, the data is labelled DELAYED, like Yahoo.
  * Angel's rate limit is not confirmed here, so calls are paced conservatively (PACE) with one back-off retry.
"""
import datetime
import json
import os
import threading
import time

from . import clock as clock_mod
from . import legacy
from . import options as opt
from .clock import IST, to_ist
from .market import chart_result, last_closed_bar_end, unavailable

PACE = 0.5                  # seconds between calls (about 2 a second); a default, not Angel's stated limit
TTL = 60                    # seconds a 5-minute chart is reused
INTRADAY_DAYS = 6           # calendar days of 5-minute bars: today plus the previous session for prev_close
DAILY_DAYS = 130            # calendar days of daily bars (about 90 sessions)
TOKEN_ERRORS = ("AG8001", "AG8002", "AG8003")     # invalid or expired token: log in again once
QUOTE_BATCH = 50            # Angel's Market Data page: up to 50 symbols per request
QUOTE_PACE = 1.1            # ... and 1 request per second
HEALTH_SAMPLE = ("RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "SBIN", "BHARTIARTL", "ITC", "LT", "AXISBANK")
FRESH_MIN = 2.0             # a liquid stock whose exchange feed time is older than this is not live
FRESH_RATIO = 0.8           # share of the sample that must be fresh for the feed to count as LIVE
STALE_MIN = 5.0             # even the newest sampled feed time older than this: STALE
SKEW_MIN = 2.0              # a feed time this far AHEAD of the clock means a time zone or clock problem
HEALTH_VALID_MIN = 10       # a LIVE verdict is trusted for this long, then the feed is DELAYED again
FAILURES_BEFORE_RELOGIN = 3
SOURCE = "Angel One SmartAPI (historical candles)"


class AngelDataError(Exception):
    pass


def stamp(dt):
    return to_ist(dt).strftime("%Y-%m-%d %H:%M")


def parse_candles(resp):
    """getCandleData reply -> [(epoch, o, h, l, c, v)] oldest first. Raises AngelDataError if the shape is not recognised."""
    data = resp.get("data") if isinstance(resp, dict) else None
    if not isinstance(data, list):
        raise AngelDataError("the candle reply had no data list")
    out = []
    for r in data:
        if not isinstance(r, (list, tuple)) or len(r) < 5:
            continue
        try:
            t = datetime.datetime.fromisoformat(str(r[0]))
            if t.tzinfo is None:
                t = t.replace(tzinfo=IST)
            o, h, l, c = (float(x) for x in r[1:5])
            v = int(float(r[5])) if len(r) > 5 and r[5] is not None else 0
        except (ValueError, TypeError):
            continue
        if c <= 0 or o <= 0 or h <= 0 or l <= 0:
            continue
        out.append((int(t.timestamp()), o, h, l, c, v))
    out.sort()
    return out


def eq_tokens(raw_master):
    """Scrip master rows -> {NSE symbol: token} for cash (-EQ) stocks."""
    out = {}
    for r in raw_master:
        if isinstance(r, dict) and r.get("exch_seg") == "NSE" and str(r.get("symbol") or "").endswith("-EQ"):
            out[str(r.get("name") or "").upper()] = str(r.get("token"))
    return out


class AngelMarket:
    name = SOURCE

    def __init__(self, max_age_min=25, realtime=False, connect=None, master_path=opt.MASTER, pace=PACE, quote_pace=QUOTE_PACE,
                 clock=time.time, sleep=time.sleep):
        self.max_age = max_age_min
        self.kind = "realtime" if realtime else "delayed"      # what you DECLARED; effective_kind() adds the live check
        self._connect = connect or opt.connect
        self._master_path = master_path
        self.pace, self.quote_pace, self._clock, self._sleep = pace, quote_pace, clock, sleep
        self._client = None
        self._client_day = None
        self._tokens = None
        self._cache = {}
        self._last = {}
        self.failures = 0
        self.health = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------ session and tokens
    def sdk_client(self, now=None):
        """The logged-in SDK client. Logs in again on a new calendar day (Angel's session ends at midnight)."""
        today = to_ist(now or datetime.datetime.now(IST)).date()
        with self._lock:
            if self._client is None or self._client_day != today:
                self._client = self._connect()          # raises opt.OptionsError with a scrubbed message
                self._client_day = today
            return self._client

    def _relogin(self):
        with self._lock:
            self._client = None

    def tokens(self):
        if self._tokens is None:
            if not os.path.exists(self._master_path):
                raise AngelDataError("the scrip master %s is missing: run `python3 trader-budget/size.py --refresh`" % self._master_path)
            with open(self._master_path, encoding="utf-8") as fh:
                self._tokens = eq_tokens(json.load(fh))
        return self._tokens

    # ------------------------------------------------------------ one request, with pacing, re-login and one rate retry
    def _pace(self, key, gap):
        with self._lock:
            wait = gap - (self._clock() - self._last.get(key, -1e9))
            if wait > 0:
                self._sleep(wait)
            self._last[key] = self._clock()

    def _call(self, method, *args, now=None, key="candle", gap=None):
        gap = self.pace if gap is None else gap
        retried_login = retried_rate = False
        while True:
            self._pace(key, gap)
            try:
                resp = getattr(self.sdk_client(now), method)(*args)
            except opt.OptionsError:
                raise
            except Exception as e:      # SDK and network errors, scrubbed of anything token-like
                import re
                raise AngelDataError("Angel call failed: %s" % re.sub(r"[A-Za-z0-9_\-]{24,}", "***", str(e))[:160])
            if opt.failed(resp):
                code, msg = str(resp.get("errorcode") or resp.get("errorCode") or ""), str(resp.get("message") or "no reason")
                if code in TOKEN_ERRORS and not retried_login:
                    retried_login = True
                    self._relogin()
                    continue
                if ("rate" in msg.lower() or "exceed" in msg.lower()) and not retried_rate:
                    retried_rate = True
                    self._sleep(1.5)
                    continue
                raise AngelDataError("Angel said: %s %s" % (code, msg[:100]))
            return resp

    def candles(self, sym, interval, start, end, now=None):
        tok = self.tokens().get(sym.upper())
        if not tok:
            raise AngelDataError("%s is not in the Angel One scrip master as an NSE -EQ stock" % sym)
        params = {"exchange": "NSE", "symboltoken": tok, "interval": interval, "fromdate": stamp(start), "todate": stamp(end)}
        return parse_candles(self._call("getCandleData", params, now=now))

    # ------------------------------------------------------------ batch quotes and the feed health check
    def quotes(self, symbols, now):
        """FULL quotes for many NSE stocks, 50 per request, one request a second.
        -> ({SYM: {bid, ask, ltp, oi, volume, time, feed_time}}, {SYM: reason}). feed_time is the exchange's own timestamp."""
        toks, data, failed, want = self.tokens(), {}, {}, []
        for s in symbols:
            t = toks.get(s.upper())
            if t:
                want.append((t, s.upper()))
            else:
                failed[s.upper()] = "not in the Angel One scrip master as an NSE -EQ stock"
        for i in range(0, len(want), QUOTE_BATCH):
            chunk = want[i:i + QUOTE_BATCH]
            try:
                resp = self._call("getMarketData", "FULL", {"NSE": [t for t, _ in chunk]}, now=now, key="quote", gap=self.quote_pace)
            except (AngelDataError, opt.OptionsError) as e:
                for _, s in want[i:] if isinstance(e, opt.OptionsError) else chunk:     # a failed login fails every later batch too
                    failed[s] = str(e)
                if isinstance(e, opt.OptionsError):
                    break
                continue
            parsed = opt.parse_quotes(resp)
            for t, s in chunk:
                q = parsed.get(t)
                if not q or q.get("ltp") is None:
                    failed[s] = "no quote returned"
                    continue
                data[s] = dict(q, feed_time=opt.parse_exch_time(q["time"]) if q.get("time") else None)
        return data, failed

    def check_health(self, now, symbols=None):
        """Is the feed keeping up with the clock? Judged only while the market is open, from the exchange's own timestamps on
        a sample of liquid stocks. -> {status, detail, as_of, checked_at, fresh, sampled}. Status is one of
        LIVE, DELAYED, STALE, UNAVAILABLE, UNVERIFIED (exchange time ahead of the clock) or CLOSED (market not open)."""
        now = to_ist(now)

        def done(status, detail, **kw):
            self.health = dict({"status": status, "detail": detail, "as_of": None, "checked_at": now, "fresh": 0, "sampled": 0}, **kw)
            return self.health
        phase = clock_mod.market_status(now)["phase"]
        if phase != "open":
            return done("CLOSED", "market is %s: feed freshness is judged only while it is open" % phase)
        try:
            sample = [s for s in (symbols or HEALTH_SAMPLE) if s in self.tokens()]
        except AngelDataError as e:
            return done("UNAVAILABLE", str(e))
        if not sample:
            return done("UNAVAILABLE", "none of the health-check stocks are in the scrip master")
        data, failed = self.quotes(sample, now)
        if not data:
            self.failures += 1
            reconnect = self.failures >= FAILURES_BEFORE_RELOGIN
            if reconnect:
                self._relogin()                # the next call logs in again; a dead session cannot recover by itself
                self.failures = 0
            why = next(iter(failed.values()), "no answer")
            return done("UNAVAILABLE", "no quotes: %s%s" % (why, " (logging in again on the next call)" if reconnect else ""), sampled=len(sample))
        self.failures = 0
        ages = {s: (now - q["feed_time"]).total_seconds() / 60.0 for s, q in data.items() if q.get("feed_time")}
        if not ages:
            return done("UNAVAILABLE", "the quotes carry no readable exchange time, so freshness cannot be verified", sampled=len(data))
        newest_t = max(q["feed_time"] for q in data.values() if q.get("feed_time"))
        ahead = max(-a for a in ages.values())
        if ahead > SKEW_MIN:
            return done("UNVERIFIED", "the exchange time is %.0f minutes AHEAD of this PC's clock: a time zone or clock problem, "
                        "so freshness cannot be trusted" % ahead, as_of=newest_t, sampled=len(ages))
        fresh = sum(1 for a in ages.values() if a <= FRESH_MIN)
        newest_age = min(ages.values())
        if fresh / float(len(ages)) >= FRESH_RATIO:
            status = "LIVE"
        elif newest_age <= STALE_MIN:
            status = "DELAYED"
        else:
            status = "STALE"
        return done(status, "%d of %d sampled stocks have an exchange time under %.0f min old (newest %.1f min old)%s"
                    % (fresh, len(ages), FRESH_MIN, max(newest_age, 0.0), "; %d had no quote" % len(failed) if failed else ""),
                    as_of=newest_t, fresh=fresh, sampled=len(ages))

    def effective_kind(self, now):
        """'realtime' only if you declared it AND the latest health check (not older than HEALTH_VALID_MIN) says LIVE."""
        h = self.health
        if self.kind == "realtime" and h and h["status"] == "LIVE" \
                and (to_ist(now) - h["checked_at"]).total_seconds() / 60.0 <= HEALTH_VALID_MIN:
            return "realtime"
        return "delayed"

    # ------------------------------------------------------------ the market provider interface
    def intraday(self, sym, now):
        hit = self._cache.get(sym)
        if hit and self._clock() - hit[0] < TTL:
            return hit[1]
        kind = self.effective_kind(now)          # LIVE only while the feed-health check passes
        try:
            start = datetime.datetime.combine(to_ist(now).date() - datetime.timedelta(days=INTRADAY_DAYS), datetime.time(9, 15), IST)
            rows = self.candles(sym, "FIVE_MINUTE", start, to_ist(now), now)
        except (AngelDataError, opt.OptionsError) as e:
            return unavailable(sym, kind, self.name, e)
        if not rows:
            return unavailable(sym, kind, self.name, "Angel returned no candles for %s" % sym)
        bars = [{"t": t, "o": o, "h": h, "l": l, "c": c, "v": v} for t, o, h, l, c, v in rows]
        today = to_ist(now).date()
        prev = [b for b in bars if datetime.datetime.fromtimestamp(b["t"], IST).date() < today]
        prev_close = prev[-1]["c"] if prev else None      # last 5-minute close of the previous session (approximate)
        chart = {"symbol": legacy.entry().yahoo_symbol(sym), "meta": {"dataGranularity": "5m", "source": "angel"},
                 "bars": bars, "prev_close": prev_close, "data_time": None}
        as_of = last_closed_bar_end(chart, now)
        chart["data_time"] = int(as_of.timestamp()) if as_of else None
        res = chart_result(sym, chart, kind, self.name, now, self.max_age, as_of)
        self._cache[sym] = (self._clock(), res)
        return res

    def daily(self, symbols, now):
        """-> ({SYM: spark-style series}, {SYM: error}) for the pre-market scan."""
        data, failed = {}, {}
        end = to_ist(now)
        start = end - datetime.timedelta(days=DAILY_DAYS)
        for sym in symbols:
            try:
                rows = self.candles(sym, "ONE_DAY", start, end, now)
            except (AngelDataError, opt.OptionsError) as e:
                failed[sym] = str(e)
                if isinstance(e, opt.OptionsError):       # login failed: every other symbol would fail the same way
                    failed.update({s: str(e) for s in symbols if s not in data})
                    break
                continue
            if not rows:
                failed[sym] = "Angel returned no daily candles"
                continue
            last = rows[-1]
            data[sym] = {"t": [r[0] for r in rows], "o": [r[1] for r in rows], "h": [r[2] for r in rows],
                         "l": [r[3] for r in rows], "c": [r[4] for r in rows], "v": [r[5] for r in rows],
                         "meta": {"regularMarketPrice": last[4], "regularMarketVolume": last[5]}}
        return data, failed
