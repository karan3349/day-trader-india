# Market regime study: result

**Overall verdict: INCONCLUSIVE**

Research only: nothing here changes any signal, stop, entry, size, risk check or order.

## Fixed definitions

- **trend**: STRONG_BULL: close > EMA20 > EMA50, EMA20 over EMA50 by 1.5% or more and EMA20 rising over 10 bars. BULL: close > EMA20 > EMA50. STRONG_BEAR and BEAR mirror it. Otherwise SIDEWAYS.
- **volatility**: ATR(14) as a percent of the close, ranked against the previous 250 bars (including today). HIGH at the 80th percentile or above, LOW at the 20th or below, else NORMAL. UNKNOWN with fewer than 120 values.
- **structure**: Efficiency ratio over 20 bars = |net change| / sum of daily changes. TREND at 0.35 or above, RANGE below 0.20, else TRANSITION.
- **breakout**: UP if today's close is above the highest high of the previous 20 bars, DOWN if below the lowest low, else NONE.
- **reversal**: Flag if the sign of EMA20 minus EMA50 changed within the last 10 bars.
- **events**: Not assessed: no verified economic or corporate event calendar is available.

## Checks

- 495 stocks, Nifty 494 bars, 2024-11-27 to 2026-11-26; dates ascending and not in the future (asserted); malformed bars 0
- regime look-ahead check: 150 Nifty days re-classified from data cut at that day, 0 mismatches (must be 0)
- data fingerprint e38c6a052e162c23, seed 7 (same data gives the same report)
- 9797 rule signals (score 6 or more)

## How often each regime occurs (percent of Nifty days)

- trend: BEAR 19.3%, BULL 24.4%, SIDEWAYS 34.5%, STRONG_BEAR 10.3%, STRONG_BULL 11.5%
- volatility: HIGH 17.7%, LOW 32.9%, NORMAL 32.6%, UNKNOWN 16.8%
- structure: RANGE 54.7%, TRANSITION 21.8%, TREND 23.4%
- breakout: DOWN 6.2%, NONE 86.4%, UP 7.4%
- reversal: NONE 81.8%, WATCH 18.2%

Trend and volatility together (days): BEAR | HIGH: 13; BEAR | LOW: 15; BEAR | NORMAL: 44; BEAR | UNKNOWN: 12; BULL | HIGH: 4; BULL | LOW: 52; BULL | NORMAL: 40; BULL | UNKNOWN: 10; SIDEWAYS | HIGH: 31; SIDEWAYS | LOW: 59; SIDEWAYS | NORMAL: 44; SIDEWAYS | UNKNOWN: 16; STRONG_BEAR | HIGH: 26; STRONG_BEAR | NORMAL: 8; STRONG_BEAR | UNKNOWN: 11; STRONG_BULL | HIGH: 3; STRONG_BULL | LOW: 17; STRONG_BULL | NORMAL: 6; STRONG_BULL | UNKNOWN: 24

## Rule signals by regime of the signal day (net R after 0.2% costs)

All signals: n=9797, avg R -0.2933, win 32.9%, profit factor 0.55

### trend

| label | signals | days | avg R | 95% CI (days resampled) | win % | first half | second half |
| --- | --- | --- | --- | --- | --- | --- | --- |
| BEAR | 2850 | 61 | -0.2628 | [-0.4166, -0.1029] | 34.9 | -0.1098 | -0.3218 |
| BULL | 2341 | 63 | -0.3427 | [-0.4555, -0.233] | 30.2 | -0.3356 | -0.352 |
| STRONG_BEAR | 2928 | 41 | -0.4529 | [-0.5907, -0.2855] | 26.2 | -0.6678 | -0.3331 |
| STRONG_BULL | 1678 | 35 | 0.0024 | [-0.2073, 0.1978] | 44.7 | 0.0024 | None |

### volatility

| label | signals | days | avg R | 95% CI (days resampled) | win % | first half | second half |
| --- | --- | --- | --- | --- | --- | --- | --- |
| HIGH | 1919 | 33 | -0.2806 | [-0.5161, 0.0036] | 32.5 | None | -0.2806 |
| LOW | 1942 | 52 | -0.3592 | [-0.4802, -0.2238] | 29.1 | -0.3176 | -0.5955 |
| NORMAL | 3111 | 70 | -0.3084 | [-0.4194, -0.2005] | 32.4 | -0.0739 | -0.3405 |
| UNKNOWN | 2825 | 45 | -0.24 | [-0.4035, -0.0605] | 36.2 | -0.24 | None |

### structure

| label | signals | days | avg R | 95% CI (days resampled) | win % | first half | second half |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RANGE | 3297 | 76 | -0.2685 | [-0.3865, -0.1399] | 32.9 | -0.2142 | -0.3559 |
| TRANSITION | 2023 | 49 | -0.2976 | [-0.4344, -0.1618] | 32.7 | -0.1264 | -0.5004 |
| TREND | 4477 | 75 | -0.3096 | [-0.4449, -0.158] | 32.9 | -0.381 | -0.2649 |

### breakout

| label | signals | days | avg R | 95% CI (days resampled) | win % | first half | second half |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DOWN | 1749 | 19 | -0.3019 | [-0.5072, -0.0046] | 32.4 | -0.3681 | -0.2872 |
| NONE | 7354 | 166 | -0.3048 | [-0.3965, -0.213] | 32.6 | -0.2551 | -0.3648 |
| UP | 694 | 15 | -0.1497 | [-0.382, 0.1268] | 36.6 | -0.1686 | -0.0987 |

## Out-of-sample gating test (train on the earlier 60%, test on the later period)

### trend: INCONCLUSIVE

the chosen label has 0 test signals

- label chosen in training: **STRONG_BULL** (train avg R 0.0024); train averages: {'BEAR': -0.4143, 'BULL': -0.4105, 'STRONG_BEAR': -0.6678, 'STRONG_BULL': 0.0024}
- test period from 2026-03-13: pool 3341 signals avg R -0.2823; chosen regime 0 signals on 0 distinct days, avg R None

### volatility: INCONCLUSIVE

only 79 test signals in the chosen regime (need 100)

- label chosen in training: **LOW** (train avg R -0.3818); train averages: {'LOW': -0.3818, 'NORMAL': -0.4851}
- test period from 2026-03-13: pool 3341 signals avg R -0.2823; chosen regime 79 signals on 4 distinct days, avg R 0.1718
- 95% CI of chosen avg R (days resampled) [0.0903, 0.2241]; random subsets [-0.5017, -0.0436]; permutation p = 0.001 (alpha 0.0167); costs {'0.0': 0.2261, '0.2': 0.1718, '0.4': 0.1175, '0.6': 0.0632}
- test halves: [{'n': 0, 'avg_R': None, 'pool_avg_R': -0.4622}, {'n': 79, 'avg_R': 0.1718, 'pool_avg_R': -0.1041}]

### structure: NO EDGE

net expectancy is -0.271 R per trade after costs, so it loses money

- label chosen in training: **RANGE** (train avg R -0.2772); train averages: {'RANGE': -0.2772, 'TRANSITION': -0.295, 'TREND': -0.4348}
- test period from 2026-03-13: pool 3341 signals avg R -0.2823; chosen regime 982 signals on 23 distinct days, avg R -0.2708
- 95% CI of chosen avg R (days resampled) [-0.4367, -0.0488]; random subsets [-0.3391, -0.2272]; permutation p = 0.3403 (alpha 0.0167); costs {'0.0': -0.2266, '0.2': -0.2708, '0.4': -0.3149, '0.6': -0.359}
- test halves: [{'n': 365, 'avg_R': -0.3104, 'pool_avg_R': -0.4622}, {'n': 617, 'avg_R': -0.2473, 'pool_avg_R': -0.1041}]

## How to read this

- Regimes are separate dimensions on purpose: a market can be bullish and volatile on the same day.
- Signals overlap and cluster by day, so n overstates independent evidence; intervals resample whole days. The permutation p-value treats signals as independent and is therefore optimistic: that is why a verdict also needs at least 20 distinct days.
- About two years of data is one or two market cycles: many regimes have few days. Small groups are not evidence.
- Event-driven regimes are not assessed (no verified event calendar).
- The SIDEWAYS trend regime has no signals by construction: the rule only signals when its own Nifty gate is bullish or bearish.
- A regime chosen in training can be absent in the test period (markets change): then the test says INCONCLUSIVE, which is itself informative.
- One fix after the first run: the label UNKNOWN (missing history) is no longer eligible to be chosen, because it is not a regime. It had been chosen for volatility and could never occur later.
- The strategy is the 20-day breakout score on the underlying, with the costs above; this is not a portfolio and not options.
- Regime labels are for understanding the market. They are not a reason to change any signal, stop or order unless the verdict is EDGE and holds on newer data.
