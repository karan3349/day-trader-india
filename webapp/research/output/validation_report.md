# Priority 7: backtesting and performance validation, result

**Overall verdict: INCONCLUSIVE**

Research only: nothing here changes any signal, stop, entry, size, risk check or order.

## Data

- 476 stocks usable, Nifty 2466 bars, 2016-11-28 to 2026-11-26; dates ascending, none in the future (asserted); malformed bars 0
- excluded for an impossible single-day move (over 35%): 19 symbols ['ABREL', 'BANDHANBNK', 'CANBK', 'CDSL', 'CGCL', 'GPIL', 'HEGAM', 'IDEA', 'INDIAMART', 'INDUSINDBK', 'J&KBANK', 'MOTILALOFS']
- look-ahead check: signals on 6 sampled days re-computed from data cut at that day: 0 mismatches (must be 0)
- fingerprint 11ae0afc9e11136c, seed 7, 148929 signals across five strategies
- stocks with data by year (grows with time: survivorship bias is stronger further back): {'2016': 312, '2017': 328, '2018': 342, '2019': 350, '2020': 360, '2021': 388, '2022': 402, '2023': 419, '2024': 441, '2025': 468, '2026': 476}

## Costs (Indian equity delivery, see india_costs.json for rates, sources and the date they were checked)

- round-trip statutory and DP charges: [0.529, 0.299, 0.253] percent of the trade at Rs 5,000 / 20,000 / 50,000 (before slippage)
- slippage is an assumption: 0.05% per side by default, tested at 0, 0.05, 0.1, 0.2
- futures, options and short selling are not modelled

## Benchmarks over 2017-02-22 to 2026-11-26

- Nifty buy and hold: {"total_return_pct": 190.0, "cagr_pct": 11.53, "max_drawdown_pct": 38.4}
- Equal-weight, same stocks, daily rebalanced: {"total_return_pct": 660.5, "cagr_pct": 23.11, "max_drawdown_pct": 46.5, "caveat": "uses today's Nifty 500 members, so it is flattered by survivorship"}
- Random liquid long entries, same exit rules and costs (the no-skill reference): {"n": 6000, "win_pct": 41.1, "avg_R": -0.0854, "total_R": -512.7, "profit_factor": 0.84, "max_drawdown_R": 562.4, "ci95": [-0.1199, -0.0499]}

## RULE_SCORE: NO EDGE

net expectancy is -0.053 R per trade after Indian costs and slippage

All periods (long only, net of Indian costs and 0.05% slippage per side): 35314 signals on 901 days, win 40.9%, avg R -0.0535, 95% CI [-0.09, -0.0167], profit factor 0.91

Average R by slippage per side (0 / 0.05 / 0.1 / 0.2%): [-0.0305, -0.0535, -0.0764, -0.1223]

| window | signals | days | avg R | 95% CI (days resampled) | win % |
| --- | --- | --- | --- | --- | --- |
| holdout_before_2024-11-27 | 31557 | 804 | -0.0352 | [-0.0734, 0.0015] | 41.4 |
| recent_from_2024-11-27 | 3757 | 97 | -0.207 | [-0.3143, -0.0982] | 36.5 |
| 2017 | 3007 | 121 | -0.1588 | [-0.2489, -0.0654] | 36.8 |
| 2018 | 1845 | 92 | -0.2813 | [-0.3675, -0.1866] | 32.5 |
| 2019 | 1724 | 83 | -0.2598 | [-0.3523, -0.1718] | 34.8 |
| 2020 | 4494 | 112 | 0.0642 | [-0.0546, 0.1876] | 44.5 |
| 2021 | 4902 | 115 | -0.0133 | [-0.097, 0.0726] | 40.8 |
| 2022 | 3628 | 86 | -0.1051 | [-0.2295, 0.0251] | 38.4 |
| 2023 | 7128 | 101 | 0.1638 | [0.085, 0.2376] | 49.6 |
| 2024 | 4829 | 94 | -0.1397 | [-0.2263, -0.0616] | 38.1 |
| 2025 | 2667 | 72 | -0.1126 | [-0.2453, 0.0269] | 40.8 |
| 2026 | 1090 | 25 | -0.4378 | [-0.5656, -0.2919] | 26.0 |

Portfolio (Rs 50,000, 1.5% risk per trade, max 2 open, 50% cap, realised equity): {"0.05": {"final_equity": 21303.0, "trades": 326, "win_pct": 39.6, "max_drawdown_pct": 60.6, "avg_gross_R_of_taken_trades": -0.0491, "avg_cost_in_R_of_taken_trades": 0.1257, "first_k": 61, "last_exit_k": 2463, "cagr_pct": -8.38}, "0.1": {"final_equity": 18542.0, "trades": 326, "win_pct": 38.7, "max_drawdown_pct": 65.3, "avg_gross_R_of_taken_trades": -0.0491, "avg_cost_in_R_of_taken_trades": 0.1567, "first_k": 61, "last_exit_k": 2463, "cagr_pct": -9.67}}

Monte Carlo (block bootstrap of realised trade returns): {"trades": 326, "sims": 5000, "final_multiple_p5_p50_p95": [0.26, 0.422, 0.707], "max_drawdown_pct_p50_p95": [61.0, 75.4], "prob_end_below_start_pct": 99.7, "prob_drawdown_over_25pct_pct": 99.7, "prob_lose_half_pct": 76.6}

Hypothetical short side (not implementable as delivery): {"n": 17260, "win_pct": 35.6, "avg_R": -0.212, "total_R": -3659.2, "profit_factor": 0.65, "max_drawdown_R": 4324.3, "note": "the stock's short side is not implementable as delivery; a PE option differs"}

## BREAKOUT20: NO EDGE

net expectancy is -0.098 R per trade after Indian costs and slippage

All periods (long only, net of Indian costs and 0.05% slippage per side): 31984 signals on 2265 days, win 39.5%, avg R -0.0984, 95% CI [-0.1258, -0.0718], profit factor 0.83

Average R by slippage per side (0 / 0.05 / 0.1 / 0.2%): [-0.0755, -0.0984, -0.1214, -0.1673]

| window | signals | days | avg R | 95% CI (days resampled) | win % |
| --- | --- | --- | --- | --- | --- |
| holdout_before_2024-11-27 | 23697 | 1788 | -0.0768 | [-0.1056, -0.0457] | 40.0 |
| recent_from_2024-11-27 | 8287 | 477 | -0.1603 | [-0.2258, -0.0972] | 38.0 |
| 2017 | 1798 | 203 | -0.1456 | [-0.2191, -0.0696] | 38.2 |
| 2018 | 1661 | 212 | -0.2281 | [-0.303, -0.1434] | 35.6 |
| 2019 | 1517 | 215 | -0.2301 | [-0.3207, -0.1291] | 36.3 |
| 2020 | 2643 | 223 | 0.0004 | [-0.0935, 0.0933] | 42.8 |
| 2021 | 3514 | 245 | -0.0211 | [-0.0923, 0.05] | 40.1 |
| 2022 | 3330 | 230 | -0.1387 | [-0.224, -0.0547] | 38.0 |
| 2023 | 4992 | 244 | 0.0536 | [-0.0234, 0.1217] | 45.0 |
| 2024 | 4713 | 240 | -0.1412 | [-0.2079, -0.0777] | 37.5 |
| 2025 | 4020 | 244 | -0.1933 | [-0.2879, -0.1066] | 37.5 |
| 2026 | 3796 | 209 | -0.1183 | [-0.212, -0.0313] | 38.7 |

Portfolio (Rs 50,000, 1.5% risk per trade, max 2 open, 50% cap, realised equity): {"0.05": {"final_equity": 10848.0, "trades": 716, "win_pct": 38.5, "max_drawdown_pct": 79.4, "avg_gross_R_of_taken_trades": -0.0138, "avg_cost_in_R_of_taken_trades": 0.1241, "first_k": 61, "last_exit_k": 2460, "cagr_pct": -14.53}, "0.1": {"final_equity": 7622.0, "trades": 716, "win_pct": 38.1, "max_drawdown_pct": 85.5, "avg_gross_R_of_taken_trades": -0.0138, "avg_cost_in_R_of_taken_trades": 0.1585, "first_k": 61, "last_exit_k": 2460, "cagr_pct": -17.57}}

Monte Carlo (block bootstrap of realised trade returns): {"trades": 716, "sims": 5000, "final_multiple_p5_p50_p95": [0.097, 0.217, 0.493], "max_drawdown_pct_p50_p95": [81.1, 91.1], "prob_end_below_start_pct": 99.9, "prob_drawdown_over_25pct_pct": 100.0, "prob_lose_half_pct": 97.5}

## MOMENTUM: NO EDGE

net expectancy is -0.014 R per trade after Indian costs and slippage

All periods (long only, net of Indian costs and 0.05% slippage per side): 52296 signals on 2049 days, win 43.1%, avg R -0.0139, 95% CI [-0.0386, 0.0092], profit factor 0.97

Average R by slippage per side (0 / 0.05 / 0.1 / 0.2%): [0.003, -0.0139, -0.0309, -0.0648]

| window | signals | days | avg R | 95% CI (days resampled) | win % |
| --- | --- | --- | --- | --- | --- |
| holdout_before_2024-11-27 | 38465 | 1696 | 0.0074 | [-0.0184, 0.0353] | 43.8 |
| recent_from_2024-11-27 | 13831 | 353 | -0.0731 | [-0.1231, -0.0215] | 41.3 |
| 2017 | 3211 | 211 | -0.0062 | [-0.0838, 0.0661] | 44.1 |
| 2018 | 3294 | 204 | -0.1789 | [-0.2579, -0.1033] | 37.9 |
| 2019 | 3156 | 210 | -0.0808 | [-0.1542, -0.0063] | 42.3 |
| 2020 | 3836 | 218 | 0.0486 | [-0.0256, 0.1277] | 44.7 |
| 2021 | 5845 | 240 | 0.0409 | [-0.0244, 0.1076] | 44.5 |
| 2022 | 5087 | 198 | -0.0445 | [-0.1191, 0.0324] | 41.2 |
| 2023 | 6579 | 213 | 0.2044 | [0.1441, 0.2646] | 50.6 |
| 2024 | 8072 | 218 | -0.0426 | [-0.1179, 0.0328] | 42.1 |
| 2025 | 7786 | 203 | -0.1331 | [-0.2039, -0.0646] | 39.3 |
| 2026 | 5430 | 134 | -0.0052 | [-0.0817, 0.0734] | 43.5 |

Portfolio (Rs 50,000, 1.5% risk per trade, max 2 open, 50% cap, realised equity): {"0.05": {"final_equity": 30174.0, "trades": 612, "win_pct": 43.0, "max_drawdown_pct": 47.1, "avg_gross_R_of_taken_trades": 0.0453, "avg_cost_in_R_of_taken_trades": 0.0841, "first_k": 61, "last_exit_k": 2462, "cagr_pct": -5.05}, "0.1": {"final_equity": 24980.0, "trades": 612, "win_pct": 42.5, "max_drawdown_pct": 55.5, "avg_gross_R_of_taken_trades": 0.0453, "avg_cost_in_R_of_taken_trades": 0.1048, "first_k": 61, "last_exit_k": 2462, "cagr_pct": -6.88}}

Monte Carlo (block bootstrap of realised trade returns): {"trades": 612, "sims": 5000, "final_multiple_p5_p50_p95": [0.286, 0.601, 1.305], "max_drawdown_pct_p50_p95": [54.8, 75.7], "prob_end_below_start_pct": 85.9, "prob_drawdown_over_25pct_pct": 99.0, "prob_lose_half_pct": 46.2}

## PULLBACK: INCONCLUSIVE

net average is positive but: holdout (unseen older data) is not positive with an interval above zero; the recent period is not positive

All periods (long only, net of Indian costs and 0.05% slippage per side): 261 signals on 207 days, win 50.6%, avg R 0.0791, 95% CI [-0.0583, 0.2233], profit factor 1.19

Average R by slippage per side (0 / 0.05 / 0.1 / 0.2%): [0.0949, 0.0791, 0.0633, 0.0317]

| window | signals | days | avg R | 95% CI (days resampled) | win % |
| --- | --- | --- | --- | --- | --- |
| holdout_before_2024-11-27 | 203 | 156 | 0.1069 | [-0.0578, 0.2634] | 51.2 |
| recent_from_2024-11-27 | 58 | 51 | -0.0179 | [-0.3078, 0.266] | 48.3 |
| 2017 | 17 | 16 | 0.4177 | None | 70.6 |
| 2018 | 13 | 12 | -0.3138 | None | 30.8 |
| 2019 | 8 | 7 | -0.6996 | None | 25.0 |
| 2020 | 12 | 11 | -0.0011 | None | 41.7 |
| 2021 | 47 | 35 | -0.0873 | [-0.4097, 0.2661] | 46.8 |
| 2022 | 40 | 25 | 0.2594 | [-0.1211, 0.6288] | 55.0 |
| 2023 | 22 | 16 | 0.3142 | [-0.1093, 0.7554] | 54.5 |
| 2024 | 47 | 37 | 0.167 | [-0.2112, 0.5101] | 53.2 |
| 2025 | 29 | 25 | 0.1904 | [-0.1976, 0.5532] | 65.5 |
| 2026 | 26 | 23 | -0.1276 | [-0.528, 0.3287] | 34.6 |

Portfolio (Rs 50,000, 1.5% risk per trade, max 2 open, 50% cap, realised equity): {"0.05": {"final_equity": 50072.0, "trades": 177, "win_pct": 48.6, "max_drawdown_pct": 20.1, "avg_gross_R_of_taken_trades": 0.0823, "avg_cost_in_R_of_taken_trades": 0.0711, "first_k": 103, "last_exit_k": 2442, "cagr_pct": 0.02}, "0.1": {"final_equity": 47973.0, "trades": 177, "win_pct": 48.6, "max_drawdown_pct": 20.5, "avg_gross_R_of_taken_trades": 0.0823, "avg_cost_in_R_of_taken_trades": 0.0872, "first_k": 103, "last_exit_k": 2442, "cagr_pct": -0.44}}

Monte Carlo (block bootstrap of realised trade returns): {"trades": 177, "sims": 5000, "final_multiple_p5_p50_p95": [0.696, 1.023, 1.503], "max_drawdown_pct_p50_p95": [20.9, 38.0], "prob_end_below_start_pct": 46.1, "prob_drawdown_over_25pct_pct": 32.8, "prob_lose_half_pct": 0.2}

## OVERSOLD_BOUNCE: NO EDGE

net expectancy is -0.044 R per trade after Indian costs and slippage

All periods (long only, net of Indian costs and 0.05% slippage per side): 11814 signals on 1587 days, win 43.8%, avg R -0.0436, 95% CI [-0.1067, 0.0186], profit factor 0.91

Average R by slippage per side (0 / 0.05 / 0.1 / 0.2%): [-0.0242, -0.0436, -0.063, -0.1019]

| window | signals | days | avg R | 95% CI (days resampled) | win % |
| --- | --- | --- | --- | --- | --- |
| holdout_before_2024-11-27 | 7184 | 1199 | -0.0163 | [-0.0835, 0.0543] | 46.2 |
| recent_from_2024-11-27 | 4630 | 388 | -0.086 | [-0.2019, 0.0357] | 39.9 |
| 2017 | 375 | 129 | 0.1576 | [0.0191, 0.3031] | 51.5 |
| 2018 | 1043 | 164 | -0.1485 | [-0.2805, -0.0258] | 38.9 |
| 2019 | 839 | 158 | -0.0506 | [-0.1894, 0.1053] | 44.9 |
| 2020 | 1043 | 98 | -0.0747 | [-0.4377, 0.2325] | 47.0 |
| 2021 | 548 | 137 | 0.0791 | [-0.1364, 0.2559] | 52.4 |
| 2022 | 1269 | 161 | -0.0719 | [-0.2033, 0.0548] | 45.2 |
| 2023 | 872 | 183 | 0.1416 | [-0.0215, 0.3111] | 50.0 |
| 2024 | 1334 | 192 | 0.0074 | [-0.1444, 0.1423] | 45.8 |
| 2025 | 2190 | 185 | -0.134 | [-0.2739, 0.0162] | 39.3 |
| 2026 | 2301 | 180 | -0.0395 | [-0.2345, 0.163] | 40.6 |

Portfolio (Rs 50,000, 1.5% risk per trade, max 2 open, 50% cap, realised equity): {"0.05": {"final_equity": 19141.0, "trades": 555, "win_pct": 42.5, "max_drawdown_pct": 65.6, "avg_gross_R_of_taken_trades": 0.0102, "avg_cost_in_R_of_taken_trades": 0.1078, "first_k": 67, "last_exit_k": 2462, "cagr_pct": -9.41}, "0.1": {"final_equity": 15444.0, "trades": 555, "win_pct": 42.2, "max_drawdown_pct": 71.7, "avg_gross_R_of_taken_trades": 0.0102, "avg_cost_in_R_of_taken_trades": 0.1344, "first_k": 67, "last_exit_k": 2462, "cagr_pct": -11.39}}

Monte Carlo (block bootstrap of realised trade returns): {"trades": 555, "sims": 5000, "final_multiple_p5_p50_p95": [0.188, 0.382, 0.781], "max_drawdown_pct_p50_p95": [66.9, 82.8], "prob_end_below_start_pct": 98.4, "prob_drawdown_over_25pct_pct": 99.8, "prob_lose_half_pct": 80.6}

## How to read this

- Signals overlap and cluster by day: intervals resample whole days; n overstates independent evidence.
- Today's Nifty 500 members give survivorship bias, bigger for older years. Yahoo bars are unofficial, split-adjusted, not dividend-adjusted.
- The rules were fixed before the older data was fetched, so the holdout window is unseen by them; it is still one market history, not many.
- Drawdowns use realised equity only. Position sizes ignore whole-share rounding. Cost rates come from secondary sources.
- NO EDGE or INCONCLUSIVE means: not proven on this data, not proven impossible. Do not trade real money on a strategy that is not EDGE here, and even an EDGE needs forward paper trading first.
