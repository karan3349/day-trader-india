"""Priority 7 research study (NOT part of the live app): backtesting and performance validation on up to 10 years of data.

Steps (approved in advance; research only, nothing here changes any signal, stop, entry, size, risk check or order):
  1. Long history: up to 10 years of Yahoo daily bars for the Nifty 500 (long_data.py, its own cache folder).
  2. Benchmarks and costs: Nifty buy and hold, equal-weight buy and hold of the same stocks (survivor-biased), a random-entry
     baseline with the same exit rules, and an Indian equity DELIVERY cost model (india_costs.json) plus tested slippage,
     instead of the flat 0.2% used earlier.
  3. Stability: year by year, and a holdout split. The strategy rules were fixed before this older data was fetched, so
     signals dated before 2024-11-27 (the start of the 2-year data used so far) are genuinely unseen by those rules.
  4. Portfolio and Monte Carlo: Rs 50,000, 1.5% risk per trade, at most 2 open positions, 50% position cap, then a block
     bootstrap of the realised trade returns (5,000 sequences) for the spread of final result and drawdown.

Strategies and their entry and exit rules are exactly those of meta_strategy_study.py, long side (the short side of the
app's score is not implementable as delivery and is reported separately as hypothetical). Verdict per strategy is
mechanical; losing money is NO EDGE; EDGE needs every condition in verdict().

Honest limits: today's Nifty 500 list (survivorship bias grows with history), unofficial Yahoo bars (split-adjusted, not
dividend-adjusted), the underlying stock rather than options, realised-equity drawdowns (open positions are not marked),
whole-share and lot rounding ignored, cost rates secondary-sourced (see india_costs.json), slippage is an assumption."""
import bisect
import datetime
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import india_costs as C  # noqa: E402
import long_data as LD  # noqa: E402
import meta_strategy_study as MS  # noqa: E402
import ml_meta_label as M  # noqa: E402
import regime_study as RS  # noqa: E402
from dtapp import discovery as D  # noqa: E402

HOLDOUT_END = datetime.date(2024, 11, 27)      # start of the 2-year data every earlier study used
TRADE_VALUE = 20_000.0                          # representative trade size for the signal-level cost
SLIP_GRID = (0.0, 0.05, 0.10, 0.20)             # percent per side
BASE_SLIP = C.RATES["slippage_pct_per_side_default"]
CAPITAL, RISK_FRAC, CAP_FRAC, MAX_OPEN = 50_000.0, 0.015, 0.5, 2
MC_SIMS, MC_BLOCK = 5000, 5
RANDOM_ENTRIES = 6000
MIN_DAYS = 20
MIN_YEAR_SIGNALS = 20


# ------------------------------------------------------------------ signal level

def net_r(rows, slip, value=TRADE_VALUE):
    pct = C.round_trip_pct(value, slip)
    return np.array([r["r0"] - pct * r["cr"] for r in rows])


def year_of(r):
    return int(r["date"][:4])


def years_table(rows, R0, rng, boot):
    out = {}
    days = np.array([r["k"] for r in rows])
    for y in sorted({year_of(r) for r in rows}):
        idx = np.array([i for i, r in enumerate(rows) if year_of(r) == y], int)
        m = M.metrics(R0[idx], days[idx])
        m["days"] = int(len(np.unique(days[idx])))
        m["ci95"] = M.cluster_ci(R0[idx], days[idx], rng, boot) if len(idx) >= MIN_YEAR_SIGNALS else None
        out[str(y)] = m
    return out


def split_stats(rows, R0, rng, boot, label_cut):
    days = np.array([r["k"] for r in rows])
    old = np.array([i for i, r in enumerate(rows) if r["date"] < label_cut], int)
    new = np.array([i for i, r in enumerate(rows) if r["date"] >= label_cut], int)
    res = {}
    for name, idx in (("holdout_before_" + label_cut, old), ("recent_from_" + label_cut, new)):
        m = M.metrics(R0[idx], days[idx]) if len(idx) else {"n": 0}
        m["days"] = int(len(np.unique(days[idx]))) if len(idx) else 0
        m["ci95"] = M.cluster_ci(R0[idx], days[idx], rng, boot) if len(idx) >= 30 else None
        res[name] = m
    return res


# ------------------------------------------------------------------ benchmarks

def max_drawdown(curve):
    peak, dd = -1e18, 0.0
    for v in curve:
        peak = max(peak, v)
        dd = max(dd, (peak - v) / peak)
    return dd


def cagr(first, last, days):
    yrs = max(days / 365.25, 1e-9)
    return (last / first) ** (1.0 / yrs) - 1.0


def buy_and_hold(stocks, index, k0):
    cal = index["d"]
    span = (cal[-1] - cal[k0]).days
    idx_curve = [index["c"][k] / index["c"][k0] for k in range(k0, index["n"])]
    ew, level = [1.0], 1.0
    for k in range(k0 + 1, index["n"]):
        rets = []
        for s in stocks.values():
            p, q = s["pos"].get(cal[k]), s["pos"].get(cal[k - 1])
            if p is not None and q is not None and s["c"][q] > 0:
                rets.append(s["c"][p] / s["c"][q] - 1.0)
        level *= 1.0 + (sum(rets) / len(rets) if rets else 0.0)
        ew.append(level)
    return {"from": cal[k0].isoformat(), "to": cal[-1].isoformat(),
            "nifty": {"total_return_pct": round(100 * (idx_curve[-1] - 1), 1), "cagr_pct": round(100 * cagr(1.0, idx_curve[-1], span), 2),
                      "max_drawdown_pct": round(100 * max_drawdown(idx_curve), 1)},
            "equal_weight_same_stocks_daily_rebalanced": {"total_return_pct": round(100 * (ew[-1] - 1), 1), "cagr_pct": round(100 * cagr(1.0, ew[-1], span), 2),
                                                          "max_drawdown_pct": round(100 * max_drawdown(ew), 1),
                                                          "caveat": "uses today's Nifty 500 members, so it is flattered by survivorship"}}


def random_baseline(stocks, index, regs, rng, n=RANDOM_ENTRIES):
    """Random liquid LONG entries across the whole period, same exit rules: the 'no skill' reference."""
    cal = index["d"]
    pool = []
    for k in range(D.MIN_BARS + 1, len(cal) - 1):
        for sym in sorted(stocks):
            s = stocks[sym]
            p = s["pos"].get(cal[k])
            if p is None or p < 61 or s["turn20"][p] is None or s["turn20"][p] < D.TURNOVER_MIN or s["atr"][p] is None:
                continue
            if p + D.HOLD_DAYS > s["n"] - 1 or s["d"][p + 1] != cal[k + 1]:
                continue
            pool.append((k, sym, p))
    pick = rng.choice(len(pool), min(n, len(pool)), replace=False)
    rows = []
    for i in sorted(pick):
        k, sym, p = pool[i]
        gt = M.gross_trade(stocks[sym], p, "bull")
        if gt:
            rows.append({"k": k, "date": cal[k].isoformat(), "r0": gt[0], "cr": gt[1]})
    return rows


# ------------------------------------------------------------------ portfolio and Monte Carlo

def portfolio(rows, slip, capital=CAPITAL, risk_frac=RISK_FRAC, cap_frac=CAP_FRAC, max_open=MAX_OPEN):
    """Chronological portfolio of one strategy's signals. Entry at the next open after a signal day, at most `max_open`
    positions, the most liquid signals first, size = risk_frac of CURRENT realised equity over the stop distance, capped at
    cap_frac of equity. Costs from india_costs on the actual position value plus slippage. Realised equity only."""
    by_k = {}
    for r in rows:
        by_k.setdefault(r["k"], []).append(r)
    equity, open_, done = float(capital), [], []
    peak, maxdd = equity, 0.0

    def settle(upto):
        nonlocal equity, peak, maxdd, open_
        keep = []
        for t in sorted(open_, key=lambda x: x["exit_k"]):
            if t["exit_k"] <= upto:
                equity += t["pnl"]
                peak = max(peak, equity)
                maxdd = max(maxdd, (peak - equity) / peak)
                done.append(t)
            else:
                keep.append(t)
        open_ = keep

    for k in sorted(by_k):
        settle(k)
        free = max_open - len(open_)
        if free <= 0:
            continue
        for r in sorted(by_k[k], key=lambda x: (-x["turn"], x["sym"]))[:free]:
            stop_pct = 1.0 / (100.0 * r["cr"])                  # risk per share as a fraction of the entry price
            value = min(risk_frac * equity / stop_pct, cap_frac * equity)
            if value <= 0:
                continue
            gross = r["r0"] * value * stop_pct
            cost = C.round_trip_inr(value) + 2.0 * slip / 100.0 * value
            open_.append({"k": k, "exit_k": r["exit_k"], "entry_equity": equity, "pnl": gross - cost, "value": value, "sym": r["sym"], "R": r["r0"], "cost_R": cost / (value / (100.0 * r["cr"]) if value else 1.0)})
    settle(10 ** 9)
    fr = np.array([t["pnl"] / t["entry_equity"] for t in done]) if done else np.array([])
    return {"final_equity": round(equity, 0), "trades": len(done), "win_pct": round(100.0 * float((fr > 0).mean()), 1) if len(fr) else None,
            "max_drawdown_pct": round(100 * maxdd, 1), "returns": fr,
            "avg_gross_R_of_taken_trades": round(float(np.mean([t["R"] for t in done])), 4) if done else None,
            "avg_cost_in_R_of_taken_trades": round(float(np.mean([t["cost_R"] for t in done])), 4) if done else None, "first_k": min(by_k) if by_k else None, "last_exit_k": max((t["exit_k"] for t in done), default=None)}


def monte_carlo(returns, rng, sims=MC_SIMS, block=MC_BLOCK):
    """Block bootstrap of realised per-trade returns (fractions of equity at entry): spread of the final multiple and drawdown."""
    f = np.asarray(returns, float)
    n = len(f)
    if n < 2 * block:
        return {"note": "only %d trades: too few to bootstrap" % n}
    nb = int(np.ceil(n / block))
    starts = rng.integers(0, n - block + 1, (sims, nb))
    seq = f[(starts[:, :, None] + np.arange(block)[None, None, :]).reshape(sims, -1)][:, :n]
    eq = np.cumprod(1.0 + seq, axis=1)
    top = np.maximum(np.maximum.accumulate(eq, axis=1), 1.0)
    dd = ((top - eq) / top).max(axis=1)
    final = eq[:, -1]
    pct = lambda a, q: round(float(np.percentile(a, q)), 3)
    return {"trades": n, "sims": sims, "final_multiple_p5_p50_p95": [pct(final, 5), pct(final, 50), pct(final, 95)],
            "max_drawdown_pct_p50_p95": [round(100 * float(np.percentile(dd, 50)), 1), round(100 * float(np.percentile(dd, 95)), 1)],
            "prob_end_below_start_pct": round(100.0 * float((final < 1.0).mean()), 1),
            "prob_drawdown_over_25pct_pct": round(100.0 * float((dd > 0.25).mean()), 1),
            "prob_lose_half_pct": round(100.0 * float((eq.min(axis=1) < 0.5).mean()), 1)}


# ------------------------------------------------------------------ verdict (mechanical)

def verdict(s):
    """EDGE needs ALL: net avg R > 0 in the holdout (before 2024-11-27) with its day-clustered 95% interval above zero and at
    least 20 distinct days; net avg R > 0 in the recent period; still positive with 0.1% slippage per side; at least 60% of
    calendar years (with 20+ signals) positive; and an all-period interval whose lower bound beats the random-entry average.
    All-period net avg R <= 0 is NO EDGE. Anything else is INCONCLUSIVE."""
    full = s["all_period"]
    if full["n"] < 200:
        return "INCONCLUSIVE", "only %d signals" % full["n"]
    if full["avg_R"] <= 0:
        return "NO EDGE", "net expectancy is %.3f R per trade after Indian costs and slippage" % full["avg_R"]
    ho = next(v for k, v in s["split"].items() if k.startswith("holdout"))
    rc = next(v for k, v in s["split"].items() if k.startswith("recent"))
    yrs = [m for m in s["by_year"].values() if m["n"] >= MIN_YEAR_SIGNALS]
    pos_years = sum(1 for m in yrs if m["avg_R"] > 0)
    why = []
    if not (ho.get("n") and ho.get("ci95") and ho["avg_R"] > 0 and ho["ci95"][0] > 0 and ho["days"] >= MIN_DAYS):
        why.append("holdout (unseen older data) is not positive with an interval above zero")
    if not (rc.get("n") and rc["avg_R"] > 0):
        why.append("the recent period is not positive")
    if s["slippage_sensitivity"]["0.1"] <= 0:
        why.append("it turns negative with 0.1%% slippage per side")
    if not yrs or pos_years / len(yrs) < 0.6:
        why.append("only %d of %d years are positive" % (pos_years, len(yrs)))
    if not (s["all_period_ci95"] and s["all_period_ci95"][0] > s["random_entry_avg_R"]):
        why.append("its interval does not clear the random-entry average")
    if why:
        return "INCONCLUSIVE", "net average is positive but: " + "; ".join(why)
    return "EDGE", "positive in unseen older data and recent data, robust to slippage and to most years (still needs forward proof)"


# ------------------------------------------------------------------ study

def check_signals_no_lookahead(stocks, sectors, index, regs, rsis, n_days=6, n_stocks=40, seed=M.SEED):
    """Signals on sampled days must be identical when computed from data cut off at that day (restricted to a stock subset so
    the cross-sectional momentum rank is consistent on both sides)."""
    import random
    rr = random.Random(seed)
    syms = sorted(stocks)
    sub = rr.sample(syms, min(n_stocks, len(syms)))
    sub_stocks = {s: stocks[s] for s in sub}
    ks = rr.sample(range(max(D.MIN_BARS + 5, 300), index["n"] - 1), n_days)
    bad = 0
    for k in ks:
        day = index["d"][k]
        full = MS.signals_for_day(sub_stocks, {s: rsis[s] for s in sub}, sectors, index, k, D.sector_relatives(sub_stocks, sectors, index, day))
        cut_stocks = {}
        for sym, s in sub_stocks.items():
            p = s["pos"].get(day)
            if p is not None:
                cut_stocks[sym] = D.prepare(M.bars_upto(s, p))
        cut_index = D.prepare(M.bars_upto(index, k))
        part = MS.signals_for_day(cut_stocks, {s: MS.rsi_array(v["c"]) for s, v in cut_stocks.items()}, sectors, cut_index, k,
                                  D.sector_relatives(cut_stocks, sectors, cut_index, day))
        key = lambda sig: (sig[0], sig[1], sig[2])
        if sorted(map(key, full)) != sorted(map(key, part)):
            bad += 1
    assert bad == 0, "%d sampled days gave different signals when future bars were removed" % bad
    return {"days_checked": len(ks), "stocks_in_subset": len(sub), "mismatches": bad}


def study(stocks, sectors, index, excluded, today, boot=M.BOOT, mc_sims=MC_SIMS, n_random=RANDOM_ENTRIES):
    rng = np.random.default_rng(M.SEED)
    ver = M.verify_data(stocks, index, today)
    regs = RS.regimes_for(index)
    rsis = {sym: MS.rsi_array(s["c"]) for sym, s in stocks.items()}
    look = check_signals_no_lookahead(stocks, sectors, index, regs, rsis)
    rows = MS.build_rows(stocks, sectors, index, rsis, regs)
    out = {"data": ver, "lookahead_check": look, "fingerprint": M.fingerprint(stocks, index), "seed": M.SEED,
           "excluded_symbols": excluded, "signals_total": len(rows), "holdout_cut": HOLDOUT_END.isoformat(),
           "cost_model": {"round_trip_pct_at_Rs": {str(v): round(C.round_trip_pct(v, 0.0), 3) for v in (5000, 20000, 50000)},
                          "slippage_pct_per_side_default": BASE_SLIP, "rates": C.RATES},
           "stocks_with_data_by_year": {}}
    for y in range(index["d"][0].year, index["d"][-1].year + 1):
        out["stocks_with_data_by_year"][str(y)] = sum(1 for s in stocks.values() if s["d"][0].year <= y <= s["d"][-1].year)
    if len(rows) < 2000:
        out["verdict"] = {"overall": "INCONCLUSIVE", "why": "only %d signals" % len(rows)}
        return out
    first_k = min(r["k"] for r in rows)
    out["benchmarks"] = buy_and_hold(stocks, index, first_k)
    base = random_baseline(stocks, index, regs, rng, n_random)
    rb = net_r(base, BASE_SLIP)
    bdays = np.array([r["k"] for r in base])
    out["random_entry_baseline"] = dict(M.metrics(rb, bdays), ci95=M.cluster_ci(rb, bdays, rng, boot))
    out["strategies"], verdicts = {}, {}
    for st in MS.STRATEGIES:
        sr = [r for r in rows if r["strat"] == st and r["dir"] == "bull"]
        if st == "RULE_SCORE":
            hyp = [r for r in rows if r["strat"] == st and r["dir"] == "bear"]
        if len(sr) < 50:
            out["strategies"][st] = {"verdict": "INCONCLUSIVE", "why": "only %d long signals" % len(sr), "all_period": {"n": len(sr)}}
            verdicts[st] = "INCONCLUSIVE"
            continue
        R0 = net_r(sr, BASE_SLIP)
        days = np.array([r["k"] for r in sr])
        s = {"all_period": dict(M.metrics(R0, days), days=int(len(np.unique(days)))), "all_period_ci95": M.cluster_ci(R0, days, rng, boot),
             "random_entry_avg_R": out["random_entry_baseline"]["avg_R"],
             "slippage_sensitivity": {str(sl): round(float(net_r(sr, sl).mean()), 4) for sl in SLIP_GRID},
             "by_year": years_table(sr, R0, rng, boot), "split": split_stats(sr, R0, rng, boot, HOLDOUT_END.isoformat())}
        pf = {}
        for sl in (BASE_SLIP, 0.1):
            p = portfolio(sr, sl)
            span = (index["d"][min(p["last_exit_k"], index["n"] - 1)] - index["d"][p["first_k"]]).days if p["trades"] else 1
            pf[str(sl)] = {k: v for k, v in p.items() if k not in ("returns",)}
            pf[str(sl)]["cagr_pct"] = round(100 * cagr(CAPITAL, max(p["final_equity"], 1.0), span), 2) if p["trades"] else None
            if sl == BASE_SLIP:
                s["monte_carlo"] = monte_carlo(p["returns"], rng, mc_sims) if p["trades"] else {"note": "no trades"}
        s["portfolio"] = pf
        s["verdict"], s["why"] = verdict(s)
        if st == "RULE_SCORE" and hyp:
            hr = net_r(hyp, BASE_SLIP)
            s["hypothetical_short_side"] = dict(M.metrics(hr, np.array([r["k"] for r in hyp])),
                                                note="the stock's short side is not implementable as delivery; a PE option differs")
        out["strategies"][st] = s
        verdicts[st] = s["verdict"]
    overall = "EDGE" if "EDGE" in verdicts.values() else ("INCONCLUSIVE" if "INCONCLUSIVE" in verdicts.values() else "NO EDGE")
    out["verdict"] = {"overall": overall, "by_strategy": verdicts,
                      "reading": "NO EDGE or INCONCLUSIVE means: not proven on this data, not proven impossible. Do not trade real money on a strategy "
                                 "that is not EDGE here, and even an EDGE needs forward paper trading first."}
    return out


def write_report(res, md, js):
    with open(js, "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=2, sort_keys=True, default=str)
    L = ["# Priority 7: backtesting and performance validation, result", "", "**Overall verdict: %s**" % res["verdict"]["overall"], "",
         "Research only: nothing here changes any signal, stop, entry, size, risk check or order.", ""]
    d = res["data"]
    L += ["## Data", "", "- %d stocks usable, Nifty %d bars, %s to %s; dates ascending, none in the future (asserted); malformed bars %d" % (
        d["stocks"], d["index_bars"], d["first_day"], d["last_day"], d["bad_ohlc"]),
          "- excluded for an impossible single-day move (over 35%%): %d symbols %s" % (len(res["excluded_symbols"]), sorted(res["excluded_symbols"])[:12]),
          "- look-ahead check: signals on %d sampled days re-computed from data cut at that day: %d mismatches (must be 0)" % (
              res["lookahead_check"]["days_checked"], res["lookahead_check"]["mismatches"]),
          "- fingerprint %s, seed %d, %d signals across five strategies" % (res["fingerprint"], res["seed"], res["signals_total"]),
          "- stocks with data by year (grows with time: survivorship bias is stronger further back): %s" % res["stocks_with_data_by_year"]]
    if "benchmarks" not in res:
        L += ["", "Stopped: " + res["verdict"]["why"]]
    else:
        cm = res["cost_model"]
        L += ["", "## Costs (Indian equity delivery, see india_costs.json for rates, sources and the date they were checked)", "",
              "- round-trip statutory and DP charges: %s percent of the trade at Rs 5,000 / 20,000 / 50,000 (before slippage)" % list(cm["round_trip_pct_at_Rs"].values()),
              "- slippage is an assumption: %s%% per side by default, tested at 0, 0.05, 0.1, 0.2" % cm["slippage_pct_per_side_default"],
              "- futures, options and short selling are not modelled", "", "## Benchmarks over %s to %s" % (res["benchmarks"]["from"], res["benchmarks"]["to"]), "",
              "- Nifty buy and hold: %s" % json.dumps(res["benchmarks"]["nifty"]),
              "- Equal-weight, same stocks, daily rebalanced: %s" % json.dumps(res["benchmarks"]["equal_weight_same_stocks_daily_rebalanced"]),
              "- Random liquid long entries, same exit rules and costs (the no-skill reference): %s" % json.dumps(res["random_entry_baseline"])]
        for st, s in res["strategies"].items():
            L += ["", "## %s: %s" % (st, s["verdict"]), "", s.get("why", "")]
            if "by_year" not in s:
                continue
            a = s["all_period"]
            L += ["", "All periods (long only, net of Indian costs and %s%% slippage per side): %d signals on %d days, win %s%%, avg R %s, 95%% CI %s, profit factor %s" % (
                BASE_SLIP, a["n"], a["days"], a["win_pct"], a["avg_R"], s["all_period_ci95"], a["profit_factor"]),
                  "", "Average R by slippage per side (0 / 0.05 / 0.1 / 0.2%%): %s" % list(s["slippage_sensitivity"].values()), "",
                  "| window | signals | days | avg R | 95% CI (days resampled) | win % |", "| --- | --- | --- | --- | --- | --- |"]
            for k, m in s["split"].items():
                L.append("| %s | %s | %s | %s | %s | %s |" % (k, m.get("n"), m.get("days"), m.get("avg_R"), m.get("ci95"), m.get("win_pct")))
            for y, m in s["by_year"].items():
                L.append("| %s | %s | %s | %s | %s | %s |" % (y, m["n"], m["days"], m["avg_R"], m["ci95"], m["win_pct"]))
            L += ["", "Portfolio (Rs 50,000, 1.5%% risk per trade, max 2 open, 50%% cap, realised equity): %s" % json.dumps(s["portfolio"]),
                  "", "Monte Carlo (block bootstrap of realised trade returns): %s" % json.dumps(s["monte_carlo"])]
            if "hypothetical_short_side" in s:
                L += ["", "Hypothetical short side (not implementable as delivery): %s" % json.dumps(s["hypothetical_short_side"])]
    L += ["", "## How to read this", "",
          "- Signals overlap and cluster by day: intervals resample whole days; n overstates independent evidence.",
          "- Today's Nifty 500 members give survivorship bias, bigger for older years. Yahoo bars are unofficial, split-adjusted, not dividend-adjusted.",
          "- The rules were fixed before the older data was fetched, so the holdout window is unseen by them; it is still one market history, not many.",
          "- Drawdowns use realised equity only. Position sizes ignore whole-share rounding. Cost rates come from secondary sources.",
          "- %s" % res["verdict"].get("reading", "")]
    with open(md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


def main():
    sectors = D.load_universe()
    stocks, index, excluded, errors = LD.load(sorted(sectors), fetch_missing=False)
    if index is None or len(stocks) < 100:
        print("Not enough 10-year data cached: run `python long_data.py` in webapp/research first.")
        return 1
    res = study(stocks, sectors, index, excluded, datetime.date.today())
    out = os.path.join(HERE, "output")
    os.makedirs(out, exist_ok=True)
    write_report(res, os.path.join(out, "validation_report.md"), os.path.join(out, "validation_report.json"))
    print("verdict:", res["verdict"]["overall"], res["verdict"].get("by_strategy"))
    print("report: webapp/research/output/validation_report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
