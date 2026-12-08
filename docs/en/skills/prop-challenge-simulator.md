---
layout: default
title: "Prop Challenge Simulator"
grand_parent: English
parent: Skill Guides
nav_order: 54
lang_peer: /ja/skills/prop-challenge-simulator/
permalink: /en/skills/prop-challenge-simulator/
generated: true
---

# Prop Challenge Simulator
{: .no_toc }

Estimate the odds of passing a futures prop-firm evaluation (profit target, static / end-of-day / intraday trailing drawdown, daily loss limit, consistency rule, minimum days) with a Monte Carlo replay of either an assumed win rate and payoff or real R multiples from a futures trade journal, and find the position size that maximizes the pass rate. Includes a CSV futures journal (MNQ, NQ, MES, ES and other CME contracts) that computes points, R, net dollars after commission and per-setup expectancy for simulator practice. Pure calculation; never connects to a broker or firm.
{: .fs-6 .fw-300 }

<span class="badge badge-free">No API</span>

[View Source on GitHub](https://github.com/tradermonty/claude-trading-skills/tree/main/skills/prop-challenge-simulator){: .btn .fs-5 .mb-4 .mb-md-0 }

<details open markdown="block">
  <summary>Table of Contents</summary>
  {: .text-delta }
- TOC
{:toc}
</details>

---

## 1. Overview

Answer two questions before paying for a funded-trader evaluation:

1. **Do I have an edge?** Log every practice trade in a futures journal and measure expectancy in R per setup, after commission.
2. **Do my numbers survive these rules?** Replay thousands of evaluations under the firm's exact rule shape using the journal's own trades (or an assumed win rate), at several position sizes, and report pass, fail and timeout rates, days to pass and the expected fee cost of getting funded.

Both scripts use the Python standard library only and work offline.

---

## 2. When to Use

- Practicing an order-flow, scalping or day-trading method on a futures simulator and needing a disciplined trade log.
- Deciding whether to buy a prop evaluation, and at what contract size to trade it.
- Explaining what edge a rule set demands, or why zero-edge traders still pass sometimes (variance) and then fail later.

Do not use it for stock or options accounts, live order entry, or as evidence of an edge from fewer than about 100 trades.

---

## 3. Prerequisites

- Pure calculation on a local CSV futures journal or assumed win rate and payoff; works offline
- Python 3.9+ recommended

---

## 4. Quick Start

```bash
python3 skills/prop-challenge-simulator/scripts/futures_journal.py add \
  --date 2026-12-08 --symbol MNQ --side long --setup absorption \
  --entry 21000 --stop 20990 --exit 21022 --contracts 1 --notes "VAL absorption, delta flip"
```

---

## 5. Workflow

### 1. Journal every practice trade

Record the planned stop at entry time, not a moved stop, so R stays honest. Run from the repository root:

```bash
python3 skills/prop-challenge-simulator/scripts/futures_journal.py add \
  --date 2026-12-08 --symbol MNQ --side long --setup absorption \
  --entry 21000 --stop 20990 --exit 21022 --contracts 1 --notes "VAL absorption, delta flip"
```

The journal defaults to `state/futures_journal.csv` (`--journal` to change). Commission defaults to 0.62 per contract per side, about the IBKR all-in rate for micro index futures; pass `--commission-per-side` for another broker.

### 2. Review the journal weekly

```bash
python3 skills/prop-challenge-simulator/scripts/futures_journal.py summary --output-dir reports/
```

Writes `reports/futures_journal_summary_<last-date>.{json,md}` with win rate, expectancy (R), average win and loss, profit factor, net dollars, maximum drawdown and longest losing streak, overall and per setup. Drop setups whose expectancy stays at or below zero after 50-100 trades.

### 3. Simulate the evaluation

Before you have trades, ask what edge the rules demand:

```bash
python3 skills/prop-challenge-simulator/scripts/prop_challenge_sim.py \
  --preset example-50k-eod --win-rate 0.5 --avg-win-r 1.5 --trades-per-day 3 \
  --symbol MNQ --stop-points 20 --contracts 1,2,3,5
```

With a journal, resample whole trading days so real loss streaks and trade counts carry over:

```bash
python3 skills/prop-challenge-simulator/scripts/prop_challenge_sim.py \
  --preset example-50k-eod --journal state/futures_journal.csv --bootstrap day \
  --setup absorption --symbol MNQ --stop-points 20 --contracts 1,2,3
```

Presets in `assets/rule_presets.json` are illustrative shapes only. Firms change their terms often: copy the current target, drawdown type, limits and fee from the firm's rules page and pass them as flags (`--profit-target`, `--max-drawdown`, `--drawdown-mode`, `--trail-stop-offset`, `--daily-loss-limit`, `--daily-loss-action`, `--consistency-pct`, `--min-days`, `--max-days`, `--fee`), which override the preset.

### 4. Decide

- Buy an evaluation only when the journal-based pass rate is high at a size you can execute calmly, and the sample has 100+ trades of the setup.
- Trade the evaluation at the size the simulation favors, not larger. Oversizing raises the pass rate of a zero-edge trader but lowers it for a real edge.
- Expectancy at or below zero means any pass is luck and repeated attempts lose the fees on average.

See [simulation method](references/simulation-method.md) for rule definitions, modeling limits and interpretation.

---

## 6. Resources

**References:**

- `skills/prop-challenge-simulator/references/simulation-method.md`

**Scripts:**

- `skills/prop-challenge-simulator/scripts/fj_core.py`
- `skills/prop-challenge-simulator/scripts/futures_journal.py`
- `skills/prop-challenge-simulator/scripts/pcs_core.py`
- `skills/prop-challenge-simulator/scripts/prop_challenge_sim.py`
