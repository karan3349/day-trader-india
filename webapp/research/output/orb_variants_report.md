# ORB variants and the Module 7 pullback (5-minute bars from Angel One)

Research only. Rules fixed before the first run; 6 variants tested, so the holdout half must confirm any good result.

- 135 stocks, 2023-12-07 to 2026-12-04; holdout (later half) from 2025-06-09
- NIFTY filter: 1185 days, uptrend on 59.3% of them (Yahoo daily closes, unofficial)
- look-ahead check per variant (must be 0): V0 0/200, V1 0/200, V2 0/200, V3 0/200, V4 0/187, V5 0/200
- V0 equals orb_study's app rule on 300 sampled days: 0 mismatches (must be 0)
- costs: intraday model plus 0.05% slippage per side

| variant | verdict | trades | days | win % | avg R net | 95% CI | earlier half | holdout half | holdout CI | before costs | cost R | stop % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| V0 app rule: OR-high breakout, stop OR mid | **NO EDGE** | 51254 | 735 | 36.0 | -0.291 | [-0.3176, -0.2633] | -0.258 | -0.323 | [-0.3576, -0.2909] | 0.008 | 0.298 | 0.89 |
| V1 stop at OR low | **NO EDGE** | 51256 | 735 | 39.0 | -0.156 | [-0.1784, -0.1328] | -0.132 | -0.179 | [-0.2102, -0.149] | 0.011 | 0.167 | 1.57 |
| V2 V0 on NIFTY uptrend days | **NO EDGE** | 30858 | 446 | 35.1 | -0.314 | [-0.3456, -0.2819] | -0.277 | -0.359 | [-0.4056, -0.3133] | -0.002 | 0.311 | 0.85 |
| V3 V0 with 1.5x relative volume | **NO EDGE** | 7899 | 713 | 38.9 | -0.170 | [-0.2059, -0.1342] | -0.137 | -0.200 | [-0.2505, -0.1486] | 0.034 | 0.204 | 1.33 |
| V4 OR-low stop + NIFTY uptrend + volume | **NO EDGE** | 4604 | 424 | 40.5 | -0.098 | [-0.1328, -0.0645] | -0.083 | -0.115 | [-0.1644, -0.066] | 0.019 | 0.118 | 2.28 |
| V5 Module 7: 15-min trend, VWAP pullback, 1:2 | **NO EDGE** | 44577 | 735 | 31.7 | -0.757 | [-0.7838, -0.7297] | -0.676 | -0.837 | [-0.8718, -0.802] | -0.027 | 0.730 | 0.42 |

## Why each verdict

- **V0** (NO EDGE): average -0.291 R over the whole period, -0.323 R in the holdout half
- **V1** (NO EDGE): average -0.156 R over the whole period, -0.179 R in the holdout half
- **V2** (NO EDGE): average -0.314 R over the whole period, -0.359 R in the holdout half
- **V3** (NO EDGE): average -0.170 R over the whole period, -0.200 R in the holdout half
- **V4** (NO EDGE): average -0.098 R over the whole period, -0.115 R in the holdout half
- **V5** (NO EDGE): average -0.757 R over the whole period, -0.837 R in the holdout half

## Detail

- V0: exits {"target": 9088, "stop": 23321, "time": 18845}; avg R by slippage 0/0.05/0.1/0.2%: [-0.146, -0.2907, -0.4354, -0.7248]; by year: 2023 -0.283 (n 1180), 2024 -0.276 (n 16633), 2025 -0.307 (n 17487), 2026 -0.288 (n 15954); skipped: {"no breakout": 46971, "no valid exit plan": 11, "opening range incomplete": 7}
- V1: exits {"target": 3130, "stop": 11602, "time": 36524}; avg R by slippage 0/0.05/0.1/0.2%: [-0.075, -0.1558, -0.2366, -0.3983]; by year: 2023 -0.156 (n 1180), 2024 -0.149 (n 16633), 2025 -0.161 (n 17489), 2026 -0.157 (n 15954); skipped: {"no breakout": 46971, "no valid exit plan": 9, "opening range incomplete": 7}
- V2: exits {"target": 5623, "stop": 14408, "time": 10827}; avg R by slippage 0/0.05/0.1/0.2%: [-0.1627, -0.3137, -0.4646, -0.7666]; by year: 2023 -0.283 (n 1180), 2024 -0.287 (n 12447), 2025 -0.344 (n 10835), 2026 -0.319 (n 6396); skipped: {"no breakout": 46971, "NIFTY not in uptrend (or no NIFTY close)": 20396, "no valid exit plan": 11, "opening range incomplete": 7}
- V3: exits {"target": 1204, "stop": 3111, "time": 3584}; avg R by slippage 0/0.05/0.1/0.2%: [-0.0711, -0.17, -0.2689, -0.4666]; by year: 2024 -0.138 (n 2596), 2025 -0.205 (n 2650), 2026 -0.166 (n 2653); skipped: {"no breakout": 46971, "relative volume under 1.5x (or under 20 days of history)": 43355, "no valid exit plan": 11, "opening range incomplete": 7}
- V4: exits {"target": 223, "stop": 799, "time": 3582}; avg R by slippage 0/0.05/0.1/0.2%: [-0.0413, -0.0983, -0.1553, -0.2694]; by year: 2024 -0.087 (n 1985), 2025 -0.145 (n 1555), 2026 -0.051 (n 1064); skipped: {"no breakout": 46971, "relative volume under 1.5x (or under 20 days of history)": 26256, "NIFTY not in uptrend (or no NIFTY close)": 20396, "no valid exit plan": 9, "opening range incomplete": 7}
- V5: exits {"target": 12018, "stop": 27109, "time": 5450}; avg R by slippage 0/0.05/0.1/0.2%: [-0.4031, -0.757, -1.1108, -1.8185]; by year: 2023 -0.821 (n 1130), 2024 -0.699 (n 14621), 2025 -0.789 (n 15316), 2026 -0.779 (n 13510); skipped: {"no pullback setup": 53666}

Not tested: news, options, portfolio limits, short selling, live-feed delay. Any EDGE here still needs the forward paper log.
