# ML meta-labeling experiment: result

**Overall verdict: NO EDGE**

Research only. The live app, its signals and broker code were not changed. No orders are ever placed.

## Data checks

- 495 stocks, Nifty 494 bars, 2024-11-27 to 2026-11-26
- dates strictly increasing and none in the future (asserted); weekend bars 456; malformed bars 0; missing days vs Nifty 0.00%
- look-ahead check: 150 signals re-featured from data cut off at their own day, max difference 0 (must be 0)
- data fingerprint e38c6a052e162c23, seed 7 (same data and seed gives the same report)
- 9797 rule signals (score 6 or more) over the whole history

## Out-of-sample pool (2025-10-27 to 2026-11-11, 5443 signals)

All rule signals: {"n": 5443, "win_pct": 31.0, "avg_R": -0.3296, "total_R": -1793.8, "profit_factor": 0.52, "max_drawdown_R": 1810.7}, 95% CI of avg R [-0.4366, -0.2153]

Exit reasons: {"stop": 2733, "stop (gap)": 473, "target": 602, "time": 1635}

## Model: logistic  ->  NO EDGE

net expectancy is -0.310 R per trade after costs, so it loses money (improvement over random 0.020 R, p=0.139)

| set | trades | win % | avg R (net 0.2%) | profit factor | max drawdown R |
| --- | --- | --- | --- | --- | --- |
| ML selected | 2103 | 31.9 | -0.3097 | 0.53 | 768.8 |
| Rule top-N (same N) | 2103 | 27.9 | -0.386 | 0.45 | 819.8 |
| All rule signals | 5443 | 31.0 | -0.3296 | 0.52 | 1810.7 |
| Random same-size subsets (mean) | 2103 | | -0.3294 | | |

- ML avg R 95% CI (days resampled): [-0.5115, -0.0932]; random subsets 95% range: [-0.3652, -0.2936]; permutation p = 0.1389
- AUC by fold (0.5 = no ranking skill): [0.521, 0.311, 0.512, 0.488]; ML kept 0.386 of signals

Cost and slippage sensitivity (avg R):

| round-trip cost % | ML | all rule signals | random mean |
| --- | --- | --- | --- |
| 0.0 | -0.269 | -0.2833 | -0.2833 |
| 0.2 | -0.3097 | -0.3296 | -0.3286 |
| 0.4 | -0.3504 | -0.3758 | -0.376 |
| 0.6 | -0.3911 | -0.4221 | -0.4217 |

By fold (ML avg R vs the fold's all-signal mean):

- fold 0: ML 160 trades, avg R -0.5265; fold mean -0.5847
- fold 1: ML 1210 trades, avg R -0.3192; fold mean -0.3057
- fold 2: ML 652 trades, avg R -0.2988; fold mean -0.2944
- fold 3: ML 81 trades, avg R 0.1724; fold mean -0.1053

By regime (ML vs all rule signals, avg R):

- bull_gate: ML n=795 avg R -0.2586; all n=1506 avg R -0.3357
- bear_gate: ML n=1308 avg R -0.3408; all n=3937 avg R -0.3272
- nifty_vol_high: ML n=1394 avg R -0.3163; all n=2820 avg R -0.3551
- nifty_vol_low: ML n=709 avg R -0.2967; all n=2623 avg R -0.3022

## Model: gradient_boosting  ->  NO EDGE

net expectancy is -0.389 R per trade after costs, so it loses money (improvement over random -0.059 R, p=1.000)

| set | trades | win % | avg R (net 0.2%) | profit factor | max drawdown R |
| --- | --- | --- | --- | --- | --- |
| ML selected | 2891 | 29.3 | -0.3887 | 0.44 | 1143.7 |
| Rule top-N (same N) | 2891 | 30.1 | -0.352 | 0.49 | 1029.2 |
| All rule signals | 5443 | 31.0 | -0.3296 | 0.52 | 1810.7 |
| Random same-size subsets (mean) | 2891 | | -0.3294 | | |

- ML avg R 95% CI (days resampled): [-0.5308, -0.2236]; random subsets 95% range: [-0.3555, -0.3025]; permutation p = 1.0
- AUC by fold (0.5 = no ranking skill): [0.421, 0.371, 0.507, 0.448]; ML kept 0.531 of signals

Cost and slippage sensitivity (avg R):

| round-trip cost % | ML | all rule signals | random mean |
| --- | --- | --- | --- |
| 0.0 | -0.3469 | -0.2833 | -0.2833 |
| 0.2 | -0.3887 | -0.3296 | -0.3311 |
| 0.4 | -0.4305 | -0.3758 | -0.3755 |
| 0.6 | -0.4723 | -0.4221 | -0.4242 |

By fold (ML avg R vs the fold's all-signal mean):

- fold 0: ML 362 trades, avg R -0.9369; fold mean -0.5847
- fold 1: ML 1300 trades, avg R -0.407; fold mean -0.3057
- fold 2: ML 433 trades, avg R -0.3556; fold mean -0.2944
- fold 3: ML 796 trades, avg R -0.1275; fold mean -0.1053

By regime (ML vs all rule signals, avg R):

- bull_gate: ML n=395 avg R -0.2333; all n=1506 avg R -0.3357
- bear_gate: ML n=2496 avg R -0.4133; all n=3937 avg R -0.3272
- nifty_vol_high: ML n=2370 avg R -0.4244; all n=2820 avg R -0.3551
- nifty_vol_low: ML n=521 avg R -0.2263; all n=2623 avg R -0.3022

## How to read this

- The verdict rule is in `verdict()`: EDGE needs a permutation p below 0.025, positive net R at 0.2% and 0.4% costs, and being better in at least 3 folds.
- Signals overlap in time and several fire on the same day, so n overstates independent evidence; confidence intervals resample whole days.
- This is the underlying stock, not options, and an unconstrained set of signals, not a portfolio with position limits.
- Today's Nifty 500 list has survivorship bias, and Yahoo's daily bars are unofficial.
- Models and settings were chosen before any result was seen and were not tuned.
- One rule was amended after the first run: a negative net expectancy is now always NO EDGE (the first run had labelled the logistic model INCONCLUSIVE although it lost money). The change is stricter, so it can only reduce claims of an edge.

Production rule: Add ML to the app only if overall is EDGE and the result is reproduced on newer data.
