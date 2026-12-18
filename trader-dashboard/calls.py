#!/usr/bin/env python3
"""Daily CE and PE call list (swing, monthly stock options). Standard library only.

    python3 trader-dashboard/calls.py                # both sides, top 5 each
    python3 trader-dashboard/calls.py --top 8 --budget 40000

Scans the Nifty 500 on Yahoo daily bars (liquid names only) and lists, for BOTH sides:
  CE: close above the prior 20-day high, EMA20 above EMA50, price above EMA20, industry rising
  PE: close below the prior 20-day low,  EMA20 below EMA50, price below EMA20, industry falling
with an ATR stop and target on the stock, the next monthly expiry that is at least 20 days
away, the nearest ATM strike, an estimated premium per share, and the biggest lot size that
still fits your budget (look up the real lot size and premium in your broker app).

Honest status: the 10-year backtest of the bearish signal found no edge for PE (agle 10 divas
share sarerash upar gayo), and the long swing signal is untested. Both sides are therefore
labelled with their evidence. The premium is a Black-Scholes style estimate, not a quote.
It never places an order. Not financial advice.
"""

import argparse
import concurrent.futures
import csv
import datetime
import json
import math
import os
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
UA = "Mozilla/5.0 (compatible; day-trader-skill)"
LIST = os.path.join(ROOT, "webapp", "data", "ind_nifty500list.csv")
MIN_TURNOVER = 1e9  # average daily traded value, rupees: a rough "F&O-grade liquidity" filter


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return json.load(urllib.request.urlopen(req, timeout=25))


def bars(symbol):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=6mo&interval=1d" % symbol.replace("&", "%26").replace("^", "%5E")
    q = get_json(url)["chart"]["result"][0]["indicators"]["quote"][0]
    rows = [r for r in zip(q["open"], q["high"], q["low"], q["close"], q["volume"]) if None not in r]
    return rows


def ema(x, n):
    k, e, out = 2.0 / (n + 1), x[0], []
    for v in x:
        e = v * k + e * (1 - k)
        out.append(e)
    return out


def rsi(c, n=14):
    gains = [max(c[i] - c[i - 1], 0) for i in range(1, len(c))][-n:]
    losses = [max(c[i - 1] - c[i], 0) for i in range(1, len(c))][-n:]
    ag, al = sum(gains) / n, sum(losses) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def analyse(sym, rows):
    if len(rows) < 60:
        return None
    o, h, l, c, v = [list(x) for x in zip(*rows)]
    e20, e50 = ema(c, 20), ema(c, 50)
    atr = sum(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(-14, 0)) / 14
    avg_v = sum(v[-21:-1]) / 20 or 1
    turnover = sum(c[i] * v[i] for i in range(-21, -1)) / 20
    rets = [math.log(c[i] / c[i - 1]) for i in range(-60, 0)]
    mean = sum(rets) / len(rets)
    vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)) * math.sqrt(252)
    return {"sym": sym, "px": c[-1], "hi20": max(h[-21:-1]), "lo20": min(l[-21:-1]), "e20": e20[-1], "e50": e50[-1],
            "rsi": rsi(c), "atr": atr, "vr": v[-1] / avg_v, "turnover": turnover, "vol": vol, "r20": c[-1] / c[-21] - 1}


def next_expiry(today):
    """Monthly stock F&O expiry: the last Tuesday of the month. First one at least 20 days away."""
    y, m = today.year, today.month
    for _ in range(4):
        nxt = datetime.date(y + (m == 12), m % 12 + 1, 1)
        d = nxt - datetime.timedelta(days=1)
        while d.weekday() != 1:
            d -= datetime.timedelta(days=1)
        if (d - today).days >= 20:
            return d
        y, m = nxt.year, nxt.month


def strike_step(px):
    return 5 if px < 250 else 10 if px < 1000 else 20 if px < 2000 else 50 if px < 5000 else 100


def atm_premium(px, vol, days):
    return 0.4 * px * vol * math.sqrt(days / 365.0)  # ATM approximation, no rates or skew


def build(a, side, expiry, today, budget):
    days = (expiry - today).days
    step = strike_step(a["px"])
    strike = round(a["px"] / step) * step
    prem = atm_premium(a["px"], a["vol"], days)
    sign = 1 if side == "CE" else -1
    return {"symbol": a["sym"], "side": side, "px": round(a["px"], 2), "strike": strike, "expiry": expiry.isoformat(),
            "stop": round(a["px"] - sign * 2 * a["atr"], 2), "target": round(a["px"] + sign * 3 * a["atr"], 2),
            "premium_est": round(prem, 1), "max_lot_fits": int(budget // prem) if prem else 0,
            "rsi": round(a["rsi"], 1), "vol_ratio": round(a["vr"], 2), "ind_20d": round(a["ind"] * 100, 1)}


def main():
    ap = argparse.ArgumentParser(description="Daily CE and PE call list.")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--budget", type=float, default=40000, help="rupees you would put in one option buy")
    args = ap.parse_args()
    today = datetime.datetime.now(IST).date()
    names = {r["Symbol"]: r["Industry"] for r in csv.DictReader(open(LIST, encoding="utf-8"))}

    def one(sym):
        try:
            return analyse(sym, bars(sym + ".NS"))
        except Exception:
            return None

    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        got = [a for a in pool.map(one, sorted(names)) if a and a["turnover"] >= MIN_TURNOVER]
    by_ind = {}
    for a in got:
        by_ind.setdefault(names[a["sym"]], []).append(a["r20"])
    for a in got:
        grp = by_ind[names[a["sym"]]]
        a["ind"] = sum(grp) / len(grp)
    try:
        nb = bars("^NSEI")
        nc = [r[3] for r in nb]
        regime = "Nifty %.0f, %+.1f%% vs EMA20, %+.1f%% vs EMA50" % (nc[-1], (nc[-1] / ema(nc, 20)[-1] - 1) * 100, (nc[-1] / ema(nc, 50)[-1] - 1) * 100)
    except Exception:
        regime = "Nifty trend unavailable"
    expiry = next_expiry(today)
    ce = sorted([a for a in got if a["px"] > a["hi20"] and a["e20"] > a["e50"] and a["px"] > a["e20"] and a["ind"] > 0 and a["rsi"] < 78],
                key=lambda a: -a["vr"])[:args.top]
    pe = sorted([a for a in got if a["px"] < a["lo20"] and a["e20"] < a["e50"] and a["px"] < a["e20"] and a["ind"] < 0 and a["rsi"] > 22],
                key=lambda a: -a["vr"])[:args.top]
    out = {"date": today.isoformat(), "regime": regime, "expiry": expiry.isoformat(),
           "CE": [build(a, "CE", expiry, today, args.budget) for a in ce], "PE": [build(a, "PE", expiry, today, args.budget) for a in pe]}
    print("DAILY CALLS %s IST  |  %s  |  liquid names scanned: %d" % (datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M"), regime, len(got)))
    print("Expiry used: %s (monthly, at least 20 days away). Budget per option buy: Rs %.0f\n" % (expiry, args.budget))
    notes = {"CE": "evidence: swing breakout signal is UNTESTED here",
             "PE": "evidence: 10-year backtest found NO edge for PE on this signal (stocks bounced); treat as low conviction"}
    for side in ("CE", "PE"):
        print("%s CALLS  (%s)" % (side, notes[side]))
        if not out[side]:
            print("  none qualify today\n")
        for r in out[side]:
            print("  %-11s %9.2f  %s %6g  stock stop %9.2f target %9.2f | est. premium Rs %6.1f/share, fits if lot size <= %d | RSI %.0f vol %.1fx industry 20d %+.1f%%" % (
                r["symbol"], r["px"], side, r["strike"], r["stop"], r["target"], r["premium_est"], r["max_lot_fits"], r["rsi"], r["vol_ratio"], r["ind_20d"]))
        print()
    print("Check the real lot size and premium in your broker app first. Rs 50,000 cap, one position. Nothing was placed. Not financial advice.")
    os.makedirs("trader", exist_ok=True)
    with open(os.path.join("trader", "calls-%s.json" % today.isoformat()), "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)


if __name__ == "__main__":
    main()
