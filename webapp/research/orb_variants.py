"""Variants of the opening-range breakout, plus the course's Module 7 pullback setup, on the same 5-minute bars (research only).

Every rule below was FIXED BEFORE the first run; nothing was tuned on the results. Six rules are tested, so one could look good
by luck: a variant counts as EDGE only if it also holds in the later half of the data (the holdout) on its own.

  V0  app rule (reference): first 5-min close above the 15-min opening-range high, stop at the range midpoint, 2R target
  V1  same entry, stop at the opening-range LOW (trader-exit's or_low): a wider stop, so costs are a smaller share of R
  V2  V0 only on NIFTY uptrend days: yesterday's NIFTY close above its 50-day average (known before the open)
  V3  V0 only with volume: volume from 09:15 through the breakout bar at least 1.5x the average of the same window on the
      stock's previous 20 sessions
  V4  V1 + V2 + V3 together
  V5  course Module 7: 15-minute trend up (last closed 15-min close above its 20-bar EMA and the EMA higher than 3 bars ago),
      price above VWAP, a 5-min pullback bar from 09:45 whose low comes within 0.1% of VWAP (or below) and closes above VWAP,
      entry when the NEXT 5-min bar closes above the pullback bar's high, stop at the pullback bar's low (0.05 tick, rounded
      down), target 2R

Shared with orb_study.py, unchanged: long only, one trade per stock per day, entries close by 15:00, a bar touching stop and
target counts as the stop, a bar opening through the stop exits at its open, flat at the 15:15 bar close, intraday costs plus
0.05% slippage per side (also 0, 0.1, 0.2), day-clustered 95% intervals.

Verdict per variant (mechanical): NO EDGE if the full-period OR the holdout average is <= 0. EDGE needs all of: full-period
interval above zero, holdout interval above zero, the earlier half positive, still positive at 0.1% slippage, and at least 60%
of calendar years (20+ trades) positive. Otherwise INCONCLUSIVE.

NIFTY daily closes come from Yahoo (webapp/data/nifty_daily.json, fetched with curl): unofficial, used only for the filter.

    python orb_variants.py        # writes output/orb_variants_report.md and .json"""
import datetime
import json
import math
import os
import random
import sys
from decimal import Decimal

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import orb_study as O  # noqa: E402  (also puts webapp/backend on the path)
from dtapp import legacy  # noqa: E402
from dtapp.clock import IST  # noqa: E402

NIFTY = os.path.join(os.path.dirname(HERE), "data", "nifty_daily.json")
NIFTY_SMA = 50
RVOL_DAYS, RVOL_MIN = 20, 1.5
EMA15, EMA_RISE_BACK = 20, 3
VWAP_TOUCH = 0.001
FIRST_PULLBACK_SLOT = 6          # the 09:45 bar: two 15-minute bars have closed by its start
TICK = 0.05
VARIANTS = ("V0", "V1", "V2", "V3", "V4", "V5")
NAMES = {"V0": "app rule: OR-high breakout, stop OR mid", "V1": "stop at OR low", "V2": "V0 on NIFTY uptrend days",
         "V3": "V0 with 1.5x relative volume", "V4": "OR-low stop + NIFTY uptrend + volume", "V5": "Module 7: 15-min trend, VWAP pullback, 1:2"}


# ------------------------------------------------------------------ context (pure, prior data only)
def nifty_uptrend(path=NIFTY):
    """{date: True/False}: was the PREVIOUS session's NIFTY close above its 50-day average (that average ending yesterday)?"""
    with open(path, encoding="utf-8") as fh:
        r = json.load(fh)["chart"]["result"][0]
    rows = [(datetime.datetime.fromtimestamp(t, IST).date(), c) for t, c in zip(r["timestamp"], r["indicators"]["quote"][0]["close"]) if c]
    out = {}
    for i in range(NIFTY_SMA, len(rows)):
        prev = [c for _, c in rows[i - NIFTY_SMA:i]]
        out[rows[i][0]] = prev[-1] > sum(prev) / len(prev)
    return out


def normal(day, d):
    return d.weekday() < 5 and len(day) >= 30


def cum_volume(day):
    out, run = [], 0.0
    for s in range(O.NSLOTS):
        run += day[s][4] if s in day else 0.0
        out.append(run)
    return out


class StockCtx:
    """Per-stock prior-data helpers: relative volume and the 15-minute EMA trend, built in date order."""

    def __init__(self, days):
        self.dates = [d for d in sorted(days) if normal(days[d], d)]
        self.idx = {d: i for i, d in enumerate(self.dates)}
        self.cum = {d: cum_volume(days[d]) for d in self.dates}
        self.trend = {}                      # date -> {end_slot: (close, ema, ema_back)}
        ema, hist = None, []
        k = 2.0 / (EMA15 + 1)
        for d in self.dates:
            day, marks = days[d], {}
            for g in range(O.NSLOTS // 3):
                slots = [s for s in range(3 * g, 3 * g + 3) if s in day]
                if not slots:
                    continue
                c = day[slots[-1]][3]
                ema = c if ema is None else ema + k * (c - ema)
                hist.append(ema)
                back = hist[-1 - EMA_RISE_BACK] if len(hist) > EMA_RISE_BACK else None
                marks[3 * g + 2] = (c, ema, back)
            self.trend[d] = marks

    def rvol(self, d, s):
        i = self.idx.get(d)
        if i is None or i < RVOL_DAYS:
            return None
        avg = sum(self.cum[x][s] for x in self.dates[i - RVOL_DAYS:i]) / RVOL_DAYS
        return self.cum[d][s] / avg if avg > 0 else None

    def trend_up(self, d, upto_slot):
        """Uses only 15-minute bars that CLOSED by the end of 5-minute slot upto_slot."""
        done = [m for e, m in self.trend.get(d, {}).items() if e <= upto_slot]
        if not done:
            return False
        c, ema, back = done[-1]
        return back is not None and c > ema and ema > back


# ------------------------------------------------------------------ signals: -> ((slot, entry, stop, target), None) or (None, reason)
def plan(entry, rule, orr):
    ex = legacy.exit_()
    try:
        p = ex.compute(Decimal(str(round(entry, 2))), rule, None, "r", Decimal(O.TARGET_R), round(orr[0], 2), round(orr[1], 2))
    except ex.PlanError:
        return None
    return float(p["entry"]), float(p["stop"]), float(p["target"])


def breakout(day, rule):
    orr = O.opening_range(day)
    if orr is None:
        return None, "opening range incomplete"
    s = O.find_trigger(day)
    if s is None:
        return None, "no breakout"
    p = plan(day[s][3], rule, orr)
    return ((s,) + p, None) if p else (None, "no valid exit plan")


def vwap_at(day, s):
    pv = v = 0.0
    for j in range(s + 1):
        if j in day:
            o, h, l, c, vol = day[j]
            pv += (h + l + c) / 3.0 * vol
            v += vol
    return pv / v if v else None


def module7(day, d, ctx):
    pv = vol = 0.0
    for p in range(0, O.LAST_ENTRY_SLOT):
        if p in day:                                    # running VWAP through bar p (bars up to p only)
            _o, _h, _l, _c, _v = day[p]
            pv += (_h + _l + _c) / 3.0 * _v
            vol += _v
        if p < FIRST_PULLBACK_SLOT or p not in day or (p + 1) not in day:
            continue
        o, h, l, c, _ = day[p]
        vw = pv / vol if vol else None
        if vw is None or not ctx.trend_up(d, p) or not (l <= vw * (1 + VWAP_TOUCH) and c > vw):
            continue
        entry = day[p + 1][3]
        if entry <= h:
            continue
        stop = math.floor(round(l / TICK, 6)) * TICK
        if stop >= entry:
            continue
        return (p + 1, entry, round(stop, 2), round(entry + O.TARGET_R * (entry - stop), 2)), None
    return None, "no pullback setup"


def signal(v, day, d, ctx, up):
    if v == "V5":
        return module7(day, d, ctx)
    sig, why = breakout(day, "or_low" if v in ("V1", "V4") else "or_mid")
    if sig is None:
        return None, why
    if v in ("V2", "V4") and not up.get(d, False):
        return None, "NIFTY not in uptrend (or no NIFTY close)"
    if v in ("V3", "V4"):
        rv = ctx.rvol(d, sig[0])
        if rv is None or rv < RVOL_MIN:
            return None, "relative volume under %.1fx (or under 20 days of history)" % RVOL_MIN
    return sig, None


def walk(day, sig):
    """Exit rules identical to orb_study.trade."""
    s, entry, stop, target = sig
    last_close, px, why = None, None, "time"
    for j in range(s + 1, O.LAST_EXIT_SLOT + 1):
        if j not in day:
            continue
        o, h, l, c, _ = day[j]
        if l <= stop:
            px, why = (stop if o > stop else o), "stop"
            break
        if h >= target:
            px, why = target, "target"
            break
        last_close = c
    if px is None:
        if last_close is None:
            return None
        px = last_close
    risk = entry - stop
    return {"slot": s, "entry": entry, "stop": stop, "target": target, "exit": px, "reason": why,
            "r0": (px - entry) / risk, "cr": entry / risk, "risk_pct": 100.0 * risk / entry}


# ------------------------------------------------------------------ checks
def check_lookahead(stocks, ctxs, up, n=200, seed=O.SEED):
    """For each variant, re-run the signal on sampled days with every bar after the entry bar removed: same entry."""
    rng, out = random.Random(seed), {}
    keys = [(s, d) for s, days in stocks.items() for d in days if normal(days[d], d)]
    for v in VARIANTS:
        bad = checked = 0
        for sym, d in rng.sample(keys, min(len(keys), 4000)):
            sig, _ = signal(v, stocks[sym][d], d, ctxs[sym], up)
            if sig is None:
                continue
            cut = {k: x for k, x in stocks[sym][d].items() if k <= sig[0]}
            again, _ = signal(v, cut, d, ctxs[sym], up)
            checked += 1
            bad += 0 if again == sig else 1
            if checked >= n:
                break
        out[v] = {"checked": checked, "mismatches": bad}
    return out


def check_v0_matches_orb_study(stocks, n=300, seed=O.SEED):
    rng, bad, checked = random.Random(seed), 0, 0
    keys = [(s, d) for s, days in stocks.items() for d in days if normal(days[d], d)]
    for sym, d in rng.sample(keys, min(len(keys), n)):
        day = stocks[sym][d]
        a, _ = O.trade(day)
        sig, _ = breakout(day, "or_mid")
        b = walk(day, sig) if sig else None
        checked += 1
        if (a is None) != (b is None) or (a and abs(a["r0"] - b["r0"]) > 1e-9):
            bad += 1
    return {"checked": checked, "mismatches": bad}


# ------------------------------------------------------------------ study
def verdict(r):
    f, h1, h2 = r["all_period"], r["halves"]["first"], r["halves"]["second"]
    if f.get("n", 0) < 300 or f.get("days", 0) < O.MIN_DAYS:
        return "INCONCLUSIVE", "only %d trades on %d days" % (f.get("n", 0), f.get("days", 0))
    if f["avg_R"] <= 0 or not h2.get("n") or h2["avg_R"] <= 0:
        return "NO EDGE", "average %.3f R over the whole period, %.3f R in the holdout half" % (f["avg_R"], h2.get("avg_R", float("nan")))
    why = []
    if not (f["ci95"] and f["ci95"][0] > 0):
        why.append("full-period interval %s not above zero" % (f["ci95"],))
    if not (h2.get("ci95") and h2["ci95"][0] > 0):
        why.append("holdout interval %s not above zero" % (h2.get("ci95"),))
    if not (h1.get("n") and h1["avg_R"] > 0):
        why.append("earlier half not positive")
    if r["slippage_sensitivity"]["0.1"] <= 0:
        why.append("negative at 0.1% slippage")
    yrs = [m for m in r["by_year"].values() if m.get("n", 0) >= O.MIN_YEAR_SIGNALS]
    pos = sum(1 for m in yrs if m["avg_R"] > 0)
    if not yrs or pos / float(len(yrs)) < 0.6:
        why.append("only %d of %d years positive" % (pos, len(yrs)))
    if why:
        return "INCONCLUSIVE", "positive on average but: " + "; ".join(why)
    return "EDGE", "positive in the holdout, both halves and most years, robust to slippage (still needs the forward paper log)"


def study(stocks, up, boot=O.M.BOOT, seed=O.SEED):
    rng = np.random.default_rng(seed)
    ctxs = {s: StockCtx(days) for s, days in stocks.items()}
    rows = {v: [] for v in VARIANTS}
    skips = {v: {} for v in VARIANTS}
    for sym, days in stocks.items():
        for d in sorted(days):
            day = days[d]
            if not normal(day, d):
                continue
            for v in VARIANTS:
                sig, why = signal(v, day, d, ctxs[sym], up)
                t = walk(day, sig) if sig else None
                if t is None:
                    why = why or "no bars after the entry"
                    skips[v][why] = skips[v].get(why, 0) + 1
                    continue
                rows[v].append(dict(t, sym=sym, date=d.isoformat(), k=d.toordinal()))
    alld = sorted({r["date"] for r in rows["V0"]})
    cut = alld[len(alld) // 2]
    slip = O.C.INTRADAY["slippage_pct_per_side_default"]
    res = {"stocks": len(stocks), "period": "%s to %s" % (alld[0], alld[-1]), "holdout_from": cut,
           "checks": {"look_ahead": check_lookahead(stocks, ctxs, up), "v0_equals_orb_study": check_v0_matches_orb_study(stocks)},
           "nifty_days": len(up), "nifty_up_share_pct": round(100.0 * sum(up.values()) / max(len(up), 1), 1), "variants": {}}
    for v in VARIANTS:
        rs = rows[v]
        r = {"name": NAMES[v], "skips": skips[v], "trades": len(rs)}
        if rs:
            r["all_period"] = O.block(rs, slip, rng, boot)
            r["halves"] = {"first": O.block([x for x in rs if x["date"] < cut], slip, rng, boot),
                           "second": O.block([x for x in rs if x["date"] >= cut], slip, rng, boot)}
            r["by_year"] = {y: O.block([x for x in rs if x["date"][:4] == y], slip, rng, boot) for y in sorted({x["date"][:4] for x in rs})}
            r["slippage_sensitivity"] = {("%g" % sl): round(float(O.net_r(rs, sl).mean()), 4) for sl in O.SLIP_GRID}
            r["gross_avg_R"] = round(float(np.mean([x["r0"] for x in rs])), 4)
            r["avg_risk_pct"] = round(float(np.mean([x["risk_pct"] for x in rs])), 3)
            r["cost_R"] = round(r["gross_avg_R"] - float(O.net_r(rs, slip).mean()), 4)
            r["exits"] = {w: sum(1 for x in rs if x["reason"] == w) for w in ("target", "stop", "time")}
            r["verdict"] = list(verdict(r))
        else:
            r["verdict"] = ["INCONCLUSIVE", "no trades"]
        res["variants"][v] = r
    return res


def write(res, md, js):
    os.makedirs(os.path.dirname(md), exist_ok=True)
    with open(js, "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1, default=float)
    L = ["# ORB variants and the Module 7 pullback (5-minute bars from Angel One)", "",
         "Research only. Rules fixed before the first run; %d variants tested, so the holdout half must confirm any good result." % len(VARIANTS), "",
         "- %d stocks, %s; holdout (later half) from %s" % (res["stocks"], res["period"], res["holdout_from"]),
         "- NIFTY filter: %d days, uptrend on %s%% of them (Yahoo daily closes, unofficial)" % (res["nifty_days"], res["nifty_up_share_pct"]),
         "- look-ahead check per variant (must be 0): %s" % ", ".join("%s %d/%d" % (v, c["mismatches"], c["checked"]) for v, c in res["checks"]["look_ahead"].items()),
         "- V0 equals orb_study's app rule on %d sampled days: %d mismatches (must be 0)" % (res["checks"]["v0_equals_orb_study"]["checked"], res["checks"]["v0_equals_orb_study"]["mismatches"]),
         "- costs: intraday model plus 0.05% slippage per side", "",
         "| variant | verdict | trades | days | win % | avg R net | 95% CI | earlier half | holdout half | holdout CI | before costs | cost R | stop % |",
         "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for v, r in res["variants"].items():
        a = r.get("all_period") or {}
        if not a.get("n"):
            L.append("| %s %s | %s | 0 | | | | | | | | | | |" % (v, r["name"], r["verdict"][0]))
            continue
        h1, h2 = r["halves"]["first"], r["halves"]["second"]
        L.append("| %s %s | **%s** | %d | %d | %.1f | %.3f | %s | %.3f | %.3f | %s | %.3f | %.3f | %.2f |" % (
            v, r["name"], r["verdict"][0], a["n"], a["days"], a["win_pct"], a["avg_R"], a["ci95"],
            h1.get("avg_R", float("nan")), h2.get("avg_R", float("nan")), h2.get("ci95"), r["gross_avg_R"], r["cost_R"], r["avg_risk_pct"]))
    L += ["", "## Why each verdict", ""]
    for v, r in res["variants"].items():
        L.append("- **%s** (%s): %s" % (v, r["verdict"][0], r["verdict"][1]))
    L += ["", "## Detail", ""]
    for v, r in res["variants"].items():
        if not r.get("all_period", {}).get("n"):
            continue
        L.append("- %s: exits %s; avg R by slippage 0/0.05/0.1/0.2%%: %s; by year: %s; skipped: %s" % (
            v, json.dumps(r["exits"]), list(r["slippage_sensitivity"].values()),
            ", ".join("%s %.3f (n %d)" % (y, m["avg_R"], m["n"]) for y, m in r["by_year"].items() if m.get("n")), json.dumps(r["skips"])))
    L += ["", "Not tested: news, options, portfolio limits, short selling, live-feed delay. Any EDGE here still needs the forward paper log."]
    with open(md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


def main():
    stocks = O.load_all()
    if not stocks:
        print("No data in %s: run orb_data.py first." % O.DATA)
        return 1
    if not os.path.exists(NIFTY):
        print("Missing %s (NIFTY daily closes from Yahoo)." % NIFTY)
        return 1
    res = study(stocks, nifty_uptrend())
    md, js = os.path.join(O.OUT, "orb_variants_report.md"), os.path.join(O.OUT, "orb_variants_report.json")
    write(res, md, js)
    for v, r in res["variants"].items():
        print("%s %-45s %s: %s" % (v, r["name"], r["verdict"][0], r["verdict"][1]))
    print("report:", md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
