#!/usr/bin/env python3
"""Morning routine for the India day-trading pack. Standard library only.

    python3 trader-dashboard/morning.py                 # run from your project folder
    python3 trader-dashboard/morning.py --top 3         # plan the best 3 instead of 2
    python3 trader-dashboard/morning.py --no-wait       # do not wait for 9:35 IST

One command that runs the pack in order and prints a single summary:
market clock, Nifty / Bank Nifty / VIX and sector trend (Yahoo daily bars),
the pre-market scan, the opening-range scan once the first bar after 9:30
has closed (9:35 IST), then for the best candidates trader-entry, trader-exit,
trader-timemachine, trader-budget and trader-risk. Candidates are the
charts that have BOTH a daily setup (20-day breakout or bull flag) and an
opening-range breakout today, ranked by the Time Machine's historical
average R for that exact rule.

It never places an order and never calls a broker. State lands in ./trader/
like the other skills; the summary is also written to
trader/morning-YYYY-MM-DD.txt. A scan is a list of charts that match a rule,
not a list of stocks to buy. Not financial advice.
"""

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
UA = "Mozilla/5.0 (compatible; day-trader-skill)"
INDICES = [("^NSEI", "Nifty 50"), ("^NSEBANK", "Bank Nifty"), ("^INDIAVIX", "India VIX"),
           ("^CNXIT", "Nifty IT"), ("^CNXAUTO", "Nifty Auto"), ("^CNXPHARMA", "Nifty Pharma"),
           ("^CNXFMCG", "Nifty FMCG"), ("^CNXENERGY", "Nifty Energy"), ("^CNXMETAL", "Nifty Metal"),
           ("^CNXREALTY", "Nifty Realty"), ("^CNXINFRA", "Nifty Infra")]
SETUPS = ("breakout_20d", "bull_flag")


def now_ist():
    return datetime.datetime.now(IST)


def run(tool, *args, timeout=600):
    """Run one skill script; return its text output (stdout and stderr)."""
    cmd = [sys.executable, os.path.join(ROOT, tool)] + list(args)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "(timed out after %d s)" % timeout
    return (p.stdout or "") + (p.stderr or "")


def ema(closes, n):
    k = 2.0 / (n + 1)
    e = sum(closes[:n]) / n
    for x in closes[n:]:
        e = x * k + e * (1 - k)
    return e


def index_row(symbol, name):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=1y&interval=1d" % symbol.replace("^", "%5E")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        res = json.load(urllib.request.urlopen(req, timeout=20))["chart"]["result"][0]
        c = [x for x in res["indicators"]["quote"][0]["close"] if x]
        return "%-13s %9.1f  5d %+5.1f%%  20d %+5.1f%%  vs EMA20 %+5.1f%%  vs EMA50 %+5.1f%%" % (
            name, c[-1], (c[-1] / c[-6] - 1) * 100, (c[-1] / c[-21] - 1) * 100,
            (c[-1] / ema(c, 20) - 1) * 100, (c[-1] / ema(c, 50) - 1) * 100)
    except Exception as exc:
        return "%-13s no data (%s)" % (name, exc)


def wait_for_first_bar():
    """The first 5-minute bar after the 9:15 to 9:30 range closes at 9:35 IST."""
    while True:
        t = now_ist()
        if t.hour * 60 + t.minute >= 9 * 60 + 36:
            return
        print("  waiting for 9:36 IST (now %s) ..." % t.strftime("%H:%M"), flush=True)
        time.sleep(20)


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def candidates(daily, orb):
    by_orb = {h["symbol"]: h for h in orb.get("hits", [])}
    out = []
    for h in daily.get("hits", []):
        sym = h["symbol"]
        if sym in by_orb and any(s in SETUPS for s in h.get("setups", [])):
            out.append((sym, h, by_orb[sym]))
    return sorted(out, key=lambda r: -r[2].get("pct_over", 0))


def grab(text, pattern):
    m = re.search(pattern, text)
    return m.group(0) if m else None


def plan_one(sym):
    """entry -> exit -> time machine -> budget -> risk for one symbol. Returns a summary dict."""
    e = run("trader-entry/entry.py", "check", sym, "--setup", "orb", "--write")
    x = run("trader-exit/exit.py", "plan", "--stop", "or-mid", "--target", "2R", "--write")
    t = run("trader-timemachine/timemachine.py", "run", "--write")
    b = run("trader-budget/size.py", "--write")
    r = run("trader-risk/check.py")
    hist = re.search(r"fired (\d+) times: (\d+) target, (\d+) stop, (\d+) neither\. Average R ([+-]\d+\.\d+)", t)
    return {
        "symbol": sym,
        "entry": grab(e, r"(TRIGGERED|WAITING|waiting|EXPIRED|expired|not open yet)[^\n]*"),
        "stop": grab(x, r"Stop\s+Rs [\d,.]+"), "target": grab(x, r"Target\s+Rs [\d,.]+"),
        "entry_px": grab(x, r"Entry\s+Rs [\d,.]+ at [^\n]*"),
        "odds": grab(t, r"target first\s+[\d.]+ %") , "odds2": grab(t, r"stop first\s+[\d.]+ %"),
        "history": hist.group(0) if hist else None,
        "avg_r": float(hist.group(5)) if hist else -9.0,
        "size": grab(b, r"Size: [^\n]*"), "risk": grab(r, r"(PASS|BLOCK)[^\n]*"),
    }


def main():
    ap = argparse.ArgumentParser(description="Morning routine for the India day-trading pack.")
    ap.add_argument("--top", type=int, default=2, help="how many candidates to plan (default 2)")
    ap.add_argument("--no-wait", action="store_true", help="do not wait for the 9:35 IST bar")
    args = ap.parse_args()
    lines = []

    def say(s=""):
        print(s, flush=True)
        lines.append(s)

    say("MORNING ROUTINE  %s IST" % now_ist().strftime("%Y-%m-%d %H:%M"))
    clock = run("trader-alerts/alerts.py", "clock").strip().splitlines()
    say(clock[0] if clock else "clock unavailable")
    if clock and "NSE OPEN" not in clock[0] and "before the open" not in clock[0].lower():
        say("The market is not open for trading right now; the scans need today's bars. Stopping.")
        return 0

    say("\nMARKET AND SECTORS (daily bars, Yahoo)")
    for sym, name in INDICES:
        say("  " + index_row(sym, name))

    say("\nPRE-MARKET SCAN (daily setups, affordable for your capital)")
    os.makedirs("trader", exist_ok=True)
    run("trader-scanner/scan.py", "universe")
    out = run("trader-scanner/scan.py", "daily", "--affordable")
    say("  " + (grab(out, r"Wrote trader/watchlist\.json[^\n]*") or out.strip()[-200:]))
    shutil.copy("trader/watchlist.json", "trader/morning-daily.json")

    if not args.no_wait:
        wait_for_first_bar()
    say("\nOPENING-RANGE SCAN")
    out = run("trader-scanner/scan.py", "orb", "--affordable")
    say("  " + (grab(out, r"Wrote trader/watchlist\.json[^\n]*") or out.strip()[-200:]))
    shutil.copy("trader/watchlist.json", "trader/morning-orb.json")

    try:
        cands = candidates(load("trader/morning-daily.json"), load("trader/morning-orb.json"))
    except (OSError, ValueError, KeyError) as exc:
        say("Could not read the scan results: %s" % exc)
        return 1
    say("\nCANDIDATES (a daily breakout or bull flag AND an opening-range breakout today): %d" % len(cands))
    for sym, d, o in cands[:12]:
        say("  %-12s RSI %5.1f  %-22s ORB +%.2f%% at %s" % (sym, d.get("rsi", 0), "+".join(d["setups"]),
                                                          o.get("pct_over", 0), o.get("at")))
    if not cands:
        say("\nNo chart has both signals. No trade today is a valid outcome.")
    else:
        plans = [plan_one(sym) for sym, _, _ in cands[:max(1, args.top)]]
        plans.sort(key=lambda p: -p["avg_r"])
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import track_record
            track_record.record_plans(plans, now_ist().strftime("%Y-%m-%d"))
        except Exception as exc:
            say("(could not add today's plans to trader/journal.json: %s)" % exc)
        say("\nTRADE PLANS (ranked by the Time Machine's historical average R for this rule)")
        for p in plans:
            say("\n  %s" % p["symbol"])
            for k in ("entry", "entry_px", "stop", "target", "odds", "odds2", "history", "size", "risk"):
                if p.get(k):
                    say("    %-9s %s" % (k, p[k]))
        best = plans[0]
        if best["avg_r"] > 0.15:
            say("\nBest on the numbers: %s (history average R %+.2f). Still a plan, not a prediction." % (best["symbol"], best["avg_r"]))
        else:
            say("\nNo candidate has a clear historical edge (best average R %+.2f). Skipping is a fair call." % best["avg_r"])
    say("\nF&O: stock options are not planned here. Check lot size, premium and spread in your broker app,")
    say("Rs 50,000 cap, monthly expiry, never within 2 trading days of expiry. Nothing was placed.")
    say("Not financial advice. Rules produce lists of charts, not predictions.")
    path = os.path.join("trader", "morning-%s.txt" % now_ist().strftime("%Y-%m-%d"))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\nSaved %s" % path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
