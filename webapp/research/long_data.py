"""Step 1 of the Priority 7 study: up to 10 years of Yahoo DAILY bars for the Nifty 500 and the Nifty index.

Written to its OWN folder (webapp/data/daily10y/) so the live app's 2-year cache is never touched. Resumable (cached files
are reused for 20 hours), polite (0.5 s between requests), and it stops after 8 failures in a row instead of hammering Yahoo.
Yahoo's daily bars are unofficial. Quote arrays are split-adjusted but NOT dividend-adjusted. Symbols with an impossible
single-day move (over 35%, usually an unadjusted split or bad tick) are excluded and listed, by a rule fixed in advance."""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))

from dtapp import discovery as D  # noqa: E402
from dtapp import legacy  # noqa: E402

CACHE = os.path.join(os.path.dirname(HERE), "data", "daily10y")
MAX_MOVE = 0.35
PAUSE = 0.5


def path(sym):
    return os.path.join(CACHE, sym.replace("^", "_").replace("&", "_AND_") + ".json")


def fetch(sym, force=False):
    """-> (series or None, error or None). Cached; never raises."""
    scan = legacy.scan()
    p = path(sym)
    try:
        with open(p, encoding="utf-8") as fh:
            doc = json.load(fh)
        if not force and time.time() - doc.get("fetched", 0) < 20 * 3600:
            return doc["series"], None
    except (OSError, ValueError):
        doc = None
    time.sleep(PAUSE)
    try:
        url = ("/v8/finance/chart/%5ENSEI?range=10y&interval=1d" if sym == D.INDEX else scan.chart_path(sym, "10y", "1d"))
        series = scan.parse_chart(scan.yahoo_get(url), sym)
    except (scan.ScanError, ValueError) as e:
        return (doc["series"] if doc else None), str(e)
    os.makedirs(CACHE, exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"fetched": time.time(), "series": {k: v for k, v in series.items() if k != "meta"}}, fh)
    return series, None


def suspicious(bars):
    """Largest absolute daily close-to-close move in a list of bars."""
    worst = 0.0
    for a, b in zip(bars, bars[1:]):
        if a["c"] > 0:
            worst = max(worst, abs(b["c"] / a["c"] - 1.0))
    return worst


def load(symbols, fetch_missing=True, log=None):
    """-> (stocks {sym: prepared}, index prepared, excluded {sym: why}, errors {sym: why})."""
    stocks, excluded, errors, streak = {}, {}, {}, 0
    sidx, err = fetch(D.INDEX) if fetch_missing else ((json.load(open(path(D.INDEX))) if os.path.exists(path(D.INDEX)) else {}).get("series"), None)
    if err:
        errors[D.INDEX] = err
    index = D.prepare(D.to_bars(sidx)) if sidx else None
    for n, sym in enumerate(symbols):
        if fetch_missing:
            series, err = fetch(sym)
        else:
            try:
                series, err = json.load(open(path(sym)))["series"], None
            except (OSError, ValueError):
                series, err = None, "not cached"
        if err:
            errors[sym] = err
            streak += 1
            if streak >= 8 and fetch_missing:
                errors["_aborted"] = "stopped after 8 failures in a row (rate limited?): rerun later, cached files are kept"
                break
        else:
            streak = 0
        if not series:
            continue
        bars = D.to_bars(series)
        if len(bars) < D.MIN_BARS:
            continue
        mv = suspicious(bars)
        if mv > MAX_MOVE:
            excluded[sym] = "a single-day move of %.0f%% (likely an unadjusted split or bad data)" % (100 * mv)
            continue
        stocks[sym] = D.prepare(bars)
        if log and (n + 1) % 50 == 0:
            log("  %d of %d symbols" % (n + 1, len(symbols)))
    return stocks, index, excluded, errors


def main():
    sectors = D.load_universe()
    symbols = sorted(sectors)
    print("%d symbols; fetching 10y daily bars to %s" % (len(symbols), CACHE), flush=True)
    stocks, index, excluded, errors = load(symbols, True, lambda m: print(m, flush=True))
    n_bars = sorted(s["n"] for s in stocks.values())
    print("done: %d usable, %d excluded, %d errors; Nifty bars %s; median bars per stock %s" % (
        len(stocks), len(excluded), len(errors), index["n"] if index else None, n_bars[len(n_bars) // 2] if n_bars else None), flush=True)
    for k, v in list(excluded.items())[:10]:
        print("  excluded", k, v, flush=True)
    if errors:
        print("  first errors:", list(errors.items())[:3], flush=True)


if __name__ == "__main__":
    main()
