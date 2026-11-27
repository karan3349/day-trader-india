"""Market regime of the Nifty from its DAILY bars. Descriptive only: it changes no signal, entry, stop, size or order.

Regimes are separate DIMENSIONS, never one forced label (a market can be bullish and highly volatile at once):

  trend        STRONG_BULL | BULL | SIDEWAYS | BEAR | STRONG_BEAR
  volatility   HIGH | NORMAL | LOW | UNKNOWN
  structure    TREND | TRANSITION | RANGE        (how efficiently price moved over 20 days)
  breakout     UP | DOWN | NONE                  (today's close beyond the prior 20-day high or low)
  reversal     EMA20 / EMA50 crossed in the last 10 bars (a lagging flag, not a forecast)
  events       NOT ASSESSED (no verified economic or corporate event calendar exists in this repo)

Every threshold below is fixed in advance and was not tuned on results. Everything is computed from bars up to and
including the bar being classified (checked by tests and by the research study). Each answer carries the reasons
with the actual numbers and the date of the bar used."""

TREND_STRONG_SPREAD = 1.5     # percent: EMA20 over EMA50 (bull) or under (bear) needed for STRONG
SLOPE_BARS = 10               # EMA20 slope window
ER_BARS = 20                  # Kaufman efficiency ratio window
ER_TREND = 0.35               # at or above: price moved efficiently in one direction
ER_RANGE = 0.20               # below: choppy, range-bound
VOL_WINDOW = 250              # trailing bars the volatility is ranked against
VOL_MIN_HISTORY = 120         # fewer ATR values than this: volatility UNKNOWN
VOL_HIGH = 80                 # percentile rank at or above: HIGH
VOL_LOW = 20                  # at or below: LOW
BREAKOUT_BARS = 20            # same 20-day window the discovery score uses
REVERSAL_BARS = 10
MIN_BARS = 60                 # EMA50 needs history before it means anything

DEFINITIONS = {
    "trend": "STRONG_BULL: close > EMA20 > EMA50, EMA20 over EMA50 by %.1f%% or more and EMA20 rising over %d bars. BULL: close > EMA20 > EMA50. "
             "STRONG_BEAR and BEAR mirror it. Otherwise SIDEWAYS." % (TREND_STRONG_SPREAD, SLOPE_BARS),
    "volatility": "ATR(14) as a percent of the close, ranked against the previous %d bars (including today). HIGH at the %dth percentile or above, "
                  "LOW at the %dth or below, else NORMAL. UNKNOWN with fewer than %d values." % (VOL_WINDOW, VOL_HIGH, VOL_LOW, VOL_MIN_HISTORY),
    "structure": "Efficiency ratio over %d bars = |net change| / sum of daily changes. TREND at %.2f or above, RANGE below %.2f, else TRANSITION."
                 % (ER_BARS, ER_TREND, ER_RANGE),
    "breakout": "UP if today's close is above the highest high of the previous %d bars, DOWN if below the lowest low, else NONE." % BREAKOUT_BARS,
    "reversal": "Flag if the sign of EMA20 minus EMA50 changed within the last %d bars." % REVERSAL_BARS,
    "events": "Not assessed: no verified economic or corporate event calendar is available.",
}


def _dim(label, reasons, values):
    return {"label": label, "reasons": reasons, "values": values}


def classify(s, i):
    """Regime of the Nifty on bar i of a dtapp.discovery.prepare()d series. Pure and causal (uses bars 0..i only)."""
    date = s["d"][i].isoformat()
    out = {"date": date, "bars_used": i + 1, "definitions": DEFINITIONS,
           "events": _dim("NOT ASSESSED", [DEFINITIONS["events"]], {}),
           "note": "Descriptive only. It changes no signal, stop, entry, size or order."}
    if i < MIN_BARS - 1:
        why = ["only %d bars of history (need %d)" % (i + 1, MIN_BARS)]
        for k in ("trend", "volatility", "structure", "breakout", "reversal"):
            out[k] = _dim("UNKNOWN", why, {})
        return out
    c, e20, e50 = s["c"][i], s["e20"][i], s["e50"][i]
    spread = 100.0 * (e20 / e50 - 1.0)
    slope = 100.0 * (e20 / s["e20"][i - SLOPE_BARS] - 1.0)
    if c > e20 > e50:
        label = "STRONG_BULL" if spread >= TREND_STRONG_SPREAD and slope > 0 else "BULL"
    elif c < e20 < e50:
        label = "STRONG_BEAR" if spread <= -TREND_STRONG_SPREAD and slope < 0 else "BEAR"
    else:
        label = "SIDEWAYS"
    out["trend"] = _dim(label, ["close %.0f, EMA20 %.0f, EMA50 %.0f" % (c, e20, e50),
                                "EMA20 minus EMA50 is %+.2f%% (strong needs %.1f%%)" % (spread, TREND_STRONG_SPREAD),
                                "EMA20 moved %+.2f%% over %d bars" % (slope, SLOPE_BARS)],
                        {"close": round(c, 2), "ema20": round(e20, 2), "ema50": round(e50, 2), "spread_pct": round(spread, 3), "slope_pct": round(slope, 3)})

    lo = max(13, i - VOL_WINDOW + 1)
    series = [s["atr"][j] / s["c"][j] for j in range(lo, i + 1) if s["atr"][j] is not None]
    if len(series) < VOL_MIN_HISTORY:
        out["volatility"] = _dim("UNKNOWN", ["only %d ATR values in the window (need %d)" % (len(series), VOL_MIN_HISTORY)], {})
    else:
        today = series[-1]
        rank = 100.0 * sum(1 for v in series if v <= today) / len(series)
        vl = "HIGH" if rank >= VOL_HIGH else "LOW" if rank <= VOL_LOW else "NORMAL"
        out["volatility"] = _dim(vl, ["ATR is %.2f%% of the close, at the %.0fth percentile of the last %d bars" % (100 * today, rank, len(series)),
                                      "HIGH at %dth or above, LOW at %dth or below" % (VOL_HIGH, VOL_LOW)],
                                 {"atr_pct": round(100 * today, 3), "percentile": round(rank, 1), "window": len(series)})

    net = abs(c - s["c"][i - ER_BARS])
    path = sum(abs(s["c"][j] - s["c"][j - 1]) for j in range(i - ER_BARS + 1, i + 1))
    er = net / path if path else 0.0
    sl = "TREND" if er >= ER_TREND else "RANGE" if er < ER_RANGE else "TRANSITION"
    out["structure"] = _dim(sl, ["efficiency ratio %.2f over %d bars (TREND at %.2f or above, RANGE below %.2f)" % (er, ER_BARS, ER_TREND, ER_RANGE)],
                            {"efficiency_ratio": round(er, 3)})

    hh, ll = s["hh20"][i], s["ll20"][i]
    if hh is not None and c > hh:
        bo, why = "UP", "close %.0f is above the previous %d-day high %.0f" % (c, BREAKOUT_BARS, hh)
    elif ll is not None and c < ll:
        bo, why = "DOWN", "close %.0f is below the previous %d-day low %.0f" % (c, BREAKOUT_BARS, ll)
    else:
        bo, why = "NONE", "close %.0f is inside the previous %d-day range %.0f to %.0f" % (c, BREAKOUT_BARS, ll or 0, hh or 0)
    out["breakout"] = _dim(bo, [why], {"high20": round(hh, 2) if hh else None, "low20": round(ll, 2) if ll else None})

    cross = None
    for j in range(i, i - REVERSAL_BARS, -1):
        a, b = s["e20"][j] - s["e50"][j], s["e20"][j - 1] - s["e50"][j - 1]
        if (a > 0) != (b > 0):
            cross = (s["d"][j].isoformat(), "bullish" if a > 0 else "bearish")
            break
    out["reversal"] = _dim("WATCH" if cross else "NONE",
                           ["EMA20 crossed EMA50 (%s) on %s" % (cross[1], cross[0]) if cross else
                            "no EMA20/EMA50 cross in the last %d bars" % REVERSAL_BARS, "a lagging flag, not a forecast"],
                           {"cross_date": cross[0] if cross else None, "cross_direction": cross[1] if cross else None})
    return out


def labels(reg):
    """The short labels of one classification, for tables."""
    return {k: reg[k]["label"] for k in ("trend", "volatility", "structure", "breakout", "reversal")}
