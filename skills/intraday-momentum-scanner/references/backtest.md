# Backtesting the Scanner Rules

`scripts/backtest_scanner.py` replays history with the exact live rules (`ims_core.evaluate_symbol`, latest completed bar only, fresh cross) and the same daily alert limits, then simulates each alert as a long trade.

## Trade Model

- Entry: next 5-minute bar open after the signal bar, plus slippage and commission. Skipped if that open is at or below the stop or the signal was on the last bar of the day.
- Exits: stop, target (`--target-r`, default 2R), or the last regular-session close (flat overnight). If one bar touches both stop and target, the stop is assumed first. A gap through the stop fills at the bar open.
- Costs: `--slippage-bps` (default 5) per side and `--commission-per-share` (default $0.005, close to IBKR tiered) per side.
- Optional `--market-filter SPY` applies the live SPY-above-VWAP filter. The morning posture gate is not replayed.

## Reading the Report

- `expectancy_r`: average result per trade in R. After costs, below about +0.1R is not worth trading.
- `profit_factor`: gross wins / gross losses. Below 1.2 is fragile.
- `max_drawdown_r`: worst peak-to-trough run in R. With 0.5% risk per trade, -20R means a 10% account drawdown.
- `by_setup` and `by_hour_et`: disable setups or hours that lose (`--setups`, `--no-new-after`).
- Verdict: `INSUFFICIENT_SAMPLE` under `--min-trades` (default 30), else `PROMISING`, `MARGINAL` or `NO_EDGE`.

## Data Limits

- yfinance serves only about 60 days of 5-minute bars. That is one market regime; treat it as a smoke test.
- IBKR (`--provider ibkr --days 120` or more) fetches in one-week chunks and is slower, but covers more regimes.
- The watchlist is chosen today, so delisted or forgotten names are missing (survivorship bias).

## Avoiding Self-Deception

- Do not tune parameters on the same window you evaluate. Tune on `--start/--end` of an earlier window, then run the unchanged settings on a later window.
- A strategy that only works with one exact parameter value is noise.
- Validation of the engine: on a zero-drift random walk with true intrabar highs and lows, the engine returned -0.02R +/- 0.03R over 2,120 trades (no edge), so there is no look-ahead in the replay. Bars whose highs and lows do not reflect the real path (for example synthetic bars with high = max(open, close)) make level fills optimistic.
