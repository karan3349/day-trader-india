"""Download years of 5-minute NSE bars from Angel One's Historical API for the opening-range-breakout study (research only).

Universe: stocks that have stock options (the F&O list in the scrip master), because they are liquid and are the ones the
options side of the app cares about. Bars go to webapp/data/orb5m/<SYMBOL>.json (git-ignored), one file per stock, resumable:
a stock whose file already covers the wanted period is skipped. Requests are 90-day windows (Angel allows 100 for 5-minute
bars) paced by AngelMarket, and the run stops after 8 failures in a row instead of hammering Angel.

Read only: login and getCandleData, nothing else. Needs ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_PIN, ANGEL_TOTP_SECRET in the
environment and trader/scripmaster.json.

    python orb_data.py --list                  # how many stocks and requests, no download
    python orb_data.py --years 3 --limit 5     # try five stocks first
    python orb_data.py --years 3               # the whole F&O list"""
import argparse
import datetime
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))

from dtapp import angel_market as A  # noqa: E402
from dtapp import options as O  # noqa: E402
from dtapp.clock import IST  # noqa: E402

CACHE = os.path.join(os.path.dirname(HERE), "data", "orb5m")
WINDOW_DAYS = 90
MAX_FAILS_IN_A_ROW = 8
FRESH_ENOUGH_DAYS = 3        # a cached file that reaches within this many days of the wanted end is reused


def path(sym):
    return os.path.join(CACHE, sym.replace("&", "_AND_") + ".json")


def fno_universe(raw_master):
    """Stock names that have stock options AND a cash (-EQ) token, sorted. Index options are excluded."""
    names = {str(r.get("name") or "").upper() for r in raw_master
             if isinstance(r, dict) and r.get("exch_seg") == "NFO" and r.get("instrumenttype") == "OPTSTK"}
    return sorted(n for n in names if n in A.eq_tokens(raw_master))


def windows(start, end, days=WINDOW_DAYS):
    """[(from_date, to_date)] covering start..end in steps of `days`, oldest first."""
    out, a = [], start
    while a <= end:
        b = min(a + datetime.timedelta(days=days - 1), end)
        out.append((a, b))
        a = b + datetime.timedelta(days=1)
    return out


def cached(sym, end):
    try:
        with open(path(sym), encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    last = datetime.date.fromisoformat(doc["end"])
    return doc if (end - last).days <= FRESH_ENOUGH_DAYS else None


def fetch_symbol(market, sym, start, end, now=None):
    """All 5-minute bars for one stock from start to end -> [[epoch, o, h, l, c, v], ...], deduplicated, oldest first."""
    rows = {}
    for a, b in windows(start, end):
        t0 = datetime.datetime.combine(a, datetime.time(9, 15), IST)
        t1 = datetime.datetime.combine(b, datetime.time(15, 30), IST)
        for r in market.candles(sym, "FIVE_MINUTE", t0, t1, now):
            rows[r[0]] = list(r)
    return [rows[t] for t in sorted(rows)]


def save(sym, start, end, rows):
    os.makedirs(CACHE, exist_ok=True)
    with open(path(sym), "w", encoding="utf-8") as fh:
        json.dump({"symbol": sym, "start": start.isoformat(), "end": end.isoformat(), "fetched": time.time(), "rows": rows}, fh)


def run(market, symbols, start, end, log=print, now=None):
    """-> {done, skipped, failed: {sym: why}, stopped: bool}."""
    out = {"done": 0, "skipped": 0, "failed": {}, "stopped": False}
    streak = 0
    for n, sym in enumerate(symbols, 1):
        if cached(sym, end):
            out["skipped"] += 1
            continue
        try:
            rows = fetch_symbol(market, sym, start, end, now)
        except (A.AngelDataError, O.OptionsError) as e:
            out["failed"][sym] = str(e)
            streak += 1
            log("  %d/%d %-12s FAILED: %s" % (n, len(symbols), sym, e))
            if streak >= MAX_FAILS_IN_A_ROW:
                out["stopped"] = True
                log("stopped after %d failures in a row: rerun later, finished stocks are kept" % streak)
                break
            continue
        streak = 0
        if not rows:
            out["failed"][sym] = "Angel returned no bars"
            log("  %d/%d %-12s no bars" % (n, len(symbols), sym))
            continue
        save(sym, start, end, rows)
        out["done"] += 1
        log("  %d/%d %-12s %d bars" % (n, len(symbols), sym, len(rows)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="orb_data.py", description=__doc__.split("\n")[0])
    ap.add_argument("--years", type=float, default=3.0)
    ap.add_argument("--limit", type=int, default=0, help="only the first N stocks (testing)")
    ap.add_argument("--symbols", help="comma separated, instead of the whole F&O list")
    ap.add_argument("--list", action="store_true", help="show the plan and stop")
    a = ap.parse_args(argv)
    if not os.path.exists(O.MASTER):
        print("the scrip master %s is missing: run `python3 trader-budget/size.py --refresh`" % O.MASTER)
        return 1
    with open(O.MASTER, encoding="utf-8") as fh:
        universe = fno_universe(json.load(fh))
    symbols = [s.strip().upper() for s in a.symbols.split(",")] if a.symbols else universe
    symbols = symbols[:a.limit] if a.limit else symbols
    end = datetime.datetime.now(IST).date()
    start = end - datetime.timedelta(days=int(a.years * 365))
    reqs = len(symbols) * len(windows(start, end))
    print("%d stocks, %s to %s, %d requests, about %.0f minutes at the default pace" % (len(symbols), start, end, reqs, reqs * (A.PACE + 0.4) / 60.0))
    if a.list:
        return 0
    if not O.configured():
        print("Set ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_PIN, ANGEL_TOTP_SECRET in the environment (values only in webapp/.env).")
        return 1
    res = run(A.AngelMarket(), symbols, start, end)
    print("done %d, already cached %d, failed %d%s" % (res["done"], res["skipped"], len(res["failed"]), ", STOPPED EARLY" if res["stopped"] else ""))
    return 1 if res["stopped"] else 0


if __name__ == "__main__":
    sys.exit(main())
