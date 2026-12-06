"""Opening-range-breakout (ORB) backtest on years of 5-minute bars (research only: changes no signal, stop, size, risk check or order).

This is the strategy the live app actually builds its CANDIDATE cards from. Rules are the app's, unchanged and fixed in advance:
  * opening range = the first three 5-minute bars (09:15 to 09:30); its high is the level
  * entry = the close of the first 5-minute bar that closes ABOVE the level, closing between 09:30 and 15:00 (long only)
  * stop = the range midpoint rounded down to the 0.05 tick (trader-exit's `or_mid`, called as is), target = 2R above the entry
  * exit = stop or target, whichever a later bar touches first (a bar touching both counts as the STOP), else the close of the
    bar ending 15:15 (flat by); a bar that opens through the stop exits at its open
  * one trade per stock per day
Costs: the intraday cost model (india_costs_intraday.json) plus 0.05% slippage per side (tested at 0, 0.05, 0.1, 0.2).

What it does NOT test: the news filter (no historical news exists), options (Angel does not serve expired option history), the
2-position / Rs 50,000 portfolio limits (this is the signal-level edge per trade), or short selling.

Checks before any result is believed: (1) for sampled days the rule is re-run with data cut at the trigger bar (no look-ahead);
(2) for sampled days the result is compared with the app's own trader-entry `evaluate` (same trigger bar and price).
Verdict is mechanical (EDGE needs every condition in verdict(); losing money is NO EDGE).

Honest limits: today's F&O list (survivorship), Angel's bars (about 2 to 3% of bars are missing; a stock-day needs its three range
bars, later missing bars are skipped, and the share of days with NO bar missing before 15:00 is reported because the app's scanner
needs that), unadjusted-vs-adjusted prices unverified across splits, slippage is an assumption, cost rates not yet verified.

    python orb_study.py                  # reads webapp/data/orb5m/ (run orb_data.py first), writes output/orb_report.md and .json"""
import argparse
import datetime
import json
import os
import random
import sys
from decimal import Decimal

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))

import india_costs as C  # noqa: E402
import ml_meta_label as M  # noqa: E402
from dtapp import clock, legacy  # noqa: E402
from dtapp.clock import IST  # noqa: E402

DATA = os.path.join(os.path.dirname(HERE), "data", "orb5m")
OUT = os.path.join(HERE, "output")
OR_BARS = 3                  # 15 minutes of 5-minute bars
LAST_ENTRY_SLOT = 68         # the bar starting 14:55 closes at 15:00, the entry cutoff
LAST_EXIT_SLOT = 71          # the bar starting 15:10 closes at 15:15, flat by
NSLOTS = 75
OPEN_MINUTE = 9 * 60 + 15
TARGET_R = 2
TRADE_VALUE = 20_000.0
SLIP_GRID = (0.0, 0.05, 0.10, 0.20)
MIN_DAYS = 200
MIN_YEAR_SIGNALS = 20
SEED = 7


# ------------------------------------------------------------------ data

def load_days(rows):
    """[[epoch, o, h, l, c, v], ...] -> {date: {slot: (o, h, l, c, v)}} on the 5-minute grid inside 09:15 to 15:30 IST."""
    days = {}
    for t, o, h, l, c, v in rows:
        d = datetime.datetime.fromtimestamp(t, IST)
        m = d.hour * 60 + d.minute - OPEN_MINUTE
        if d.second or m < 0 or m % 5 or m // 5 >= NSLOTS:
            continue
        days.setdefault(d.date(), {})[m // 5] = (o, h, l, c, v)
    return days


def load_all(folder=DATA, limit=0):
    out = {}
    names = sorted(f for f in os.listdir(folder) if f.endswith(".json")) if os.path.isdir(folder) else []
    for f in names[:limit] if limit else names:
        with open(os.path.join(folder, f), encoding="utf-8") as fh:
            doc = json.load(fh)
        out[doc["symbol"]] = load_days(doc["rows"])
    return out


# ------------------------------------------------------------------ the rule (pure)

def opening_range(day):
    """(high, low) of the first three bars, or None if any is missing."""
    if any(s not in day for s in range(OR_BARS)):
        return None
    return max(day[s][1] for s in range(OR_BARS)), min(day[s][2] for s in range(OR_BARS))


def find_trigger(day, upto=LAST_ENTRY_SLOT):
    """Slot of the first bar after the range that closes above the range high, or None."""
    orr = opening_range(day)
    if orr is None:
        return None
    for s in range(OR_BARS, min(upto, LAST_ENTRY_SLOT) + 1):
        if s in day and day[s][3] > orr[0]:
            return s
    return None


def trade(day, entry_slot=None):
    """-> ({trade fields}, None) or (None, reason). entry_slot=None takes the first breakout bar; a given slot is the
    random-entry baseline (same stop rule and exits, any bar after the range)."""
    exit_mod = legacy.exit_()
    orr = opening_range(day)
    if orr is None:
        return None, "opening range incomplete"
    s = find_trigger(day) if entry_slot is None else entry_slot
    if s is None or s not in day:
        return None, "no breakout"
    entry = day[s][3]
    try:
        plan = exit_mod.compute(Decimal(str(round(entry, 2))), "or_mid", None, "r", Decimal(TARGET_R), round(orr[0], 2), round(orr[1], 2))
    except exit_mod.PlanError:
        return None, "no valid exit plan"
    entry, stop, target = float(plan["entry"]), float(plan["stop"]), float(plan["target"])
    last_close, last_slot, why, px = None, None, "time", None
    for j in range(s + 1, LAST_EXIT_SLOT + 1):
        if j not in day:
            continue
        o, h, l, c, _ = day[j]
        if l <= stop:                       # stop first: a bar touching both counts as the loss
            px, why, last_slot = (stop if o > stop else o), "stop", j
            break
        if h >= target:
            px, why, last_slot = target, "target", j
            break
        last_close, last_slot = c, j
    if px is None:
        if last_close is None:
            return None, "no bars after the entry"
        px = last_close
    risk = entry - stop
    return {"slot": s, "entry": entry, "stop": stop, "target": target, "exit": px, "reason": why, "exit_slot": last_slot,
            "r0": (px - entry) / risk, "cr": entry / risk, "risk_pct": 100.0 * risk / entry}, None


def net_r(rows, slip):
    pct = C.round_trip_pct_intraday(TRADE_VALUE, slip)
    return np.array([r["r0"] - pct / 100.0 * r["cr"] for r in rows])


# ------------------------------------------------------------------ checks

def check_no_lookahead(stocks, n=300, seed=SEED):
    """Re-run the trigger on each sampled day with every bar AFTER the trigger bar removed: must give the same bar."""
    rng, pool, bad = random.Random(seed), [], 0
    for sym, days in stocks.items():
        for d, day in days.items():
            if find_trigger(day) is not None:
                pool.append((sym, d))
    sample = rng.sample(pool, min(n, len(pool)))
    for sym, d in sample:
        day = stocks[sym][d]
        s = find_trigger(day)
        cut = {k: v for k, v in day.items() if k <= s}
        if find_trigger(cut) != s:
            bad += 1
    return {"checked": len(sample), "mismatches": bad}


def check_against_app(stocks, n=60, seed=SEED):
    """Compare our trigger with trader-entry's evaluate() on sampled weekdays: same bar and same trigger price."""
    entry_mod, rng, pool, bad, notes = legacy.entry(), random.Random(seed), [], 0, []
    for sym, days in stocks.items():
        for d, day in days.items():
            if d.weekday() < 5 and len(day) >= 60 and opening_range(day):
                pool.append((sym, d))
    sample = rng.sample(pool, min(n, len(pool)))
    for sym, d in sample:
        day = stocks[sym][d]
        base = datetime.datetime.combine(d, datetime.time(9, 15), IST)
        bars = [{"t": int((base + datetime.timedelta(minutes=5 * s)).timestamp()), "o": v[0], "h": v[1], "l": v[2], "c": v[3], "v": int(v[4])}
                for s, v in sorted(day.items())]
        chart = {"symbol": entry_mod.yahoo_symbol(sym), "meta": {}, "bars": bars, "prev_close": None, "data_time": None}
        now = clock.naive_utc(datetime.datetime.combine(d, datetime.time(15, 20), IST))
        ev = entry_mod.evaluate(chart, now, "orb", 15, "5m", None, None, {"no_entries_before": "09:30", "no_entries_after": "15:00"})
        ours = find_trigger(day)
        theirs = ev.get("trigger")
        if (ours is None) != (theirs is None) or (ours is not None and (
                abs(theirs["price"] - round(day[ours][3], 2)) > 0.011 or theirs["bar_index"] != ours)):
            bad += 1
            if len(notes) < 5:
                notes.append("%s %s ours=%s app=%s" % (sym, d, ours, theirs and theirs["bar_index"]))
    return {"checked": len(sample), "mismatches": bad, "examples": notes}


# ------------------------------------------------------------------ the study

def collect(stocks, rng, with_baseline=True):
    rows, base, skips, days_seen, strict_ok, bars_total, bars_missing = [], [], {}, 0, 0, 0, 0
    for sym, days in stocks.items():
        for d in sorted(days):
            day = days[d]
            if d.weekday() >= 5 or len(day) < 30:                  # weekends and special sessions (Muhurat) are not normal days
                continue
            days_seen += 1
            present = sum(1 for s in range(LAST_ENTRY_SLOT + 1) if s in day)
            bars_total += LAST_ENTRY_SLOT + 1
            bars_missing += LAST_ENTRY_SLOT + 1 - present
            strict_ok += 1 if present == LAST_ENTRY_SLOT + 1 else 0
            t, why = trade(day)
            if t is None:
                skips[why] = skips.get(why, 0) + 1
                continue
            row = dict(t, sym=sym, date=d.isoformat(), k=d.toordinal())
            rows.append(row)
            if with_baseline:
                orr = opening_range(day)
                mid = (orr[0] + orr[1]) / 2.0
                cands = [s for s in range(OR_BARS, LAST_ENTRY_SLOT + 1) if s in day and day[s][3] > mid]
                if cands:
                    b, _ = trade(day, entry_slot=rng.choice(cands))
                    if b:
                        base.append(dict(b, sym=sym, date=d.isoformat(), k=d.toordinal()))
    return rows, base, {"stock_days": days_seen, "skips": skips, "strict_days_pct": round(100.0 * strict_ok / max(days_seen, 1), 1),
                        "bars_missing_pct": round(100.0 * bars_missing / max(bars_total, 1), 2)}


def block(rows, slip, rng, boot):
    if not rows:
        return {"n": 0}
    R, days = net_r(rows, slip), np.array([r["k"] for r in rows])
    m = M.metrics(R, days)
    m["days"] = int(len(np.unique(days)))
    m["ci95"] = M.cluster_ci(R, days, rng, boot) if len(rows) >= 30 else None
    return m


def verdict(s):
    """EDGE needs ALL: all-period net avg R > 0 with a day-clustered 95% interval above zero over at least 200 distinct days;
    both chronological halves positive; still positive with 0.1% slippage per side; at least 60% of calendar years (with 20+
    signals) positive; and an interval whose lower bound beats the random-entry average. Net avg R <= 0 is NO EDGE."""
    full = s["all_period"]
    if full["n"] < 500 or full["days"] < MIN_DAYS:
        return "INCONCLUSIVE", "only %d trades on %d days" % (full["n"], full.get("days", 0))
    if full["avg_R"] <= 0:
        return "NO EDGE", "net expectancy is %.3f R per trade after intraday costs and slippage" % full["avg_R"]
    why = []
    if not (full["ci95"] and full["ci95"][0] > 0):
        why.append("the all-period 95%% interval %s is not above zero" % (full["ci95"],))
    h1, h2 = s["halves"]["first"], s["halves"]["second"]
    if not (h1.get("n") and h2.get("n") and h1["avg_R"] > 0 and h2["avg_R"] > 0):
        why.append("the two chronological halves are not both positive")
    if s["slippage_sensitivity"]["0.1"] <= 0:
        why.append("it turns negative with 0.1% slippage per side")
    yrs = [m for m in s["by_year"].values() if m["n"] >= MIN_YEAR_SIGNALS]
    pos = sum(1 for m in yrs if m["avg_R"] > 0)
    if not yrs or pos / float(len(yrs)) < 0.6:
        why.append("only %d of %d years are positive" % (pos, len(yrs)))
    if not (full["ci95"] and full["ci95"][0] > s["random_entry"]["avg_R"]):
        why.append("its interval does not clear the random-entry average")
    if why:
        return "INCONCLUSIVE", "net average is positive but: " + "; ".join(why)
    return "EDGE", "positive in both halves and most years, robust to slippage, and better than random entries (still needs forward proof)"


def study(stocks, boot=M.BOOT, seed=SEED):
    rng_np, rng_py = np.random.default_rng(seed), random.Random(seed)
    rows, base, info = collect(stocks, rng_py)
    res = {"stocks": len(stocks), "info": info, "trades": len(rows), "checks": {
        "look_ahead": check_no_lookahead(stocks), "against_trader_entry": check_against_app(stocks)}}
    res["costs"] = {"round_trip_pct_before_slippage_at_20k": round(C.round_trip_pct_intraday(TRADE_VALUE, 0.0), 4),
                    "verified_on": C.INTRADAY["verified_on"], "slippage_default_pct_per_side": C.INTRADAY["slippage_pct_per_side_default"]}
    if not rows:
        res["verdict"] = ["INCONCLUSIVE", "no trades: is webapp/data/orb5m/ filled? run orb_data.py first"]
        return res
    dates = sorted({r["date"] for r in rows})
    res["period"] = "%s to %s" % (dates[0], dates[-1])
    base_slip = C.INTRADAY["slippage_pct_per_side_default"]
    res["all_period"] = block(rows, base_slip, rng_np, boot)
    cut = dates[len(dates) // 2]
    res["halves"] = {"first": block([r for r in rows if r["date"] < cut], base_slip, rng_np, boot),
                     "second": block([r for r in rows if r["date"] >= cut], base_slip, rng_np, boot), "split_date": cut}
    res["by_year"] = {y: block([r for r in rows if r["date"][:4] == y], base_slip, rng_np, boot) for y in sorted({d[:4] for d in dates})}
    res["slippage_sensitivity"] = {("%g" % sl): round(float(net_r(rows, sl).mean()), 4) for sl in SLIP_GRID}
    res["gross_avg_R_before_costs"] = round(float(np.mean([r["r0"] for r in rows])), 4)
    res["random_entry"] = block(base, base_slip, rng_np, boot) if base else {"n": 0, "avg_R": 0.0}
    res["exits"] = {w: sum(1 for r in rows if r["reason"] == w) for w in ("target", "stop", "time")}
    res["avg_risk_pct_of_entry"] = round(float(np.mean([r["risk_pct"] for r in rows])), 3)
    res["avg_cost_in_R_at_base_slippage"] = round(float(np.mean([r["r0"] for r in rows]) - net_r(rows, base_slip).mean()), 4)
    res["verdict"] = list(verdict(res))
    return res


def write_report(res, md, js):
    os.makedirs(os.path.dirname(md), exist_ok=True)
    with open(js, "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1, default=float)
    a = res.get("all_period") or {}
    L = ["# Opening-range breakout backtest (5-minute bars from Angel One)", "",
         "**Verdict: %s**" % res["verdict"][0], "", res["verdict"][1], "",
         "Research only: nothing here changes any signal, stop, entry, size, risk check or order.", "",
         "## Data and checks", "",
         "- %d stocks, %s, %d stock-days, %d trades" % (res["stocks"], res.get("period", "n/a"), res["info"]["stock_days"], res["trades"]),
         "- bars missing before 15:00: %s%%; stock-days with NO missing bar (what the app's scanner needs): %s%%" % (res["info"]["bars_missing_pct"], res["info"]["strict_days_pct"]),
         "- no trade because: %s" % json.dumps(res["info"]["skips"]),
         "- look-ahead check: %d sampled days, %d mismatches (must be 0)" % (res["checks"]["look_ahead"]["checked"], res["checks"]["look_ahead"]["mismatches"]),
         "- agreement with the app's own trader-entry on %d sampled days: %d mismatches (must be 0) %s" % (
             res["checks"]["against_trader_entry"]["checked"], res["checks"]["against_trader_entry"]["mismatches"], res["checks"]["against_trader_entry"]["examples"] or ""),
         "- costs: intraday model, %s%% round trip at Rs 20,000 before slippage; rates verified on: %s" % (res["costs"]["round_trip_pct_before_slippage_at_20k"], res["costs"]["verified_on"]), ""]
    if a.get("n"):
        L += ["## Result (long only, net of intraday costs and %.2f%% slippage per side)" % res["costs"]["slippage_default_pct_per_side"], "",
              "- %d trades on %d days, win %.1f%%, avg R %.4f, 95%% CI (days resampled) %s, profit factor %s" % (
                  a["n"], a["days"], a["win_pct"], a["avg_R"], a["ci95"], a["profit_factor"]),
              "- before costs: %.4f R. Cost per trade: %.4f R. Average stop distance: %.3f%% of the entry." % (
                  res["gross_avg_R_before_costs"], res["avg_cost_in_R_at_base_slippage"], res["avg_risk_pct_of_entry"]),
              "- exits: %s" % json.dumps(res["exits"]),
              "- random entries after the range, same stop and exits: avg R %.4f (n %d)" % (res["random_entry"].get("avg_R", 0.0), res["random_entry"].get("n", 0)),
              "- average R by slippage per side (0 / 0.05 / 0.1 / 0.2%%): %s" % list(res["slippage_sensitivity"].values()), "",
              "| window | trades | days | avg R | 95% CI | win % |", "| --- | --- | --- | --- | --- | --- |"]
        for name, m in [("first half (before %s)" % res["halves"]["split_date"], res["halves"]["first"]),
                        ("second half", res["halves"]["second"])] + [(y, m) for y, m in res["by_year"].items()]:
            if m.get("n"):
                L.append("| %s | %d | %d | %.4f | %s | %.1f |" % (name, m["n"], m["days"], m["avg_R"], m.get("ci95"), m["win_pct"]))
    L += ["", "## Not tested", "", "The news filter, options, the 2-position and Rs 50,000 portfolio limits, short selling and any live-feed delay. "
          "A positive result here would still need the forward paper log."]
    with open(md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="orb_study.py", description=__doc__.split("\n")[0])
    ap.add_argument("--limit", type=int, default=0, help="only the first N stocks (testing)")
    ap.add_argument("--boot", type=int, default=M.BOOT)
    ap.add_argument("--seed", type=int, default=SEED)
    a = ap.parse_args(argv)
    stocks = load_all(limit=a.limit)
    if not stocks:
        print("No data in %s: run orb_data.py first." % DATA)
        return 1
    res = study(stocks, a.boot, a.seed)
    write_report(res, os.path.join(OUT, "orb_report.md"), os.path.join(OUT, "orb_report.json"))
    print("VERDICT: %s: %s" % tuple(res["verdict"]))
    print("report: %s" % os.path.join(OUT, "orb_report.md"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
