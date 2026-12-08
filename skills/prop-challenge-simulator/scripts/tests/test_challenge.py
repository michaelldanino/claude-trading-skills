"""Tests for the prop challenge rule engine and Monte Carlo simulator."""

import random

import pytest
from pcs_core import (
    ChallengeRules,
    bootstrap_day_sampler,
    bootstrap_trade_sampler,
    parametric_sampler,
    run_challenge,
    simulate,
)


def days_from(seq):
    """Return a day sampler that replays a fixed list of days."""
    it = iter(seq)
    return lambda: next(it)


def rules(**kw):
    base = dict(
        account_size=50_000,
        profit_target=3_000,
        max_drawdown=2_000,
        drawdown_mode="eod_trailing",
        trail_stop_offset=0.0,
        daily_loss_limit=None,
        consistency_pct=None,
        min_days=1,
        max_days=60,
    )
    base.update(kw)
    return ChallengeRules(**base)


def test_pass_when_target_reached():
    res = run_challenge(days_from([[1_000], [1_000], [1_000]]), rules())
    assert res.outcome == "pass"
    assert res.days == 3
    assert res.pnl == 3_000


def test_fail_on_static_drawdown():
    res = run_challenge(days_from([[-1_000], [-1_000]]), rules(drawdown_mode="static"))
    assert res.outcome == "fail"
    assert res.reason == "max_drawdown"
    assert res.days == 2


def test_eod_trailing_floor_moves_up_after_profit_day():
    # +1500 end of day 1 lifts the floor to 49_500; a -2100 day breaches it,
    # although it would survive a static floor at 48_000.
    seq = [[1_500], [-2_100]]
    assert run_challenge(days_from(seq), rules()).outcome == "fail"
    static = run_challenge(days_from(seq + [[0]] * 58), rules(drawdown_mode="static"))
    assert static.outcome == "timeout"


def test_trailing_floor_stops_at_start_balance():
    # +2500 would lift the floor to 50_500, but it locks at 50_000 (offset 0).
    seq = [[2_500], [-2_400], [0]]
    res = run_challenge(days_from(seq + [[0]] * 57), rules())
    assert res.outcome == "timeout"
    unlocked = run_challenge(days_from(seq), rules(trail_stop_offset=None))
    assert unlocked.outcome == "fail"


def test_intraday_trailing_uses_peak_inside_day():
    # Peaks at +1900 intraday then gives back 2000 in the same day.
    seq = [[1_900, -2_000]]
    assert run_challenge(days_from(seq), rules(drawdown_mode="intraday_trailing")).outcome == "fail"
    eod = run_challenge(days_from(seq + [[0]] * 59), rules())
    assert eod.outcome == "timeout"


def test_daily_loss_limit_stops_the_day():
    # Third trade is never taken because the day's loss hit the limit.
    seq = [[-600, -500, -900], [0]]
    res = run_challenge(days_from(seq + [[0]] * 58), rules(daily_loss_limit=1_000))
    assert res.outcome == "timeout"
    assert res.pnl == -1_100


def test_daily_loss_limit_can_fail_account():
    res = run_challenge(
        days_from([[-600, -500]]),
        rules(daily_loss_limit=1_000, daily_loss_action="fail"),
    )
    assert res.outcome == "fail"
    assert res.reason == "daily_loss_limit"


def test_consistency_rule_delays_pass():
    # One 2500 day of 3000 total is 83% > 50%; keep trading until it is <= 50%.
    seq = [[2_500], [500], [500], [500], [1_000]]
    res = run_challenge(days_from(seq), rules(consistency_pct=50))
    assert res.outcome == "pass"
    assert res.days == 5
    assert res.best_day / res.pnl <= 0.5


def test_min_days_delays_pass():
    seq = [[3_000], [0], [0]]
    res = run_challenge(days_from(seq), rules(min_days=3))
    assert res.outcome == "pass"
    assert res.days == 3


def test_empty_days_do_not_count_as_trading_days():
    seq = [[3_000], [], [], [0], [0]]
    res = run_challenge(days_from(seq), rules(min_days=3))
    assert res.days == 3


def test_timeout():
    res = run_challenge(days_from([[10]] * 5), rules(max_days=5))
    assert res.outcome == "timeout"
    assert res.days == 5


def test_parametric_sampler_costs_and_shape():
    rng = random.Random(1)
    sampler = parametric_sampler(
        win_rate=1.0, avg_win_r=2.0, avg_loss_r=1.0, trades_per_day=3, risk=100, cost=5, rng=rng
    )
    assert sampler() == [195.0, 195.0, 195.0]


def test_bootstrap_samplers_draw_from_history():
    rng = random.Random(2)
    s = bootstrap_trade_sampler([1.0, -1.0], trades_per_day=4, risk=50, cost=0, rng=rng)
    day = s()
    assert len(day) == 4 and set(day) <= {50.0, -50.0}
    d = bootstrap_day_sampler([[2.0, -1.0], [-1.0]], risk=10, cost=1, rng=rng)
    assert d() in ([19.0, -11.0], [-11.0])


def test_simulate_positive_edge_passes_more_than_negative():
    r = rules(consistency_pct=None)

    def factory(win):
        return lambda rng: parametric_sampler(win, 2.0, 1.0, 3, 200, 2, rng)

    good = simulate(r, factory(0.55), n=400, seed=3)
    bad = simulate(r, factory(0.25), n=400, seed=3)
    assert good["pass_rate"] > bad["pass_rate"]
    total = good["pass_rate"] + good["fail_rate"] + good["timeout_rate"]
    assert total == pytest.approx(1.0)
    assert good["expected_attempts"] == pytest.approx(1 / good["pass_rate"])


def test_simulate_is_deterministic_with_seed():
    def f(rng):
        return parametric_sampler(0.45, 1.5, 1.0, 2, 250, 2, rng)

    assert simulate(rules(), f, n=200, seed=9) == simulate(rules(), f, n=200, seed=9)


def test_simulate_zero_pass_rate_has_no_attempt_estimate():
    def f(rng):
        return parametric_sampler(0.0, 2.0, 1.0, 1, 500, 0, rng)

    res = simulate(rules(), f, n=50, seed=1)
    assert res["pass_rate"] == 0
    assert res["expected_attempts"] is None
    assert res["expected_fee_cost"] is None


def test_rules_validation():
    with pytest.raises(ValueError):
        rules(drawdown_mode="weird")
    with pytest.raises(ValueError):
        rules(profit_target=0)
    with pytest.raises(ValueError):
        rules(daily_loss_action="ignore")
