# Opening-range breakout backtest (5-minute bars from Angel One)

**Verdict: NO EDGE**

net expectancy is -0.291 R per trade after intraday costs and slippage

Research only: nothing here changes any signal, stop, entry, size, risk check or order.

## Data and checks

- 135 stocks, 2023-12-07 to 2026-12-04, 98243 stock-days, 51254 trades
- bars missing before 15:00: 0.0%; stock-days with NO missing bar (what the app's scanner needs): 99.9%
- no trade because: {"no breakout": 46971, "no valid exit plan": 11, "opening range incomplete": 7}
- look-ahead check: 300 sampled days, 0 mismatches (must be 0)
- agreement with the app's own trader-entry on 60 sampled days: 0 mismatches (must be 0) 
- costs: intraday model, 0.1063% round trip at Rs 20,000 before slippage; rates verified on: 2026-12-06 (statutory lines only)

## Result (long only, net of intraday costs and 0.05% slippage per side)

- 51254 trades on 735 days, win 36.0%, avg R -0.2907, 95% CI (days resampled) [-0.3176, -0.2633], profit factor 0.58
- before costs: 0.0078 R. Cost per trade: 0.2985 R. Average stop distance: 0.886% of the entry.
- exits: {"target": 9088, "stop": 23321, "time": 18845}
- random entries after the range, same stop and exits: avg R -0.5449 (n 49239)
- average R by slippage per side (0 / 0.05 / 0.1 / 0.2%): [-0.146, -0.2907, -0.4354, -0.7248]

| window | trades | days | avg R | 95% CI | win % |
| --- | --- | --- | --- | --- | --- |
| first half (before 2025-06-09) | 25332 | 367 | -0.2576 | [-0.2992, -0.2187] | 36.8 |
| second half | 25922 | 368 | -0.3231 | [-0.3576, -0.2909] | 35.3 |
| 2023 | 1180 | 16 | -0.2834 | [-0.4781, -0.0692] | 36.9 |
| 2024 | 16633 | 245 | -0.2762 | [-0.3229, -0.2284] | 36.1 |
| 2025 | 17487 | 247 | -0.3071 | [-0.3611, -0.254] | 35.8 |
| 2026 | 15954 | 227 | -0.2884 | [-0.329, -0.2458] | 36.1 |

## Not tested

The news filter, options, the 2-position and Rs 50,000 portfolio limits, short selling and any live-feed delay. A positive result here would still need the forward paper log.
