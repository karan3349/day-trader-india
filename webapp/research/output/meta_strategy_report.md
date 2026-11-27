# Priority 6: meta-labeling and strategy selection, result

**Overall verdict: NO EDGE**

Research only: nothing here changes any signal, stop, entry, size, risk check or order.

## Strategies tested

- RULE_SCORE
- BREAKOUT20
- MOMENTUM
- PULLBACK
- OVERSOLD_BOUNCE

Not tested, with the reason:

- **ORB**: needs intraday history; Yahoo keeps about 60 days of 5-minute bars
- **MEAN_REVERSION_SELL**: short selling is excluded by the user's profile
- **NEWS_EFFECT**: no historical news record to test against

## Checks

- 495 stocks, Nifty 494 bars, 2024-11-27 to 2026-11-26; dates ascending, none in the future (asserted); malformed bars 0
- data fingerprint e38c6a052e162c23, seed 7, 35050 signals across all strategies (same data gives the same report)
- past-success check: 300 signals recomputed by brute force from trades that had exited before the signal day, max difference 9.99201e-16 (must be 0)

## Step 1: each strategy alone, out of sample (2025-10-30 to 2026-11-11, 20195 signals)

| strategy | signals | days | win % | avg R (net 0.2%) | 95% CI (days resampled) | profit factor | avg R at 0 / 0.2 / 0.4 / 0.6% |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RULE_SCORE | 5286 | 117 | 30.9 | -0.3345 | [-0.4442, -0.2196] | 0.51 | -0.2885 / -0.3345 / -0.3804 / -0.4264 |
| BREAKOUT20 | 4547 | 252 | 39.9 | -0.0695 | [-0.1536, 0.0148] | 0.88 | -0.0244 / -0.0695 / -0.1146 / -0.1597 |
| MOMENTUM | 7372 | 177 | 44.0 | 0.0111 | [-0.0562, 0.0779] | 1.02 | 0.0489 / 0.0111 / -0.0267 / -0.0646 |
| PULLBACK | 31 | 27 | 41.9 | 0.0261 | [-0.4037, 0.4676] | 1.06 | 0.0594 / 0.0261 / -0.0071 / -0.0404 |
| OVERSOLD_BOUNCE | 2959 | 232 | 39.8 | -0.0413 | [-0.2078, 0.1319] | 0.93 | 0.0028 / -0.0413 / -0.0853 / -0.1294 |

Strategies with a positive net average AND a confidence interval above zero: **none**

A meta layer cannot create an edge. If this list is empty, step 2 can only filter noise.

## Step 2: meta layer (TRADE / WAIT / REJECT)

### logistic: NO EDGE

net expectancy is -0.081 R per trade after costs, so it loses money (improvement over random 0.023 R, p=0.036)

| bucket | signals | win % | avg R | profit factor |
| --- | --- | --- | --- | --- |
| TRADE | 5937 | 39.0 | -0.0811 | 0.86 |
| WAIT | 7638 | 44.4 | 0.0224 | 1.04 |
| REJECT | 6620 | 32.8 | -0.274 | 0.57 |

- TRADE set: 212 distinct days, 95% CI of avg R [-0.194, 0.0412]; random subsets of the same size average -0.1046; permutation p = 0.0365 (optimistic: signals cluster by day)
- TRADE > WAIT > REJECT in average R (a useful meta layer should rank like this): False
- AUC by fold (0.5 = no ranking skill): [0.54, 0.49, 0.564, 0.551]
- avg R by cost (TRADE vs all signals): {"0.0": {"trade": -0.0423, "all": -0.0627}, "0.2": {"trade": -0.0811, "all": -0.1052}, "0.4": {"trade": -0.1198, "all": -0.1477}, "0.6": {"trade": -0.1586, "all": -0.1901}}
- by fold: [{"fold": 0, "n": 2351, "avg_R": -0.2062, "random_mean_avg_R": -0.2615, "all_rule_avg_R": -0.2615}, {"fold": 1, "n": 2077, "avg_R": -0.1896, "random_mean_avg_R": -0.0691, "all_rule_avg_R": -0.0691}, {"fold": 2, "n": 489, "avg_R": 0.0643, "random_mean_avg_R": -0.0434, "all_rule_avg_R": -0.0434}, {"fold": 3, "n": 1020, "avg_R": 0.3587, "random_mean_avg_R": -0.023, "all_rule_avg_R": -0.023}]

### gradient_boosting: NO EDGE

net expectancy is -0.000 R per trade after costs, so it loses money (improvement over random 0.105 R, p=0.001)

| bucket | signals | win % | avg R | profit factor |
| --- | --- | --- | --- | --- |
| TRADE | 5695 | 42.4 | -0.0004 | 1.0 |
| WAIT | 6455 | 38.4 | -0.1214 | 0.78 |
| REJECT | 8045 | 37.1 | -0.1662 | 0.72 |

- TRADE set: 219 distinct days, 95% CI of avg R [-0.1402, 0.126]; random subsets of the same size average -0.1051; permutation p = 0.0005 (optimistic: signals cluster by day)
- TRADE > WAIT > REJECT in average R (a useful meta layer should rank like this): True
- AUC by fold (0.5 = no ranking skill): [0.582, 0.464, 0.488, 0.501]
- avg R by cost (TRADE vs all signals): {"0.0": {"trade": 0.0401, "all": -0.0627}, "0.2": {"trade": -0.0004, "all": -0.1052}, "0.4": {"trade": -0.0409, "all": -0.1477}, "0.6": {"trade": -0.0814, "all": -0.1901}}
- by fold: [{"fold": 0, "n": 1154, "avg_R": 0.1354, "random_mean_avg_R": -0.2615, "all_rule_avg_R": -0.2615}, {"fold": 1, "n": 2290, "avg_R": -0.0979, "random_mean_avg_R": -0.0691, "all_rule_avg_R": -0.0691}, {"fold": 2, "n": 706, "avg_R": -0.1002, "random_mean_avg_R": -0.0434, "all_rule_avg_R": -0.0434}, {"fold": 3, "n": 1545, "avg_R": 0.0883, "random_mean_avg_R": -0.023, "all_rule_avg_R": -0.023}]

## Step 3: pick the strategy with the best past success each day

Verdict: **INCONCLUSIVE**. 3579 signals on 254 days

avg R 0.0315 (95% CI [-0.0934, 0.165]) against a random-strategy average of -0.105 and the pool mean -0.1052; p = 0.0005

Strategy chosen, in days: {'RULE_SCORE': 0, 'BREAKOUT20': 2, 'MOMENTUM': 25, 'PULLBACK': 19, 'OVERSOLD_BOUNCE': 208}

avg R by cost (0 / 0.2 / 0.4 / 0.6%): {'0.0': 0.0732, '0.2': 0.0315, '0.4': -0.0102, '0.6': -0.0518}

net average 0.032 R is positive but its 95% interval [-0.0934, 0.165] includes zero, or costs at 0.4% erase it, or fewer than 20 days

Note: the 'pool' includes RULE_SCORE signals (about -0.33 R), so beating the random mean is easy and proves little. The rule therefore also needs the interval's lower bound above zero.

## How to read this

- Signals overlap and several fire on the same day, so n overstates independent evidence; intervals resample whole days; permutation p-values are optimistic.
- Every strategy trades the underlying stock with the same stops, targets, costs and 10-day limit, which may suit some strategies badly. A strategy failing here is not proof that no version of it could work.
- One rule was tightened after the first run: strategy selection had been called EDGE on a positive average alone; it now needs an interval above zero and positive net R at 0.4% costs. The change can only reduce claims of an edge.
- About two years of data is one or two market cycles. Today's Nifty 500 has survivorship bias. Yahoo bars are unofficial.
- Add a TRADE / WAIT / REJECT layer to the app only if the overall verdict is EDGE and holds on newer data.
