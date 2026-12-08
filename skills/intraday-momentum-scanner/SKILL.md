---
name: intraday-momentum-scanner
description: Scan a US stock watchlist on completed 5-minute bars for long day-trading setups (opening-range breakout, high-of-day breakout, VWAP reclaim) with relative-volume, stop-width and daily-cap guards, then report, optionally send Telegram alerts, and backtest the same rules on history. Data from Interactive Brokers (TWS / IB Gateway, read-only) or free Yahoo data. Alert only; never places orders.
---

# Intraday Momentum Scanner

## Overview

Poll a watchlist during the US regular session and flag fresh long setups on the most recent *completed* 5-minute bar. Every alert carries a reference price, a structural stop, 1R/2R targets, relative volume and optional risk-based share size. The scanner connects to Interactive Brokers read-only and has no order code path: the trader decides and executes.

## When to Use

- Watch a day-trading watchlist for opening-range breakouts, high-of-day breakouts and VWAP reclaims without staring at charts.
- Receive Telegram alerts (English or Hebrew) with pre-computed stop, targets and size.
- Replay a saved snapshot at a chosen time to study how a rule would have fired.

Do not use it to execute trades, for short setups, or for pre/post-market sessions.

## Prerequisites

- Python 3.11+. Install optional providers with `pip install -r requirements.txt`; a missing provider package exits 2 with an install hint.
- **IBKR (recommended for real decisions):** TWS or IB Gateway running with the API enabled and a US equities market-data subscription. See [IBKR setup](references/ibkr-setup.md).
- **yfinance (free):** unofficial Yahoo data, possibly delayed; use for testing and paper monitoring only.
- **Telegram (optional):** `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` environment variables.

## Workflow

1. Before the open, run `market-breadth-analyzer`, `uptrend-analyzer` and `exposure-coach` (the `market-regime-daily` workflow) so a fresh `reports/exposure_posture_*.json` exists. Pass `--posture auto` to let it tighten or block the day's alerts.
2. Build a watchlist file (one ticker per line). Start from `assets/watchlist_example.txt` or from a morning screener's candidates. Keep it to liquid names; 20-60 symbols is a practical size.
3. Run one scan to verify connectivity, from the repository root:

   ```bash
   python3 skills/intraday-momentum-scanner/scripts/intraday_scanner.py \
     --watchlist skills/intraday-momentum-scanner/assets/watchlist_example.txt
   ```

4. Run during the session in loop mode. It waits for the opening range, scans every `--interval` seconds and exits at the close:

   ```bash
   python3 skills/intraday-momentum-scanner/scripts/intraday_scanner.py \
     --provider ibkr --ibkr-port 7497 --watchlist my_watchlist.txt \
     --loop --telegram --lang he --account-size 25000 --risk-pct 0.5 \
     --posture auto --market-filter SPY
   ```

5. Replay offline with a fixture to inspect rule behavior:

   ```bash
   python3 skills/intraday-momentum-scanner/scripts/intraday_scanner.py \
     --provider fixture --fixture snapshot.json --symbols AAPL \
     --now 2026-12-07T09:55:30-05:00
   ```

6. Treat each alert as a prompt to look, not a trade. Check the live quote and spread, confirm the setup on the chart, and size with `position-sizer` if a different risk model is wanted. Log taken trades in `trader-memory-core`.

## Backtest Before Trusting Alerts

Replay history with the same rules and limits, then simulate next-bar-open entries with stop, target and end-of-day exits after costs:

```bash
python3 skills/intraday-momentum-scanner/scripts/backtest_scanner.py \
  --watchlist my_watchlist.txt --days 59 --market-filter SPY
python3 skills/intraday-momentum-scanner/scripts/backtest_scanner.py \
  --provider ibkr --watchlist my_watchlist.txt --days 180
```

Report expectancy in R, win rate, profit factor and drawdown overall, by setup and by hour, plus the verdict (`INSUFFICIENT_SAMPLE`, `PROMISING`, `MARGINAL`, `NO_EDGE`). Never present a backtest as a forecast. See [backtest notes](references/backtest.md) for the trade model and how to avoid overfitting.

## Setup Rules

Read [setup rules](references/setup-rules.md) for exact definitions. In short, all three require a fresh cross on the latest completed bar, a close above session VWAP, a close in the upper half of the bar, RVOL at or above `--min-rvol` (default 1.5) and a stop no wider than `--max-stop-atr` (default 0.6) times the 14-day ATR.

| Setup | Trigger | Stop |
|---|---|---|
| `orb` | Close crosses above the opening-range high (`--or-minutes`, default 15) | Opening-range low |
| `hod` | Close crosses above the prior intraday high, after the opening range | Lowest low of the last 3 bars |
| `vwap_reclaim` | Close crosses from below to above VWAP while green on the day | Lowest low of the last 3 bars |

## Risk Guards

- **Market posture (`--posture PATH|auto`)**, read once at start from `exposure-coach`:
  `NEW_ENTRY_ALLOWED` keeps limits (alert cap halved when the exposure ceiling is below 50%);
  `REDUCE_ONLY` caps alerts at 3, raises the RVOL floor to 2.0 and halves `--risk-pct`;
  `CASH_PRIORITY` suppresses every alert. A posture older than `--posture-max-age-days` (default 4) is ignored with a warning.
- **Intraday market filter (`--market-filter SPY`)**: suppress alerts while the symbol's last completed bar is below its session VWAP, or when its data is missing or stale.

- `--max-alerts` (default 10) per day and `--max-per-symbol` (default 2); each symbol/setup alerts once per day.
- No new alerts after `--no-new-after` (default 15:30 ET).
- Optional `--no-new-before` (e.g. 10:00) to skip the opening volatility; available in the backtest too.
- Stale data (latest completed bar older than 15 minutes) is reported, never alerted.
- Price range and 20-day average volume filters (`--min-price`, `--max-price`, `--min-avg-volume`).

## Output Format

- stdout: one summary line per scan plus each new alert.
- `reports/intraday_scanner_<date>.json`: every scan with alerts, suppressed signals and their reasons, per-symbol statuses (`signal`, `rejected`, `no_signal`, `waiting`, `filtered`, `stale`, `insufficient_data`, `no_data`).
- `reports/intraday_scanner_<date>.md`: the day's alert table.
- `reports/intraday_backtest_<first>_<last>.{json,md}`: backtest summary and every simulated trade.
- `state/intraday_scanner/alerts_<date>.json`: the de-duplication ledger.

Exit codes: 0 success, 1 input or provider error, 2 missing optional dependency.

## Resources

- [Setup rules and limitations](references/setup-rules.md)
- [IBKR and Telegram setup](references/ibkr-setup.md)
- [Backtest model and limits](references/backtest.md)
- [Research log](references/research-log.md) — past evaluations; read before changing rules
- `scripts/intraday_scanner.py` — live CLI; `scripts/backtest_scanner.py` — historical replay; `scripts/ims_core.py` — pure rule engine
- `assets/watchlist_example.txt` — starter watchlist
