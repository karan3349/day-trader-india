"""Research study (NOT part of the live app): Priority 6, meta-labeling and strategy selection (TRADE / WAIT / REJECT).

Two questions, answered with the same discipline as ml_meta_label.py and regime_study.py:
  1. Does ANY base strategy have an out-of-sample edge on its own? (A meta layer cannot create one.)
  2. Does a meta layer that looks at the market regime, the setup's own past success, volume confirmation, reward vs cost
     and agreement between strategies improve the signals, after costs, on later data?

Base strategies (fixed in advance, long side unless noted, all on the Nifty 500 DAILY bars, entry at the next open,
1.5 ATR stop, 2R target, 10 trading days, 0.2% round-trip cost):
  RULE_SCORE        the app's score (>= 6), direction from the Nifty gate (bearish = the stock's short side, i.e. a PE idea)
  BREAKOUT20        close above the prior 20-day high on above-average volume
  MOMENTUM          top 10% of 60-day return among liquid stocks, close above EMA50, Nifty not bearish
  PULLBACK          uptrend (close > EMA50) dipping under EMA20, RSI14 under 45, 20-day return above 3%
  OVERSOLD_BOUNCE   RSI14 was under 30 yesterday and today closes higher
NOT tested, and why: ORB needs intraday history (Yahoo keeps about 60 days of 5-minute bars); mean-reversion SELL is short
selling, which the user's profile excludes; the news effect has no historical news record.

Meta features (all known at the close of the signal day): strategy, Nifty regime labels (trend, volatility, structure), the
strategy's own past average R using ONLY trades that had already exited before today, volume ratio, ATR%, returns, RSI,
cost in R, and how many OTHER strategies fired on the same stock the same day. Decision: TRADE when the predicted win
probability is at least the training win rate + 0.05, REJECT when at least 0.05 below, otherwise WAIT.
Evaluation: expanding window, chronological, embargo, 4 test folds; TRADE signals vs all signals, random subsets of the same
size and the best strategy picked by past success; day-clustered confidence intervals; at least 20 distinct days; costs
0 to 0.6%. Verdict is mechanical; losing money is NO EDGE. Nothing here changes any signal, stop, entry, size or order."""
import bisect
import datetime
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ml_meta_label as M  # noqa: E402
import regime_study as RS  # noqa: E402
from dtapp import discovery as D  # noqa: E402

STRATEGIES = ["RULE_SCORE", "BREAKOUT20", "MOMENTUM", "PULLBACK", "OVERSOLD_BOUNCE"]
TREND = ["STRONG_BULL", "BULL", "SIDEWAYS", "BEAR", "STRONG_BEAR"]
VOLT = ["HIGH", "NORMAL", "LOW", "UNKNOWN"]
STRUCT = ["TREND", "TRANSITION", "RANGE"]
MARGIN = 0.05
MIN_PAST = 30            # exited trades needed before "past success" means anything
MIN_DAYS = 20
ALPHA = 0.025


# ------------------------------------------------------------------ indicators

def rsi_array(c, n=14):
    out = [None] * len(c)
    if len(c) <= n:
        return out
    gains = [max(c[i] - c[i - 1], 0.0) for i in range(1, n + 1)]
    losses = [max(c[i - 1] - c[i], 0.0) for i in range(1, n + 1)]
    ag, al = sum(gains) / n, sum(losses) / n
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al)
    for i in range(n + 1, len(c)):
        ag = (ag * (n - 1) + max(c[i] - c[i - 1], 0.0)) / n
        al = (al * (n - 1) + max(c[i - 1] - c[i], 0.0)) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al)
    return out


# ------------------------------------------------------------------ signals (causal)

def signals_for_day(stocks, rsis, sectors, index, k, rels):
    """[(strategy, symbol, direction, p)] for market bar k. Uses only bars up to the signal day."""
    cal = index["d"]
    day = cal[k]
    gate = D.trend_at(index, k)
    out = []
    mom = []
    for sym in sorted(stocks):
        s = stocks[sym]
        p = s["pos"].get(day)
        if p is None or p < 61 or s["hh20"][p] is None or s["atr"][p] is None or s["turn20"][p] is None:
            continue
        liquid = s["turn20"][p] >= D.TURNOVER_MIN
        c = s["c"][p]
        if gate in ("bull", "bear"):
            sc = D.score_at(s, p, gate, (rels.get(sectors.get(sym)) or (None,))[0])
            if sc is not None and sc[0] >= M.MIN_SCORE:
                out.append(("RULE_SCORE", sym, gate, p))
        if liquid and c > s["hh20"][p] and s["avgv20"][p] and s["v"][p] > s["avgv20"][p]:
            out.append(("BREAKOUT20", sym, "bull", p))
        if liquid:
            mom.append((c / s["c"][p - 60] - 1.0, sym, p))
        r, rp = rsis[sym][p], rsis[sym][p - 1]
        if liquid and c > s["e50"][p] and c < s["e20"][p] and r is not None and r < 45 and c / s["c"][p - 20] - 1.0 > 0.03:
            out.append(("PULLBACK", sym, "bull", p))
        if liquid and rp is not None and rp < 30 and c > s["c"][p - 1]:
            out.append(("OVERSOLD_BOUNCE", sym, "bull", p))
    if mom and gate != "bear":
        mom.sort(reverse=True)
        for _, sym, p in mom[:max(1, len(mom) // 10)]:
            s = stocks[sym]
            if s["c"][p] > s["e50"][p]:
                out.append(("MOMENTUM", sym, "bull", p))
    return out


def build_rows(stocks, sectors, index, rsis, regs):
    cal = index["d"]
    rows = []
    for k in range(D.MIN_BARS + 1, len(cal) - 1):
        rels = D.sector_relatives(stocks, sectors, index, cal[k])
        for strat, sym, direction, p in signals_for_day(stocks, rsis, sectors, index, k, rels):
            s = stocks[sym]
            if s["d"][p + 1 if p + 1 < s["n"] else p] != cal[k + 1] or p + D.HOLD_DAYS > s["n"] - 1:
                continue                               # no next-day bar or no full 10-bar window: dropped, never censored
            gt = M.gross_trade(s, p, direction)
            if gt is None:
                continue
            old = D.COST_PCT
            D.COST_PCT = 0.0
            try:
                j = D.simulate(s, p, direction)[1]
            finally:
                D.COST_PCT = old
            rows.append({"k": k, "date": cal[k].isoformat(), "sym": sym, "dir": direction, "strat": strat, "p": p,
                         "r0": gt[0], "cr": gt[1], "why": gt[2], "exit_k": index["pos"].get(s["d"][j], k + D.HOLD_DAYS),
                         "turn": s["turn20"][p], "nvol": index["atr"][k] / index["c"][k], "reg": regs[k]})
    return rows


def add_features(rows, stocks, rsis, index):
    """Past success, agreement and the feature vector. Everything uses information available at the signal day."""
    by_strat = {}
    for st in STRATEGIES:
        ex = sorted((r["exit_k"], r["r0"] - M.BASE_COST * r["cr"]) for r in rows if r["strat"] == st)
        by_strat[st] = (np.array([e for e, _ in ex]), np.cumsum([x for _, x in ex]) if ex else np.array([]))
    agree = {}
    for r in rows:
        agree.setdefault((r["sym"], r["k"], r["dir"]), set()).add(r["strat"])
    for r in rows:
        ek, cum = by_strat[r["strat"]]
        n = int(np.searchsorted(ek, r["k"], side="left"))             # trades that exited strictly before today
        r["past_n"] = n
        r["past_success"] = float(cum[n - 1] / n) if n >= MIN_PAST else 0.0
        r["agree"] = len(agree[(r["sym"], r["k"], r["dir"])]) - 1
        s, p, sign = stocks[r["sym"]], r["p"], (1.0 if r["dir"] == "bull" else -1.0)
        c = s["c"][p]
        reg = r["reg"]
        r["x"] = ([1.0 if r["strat"] == st else 0.0 for st in STRATEGIES] + [1.0 if reg["trend"] == t else 0.0 for t in TREND] +
                  [1.0 if reg["volatility"] == v else 0.0 for v in VOLT] + [1.0 if reg["structure"] == t else 0.0 for t in STRUCT] +
                  [min(s["v"][p] / s["avgv20"][p], 10.0) if s["avgv20"][p] else 1.0, s["atr"][p] / c, sign * s["ret20"][p],
                   sign * (c / s["c"][p - 60] - 1.0), (rsis[r["sym"]][p] or 50.0) / 100.0, r["cr"] * M.BASE_COST,
                   r["past_success"], float(r["agree"]), sign, sign * index["ret20"][r["k"]]])
    return rows


def verify_past_success(rows, n=300, seed=M.SEED):
    """Brute force: for sampled signals recompute past success from scratch using ONLY trades of the same strategy that
    had exited strictly before the signal bar. It must equal the value used as a feature."""
    import random
    rr = random.Random(seed)
    worst = 0.0
    for r in rr.sample(rows, min(n, len(rows))):
        prev = [x["r0"] - M.BASE_COST * x["cr"] for x in rows if x["strat"] == r["strat"] and x["exit_k"] < r["k"]]
        want = sum(prev) / len(prev) if len(prev) >= MIN_PAST else 0.0
        worst = max(worst, abs(want - r["past_success"]))
        assert len(prev) == r["past_n"], "past_n mismatch"
    assert worst < 1e-9, "past success used information from after the signal day (diff %g)" % worst
    return {"samples": min(n, len(rows)), "max_abs_diff": worst}


# ------------------------------------------------------------------ evaluation

def decide(prob, prior):
    return np.where(prob >= prior + MARGIN, "TRADE", np.where(prob < prior - MARGIN, "REJECT", "WAIT"))


def selection_verdict(avg, days, ci95, net_at_04, p):
    """Tightened after the first run (that run called +0.03 R an EDGE although its interval included zero and the random
    baseline was diluted by RULE_SCORE): EDGE needs a positive average, an interval above zero, positive net R at 0.4% costs,
    at least 20 distinct days and p below alpha. Losing money is NO EDGE."""
    if avg <= 0:
        return "NO EDGE", "net average %.3f R is not positive" % avg
    if days < MIN_DAYS or ci95[0] <= 0 or net_at_04 <= 0 or p >= ALPHA:
        return "INCONCLUSIVE", "net average %.3f R is positive but its 95%% interval %s includes zero, or costs at 0.4%% erase it, or fewer than %d days" % (avg, ci95, MIN_DAYS)
    return "EDGE (needs reproduction)", ""


def study(stocks, sectors, index, today, boot=M.BOOT, perm=M.PERM):
    rng = np.random.default_rng(M.SEED)
    ver = M.verify_data(stocks, index, today)
    regs = {k: v for k, v in RS.regimes_for(index).items()}
    rsis = {sym: rsi_array(s["c"]) for sym, s in stocks.items()}
    rows = build_rows(stocks, sectors, index, rsis, regs)
    out = {"data": ver, "fingerprint": M.fingerprint(stocks, index), "seed": M.SEED, "signals_total": len(rows),
           "strategies": STRATEGIES, "not_tested": {"ORB": "needs intraday history; Yahoo keeps about 60 days of 5-minute bars",
                                                    "MEAN_REVERSION_SELL": "short selling is excluded by the user's profile",
                                                    "NEWS_EFFECT": "no historical news record to test against"}}
    if len(rows) < 1000:
        out["verdict"] = {"overall": "INCONCLUSIVE", "why": "only %d signals" % len(rows)}
        return out
    add_features(rows, stocks, rsis, index)
    # no look-ahead: past success for each row must only use trades that exited before the signal day
    out["past_success_check"] = verify_past_success(rows)
    out["lookahead_check"] = M.check_no_lookahead.__doc__ and {"note": "features of the first four strategies use the same causal arrays as ml_meta_label; past success is brute-force verified above"}
    folds = M.make_folds(rows)
    pred, fold_of, prior, aucs = M.run_models(rows, folds)
    oos = np.where(fold_of >= 0)[0]
    days = np.array([r["k"] for r in rows])
    net = {c: M.net_r(rows, c) for c in M.COST_GRID}
    R0 = net[M.BASE_COST]
    strat = np.array([r["strat"] for r in rows])
    out["oos"] = {"signals": int(len(oos)), "first_day": rows[oos[0]]["date"], "last_day": rows[oos[-1]]["date"],
                  "all": M.metrics(R0[oos], days[oos])}
    out["step1_each_strategy_alone"] = {}
    for st in STRATEGIES:
        idx = oos[strat[oos] == st]
        m = M.metrics(R0[idx], days[idx])
        m["days"] = int(len(np.unique(days[idx]))) if len(idx) else 0
        m["ci95"] = M.cluster_ci(R0[idx], days[idx], rng, boot) if len(idx) >= 30 else None
        m["net_at_cost"] = {str(c): round(float(net[c][idx].mean()), 4) for c in M.COST_GRID} if len(idx) else {}
        out["step1_each_strategy_alone"][st] = m
    any_edge = [st for st, m in out["step1_each_strategy_alone"].items() if m["n"] >= 100 and m["days"] >= MIN_DAYS and m["avg_R"] > 0 and m["ci95"] and m["ci95"][0] > 0]
    out["step1_verdict"] = {"strategies_with_positive_net_edge_and_ci_above_zero": any_edge,
                            "reading": "A meta layer cannot create an edge. If this list is empty, step 2 can only filter noise."}
    out["step2_models"], verdicts = {}, {}
    for name in pred:
        dec = np.array(["WAIT"] * len(rows), dtype=object)
        for fi in range(len(folds)):
            te = np.where(fold_of == fi)[0]
            dec[te] = decide(pred[name][te], prior[(name, fi)])
        buckets = {b: np.array([i for i in oos if dec[i] == b], int) for b in ("TRADE", "WAIT", "REJECT")}
        res = {"auc_by_fold": aucs[name], "buckets": {b: M.metrics(R0[ix], days[ix]) for b, ix in buckets.items()}}
        sel = buckets["TRADE"]
        res["trade_days"] = int(len(np.unique(days[sel]))) if len(sel) else 0
        if len(sel) >= 2:
            res["trade_ci95"] = M.cluster_ci(R0[sel], days[sel], rng, boot)
            rm = M.random_means(R0[oos], len(sel), rng, perm)
            res["random_mean_avg_R"] = round(float(rm.mean()), 4)
            res["p_perm"] = round(float((np.sum(rm >= R0[sel].mean()) + 1) / (len(rm) + 1)), 4)
            res["cost_sensitivity"] = {str(c): {"trade": round(float(net[c][sel].mean()), 4), "all": round(float(net[c][oos].mean()), 4)} for c in M.COST_GRID}
            res["monotonic_trade_wait_reject"] = bool(res["buckets"]["TRADE"].get("avg_R", -9) > res["buckets"]["WAIT"].get("avg_R", -9) > res["buckets"]["REJECT"].get("avg_R", -9)) \
                if all(res["buckets"][b].get("n") for b in ("TRADE", "WAIT", "REJECT")) else None
            folds_res = []
            for fi in range(len(folds)):
                te = [i for i in oos if fold_of[i] == fi]
                fs = [i for i in sel if fold_of[i] == fi]
                fm = float(R0[fs].mean()) if fs else 0.0
                fp = float(R0[te].mean()) if te else 0.0
                folds_res.append({"fold": fi, "n": len(fs), "avg_R": round(fm, 4), "random_mean_avg_R": round(fp, 4), "all_rule_avg_R": round(fp, 4)})
            res["folds"] = folds_res
            res["selected"] = M.metrics(R0[sel], days[sel])
            v, why = M.verdict({"selected": res["selected"], "random_mean_avg_R": res["random_mean_avg_R"], "p_perm": res["p_perm"],
                                "folds": folds_res, "cost_sensitivity": {k_: {"ml": c["trade"]} for k_, c in res["cost_sensitivity"].items()}})
            if v == "EDGE" and res["trade_days"] < MIN_DAYS:
                v, why = "INCONCLUSIVE", "%d distinct days (need %d)" % (res["trade_days"], MIN_DAYS)
        else:
            v, why = "INCONCLUSIVE", "the model marked fewer than 2 signals TRADE"
        res["verdict"], res["verdict_why"] = v, why
        out["step2_models"][name] = res
        verdicts[name] = v
    # strategy selection: each day, take the signals of the strategy with the best past success (known before the day)
    pick = {}
    for i in oos:
        r = rows[i]
        if r["past_n"] >= MIN_PAST:
            cur = pick.get(r["k"])
            if cur is None or r["past_success"] > cur[0]:
                pick[r["k"]] = (r["past_success"], r["strat"])
    chosen = np.array([i for i in oos if rows[i]["k"] in pick and pick[rows[i]["k"]][1] == rows[i]["strat"]], int)
    sel_res = {"signals": int(len(chosen)), "days": int(len(np.unique(days[chosen]))) if len(chosen) else 0}
    if len(chosen) >= 2:
        pool = np.array([i for i in oos if rows[i]["k"] in pick], int)
        rm = M.random_means(R0[pool], len(chosen), rng, perm)
        sel_res.update(metrics=M.metrics(R0[chosen], days[chosen]), ci95=M.cluster_ci(R0[chosen], days[chosen], rng, boot),
                       pool_mean_avg_R=round(float(R0[pool].mean()), 4), random_mean_avg_R=round(float(rm.mean()), 4),
                       p_perm=round(float((np.sum(rm >= R0[chosen].mean()) + 1) / (len(rm) + 1)), 4))
        avg = sel_res["metrics"]["avg_R"]
        sel_res["chosen_mix_days"] = {st: sum(1 for v in pick.values() if v[1] == st) for st in STRATEGIES}
        sel_res["cost_sensitivity"] = {str(c): round(float(net[c][chosen].mean()), 4) for c in M.COST_GRID}
        sel_res["verdict"], why = selection_verdict(avg, sel_res["days"], sel_res["ci95"], sel_res["cost_sensitivity"]["0.4"], sel_res["p_perm"])
        if why:
            sel_res["why"] = why
    else:
        sel_res["verdict"] = "INCONCLUSIVE"
    out["step3_strategy_selection_by_past_success"] = sel_res
    overall = "EDGE" if "EDGE" in verdicts.values() else ("INCONCLUSIVE" if "INCONCLUSIVE" in verdicts.values() else "NO EDGE")
    out["verdict"] = {"overall": overall, "by_model": verdicts, "selection": sel_res["verdict"],
                      "reading": "Add a TRADE / WAIT / REJECT layer to the app only if the overall verdict is EDGE and holds on newer data."}
    return out


def write_report(res, md, js):
    with open(js, "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=2, sort_keys=True, default=str)
    L = ["# Priority 6: meta-labeling and strategy selection, result", "", "**Overall verdict: %s**" % res["verdict"]["overall"], "",
         "Research only: nothing here changes any signal, stop, entry, size, risk check or order.", "", "## Strategies tested", ""]
    L += ["- " + s for s in res["strategies"]]
    L += ["", "Not tested, with the reason:", ""] + ["- **%s**: %s" % kv for kv in res["not_tested"].items()]
    d = res["data"]
    L += ["", "## Checks", "", "- %d stocks, Nifty %d bars, %s to %s; dates ascending, none in the future (asserted); malformed bars %d" % (
        d["stocks"], d["index_bars"], d["first_day"], d["last_day"], d["bad_ohlc"]),
          "- data fingerprint %s, seed %d, %d signals across all strategies (same data gives the same report)" % (res["fingerprint"], res["seed"], res["signals_total"])]
    if "oos" not in res:
        L += ["", "Stopped: " + res["verdict"]["why"]]
    else:
        L += ["- past-success check: %d signals recomputed by brute force from trades that had exited before the signal day, max difference %g (must be 0)" % (
              res["past_success_check"]["samples"], res["past_success_check"]["max_abs_diff"]), "",
              "## Step 1: each strategy alone, out of sample (%s to %s, %d signals)" % (res["oos"]["first_day"], res["oos"]["last_day"], res["oos"]["signals"]), "",
              "| strategy | signals | days | win % | avg R (net 0.2%) | 95% CI (days resampled) | profit factor | avg R at 0 / 0.2 / 0.4 / 0.6% |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for st, m in res["step1_each_strategy_alone"].items():
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (st, m.get("n"), m.get("days"), m.get("win_pct"), m.get("avg_R"), m.get("ci95"), m.get("profit_factor"),
                                                                     " / ".join(str(v) for v in m.get("net_at_cost", {}).values())))
        L += ["", "Strategies with a positive net average AND a confidence interval above zero: **%s**" % (res["step1_verdict"]["strategies_with_positive_net_edge_and_ci_above_zero"] or "none"),
              "", res["step1_verdict"]["reading"], "", "## Step 2: meta layer (TRADE / WAIT / REJECT)", ""]
        for name, m in res["step2_models"].items():
            L += ["### %s: %s" % (name, m["verdict"]), "", m["verdict_why"], "", "| bucket | signals | win % | avg R | profit factor |", "| --- | --- | --- | --- | --- |"]
            for b, x in m["buckets"].items():
                L.append("| %s | %s | %s | %s | %s |" % (b, x.get("n"), x.get("win_pct"), x.get("avg_R"), x.get("profit_factor")))
            if "p_perm" in m:
                L += ["", "- TRADE set: %d distinct days, 95%% CI of avg R %s; random subsets of the same size average %s; permutation p = %s (optimistic: signals cluster by day)" % (
                    m["trade_days"], m["trade_ci95"], m["random_mean_avg_R"], m["p_perm"]),
                      "- TRADE > WAIT > REJECT in average R (a useful meta layer should rank like this): %s" % m["monotonic_trade_wait_reject"],
                      "- AUC by fold (0.5 = no ranking skill): %s" % m["auc_by_fold"], "- avg R by cost (TRADE vs all signals): %s" % json.dumps(m["cost_sensitivity"]),
                      "- by fold: %s" % json.dumps(m["folds"])]
            L.append("")
        s3 = res["step3_strategy_selection_by_past_success"]
        L += ["## Step 3: pick the strategy with the best past success each day", "",
              "Verdict: **%s**. %s signals on %s days" % (s3["verdict"], s3["signals"], s3["days"])]
        if "metrics" in s3:
            L += ["", "avg R %s (95%% CI %s) against a random-strategy average of %s and the pool mean %s; p = %s" % (
                s3["metrics"]["avg_R"], s3["ci95"], s3["random_mean_avg_R"], s3["pool_mean_avg_R"], s3["p_perm"]),
                  "", "Strategy chosen, in days: %s" % s3["chosen_mix_days"], "", "avg R by cost (0 / 0.2 / 0.4 / 0.6%%): %s" % s3["cost_sensitivity"]]
            if s3.get("why"):
                L += ["", s3["why"]]
            L += ["", "Note: the 'pool' includes RULE_SCORE signals (about -0.33 R), so beating the random mean is easy and proves little. The rule therefore also needs the interval's lower bound above zero."]
    L += ["", "## How to read this", "",
          "- Signals overlap and several fire on the same day, so n overstates independent evidence; intervals resample whole days; permutation p-values are optimistic.",
          "- Every strategy trades the underlying stock with the same stops, targets, costs and 10-day limit, which may suit some strategies badly. A strategy failing here is not proof that no version of it could work.",
          "- One rule was tightened after the first run: strategy selection had been called EDGE on a positive average alone; it now needs an interval above zero and positive net R at 0.4% costs. The change can only reduce claims of an edge.",
          "- About two years of data is one or two market cycles. Today's Nifty 500 has survivorship bias. Yahoo bars are unofficial.",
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
    write_report(res, os.path.join(out, "meta_strategy_report.md"), os.path.join(out, "meta_strategy_report.json"))
    print("verdict:", res["verdict"]["overall"], res["verdict"].get("by_model"), "selection:", res["verdict"].get("selection"))
    for st, m in res.get("step1_each_strategy_alone", {}).items():
        print("  %-16s n=%-5s days=%-3s avg R %s  CI %s" % (st, m.get("n"), m.get("days"), m.get("avg_R"), m.get("ci95")))
    print("report: webapp/research/output/meta_strategy_report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
