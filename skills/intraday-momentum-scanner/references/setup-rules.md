# Setup Rules and Limitations

## Data Basis

- Regular session only (09:30-16:00 America/New_York). Pre- and post-market bars are dropped.
- 5-minute bars. The bar still forming at scan time is discarded, so every decision uses finalized bars only.
- Daily context uses sessions strictly before today: previous close and high, 20-day average volume and 14-day ATR (simple average of true range).

## Common Conditions (all setups)

1. Fresh cross on the latest completed bar: the previous bar closed at or below the trigger level, the latest bar closed above it.
2. Close above session VWAP (cumulative typical price x volume / volume).
3. Close location in the bar of at least 0.5: `(close - low) / (high - low)`.
4. RVOL >= `--min-rvol`, where `RVOL = cumulative volume today / (20-day average daily volume x fraction of the 390-minute session elapsed)`.
5. Stop distance > 0 and <= `--max-stop-atr` x ATR(14).

## Setups

### Opening Range Breakout (`orb`)

- Opening range = first `--or-minutes` (default 15, i.e. three 5-minute bars).
- Trigger: close crosses above the opening-range high.
- Stop: opening-range low.

### High-of-Day Breakout (`hod`)

- Only after the opening range is complete.
- Trigger: close crosses above the highest high of all earlier bars today.
- Suppressed on a bar that already fired `orb`, to avoid duplicate alerts for one event.
- Stop: lowest low of the last three bars (including the trigger bar).

### VWAP Reclaim (`vwap_reclaim`)

- Trigger: previous bar closed below its VWAP and the latest bar closed above the current VWAP.
- Requires the price to be above the previous close (green on the day).
- Stop: lowest low of the last three bars.

## Targets and Sizing

- Targets at 1R and 2R from the reference price (latest close).
- With `--account-size`: `shares = floor(account x risk_pct / risk_per_share)`, capped at `max_position_pct` of the account.

## Known Limitations

- RVOL uses a linear time fraction. Volume is heavier at the open and close, so early RVOL is overstated and midday RVOL understated. Raise `--min-rvol` for the first hour if alerts are too frequent.
- Only the latest completed bar is evaluated. If the scanner is offline when a cross happens, that event is not recovered.
- The reference price is the bar close, not an executable quote. Fills, spreads and slippage are not modeled.
- The market gate is coarse: the morning posture is read once per run, and the SPY filter only checks price against VWAP.
- The rules have not been validated statistically. Run `scripts/backtest_scanner.py` and paper-trade them before risking money.
- Long setups only.
