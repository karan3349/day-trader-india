"""Research study (NOT part of the live app): do the market regimes explain when the rule-based signals work?

Purpose: UNDERSTAND market conditions, not to improve the strategy. Regimes come from dtapp.regime with thresholds fixed
in advance. The signals, entry and exit rules, costs and data are exactly those of ml_meta_label.py (score >= 6, entry at
the next open, 1.5 ATR stop, 2R target, 10 days, 0.2% round trip), so the numbers are comparable.

Steps:
  1. Verify the regimes use no future bars: re-classify 150 random Nifty days from data truncated at that day.
  2. Attach the regime of the signal day to every signal and tabulate net R per regime label (day-clustered 95% CI).
  3. Chronological out-of-sample gating test, one per regime dimension: in the TRAINING period (first 60% of signal days)
     find the label with the best average R (at least 200 signals); in the TEST period (after an embargo) look only at
     signals in that label and compare with random subsets of the same size. Alpha = 0.05 / 3 dimensions.
  4. Mechanical verdict per dimension: EDGE needs p below alpha, net R > 0 at 0.2% AND 0.4% costs and being better than
     the pool mean in both halves of the test period. Net R <= 0 is NO EDGE. Too few signals is INCONCLUSIVE.

Nothing here changes any signal, stop, entry, size, risk check or order."""
import datetime
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ml_meta_label as M  # noqa: E402
from dtapp import discovery as D  # noqa: E402
from dtapp import regime as R  # noqa: E402

DIMENSIONS = ("trend", "volatility", "structure")
ALPHA = 0.05 / len(DIMENSIONS)
MIN_TRAIN_LABEL = 200
MIN_DAYS = 20             # distinct test days required: signals on one day move together, so n alone proves little
TRAIN_FRACTION = 0.6


def regimes_for(index):
    """{bar index k: labels dict} for every bar the classifier can judge."""
    return {k: R.labels(R.classify(index, k)) for k in range(R.MIN_BARS - 1, index["n"])}


def check_regime_no_lookahead(index, n=150, seed=M.SEED):
    import random
    rr = random.Random(seed)
    ks = rr.sample(range(R.MIN_BARS - 1, index["n"]), min(n, index["n"] - R.MIN_BARS + 1))
    bad = 0
    for k in ks:
        full = R.classify(index, k)
        cut = R.classify(D.prepare(M.bars_upto(index, k)), k)
        full.pop("definitions"), cut.pop("definitions")
        if json.dumps(full, sort_keys=True) != json.dumps(cut, sort_keys=True):
            bad += 1
    assert bad == 0, "%d regime classifications changed when future bars were removed" % bad
    return {"samples": len(ks), "mismatches": bad}


def table(rows, R0, dim, rng, boot):
    days = np.array([r["k"] for r in rows])
    out = {}
    for lab in sorted({r["reg"][dim] for r in rows}):
        idx = np.array([i for i, r in enumerate(rows) if r["reg"][dim] == lab], int)
        m = M.metrics(R0[idx], days[idx])
        m["days"] = int(len(np.unique(days[idx])))
        m["ci95"] = M.cluster_ci(R0[idx], days[idx], rng, boot) if len(idx) >= 30 else None
        mid = np.median(days)
        for nm, sel in (("first_half_avg_R", days[idx] < mid), ("second_half_avg_R", days[idx] >= mid)):
            m[nm] = round(float(R0[idx][sel].mean()), 4) if sel.any() else None
        out[lab] = m
    return out


def gating(rows, net, dim, rng, perm):
    """Train-period best label -> test-period selection, tested against random subsets of the same size."""
    days = np.array([r["k"] for r in rows])
    ud = np.unique(days)
    cut = ud[int(len(ud) * TRAIN_FRACTION)]
    tr = np.where(days < cut - M.EMBARGO)[0]
    te = np.where(days >= cut)[0]
    R0 = net[M.BASE_COST]
    res = {"train_signals": int(len(tr)), "test_signals": int(len(te)), "test_first_day": rows[te[0]]["date"] if len(te) else None}
    cands = {}
    for lab in {rows[i]["reg"][dim] for i in tr} - {"UNKNOWN"}:      # UNKNOWN is missing history, not a regime
        ids = [i for i in tr if rows[i]["reg"][dim] == lab]
        if len(ids) >= MIN_TRAIN_LABEL:
            cands[lab] = float(R0[ids].mean())
    if not cands or not len(te):
        res.update(chosen=None, verdict="INCONCLUSIVE", why="no label had %d training signals" % MIN_TRAIN_LABEL)
        return res
    best = max(sorted(cands), key=lambda k: cands[k])
    sel = np.array([i for i in te if rows[i]["reg"][dim] == best], int)
    res.update(chosen=best, chosen_train_avg_R=round(cands[best], 4), train_label_avg_R={k: round(v, 4) for k, v in sorted(cands.items())},
               pool=M.metrics(R0[te], days[te]), selected=M.metrics(R0[sel], days[sel]) if len(sel) else {"n": 0})
    if len(sel) < 2:
        res.update(verdict="INCONCLUSIVE", why="the chosen label has %d test signals" % len(sel))
        return res
    rm = M.random_means(R0[te], len(sel), rng, perm)
    p = float((np.sum(rm >= R0[sel].mean()) + 1) / (len(rm) + 1))
    mid = np.median(days[te])
    halves = []
    for h in (days[sel] < mid, days[sel] >= mid):
        pool_h = R0[te][(days[te] < mid) if len(halves) == 0 else (days[te] >= mid)]
        halves.append({"n": int(h.sum()), "avg_R": round(float(R0[sel][h].mean()), 4) if h.any() else None,
                       "pool_avg_R": round(float(pool_h.mean()), 4) if len(pool_h) else None})
    res.update(selected_ci95=M.cluster_ci(R0[sel], days[sel], rng), random_mean_avg_R=round(float(rm.mean()), 4),
               random_ci95=[round(float(np.percentile(rm, 2.5)), 4), round(float(np.percentile(rm, 97.5)), 4)], p_perm=round(p, 4),
               halves=halves, cost_sensitivity={str(c): round(float(net[c][sel].mean()), 4) for c in M.COST_GRID})
    res["selected_days"] = int(len(np.unique(days[sel])))
    avg = res["selected"]["avg_R"]
    both_better = all(h["avg_R"] is not None and h["pool_avg_R"] is not None and h["avg_R"] > h["pool_avg_R"] for h in halves)
    if len(sel) < M.MIN_SELECTED:
        res.update(verdict="INCONCLUSIVE", why="only %d test signals in the chosen regime (need %d)" % (len(sel), M.MIN_SELECTED))
    elif res["selected_days"] < MIN_DAYS:
        res.update(verdict="INCONCLUSIVE", why="%d test signals but only %d distinct days (need %d): signals on one day move together, so the p-value and interval are not reliable" % (
            len(sel), res["selected_days"], MIN_DAYS))
    elif avg <= 0:
        res.update(verdict="NO EDGE", why="net expectancy is %.3f R per trade after costs, so it loses money" % avg)
    elif p < ALPHA and res["cost_sensitivity"]["0.2"] > 0 and res["cost_sensitivity"]["0.4"] > 0 and both_better:
        res.update(verdict="EDGE", why="beats chance (p=%.4f), positive at 0.2%% and 0.4%% costs, better in both test halves" % p)
    elif p >= 0.5:
        res.update(verdict="NO EDGE", why="no better than random subsets of the same size (p=%.3f)" % p)
    else:
        res.update(verdict="INCONCLUSIVE", why="net R %.3f is positive but p=%.3f (alpha %.4f) or the halves disagree" % (avg, p, ALPHA))
    return res


def study(stocks, sectors, index, today, boot=M.BOOT, perm=M.PERM):
    rng = np.random.default_rng(M.SEED)
    ver = M.verify_data(stocks, index, today)
    reg_check = check_regime_no_lookahead(index)
    regs = regimes_for(index)
    rows = M.build_dataset(stocks, sectors, index, M.MIN_SCORE)
    for r in rows:
        r["reg"] = regs[r["k"]]
    out = {"data": ver, "fingerprint": M.fingerprint(stocks, index), "seed": M.SEED, "regime_lookahead_check": reg_check,
           "signals": len(rows), "definitions": R.DEFINITIONS}
    all_days = sorted(regs)
    out["time_in_state_pct"] = {d: {lab: round(100.0 * sum(1 for k in all_days if regs[k][d] == lab) / len(all_days), 1)
                                    for lab in sorted({regs[k][d] for k in all_days})} for d in ("trend", "volatility", "structure", "breakout", "reversal")}
    xt = {}
    for k in all_days:
        key = "%s | %s" % (regs[k]["trend"], regs[k]["volatility"])
        xt[key] = xt.get(key, 0) + 1
    out["trend_by_volatility_days"] = dict(sorted(xt.items()))
    if len(rows) < 500:
        out["verdict"] = {"overall": "INCONCLUSIVE", "why": "only %d signals" % len(rows)}
        return out
    net = {c: M.net_r(rows, c) for c in M.COST_GRID}
    R0 = net[M.BASE_COST]
    out["all_signals"] = M.metrics(R0, np.array([r["k"] for r in rows]))
    out["by_regime"] = {d: table(rows, R0, d, rng, boot) for d in DIMENSIONS}
    out["breakout_flag_by_regime"] = table(rows, R0, "breakout", rng, boot)
    out["gating"] = {d: gating(rows, net, d, rng, perm) for d in DIMENSIONS}
    vs = {d: g["verdict"] for d, g in out["gating"].items()}
    overall = "EDGE" if "EDGE" in vs.values() else ("INCONCLUSIVE" if "INCONCLUSIVE" in vs.values() else "NO EDGE")
    out["verdict"] = {"overall": overall, "by_dimension": vs,
                      "reading": "Regime labels are for understanding the market. They are not a reason to change any signal, stop or order unless the verdict is EDGE and holds on newer data."}
    return out


def write_report(res, md, js):
    with open(js, "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=2, sort_keys=True, default=str)
    L = ["# Market regime study: result", "", "**Overall verdict: %s**" % res["verdict"]["overall"], "",
         "Research only: nothing here changes any signal, stop, entry, size, risk check or order.", "", "## Fixed definitions", ""]
    for k, v in res["definitions"].items():
        L.append("- **%s**: %s" % (k, v))
    d = res["data"]
    L += ["", "## Checks", "", "- %d stocks, Nifty %d bars, %s to %s; dates ascending and not in the future (asserted); malformed bars %d" % (
        d["stocks"], d["index_bars"], d["first_day"], d["last_day"], d["bad_ohlc"]),
          "- regime look-ahead check: %d Nifty days re-classified from data cut at that day, %d mismatches (must be 0)" % (
              res["regime_lookahead_check"]["samples"], res["regime_lookahead_check"]["mismatches"]),
          "- data fingerprint %s, seed %d (same data gives the same report)" % (res["fingerprint"], res["seed"]), "- %d rule signals (score 6 or more)" % res["signals"],
          "", "## How often each regime occurs (percent of Nifty days)", ""]
    for dim, v in res["time_in_state_pct"].items():
        L.append("- %s: %s" % (dim, ", ".join("%s %s%%" % kv for kv in v.items())))
    L += ["", "Trend and volatility together (days): " + "; ".join("%s: %d" % kv for kv in res["trend_by_volatility_days"].items())]
    if "by_regime" not in res:
        L += ["", "Stopped: " + res["verdict"]["why"]]
    else:
        a = res["all_signals"]
        L += ["", "## Rule signals by regime of the signal day (net R after 0.2% costs)", "",
              "All signals: n=%d, avg R %s, win %s%%, profit factor %s" % (a["n"], a["avg_R"], a["win_pct"], a["profit_factor"])]
        for dim, tab in list(res["by_regime"].items()) + [("breakout", res["breakout_flag_by_regime"])]:
            L += ["", "### %s" % dim, "", "| label | signals | days | avg R | 95% CI (days resampled) | win % | first half | second half |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
            for lab, m in tab.items():
                L.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (lab, m["n"], m["days"], m["avg_R"], m["ci95"], m["win_pct"], m["first_half_avg_R"], m["second_half_avg_R"]))
        L += ["", "## Out-of-sample gating test (train on the earlier 60%, test on the later period)", ""]
        for dim, g in res["gating"].items():
            L += ["### %s: %s" % (dim, g["verdict"]), "", g["why"], ""]
            if g.get("chosen"):
                L += ["- label chosen in training: **%s** (train avg R %s); train averages: %s" % (g["chosen"], g["chosen_train_avg_R"], g["train_label_avg_R"]),
                      "- test period from %s: pool %d signals avg R %s; chosen regime %s signals on %s distinct days, avg R %s" % (
                          g["test_first_day"], g["pool"]["n"], g["pool"]["avg_R"], g["selected"].get("n"), g.get("selected_days", 0), g["selected"].get("avg_R"))]
                if "p_perm" in g:
                    L += ["- 95%% CI of chosen avg R (days resampled) %s; random subsets %s; permutation p = %s (alpha %.4f); costs %s" % (
                        g["selected_ci95"], g["random_ci95"], g["p_perm"], ALPHA, g["cost_sensitivity"]), "- test halves: %s" % g["halves"]]
            L.append("")
    L += ["## How to read this", "",
          "- Regimes are separate dimensions on purpose: a market can be bullish and volatile on the same day.",
          "- Signals overlap and cluster by day, so n overstates independent evidence; intervals resample whole days. The permutation p-value treats signals as independent and is therefore optimistic: that is why a verdict also needs at least %d distinct days." % MIN_DAYS,
          "- About two years of data is one or two market cycles: many regimes have few days. Small groups are not evidence.",
          "- Event-driven regimes are not assessed (no verified event calendar).",
          "- The SIDEWAYS trend regime has no signals by construction: the rule only signals when its own Nifty gate is bullish or bearish.",
          "- A regime chosen in training can be absent in the test period (markets change): then the test says INCONCLUSIVE, which is itself informative.",
          "- One fix after the first run: the label UNKNOWN (missing history) is no longer eligible to be chosen, because it is not a regime. It had been chosen for volatility and could never occur later.",
          "- The strategy is the 20-day breakout score on the underlying, with the costs above; this is not a portfolio and not options.",
          "- %s" % res["verdict"].get("reading", "")]
    with open(md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


def main():
    sectors = D.load_universe()
    stocks, index, errors = D.load_all(sorted(sectors), fetch=False)
    if index is None or len(stocks) < 100:
        print("Not enough cached data: run `python -m dtapp.discovery fetch` first (from webapp/backend).")
        return 1
    res = study(stocks, sectors, index, datetime.date.today())
    out = os.path.join(HERE, "output")
    os.makedirs(out, exist_ok=True)
    write_report(res, os.path.join(out, "regime_report.md"), os.path.join(out, "regime_report.json"))
    print("verdict:", res["verdict"]["overall"], res["verdict"].get("by_dimension"))
    print("report: webapp/research/output/regime_report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
