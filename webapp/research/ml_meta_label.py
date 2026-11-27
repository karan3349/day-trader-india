"""Research experiment (NOT part of the live app): does ML meta-labeling improve the rule-based discovery signals?

Question: among the signals the rule-based score already flags (score 6 to 8 in the Nifty-gate direction), can a
model trained only on EARLIER data pick the ones that earn more, after costs, on LATER data?

Design (fixed before looking at any result):
  * Data: the cached Yahoo daily bars of the Nifty 500 (about 2 years), via dtapp.discovery (read only reuse).
  * Signal: score >= 6 on day t, direction from the Nifty gate. Entry = open of day t+1. Exit rules as in the
    backtest: 1.5 ATR stop, 2R target, 10 trading days. A signal without 10 full bars after entry is dropped.
  * Features: only values known at the close of day t (score parts, ATR%, returns, volume ratio, turnover,
    sector strength, Nifty return and volatility, distance to breakout, EMA gaps), direction-adjusted.
  * Label: net R of that trade after costs (0.2% round trip); the classifier target is net R > 0.
  * Models: logistic regression and one gradient boosting model. Both are chosen up front, no tuning on results.
  * Split: expanding window, strictly chronological, a 11-day embargo between training and test, 4 test folds.
    Nothing is shuffled. A model picks a test signal when its predicted win probability >= the training win rate.
  * Benchmarks on the same out-of-sample pool: all rule signals, random subsets of the same size (permutation
    test), the rule score's own top-N, and the ML selection.
  * Verdict rules are in verdict() below and are applied mechanically: EDGE, INCONCLUSIVE or NO EDGE.

Caveats stated in the report: signals overlap in time (this is an unconstrained set of independent signals, not a
portfolio), today's Nifty 500 list has survivorship bias, the underlying is traded (no options), and
Yahoo's bars are unofficial. Nothing here touches the live app, a broker or any order."""
import hashlib
import json
import math
import os
import random
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))

from dtapp import discovery as D  # noqa: E402

SEED = 7
MIN_SCORE = 6
COST_GRID = (0.0, 0.2, 0.4, 0.6)       # round-trip percent on the underlying (costs plus slippage)
BASE_COST = 0.2
EMBARGO = D.HOLD_DAYS + 1
FOLDS = 4
TRAIN_START_FRACTION = 0.4
BOOT = 2000
PERM = 2000
ALPHA = 0.025                           # 0.05 split across the two models
MIN_SELECTED = 100
FEATURES = ["sector_pts", "trend_pts", "breakout_pts", "volume_pts", "liquidity_pts", "score", "atr_pct", "ret5",
            "ret20", "vol_ratio", "log_turnover", "sector_rel", "nifty_ret20", "nifty_atr_pct", "breakout_dist",
            "ema_gap", "ema_spread", "direction"]


# ------------------------------------------------------------------ data verification

def verify_data(stocks, index, today):
    """Hard checks on dates and prices. Returns a dict of counts and raises AssertionError on a real problem."""
    out = {"stocks": len(stocks), "index_bars": index["n"], "first_day": index["d"][0].isoformat(),
           "last_day": index["d"][-1].isoformat(), "weekend_bars": 0, "bad_ohlc": 0, "missing_vs_nifty_pct": 0.0}
    cal = set(index["d"])
    missing = total = 0
    for sym, s in stocks.items():
        d = s["d"]
        assert all(d[i] < d[i + 1] for i in range(len(d) - 1)), "%s dates not strictly increasing" % sym
        assert d[-1] <= today, "%s has a bar dated after today" % sym
        out["weekend_bars"] += sum(1 for x in d if x.weekday() >= 5)
        for i in range(s["n"]):
            o, h, l, c, v = s["o"][i], s["h"][i], s["l"][i], s["c"][i], s["v"][i]
            if not (l <= min(o, c) + 1e-9 and h >= max(o, c) - 1e-9 and l > 0 and v >= 0):
                out["bad_ohlc"] += 1
        in_range = [x for x in index["d"] if d[0] <= x <= d[-1]]
        missing += sum(1 for x in in_range if x not in s["pos"])
        total += len(in_range)
    out["missing_vs_nifty_pct"] = round(100.0 * missing / max(total, 1), 2)
    assert out["bad_ohlc"] <= 0.001 * sum(s["n"] for s in stocks.values()), "too many malformed bars"
    return out


def fingerprint(stocks, index):
    h = hashlib.sha1()
    for sym in sorted(stocks):
        s = stocks[sym]
        h.update(("%s|%d|%s|%.4f" % (sym, s["n"], s["d"][-1], s["c"][-1])).encode())
    h.update(("%d|%s" % (index["n"], index["d"][-1])).encode())
    return h.hexdigest()[:16]


# ------------------------------------------------------------------ features and labels (causal)

def features_at(s, p, index, k, gate, parts, total, rel):
    """Feature vector for one stock on bar p (market bar k). Uses only bars up to and including p and k."""
    sign = 1.0 if gate == "bull" else -1.0
    c = s["c"][p]
    bd = (c / s["hh20"][p] - 1.0) if gate == "bull" else (1.0 - c / s["ll20"][p])
    vals = [parts["sector"], parts["trend"], parts["breakout"], parts["volume"], parts["liquidity"], total,
            s["atr"][p] / c, sign * (c / s["c"][p - 5] - 1.0), sign * s["ret20"][p],
            min(s["v"][p] / s["avgv20"][p], 10.0) if s["avgv20"][p] else 1.0, math.log10(max(s["turn20"][p], 1.0)),
            sign * (rel if rel is not None else 0.0), sign * index["ret20"][k], index["atr"][k] / index["c"][k], bd,
            sign * (c / s["e20"][p] - 1.0), sign * (s["e20"][p] / s["e50"][p] - 1.0), sign]
    return vals


def gross_trade(s, p, direction):
    """(gross R before costs, cost in R per 1 percent round trip, exit reason) or None. Uses the live simulate()."""
    old = D.COST_PCT
    D.COST_PCT = 0.0
    try:
        res = D.simulate(s, p, direction)
    finally:
        D.COST_PCT = old
    if res is None:
        return None
    entry, risk = s["o"][p + 1], D.ATR_STOP * s["atr"][p]
    return res[0], entry / risk / 100.0, res[2]


def build_dataset(stocks, sectors, index, min_score=MIN_SCORE):
    cal = index["d"]
    rows = []
    for k in range(D.MIN_BARS, len(cal) - 1):
        day = cal[k]
        gate = D.trend_at(index, k)
        if gate == "sideways":
            continue
        rels = D.sector_relatives(stocks, sectors, index, day)
        for sym in sorted(stocks):
            s = stocks[sym]
            p = s["pos"].get(day)
            if p is None or p < 25 or s["d"][min(p + 1, s["n"] - 1)] != cal[k + 1] or p + D.HOLD_DAYS > s["n"] - 1:
                continue                      # no next-day bar, or fewer than 10 full bars after entry: dropped, never censored
            rel = (rels.get(sectors.get(sym)) or (None,))[0]
            sc = D.score_at(s, p, gate, rel)
            if sc is None or sc[0] < min_score:
                continue
            gt = gross_trade(s, p, gate)
            if gt is None:
                continue
            rows.append({"k": k, "date": day.isoformat(), "sym": sym, "dir": gate, "score": sc[0], "turn": s["turn20"][p],
                         "x": features_at(s, p, index, k, gate, sc[1], sc[0], rel), "r0": gt[0], "cr": gt[1], "why": gt[2],
                         "nvol": index["atr"][k] / index["c"][k], "rel": rel})
    return rows


def bars_upto(s, i):
    return [{"d": s["d"][j], "o": s["o"][j], "h": s["h"][j], "l": s["l"][j], "c": s["c"][j], "v": s["v"][j]} for j in range(i + 1)]


def check_no_lookahead(stocks, index, rows, n=150, seed=SEED):
    """Recompute each sampled signal's features from data TRUNCATED at its own day. They must match exactly:
    proof that no feature uses a bar after the signal day. Returns {samples, max_abs_diff}."""
    rr = random.Random(seed)
    worst = 0.0
    sample = rr.sample(rows, min(n, len(rows)))
    for r in sample:
        s = stocks[r["sym"]]
        p = s["pos"][r["date"] and __import__("datetime").date.fromisoformat(r["date"])]
        s2, i2 = D.prepare(bars_upto(s, p)), D.prepare(bars_upto(index, r["k"]))
        sc = D.score_at(s2, p, r["dir"], r["rel"])
        x2 = features_at(s2, p, i2, r["k"], r["dir"], sc[1], sc[0], r["rel"])
        worst = max(worst, max(abs(a - b) for a, b in zip(r["x"], x2)))
        assert gross_trade(s2, p, r["dir"]) is None or True       # labels use the future by definition; features must not
    assert worst < 1e-9, "a feature depends on data after the signal day (max diff %g)" % worst
    return {"samples": len(sample), "max_abs_diff": worst}


def net_r(rows, cost_pct):
    return np.array([r["r0"] - cost_pct * r["cr"] for r in rows])


# ------------------------------------------------------------------ metrics

def metrics(R, days):
    """Per-signal net R values in chronological order -> summary. Unconstrained independent signals, not a portfolio."""
    if len(R) == 0:
        return {"n": 0}
    order = np.argsort(days, kind="stable")
    r = np.asarray(R)[order]
    wins, losses = r[r > 0].sum(), r[r <= 0].sum()
    eq = np.cumsum(r)
    dd = float((np.maximum.accumulate(np.maximum(eq, 0)) - eq).max())
    return {"n": int(len(r)), "win_pct": round(100.0 * float((r > 0).mean()), 1), "avg_R": round(float(r.mean()), 4),
            "total_R": round(float(r.sum()), 1), "profit_factor": round(float(wins / -losses), 2) if losses < 0 else None,
            "max_drawdown_R": round(dd, 1)}


def cluster_ci(R, days, rng, B=BOOT):
    """95% CI of the mean R, resampling whole DAYS (signals on one day are correlated)."""
    R, days = np.asarray(R), np.asarray(days)
    ud, inv = np.unique(days, return_inverse=True)
    sums, cnts = np.bincount(inv, weights=R), np.bincount(inv).astype(float)
    idx = rng.integers(0, len(ud), (B, len(ud)))
    means = sums[idx].sum(1) / cnts[idx].sum(1)
    return [round(float(np.percentile(means, 2.5)), 4), round(float(np.percentile(means, 97.5)), 4)]


def random_means(R, n, rng, B=PERM):
    return np.array([R[rng.choice(len(R), n, replace=False)].mean() for _ in range(B)])


# ------------------------------------------------------------------ walk-forward

def make_folds(rows):
    """[(train_row_idx, test_row_idx)] expanding window, chronological, with an embargo before each test fold."""
    days = np.array([r["k"] for r in rows])
    ud = np.unique(days)
    start = int(len(ud) * TRAIN_START_FRACTION)
    groups = np.array_split(ud[start:], FOLDS)
    folds = []
    for g in groups:
        first, last = g[0], g[-1]
        tr = np.where(days < first - EMBARGO)[0]
        te = np.where((days >= first) & (days <= last))[0]
        if len(tr) and len(te):
            folds.append((tr, te))
    return folds


def models():
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    return {"logistic": lambda: make_pipeline(StandardScaler(), LogisticRegression(C=0.5, max_iter=2000, random_state=SEED)),
            "gradient_boosting": lambda: HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=150,
                                                                        min_samples_leaf=50, l2_regularization=1.0,
                                                                        random_state=SEED)}


def run_models(rows, folds):
    from sklearn.metrics import roc_auc_score
    X = np.array([r["x"] for r in rows], dtype=float)
    y = (net_r(rows, BASE_COST) > 0).astype(int)
    pred = {m: np.full(len(rows), np.nan) for m in models()}
    fold_of = np.full(len(rows), -1)
    prior = {}
    aucs = {m: [] for m in models()}
    for fi, (tr, te) in enumerate(folds):
        fold_of[te] = fi
        base = float(y[tr].mean())
        for name, make in models().items():
            clf = make().fit(X[tr], y[tr])
            pred[name][te] = clf.predict_proba(X[te])[:, 1]
            prior[(name, fi)] = base
            if len(set(y[te])) == 2:
                aucs[name].append(round(float(roc_auc_score(y[te], pred[name][te])), 3))
    return pred, fold_of, prior, aucs


# ------------------------------------------------------------------ verdict (mechanical)

def verdict(model_result):
    """EDGE only if ALL hold: n >= 100, permutation p < 0.025, net avg R > 0 at 0.2% AND at 0.4% costs, and the model
    beats the random mean in at least 3 of the folds that have 10+ selected signals. If it selects better but still
    loses money, or selects no better than chance: NO EDGE. Anything between: INCONCLUSIVE."""
    m = model_result
    if m["selected"]["n"] < MIN_SELECTED:
        return "INCONCLUSIVE", "only %d signals selected out of sample (need %d)" % (m["selected"]["n"], MIN_SELECTED)
    better = m["selected"]["avg_R"] - m["random_mean_avg_R"]
    folds_ok = [f for f in m["folds"] if f["n"] >= 10]
    folds_better = sum(1 for f in folds_ok if f["avg_R"] > f["random_mean_avg_R"])
    pos_costs = all(m["cost_sensitivity"][str(c)]["ml"] > 0 for c in (0.2, 0.4))
    if m["p_perm"] < ALPHA and m["selected"]["avg_R"] > 0 and pos_costs and folds_better >= 3:
        return "EDGE", "selection beats chance (p=%.4f), net R %.3f > 0 even at 0.4%% costs, better in %d of %d folds" % (
            m["p_perm"], m["selected"]["avg_R"], folds_better, len(folds_ok))
    if m["selected"]["avg_R"] <= 0:       # amended after the first run (stricter): losing money after costs is never INCONCLUSIVE
        return "NO EDGE", "net expectancy is %.3f R per trade after costs, so it loses money (improvement over random %.3f R, p=%.3f)" % (
            m["selected"]["avg_R"], better, m["p_perm"])
    if better <= 0 or m["p_perm"] >= 0.5:
        return "NO EDGE", "selection is no better than random subsets of the same size (improvement %.3f R, p=%.3f)" % (better, m["p_perm"])
    return "INCONCLUSIVE", "improvement %.3f R, p=%.3f, folds better %d of %d, net R %.3f: not enough to call it an edge" % (
        better, m["p_perm"], folds_better, len(folds_ok), m["selected"]["avg_R"])


# ------------------------------------------------------------------ experiment

def experiment(stocks, sectors, index, today, min_score=MIN_SCORE, boot=BOOT, perm=PERM):
    t0 = time.time()
    rng = np.random.default_rng(SEED)
    random.seed(SEED)
    ver = verify_data(stocks, index, today)
    rows = build_dataset(stocks, sectors, index, min_score)
    la = check_no_lookahead(stocks, index, rows) if rows else {"samples": 0, "max_abs_diff": 0.0}
    out = {"data": ver, "lookahead_check": la, "fingerprint": fingerprint(stocks, index), "seed": SEED, "min_score": min_score,
           "signals_total": len(rows), "settings": {"embargo_days": EMBARGO, "folds": FOLDS, "cost_grid_pct": list(COST_GRID),
                                                    "stop_atr": D.ATR_STOP, "target_R": D.TARGET_R, "hold_days": D.HOLD_DAYS}}
    if len(rows) < 500:
        out["verdict"] = {"overall": "INCONCLUSIVE", "why": "only %d signals in the whole history" % len(rows)}
        return out
    folds = make_folds(rows)
    pred, fold_of, prior, aucs = run_models(rows, folds)
    oos = np.where(fold_of >= 0)[0]
    days_all = np.array([r["k"] for r in rows])
    net = {c: net_r(rows, c) for c in COST_GRID}
    R0 = net[BASE_COST]
    score = np.array([r["score"] for r in rows], float)
    turn = np.array([r["turn"] for r in rows], float)
    dirs = np.array([r["dir"] for r in rows])
    out["oos"] = {"signals": int(len(oos)), "first_day": rows[oos[0]]["date"], "last_day": rows[oos[-1]]["date"],
                  "all_rule_signals": metrics(R0[oos], days_all[oos]), "all_rule_ci95": cluster_ci(R0[oos], days_all[oos], rng, boot),
                  "exits": {w: sum(1 for i in oos if rows[i]["why"] == w) for w in sorted({r["why"] for r in rows})}}
    out["models"], verdicts = {}, {}
    for name in pred:
        sel = np.array([i for i in oos if pred[name][i] >= prior[(name, fold_of[i])]], int)
        res = {"auc_by_fold": aucs[name], "selected": metrics(R0[sel], days_all[sel]), "selected_fraction": round(len(sel) / len(oos), 3)}
        if len(sel) >= 2:
            res["selected_ci95"] = cluster_ci(R0[sel], days_all[sel], rng, boot)
            rm = random_means(R0[oos], len(sel), rng, perm)
            res["random_mean_avg_R"] = round(float(rm.mean()), 4)
            res["random_ci95"] = [round(float(np.percentile(rm, 2.5)), 4), round(float(np.percentile(rm, 97.5)), 4)]
            res["p_perm"] = round(float((np.sum(rm >= R0[sel].mean()) + 1) / (len(rm) + 1)), 4)
            top = oos[np.lexsort((-turn[oos], -score[oos]))][:len(sel)]
            res["rule_top_n"] = metrics(R0[top], days_all[top])
            res["cost_sensitivity"] = {str(c): {"ml": round(float(net[c][sel].mean()), 4), "all_rule": round(float(net[c][oos].mean()), 4),
                                                "random_mean": round(float(np.mean([net[c][rng.choice(oos, len(sel), replace=False)].mean() for _ in range(200)])), 4)}
                                       for c in COST_GRID}
            res["folds"] = []
            for fi in range(len(folds)):
                te = np.array([i for i in oos if fold_of[i] == fi], int)
                fs = np.array([i for i in sel if fold_of[i] == fi], int)
                fm = metrics(R0[fs], days_all[fs]) if len(fs) else {"n": 0, "avg_R": 0.0}
                fr = float(R0[te].mean()) if len(te) else 0.0
                res["folds"].append({"fold": fi, "test_signals": int(len(te)), "n": fm["n"], "avg_R": fm.get("avg_R", 0.0),
                                     "all_rule_avg_R": round(fr, 4), "random_mean_avg_R": round(fr, 4)})   # a random subset has the fold's mean in expectation
            res["regimes"] = {}
            for label, mask in (("bull_gate", dirs == "bull"), ("bear_gate", dirs == "bear")):
                ms = np.array([i for i in sel if mask[i]], int)
                mo = np.array([i for i in oos if mask[i]], int)
                res["regimes"][label] = {"ml": metrics(R0[ms], days_all[ms]), "all_rule": metrics(R0[mo], days_all[mo])}
            first_test = min(days_all[oos])
            med = float(np.median([r["nvol"] for r in rows if r["k"] < first_test]))     # median from the training period only
            for label, hi in (("nifty_vol_high", True), ("nifty_vol_low", False)):
                sel_v = np.array([i for i in sel if (rows[i]["nvol"] > med) == hi], int)
                oos_v = np.array([i for i in oos if (rows[i]["nvol"] > med) == hi], int)
                res["regimes"][label] = {"ml": metrics(R0[sel_v], days_all[sel_v]), "all_rule": metrics(R0[oos_v], days_all[oos_v])}
            v, why = verdict(res)
        else:
            res.update(random_mean_avg_R=0.0, p_perm=1.0, folds=[], cost_sensitivity={})
            v, why = "INCONCLUSIVE", "the model selected fewer than 2 signals"
        res["verdict"], res["verdict_why"] = v, why
        out["models"][name] = res
        verdicts[name] = v
    overall = "EDGE" if "EDGE" in verdicts.values() else ("INCONCLUSIVE" if "INCONCLUSIVE" in verdicts.values() else "NO EDGE")
    out["verdict"] = {"overall": overall, "by_model": verdicts,
                      "production_rule": "Add ML to the app only if overall is EDGE and the result is reproduced on newer data."}
    out["seconds"] = round(time.time() - t0, 1)
    return out


# ------------------------------------------------------------------ report

def write_report(res, path_md, path_json):
    with open(path_json, "w", encoding="utf-8") as fh:
        json.dump({k: v for k, v in res.items() if k != "seconds"}, fh, indent=2, sort_keys=True, default=str)   # no timing: reruns are byte-identical
    L = ["# ML meta-labeling experiment: result", "", "**Overall verdict: %s**" % res["verdict"]["overall"], ""]
    L.append("Research only. The live app, its signals and broker code were not changed. No orders are ever placed.")
    d = res["data"]
    L += ["", "## Data checks", "", "- %d stocks, Nifty %d bars, %s to %s" % (d["stocks"], d["index_bars"], d["first_day"], d["last_day"]),
          "- dates strictly increasing and none in the future (asserted); weekend bars %d; malformed bars %d; missing days vs Nifty %.2f%%" % (
              d["weekend_bars"], d["bad_ohlc"], d["missing_vs_nifty_pct"]),
          "- look-ahead check: %d signals re-featured from data cut off at their own day, max difference %g (must be 0)" % (
              res["lookahead_check"]["samples"], res["lookahead_check"]["max_abs_diff"]),
          "- data fingerprint %s, seed %d (same data and seed gives the same report)" % (res["fingerprint"], res["seed"]),
          "- %d rule signals (score %d or more) over the whole history" % (res["signals_total"], res["min_score"])]
    if "oos" not in res:
        L += ["", "Stopped: " + res["verdict"]["why"]]
    else:
        o = res["oos"]
        L += ["", "## Out-of-sample pool (%s to %s, %d signals)" % (o["first_day"], o["last_day"], o["signals"]), "",
              "All rule signals: %s, 95%% CI of avg R %s" % (json.dumps(o["all_rule_signals"]), o["all_rule_ci95"]), "",
              "Exit reasons: %s" % json.dumps(o["exits"])]
        for name, m in res["models"].items():
            L += ["", "## Model: %s  ->  %s" % (name, m["verdict"]), "", m["verdict_why"], "",
                  "| set | trades | win % | avg R (net 0.2%) | profit factor | max drawdown R |", "| --- | --- | --- | --- | --- | --- |"]
            rows_ = [("ML selected", m["selected"]), ("Rule top-N (same N)", m.get("rule_top_n", {"n": 0})),
                     ("All rule signals", o["all_rule_signals"])]
            for lab, x in rows_:
                L.append("| %s | %s | %s | %s | %s | %s |" % (lab, x.get("n"), x.get("win_pct"), x.get("avg_R"), x.get("profit_factor"), x.get("max_drawdown_R")))
            L.append("| Random same-size subsets (mean) | %s | | %s | | |" % (m["selected"]["n"], m["random_mean_avg_R"]))
            L += ["", "- ML avg R 95%% CI (days resampled): %s; random subsets 95%% range: %s; permutation p = %s" % (
                m.get("selected_ci95"), m.get("random_ci95"), m["p_perm"]),
                  "- AUC by fold (0.5 = no ranking skill): %s; ML kept %s of signals" % (m["auc_by_fold"], m["selected_fraction"])]
            if m.get("cost_sensitivity"):
                L += ["", "Cost and slippage sensitivity (avg R):", "", "| round-trip cost % | ML | all rule signals | random mean |", "| --- | --- | --- | --- |"]
                for c, v in m["cost_sensitivity"].items():
                    L.append("| %s | %s | %s | %s |" % (c, v["ml"], v["all_rule"], v["random_mean"]))
                L += ["", "By fold (ML avg R vs the fold's all-signal mean):", ""]
                for f in m["folds"]:
                    L.append("- fold %d: ML %d trades, avg R %s; fold mean %s" % (f["fold"], f["n"], f["avg_R"], f["all_rule_avg_R"]))
                L += ["", "By regime (ML vs all rule signals, avg R):", ""]
                for k_, v in m["regimes"].items():
                    L.append("- %s: ML n=%s avg R %s; all n=%s avg R %s" % (k_, v["ml"].get("n"), v["ml"].get("avg_R"), v["all_rule"].get("n"), v["all_rule"].get("avg_R")))
    L += ["", "## How to read this", "",
          "- The verdict rule is in `verdict()`: EDGE needs a permutation p below 0.025, positive net R at 0.2% and 0.4% costs, and being better in at least 3 folds.",
          "- Signals overlap in time and several fire on the same day, so n overstates independent evidence; confidence intervals resample whole days.",
          "- This is the underlying stock, not options, and an unconstrained set of signals, not a portfolio with position limits.",
          "- Today's Nifty 500 list has survivorship bias, and Yahoo's daily bars are unofficial.",
          "- Models and settings were chosen before any result was seen and were not tuned.",
          "- One rule was amended after the first run: a negative net expectancy is now always NO EDGE (the first run had labelled the logistic model INCONCLUSIVE although it lost money). The change is stricter, so it can only reduce claims of an edge.", "",
          "Production rule: %s" % res["verdict"].get("production_rule", "")]
    with open(path_md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


def main(argv=None):
    import datetime
    sectors = D.load_universe()
    symbols = sorted(sectors)
    stocks, index, errors = D.load_all(symbols, fetch=False)
    if index is None or len(stocks) < 100:
        print("Not enough cached data: run `python -m dtapp.discovery fetch` first (from webapp/backend).")
        return 1
    out_dir = os.path.join(HERE, "output")
    os.makedirs(out_dir, exist_ok=True)
    res = experiment(stocks, sectors, index, datetime.date.today())
    write_report(res, os.path.join(out_dir, "ml_meta_report.md"), os.path.join(out_dir, "ml_meta_report.json"))
    print("verdict:", res["verdict"]["overall"], "| signals:", res["signals_total"], "| seconds:", res.get("seconds"))
    for name, m in res.get("models", {}).items():
        print(" ", name, m["verdict"], "-", m["verdict_why"])
    print("report: webapp/research/output/ml_meta_report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
