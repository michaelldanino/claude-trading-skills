---
layout: default
title: "Intraday Momentum Scanner"
grand_parent: English
parent: Skill Guides
nav_order: 38
lang_peer: /ja/skills/intraday-momentum-scanner/
permalink: /en/skills/intraday-momentum-scanner/
generated: true
---

# Intraday Momentum Scanner
{: .no_toc }

Scan a US stock watchlist on completed 5-minute bars for long day-trading setups (opening-range breakout, high-of-day breakout, VWAP reclaim) with relative-volume, stop-width and daily-cap guards, then report, optionally send Telegram alerts, and backtest the same rules on history. Data from Interactive Brokers (TWS / IB Gateway, read-only) or free Yahoo data. Alert only; never places orders.
{: .fs-6 .fw-300 }

<span class="badge badge-free">No API</span>

[Download Skill Package (.skill)](https://github.com/tradermonty/claude-trading-skills/raw/main/skill-packages/intraday-momentum-scanner.skill){: .btn .btn-primary .fs-5 .mb-4 .mb-md-0 .mr-2 }
[View Source on GitHub](https://github.com/tradermonty/claude-trading-skills/tree/main/skills/intraday-momentum-scanner){: .btn .fs-5 .mb-4 .mb-md-0 }

<details open markdown="block">
  <summary>Table of Contents</summary>
  {: .text-delta }
- TOC
{:toc}
</details>

---

## 1. Overview

Poll a watchlist during the US regular session and flag fresh long setups on the most recent *completed* 5-minute bar. Every alert carries a reference price, a structural stop, 1R/2R targets, relative volume and optional risk-based share size. The scanner connects to Interactive Brokers read-only and has no order code path: the trader decides and executes.

---

## 2. When to Use

- Watch a day-trading watchlist for opening-range breakouts, high-of-day breakouts and VWAP reclaims without staring at charts.
- Receive Telegram alerts (English or Hebrew) with pre-computed stop, targets and size.
- Replay a saved snapshot at a chosen time to study how a rule would have fired.

Do not use it to execute trades, for short setups, or for pre/post-market sessions.

---

## 3. Prerequisites

- Python 3.11+. Install optional providers with `pip install -r requirements.txt`; a missing provider package exits 2 with an install hint.
- **IBKR (recommended for real decisions):** TWS or IB Gateway running with the API enabled and a US equities market-data subscription. See [IBKR setup](references/ibkr-setup.md).
- **yfinance (free):** unofficial Yahoo data, possibly delayed; use for testing and paper monitoring only.
- **Telegram (optional):** `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` environment variables.

---

## 4. Quick Start

```bash
python3 skills/intraday-momentum-scanner/scripts/intraday_scanner.py \
     --watchlist skills/intraday-momentum-scanner/assets/watchlist_example.txt
```

---

## 5. Workflow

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

---

## 6. Resources

**References:**

- `skills/intraday-momentum-scanner/references/backtest.md`
- `skills/intraday-momentum-scanner/references/ibkr-setup.md`
- `skills/intraday-momentum-scanner/references/research-log.md`
- `skills/intraday-momentum-scanner/references/setup-rules.md`

**Scripts:**

- `skills/intraday-momentum-scanner/scripts/backtest_scanner.py`
- `skills/intraday-momentum-scanner/scripts/ims_backtest.py`
- `skills/intraday-momentum-scanner/scripts/ims_core.py`
- `skills/intraday-momentum-scanner/scripts/ims_gate.py`
- `skills/intraday-momentum-scanner/scripts/ims_notify.py`
- `skills/intraday-momentum-scanner/scripts/ims_providers.py`
- `skills/intraday-momentum-scanner/scripts/ims_state.py`
- `skills/intraday-momentum-scanner/scripts/intraday_scanner.py`
