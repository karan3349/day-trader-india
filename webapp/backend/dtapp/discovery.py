"""Stock discovery and score for the CE/PE swing idea (2 to 10 days), from Yahoo DAILY bars.

Steps (your 5-step strategy):
  1. Market gate from Nifty: 20/50 EMA plus higher-highs/higher-lows (bull), mirror (bear), else sideways = wait.
  2. Sector strength: equal-weight 20-day return of the sector's stocks minus Nifty's 20-day return.
  3. Stock score (max 8): sector +2, daily trend +2, 20-day breakout/breakdown +2, volume above its 20-day
     average +1, liquidity +1. 6 to 8 = GO, 4 to 5 = WAIT, 0 to 3 = SKIP.
  4. Direction follows the gate only: bull -> CE idea, bear -> PE idea. No gate, no pick.
  5. The option contract (expiry, strike, delta, bid-ask) needs real option data; it is NOT chosen here.

Honest limits: the liquidity point uses the STOCK's traded value as a proxy (real option liquidity needs Angel One
option data); the universe is today's Nifty 500, so a backtest has survivorship bias; a backtest trades the
UNDERLYING, so it ignores option premium, IV, theta and spreads. It measures whether the score has an edge, not
what an option would earn. Pure functions below; the CLI at the bottom does the I/O."""
import argparse
import bisect
import csv
import datetime
import json
import os
import random
import sys
import time

from . import legacy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(ROOT, "data")
CACHE = os.path.join(DATA, "daily")
NIFTY_CSV = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"
INDEX = "^NSEI"
MIN_BARS = 60
TURNOVER_MIN = 2e8          # Rs 20 crore a day: the liquidity proxy
SECTOR_EDGE = 1.0           # percentage points over/under Nifty over 20 days
GO, WAIT = 6, 4
HOLD_DAYS = 10
ATR_STOP = 1.5
TARGET_R = 2.0
COST_PCT = 0.2              # round-trip cost on the underlying, a rough stand-in


# ------------------------------------------------------------------ indicators and per-stock features

def ema(vals, n):
    k, e, out = 2.0 / (n + 1), vals[0], []
    for v in vals:
        e = v * k + e * (1 - k)
        out.append(e)
    return out


def prepare(bars):
    """bars: list of {d (date), o, h, l, c, v} oldest first -> arrays plus causal features (value i uses bars up to i)."""
    n = len(bars)
    s = {"d": [b["d"] for b in bars], "o": [b["o"] for b in bars], "h": [b["h"] for b in bars],
         "l": [b["l"] for b in bars], "c": [b["c"] for b in bars], "v": [b["v"] for b in bars], "n": n}
    c, h, l, v = s["c"], s["h"], s["l"], s["v"]
    s["e20"], s["e50"] = ema(c, 20), ema(c, 50)
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, n)]
    s["atr"] = [None] * n
    for i in range(13, n):
        s["atr"][i] = sum(tr[i - 13:i + 1]) / 14.0
    s["ret20"] = [None] * n
    s["turn20"] = [None] * n
    s["avgv20"] = [None] * n       # average volume of the 20 bars BEFORE bar i
    s["hh20"] = [None] * n         # highest high / lowest low of the 20 bars BEFORE bar i
    s["ll20"] = [None] * n
    for i in range(20, n):
        s["ret20"][i] = c[i] / c[i - 20] - 1
        s["turn20"][i] = sum(c[j] * v[j] for j in range(i - 19, i + 1)) / 20.0
        s["avgv20"][i] = sum(v[i - 20:i]) / 20.0
        s["hh20"][i] = max(h[i - 20:i])
        s["ll20"][i] = min(l[i - 20:i])
    s["pos"] = {d: i for i, d in enumerate(s["d"])}
    return s


def trend_at(s, i):
    """'bull' (close > EMA20 > EMA50 and higher highs and higher lows over 10-bar windows), 'bear' (mirror), else 'sideways'."""
    if i < MIN_BARS - 1:
        return "sideways"
    h, l, c = s["h"], s["l"], s["c"][i]
    hi_now, hi_prev = max(h[i - 9:i + 1]), max(h[i - 19:i - 9])
    lo_now, lo_prev = min(l[i - 9:i + 1]), min(l[i - 19:i - 9])
    if c > s["e20"][i] > s["e50"][i] and hi_now > hi_prev and lo_now > lo_prev:
        return "bull"
    if c < s["e20"][i] < s["e50"][i] and hi_now < hi_prev and lo_now < lo_prev:
        return "bear"
    return "sideways"


def score_at(s, i, direction, sector_rel_pct):
    """-> (total, parts) for one stock on bar i, for direction 'bull' or 'bear'. None if there is not enough history."""
    if i < MIN_BARS - 1 or s["hh20"][i] is None or s["atr"][i] is None:
        return None
    bull = direction == "bull"
    parts = {
        "sector": 2 if (sector_rel_pct is not None and (sector_rel_pct > SECTOR_EDGE if bull else sector_rel_pct < -SECTOR_EDGE)) else 0,
        "trend": 2 if trend_at(s, i) == direction else 0,
        "breakout": 2 if (s["c"][i] > s["hh20"][i] if bull else s["c"][i] < s["ll20"][i]) else 0,
        "volume": 1 if s["avgv20"][i] and s["v"][i] > s["avgv20"][i] else 0,
        "liquidity": 1 if s["turn20"][i] >= TURNOVER_MIN else 0,
    }
    return sum(parts.values()), parts


def decision(total):
    return "GO" if total >= GO else "WAIT" if total >= WAIT else "SKIP"


def sector_relatives(stocks, sectors, index, day):
    """{sector: (relative 20-day return in percentage points, members counted)} on `day`."""
    ip = index["pos"].get(day)
    if ip is None or index["ret20"][ip] is None:
        return {}
    by = {}
    for sym, s in stocks.items():
        p = s["pos"].get(day)
        sec = sectors.get(sym)
        if p is not None and sec and s["ret20"][p] is not None:
            by.setdefault(sec, []).append(s["ret20"][p])
    return {sec: (100.0 * (sum(r) / len(r) - index["ret20"][ip]), len(r)) for sec, r in by.items() if len(r) >= 3}


# ------------------------------------------------------------------ discovery for one day

def discover(stocks, sectors, index, day, top=8):
    """The picks for `day` (a date present in the index). Sideways market -> no picks (step 1 says wait)."""
    ip = index["pos"].get(day)
    if ip is None:
        return {"day": day.isoformat(), "gate": "unknown", "picks": [], "sectors": [], "note": "no index data for that day"}
    gate = trend_at(index, ip)
    rels = sector_relatives(stocks, sectors, index, day)
    out = {"day": day.isoformat(), "gate": gate, "index_close": round(index["c"][ip], 2),
           "sectors": sorted([{"sector": k, "rel_pct": round(v[0], 2), "stocks": v[1]} for k, v in rels.items()],
                             key=lambda x: -x["rel_pct"]), "picks": [], "wait": []}
    if gate == "sideways":
        out["note"] = "Nifty is sideways on the daily chart: wait, no new ideas."
        return out
    rows = []
    for sym, s in stocks.items():
        p = s["pos"].get(day)
        if p is None:
            continue
        sc = score_at(s, p, gate, (rels.get(sectors.get(sym)) or (None,))[0])
        if sc is None:
            continue
        rows.append({"symbol": sym, "sector": sectors.get(sym), "direction": gate, "idea": "CE" if gate == "bull" else "PE",
                     "score": sc[0], "parts": sc[1], "decision": decision(sc[0]), "close": round(s["c"][p], 2),
                     "turnover_cr": round(s["turn20"][p] / 1e7, 1), "atr": round(s["atr"][p], 2)})
    rows.sort(key=lambda r: (-r["score"], -r["turnover_cr"]))
    out["picks"] = [r for r in rows if r["decision"] == "GO"][:top]
    out["wait"] = [r for r in rows if r["decision"] == "WAIT"][:top]
    out["note"] = ("Ideas only. The option contract (expiry, strike, delta, bid-ask) is not chosen: it needs real option "
                   "data. Liquidity point is a stock-turnover proxy.")
    return out


# ------------------------------------------------------------------ backtest of the underlying

def simulate(s, p, direction):
    """Enter at the open of bar p+1 (the day after the signal). -> (R multiple after costs, exit index, reason) or None."""
    j0 = p + 1
    if j0 >= s["n"] or s["atr"][p] is None:
        return None
    entry, risk = s["o"][j0], ATR_STOP * s["atr"][p]
    if risk <= 0 or entry <= 0:
        return None
    sign = 1 if direction == "bull" else -1
    stop, target = entry - sign * risk, entry + sign * TARGET_R * risk
    last = min(j0 + HOLD_DAYS - 1, s["n"] - 1)
    for j in range(j0, last + 1):
        o, h, l = s["o"][j], s["h"][j], s["l"][j]
        if j > j0 and (o <= stop if sign == 1 else o >= stop):
            px, why = o, "stop (gap)"
        elif (l <= stop if sign == 1 else h >= stop):
            px, why = stop, "stop"                     # a bar that touches both is counted as the stop (conservative)
        elif (h >= target if sign == 1 else l <= target):
            px, why = target, "target"
        elif j == last:
            px, why = s["c"][j], "time"
        else:
            continue
        pnl = sign * (px - entry) - entry * COST_PCT / 100.0
        return pnl / risk, j, why
    return None


def stats(rs):
    if not rs:
        return {"trades": 0}
    wins = [r for r in rs if r > 0]
    loss = [r for r in rs if r <= 0]
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return {"trades": len(rs), "win_rate_pct": round(100.0 * len(wins) / len(rs), 1), "avg_R": round(sum(rs) / len(rs), 3),
            "total_R": round(sum(rs), 2), "profit_factor": round(sum(wins) / -sum(loss), 2) if loss and sum(loss) < 0 else None,
            "max_drawdown_R": round(dd, 2)}


def backtest(stocks, sectors, index, max_open=2, seed=7, start=None):
    """Walk every Nifty trading day. On GO signals (gate direction only) take the best scores, at most `max_open`
    positions at once, one per symbol. A baseline takes random liquid stocks in the same direction on the same days
    with the same exit rules and the same number of trades. Returns a dict of stats."""
    cal = index["d"]
    rng = random.Random(seed)
    trades, base_trades, open_pos = [], [], []     # open_pos: exit date indexes (calendar positions)
    liquid = {sym: s for sym, s in stocks.items()}
    k0 = max(MIN_BARS, bisect.bisect_left(cal, start) if start else MIN_BARS)
    for k in range(k0, len(cal) - 1):
        day = cal[k]
        open_pos = [x for x in open_pos if x > k]
        gate = trend_at(index, k)
        if gate == "sideways" or len(open_pos) >= max_open:
            continue
        rels = sector_relatives(stocks, sectors, index, day)
        cand, pool = [], []
        for sym, s in stocks.items():
            p = s["pos"].get(day)
            if p is None or p + 1 >= s["n"] or s["d"][p + 1] != cal[k + 1]:
                continue
            sc = score_at(s, p, gate, (rels.get(sectors.get(sym)) or (None,))[0])
            if sc is None:
                continue
            if s["turn20"][p] >= TURNOVER_MIN:
                pool.append((sym, p))
            if sc[0] >= GO:
                cand.append((sc[0], s["turn20"][p], sym, p))
        cand.sort(reverse=True)
        for _, _, sym, p in cand[:max_open - len(open_pos)]:
            res = simulate(stocks[sym], p, gate)
            if res:
                r, j, why = res
                exit_day = stocks[sym]["d"][j]
                ek = bisect.bisect_left(cal, exit_day)
                open_pos.append(ek)
                trades.append({"day": day, "symbol": sym, "dir": gate, "R": r, "why": why, "k": k})
                if pool:
                    bs, bp = rng.choice(pool)
                    bres = simulate(stocks[bs], bp, gate)
                    if bres:
                        base_trades.append({"day": day, "dir": gate, "R": bres[0]})
    mid = (len(cal) + k0) // 2
    out = {"period": "%s to %s" % (cal[k0].isoformat(), cal[-1].isoformat()), "stocks": len(stocks),
           "score": stats([t["R"] for t in trades]), "baseline_random_liquid": stats([t["R"] for t in base_trades]),
           "by_direction": {d: stats([t["R"] for t in trades if t["dir"] == d]) for d in ("bull", "bear")},
           "first_half": stats([t["R"] for t in trades if t["k"] < mid]),
           "second_half": stats([t["R"] for t in trades if t["k"] >= mid]),
           "exits": {w: sum(1 for t in trades if t["why"] == w) for w in sorted({t["why"] for t in trades})}}
    return out


# ------------------------------------------------------------------ I/O: universe, sectors, Yahoo daily bars

def load_universe(path=None):
    """{symbol: sector} from NSE's Nifty 500 list (the Industry column). Cached in webapp/data/."""
    path = path or os.path.join(DATA, "ind_nifty500list.csv")
    if not os.path.exists(path):
        os.makedirs(DATA, exist_ok=True)
        text = legacy.scan().http_get(NIFTY_CSV)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    with open(path, encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    return {r["Symbol"].strip().upper(): r["Industry"].strip() for r in rows
            if r.get("Series", "EQ").strip() == "EQ" and r.get("Symbol") and r.get("Industry")}


def to_bars(series, now=None):
    """A Yahoo series -> completed daily bars only (today's bar is dropped until the NSE close)."""
    scan = legacy.scan()
    now = now or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    local = scan.to_ist(now)
    done_today = local.time() >= datetime.time(15, 30)
    out = {}
    for i, t in enumerate(series["t"]):
        c = series["c"][i]
        if c is None:
            continue
        d = scan.ts_to_ist(t).date()
        if d > local.date() or (d == local.date() and not done_today):
            continue
        g = lambda k: (series.get(k) or [None] * len(series["t"]))[i]
        o, h, l, v = g("o"), g("h"), g("l"), g("v")
        out[d] = {"d": d, "o": float(o if o is not None else c), "h": float(h if h is not None else c),
                  "l": float(l if l is not None else c), "c": float(c), "v": float(v or 0)}
    return [out[d] for d in sorted(out)]


def cache_path(sym):
    return os.path.join(CACHE, sym.replace("^", "_").replace("&", "_AND_") + ".json")


def read_cache(sym):
    try:
        with open(cache_path(sym), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def fetch_daily(sym, max_age_hours=10, pause=0.5, force=False):
    """Cached 2-year daily series from Yahoo's chart API. Returns (series or None, error or None)."""
    scan = legacy.scan()
    doc = read_cache(sym)
    if doc and not force and time.time() - doc.get("fetched", 0) < max_age_hours * 3600:
        return doc["series"], None
    time.sleep(pause)
    try:
        path = ("/v8/finance/chart/%5ENSEI?range=2y&interval=1d" if sym == INDEX
                else scan.chart_path(sym, "2y", "1d"))
        series = scan.parse_chart(scan.yahoo_get(path), sym)
    except (scan.ScanError, ValueError) as e:
        return (doc["series"] if doc else None), str(e)       # an old cache is better than nothing, but the error is kept
    os.makedirs(CACHE, exist_ok=True)
    with open(cache_path(sym), "w", encoding="utf-8") as fh:
        json.dump({"fetched": time.time(), "series": {k: v for k, v in series.items() if k != "meta"}}, fh)
    return series, None


def load_all(symbols, fetch=True, max_age_hours=10, pause=0.5, now=None, log=None):
    """-> (stocks {sym: prepared}, index prepared or None, errors {sym: why}). Stops early after 8 failures in a row."""
    errors, stocks, streak = {}, {}, 0
    series, err = fetch_daily(INDEX, max_age_hours, pause) if fetch else (((read_cache(INDEX) or {}).get("series")), None)
    if err:
        errors[INDEX] = err
    index = prepare(to_bars(series, now)) if series else None
    for n, sym in enumerate(symbols):
        if fetch:
            series, err = fetch_daily(sym, max_age_hours, pause)
        else:
            series, err = (read_cache(sym) or {}).get("series"), None
        if err:
            errors[sym] = err
            streak += 1
            if streak >= 8:
                errors["_aborted"] = "stopped after 8 failures in a row (rate limited?): rerun later, cached symbols are kept"
                break
        else:
            streak = 0
        if series:
            bars = to_bars(series, now)
            if len(bars) >= MIN_BARS:
                stocks[sym] = prepare(bars)
        if log and (n + 1) % 50 == 0:
            log("  %d of %d symbols" % (n + 1, len(symbols)))
    return stocks, index, errors


def latest_day(index):
    return index["d"][-1]


# ------------------------------------------------------------------ CLI

def main(argv=None):
    ap = argparse.ArgumentParser(prog="dtapp.discovery", description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["fetch", "today", "backtest"])
    ap.add_argument("--limit", type=int, default=0, help="only the first N symbols (testing)")
    ap.add_argument("--offline", action="store_true", help="use the cache only, no network")
    ap.add_argument("--universe", help="a Nifty 500 CSV file (default: download and cache NSE's)")
    ap.add_argument("--pause", type=float, default=0.5)
    ap.add_argument("--max-open", type=int, default=2)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    sectors = load_universe(a.universe)
    symbols = sorted(sectors)[:a.limit] if a.limit else sorted(sectors)
    log = lambda m: print(m, file=sys.stderr)
    log("%d symbols in %d sectors (Nifty 500 list)" % (len(symbols), len(set(sectors.values()))))
    stocks, index, errors = load_all(symbols, fetch=not a.offline, pause=a.pause, log=log)
    if index is None:
        print("No Nifty data: %s" % errors.get(INDEX, "run without --offline first"))
        return 1
    if errors:
        print("WARNING: %d symbols failed (first: %s)" % (len(errors), "; ".join("%s: %s" % kv for kv in list(errors.items())[:3])))
    if a.cmd == "fetch":
        print("Cached %d symbols; %d have enough history." % (len(symbols), len(stocks)))
        return 0
    if a.cmd == "today":
        res = discover(stocks, sectors, index, latest_day(index))
        if a.json:
            print(json.dumps(res, indent=2))
            return 0
        print("Daily bars through %s | Nifty gate: %s | stocks scored: %d" % (res["day"], res["gate"].upper(), len(stocks)))
        for sct in res["sectors"][:5] + res["sectors"][-3:]:
            print("  sector %-42s %+6.2f pts vs Nifty (%d stocks)" % (sct["sector"], sct["rel_pct"], sct["stocks"]))
        for r in res["picks"]:
            print("  GO %d/8 %-4s %-12s %-30s close %9.2f  %s" % (r["score"], r["idea"], r["symbol"], r["sector"], r["close"],
                                                              ",".join(k for k, v in r["parts"].items() if v)))
        print(res.get("note", ""))
        return 0
    res = backtest(stocks, sectors, index, a.max_open)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
