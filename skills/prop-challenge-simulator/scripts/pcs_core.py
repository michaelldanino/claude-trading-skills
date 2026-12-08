"""Prop-firm evaluation rule engine and Monte Carlo simulator (stdlib only).

A challenge is replayed one trading day at a time. Each day is a list of net
trade P&L values in account currency. Rules mirror the common futures
evaluation shape: profit target, maximum drawdown (static, end-of-day
trailing or intraday trailing, optionally locking at a level above the start
balance), daily loss limit, consistency rule, minimum days and a time limit.

Intraday trailing is evaluated on closed-trade equity only. Real firms trail
open (unrealized) equity, which is tighter, so results for that mode are an
upper bound on the pass rate.
"""

from __future__ import annotations

import random
import statistics
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass

DRAWDOWN_MODES = ("static", "eod_trailing", "intraday_trailing")
DAILY_LOSS_ACTIONS = ("stop_day", "fail")


@dataclass(frozen=True)
class ChallengeRules:
    account_size: float = 50_000.0
    profit_target: float = 3_000.0
    max_drawdown: float = 2_000.0
    drawdown_mode: str = "eod_trailing"
    # Trailing floor stops rising at account_size + offset; None = never stops.
    trail_stop_offset: float | None = 0.0
    daily_loss_limit: float | None = None
    daily_loss_action: str = "stop_day"
    # Best single day must be <= this % of total profit at the time of passing.
    consistency_pct: float | None = None
    min_days: int = 1
    max_days: int = 60
    fee: float = 0.0

    def __post_init__(self) -> None:
        if self.drawdown_mode not in DRAWDOWN_MODES:
            raise ValueError(f"drawdown_mode must be one of {DRAWDOWN_MODES}")
        if self.daily_loss_action not in DAILY_LOSS_ACTIONS:
            raise ValueError(f"daily_loss_action must be one of {DAILY_LOSS_ACTIONS}")
        for name in ("account_size", "profit_target", "max_drawdown"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if self.daily_loss_limit is not None and self.daily_loss_limit <= 0:
            raise ValueError("daily_loss_limit must be positive")
        if self.consistency_pct is not None and not 0 < self.consistency_pct <= 100:
            raise ValueError("consistency_pct must be in (0, 100]")
        if self.min_days < 1 or self.max_days < self.min_days:
            raise ValueError("need 1 <= min_days <= max_days")
        if self.fee < 0:
            raise ValueError("fee must be >= 0")


@dataclass(frozen=True)
class ChallengeResult:
    outcome: str  # pass | fail | timeout
    reason: str  # target | max_drawdown | daily_loss_limit | max_days
    days: int
    pnl: float
    best_day: float


def _floor(rules: ChallengeRules, peak: float) -> float:
    start_floor = rules.account_size - rules.max_drawdown
    if rules.drawdown_mode == "static":
        return start_floor
    floor = peak - rules.max_drawdown
    if rules.trail_stop_offset is not None:
        floor = min(floor, rules.account_size + rules.trail_stop_offset)
    return max(floor, start_floor)


def run_challenge(next_day: Callable[[], list[float]], rules: ChallengeRules) -> ChallengeResult:
    """Replay days from ``next_day`` until the challenge passes, fails or times out."""
    balance = peak = rules.account_size
    days = 0
    best_day = 0.0
    calls = 0
    while days < rules.max_days:
        calls += 1
        if calls > rules.max_days * 20:  # sampler keeps returning empty days
            break
        trades = next_day()
        if not trades:
            continue
        days += 1
        day_pnl = 0.0
        floor = _floor(rules, peak)
        for pnl in trades:
            balance += pnl
            day_pnl += pnl
            if balance <= floor:
                return ChallengeResult(
                    "fail", "max_drawdown", days, balance - rules.account_size, best_day
                )
            if rules.drawdown_mode == "intraday_trailing" and balance > peak:
                peak = balance
                floor = _floor(rules, peak)
            if rules.daily_loss_limit is not None and day_pnl <= -rules.daily_loss_limit:
                if rules.daily_loss_action == "fail":
                    return ChallengeResult(
                        "fail", "daily_loss_limit", days, balance - rules.account_size, best_day
                    )
                break
        best_day = max(best_day, day_pnl)
        if rules.drawdown_mode == "eod_trailing":
            peak = max(peak, balance)
        profit = balance - rules.account_size
        if profit >= rules.profit_target and days >= rules.min_days:
            if rules.consistency_pct is None or best_day <= profit * rules.consistency_pct / 100:
                return ChallengeResult("pass", "target", days, profit, best_day)
    return ChallengeResult("timeout", "max_days", days, balance - rules.account_size, best_day)


DaySampler = Callable[[], list[float]]


def parametric_sampler(
    win_rate: float,
    avg_win_r: float,
    avg_loss_r: float,
    trades_per_day: int,
    risk: float,
    cost: float,
    rng: random.Random,
) -> DaySampler:
    """Fixed-size wins/losses in R; ``cost`` is the round-trip commission per trade."""

    def day() -> list[float]:
        out = []
        for _ in range(trades_per_day):
            r = avg_win_r if rng.random() < win_rate else -avg_loss_r
            out.append(r * risk - cost)
        return out

    return day


def bootstrap_trade_sampler(
    r_values: list[float], trades_per_day: int, risk: float, cost: float, rng: random.Random
) -> DaySampler:
    """Draw individual historical R multiples with replacement."""
    if not r_values:
        raise ValueError("no R values to sample")

    def day() -> list[float]:
        return [rng.choice(r_values) * risk - cost for _ in range(trades_per_day)]

    return day


def bootstrap_day_sampler(
    days_r: list[list[float]], risk: float, cost: float, rng: random.Random
) -> DaySampler:
    """Draw whole historical days, keeping the trade count and order inside a day."""
    days_r = [d for d in days_r if d]
    if not days_r:
        raise ValueError("no trading days to sample")

    def day() -> list[float]:
        return [r * risk - cost for r in rng.choice(days_r)]

    return day


def simulate(
    rules: ChallengeRules,
    sampler_factory: Callable[[random.Random], DaySampler],
    n: int = 5_000,
    seed: int | None = 7,
) -> dict:
    """Run ``n`` independent challenges and aggregate the outcomes."""
    if n < 1:
        raise ValueError("n must be >= 1")
    rng = random.Random(seed)
    results = [run_challenge(sampler_factory(rng), rules) for _ in range(n)]
    outcomes = Counter(r.outcome for r in results)
    reasons = Counter(r.reason for r in results if r.outcome == "fail")
    pass_days = [r.days for r in results if r.outcome == "pass"]
    p = outcomes["pass"] / n
    return {
        "sims": n,
        "pass_rate": p,
        "fail_rate": outcomes["fail"] / n,
        "timeout_rate": outcomes["timeout"] / n,
        "fail_reasons": dict(sorted(reasons.items())),
        "median_days_to_pass": statistics.median(pass_days) if pass_days else None,
        "median_days_to_fail": (
            statistics.median([r.days for r in results if r.outcome == "fail"])
            if outcomes["fail"]
            else None
        ),
        "expected_attempts": (1 / p) if p > 0 else None,
        "expected_fee_cost": (rules.fee / p) if p > 0 else None,
    }


def rules_dict(rules: ChallengeRules) -> dict:
    return asdict(rules)
