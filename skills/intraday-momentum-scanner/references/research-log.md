# Research Log

Record every evaluation of the scanner rules here, including failures, so later decisions are not based on a remembered best case.

## 2026-12-08 — Variant test with a holdout universe

**Protocol (fixed before running):** pick a variant on the in-sample universe, then evaluate once on a holdout universe of different stocks. Pass bar: >= 30 trades, expectancy > +0.1R after costs, profit factor > 1.2. Yahoo 5-minute data, 2026-09-15 to 2026-12-07 (59 sessions), `--market-filter SPY`, 5 bps slippage and $0.005/share per side.

- In-sample: the 30 symbols in `assets/watchlist_example.txt` (already seen in the first backtest).
- Holdout: 53 liquid US stocks not in that list, same dates. Same period, so not independent in time.

| Variant | Flags | In-sample (trades, exp R, PF) | Holdout (trades, exp R, PF) |
|---|---|---|---|
| V0 baseline | — | 397, -0.228, 0.59 | 365, -0.078, 0.85 |
| V1 | `--no-new-before 10:00` | 344, -0.229, 0.60 | 307, -0.086, 0.83 |
| V2 | `--setups orb,hod` | 335, -0.229, 0.56 | 294, -0.036, 0.92 |
| V3 | V1 + V2 | 282, -0.254, 0.53 | 248, -0.059, 0.87 |
| V4 | V3 + `--min-rvol 2.0` | 178, -0.255, 0.56 | 131, +0.059, 1.15 |

Holdout baseline before costs: +0.036R, PF 1.08.

**Conclusion:** no variant passes, in-sample or holdout. V4's holdout figure is within one standard error of zero (about 0.09R at 131 trades) and was the worst in-sample, so selecting it after seeing the holdout would be overfitting. The only finding consistent across both universes is that `vwap_reclaim` is the weakest setup. Gross edge is near zero, and costs make the expectancy negative.

**Lessons:** the hour-of-day table suggested that skipping signals before 10:00 would help, but V1 did not improve the result. Removing early signals moves the same setups to fire later instead, so slicing a report by one dimension is not the same as testing a rule.
