from dataclasses import replace

import pytest
from ims_core import (
    ScannerConfig,
    completed_bars,
    evaluate_symbol,
    running_vwap,
    session_bars,
    size_position,
)
from ims_fixtures import OPENING_RANGE, SESSION, at, daily_bars, intraday, orb_breakout

CFG = ScannerConfig()


def run(bars, now, cfg=CFG, daily=None):
    return evaluate_symbol("TEST", daily or daily_bars(), bars, now, cfg)


def test_orb_breakout_signal():
    res = run(orb_breakout(), at(9, 55, 30))
    assert res["status"] == "signal"
    (sig,) = res["signals"]
    assert sig["setup"] == "orb"
    assert sig["entry_ref"] == 101.5
    assert sig["stop"] == 100.0  # opening-range low
    assert sig["targets"] == [103.0, 104.5]
    assert sig["rvol"] == pytest.approx(2.34, abs=0.01)


def test_in_progress_bar_is_ignored():
    # At 09:54 the 09:50 bar has not finished, so the breakout bar is not evaluated.
    res = run(orb_breakout(), at(9, 54))
    assert res["status"] == "no_signal"


def test_low_relative_volume_rejects():
    res = run(orb_breakout(volume=5_000), at(9, 55, 30), cfg=replace(CFG, min_rvol=5))
    assert res["status"] == "rejected"
    assert "RVOL" in res["reason"]


def test_stop_too_wide_rejects():
    res = run(orb_breakout(), at(9, 55, 30), daily=daily_bars(rng=1.0))  # ATR 1 -> max stop 0.6
    assert res["status"] == "rejected"
    assert "wider than" in res["reason"]


def test_waiting_during_opening_range():
    res = run(intraday(OPENING_RANGE[:2]), at(9, 41))
    assert res["status"] == "waiting"


def test_stale_data_is_flagged():
    res = run(orb_breakout(), at(11, 0))
    assert res["status"] == "stale"


def test_price_and_liquidity_filters():
    assert (
        run(orb_breakout(), at(9, 55, 30), cfg=replace(CFG, max_price=50))["status"] == "filtered"
    )
    thin = daily_bars(volume=100_000)
    assert run(orb_breakout(), at(9, 55, 30), daily=thin)["status"] == "filtered"


def test_hod_breakout_after_orb():
    bars = orb_breakout() + intraday(
        [(101.5, 101.55, 101.2, 101.3, 60_000), (101.3, 102.0, 101.25, 101.9, 60_000)],
        start=(9, 55),
    )
    res = run(bars, at(10, 5, 10))
    assert res["status"] == "signal"
    (sig,) = res["signals"]
    assert sig["setup"] == "hod"
    assert sig["stop"] == 100.7  # lowest low of the last three bars


def test_vwap_reclaim():
    bars = intraday(
        OPENING_RANGE
        + [(100.8, 100.85, 100.1, 100.2, 60_000), (100.2, 100.9, 100.15, 100.85, 60_000)]
    )
    res = run(bars, at(9, 55, 30))
    assert res["status"] == "signal"
    assert [s["setup"] for s in res["signals"]] == ["vwap_reclaim"]


def test_setup_subset_respected():
    res = run(orb_breakout(), at(9, 55, 30), cfg=replace(CFG, setups=("vwap_reclaim",)))
    assert res["status"] == "no_signal"


def test_insufficient_daily_history():
    res = run(orb_breakout(), at(9, 55, 30), daily=daily_bars(n=1))
    assert res["status"] == "insufficient_data"


def test_today_daily_bar_not_used_as_context():
    daily = daily_bars()
    daily.append({"d": SESSION, "o": 0, "h": 1e9, "l": 0, "c": 1e9, "v": 1})
    assert run(orb_breakout(), at(9, 55, 30), daily=daily)["status"] == "signal"


def test_position_sizing_with_cap():
    cfg = replace(CFG, account_size=50_000, risk_pct=1.0, max_position_pct=25)
    assert size_position(100.0, 99.0, cfg) == (125, 12_500.0)  # capped by 25% of account
    assert size_position(100.0, 95.0, cfg) == (100, 10_000.0)  # risk-limited: 500 / 5
    assert size_position(100.0, 101.0, cfg) == (None, None)


def test_sizing_attached_to_signal():
    res = run(
        orb_breakout(),
        at(9, 55, 30),
        cfg=replace(CFG, account_size=25_000, risk_pct=0.5, max_position_pct=100),
    )
    sig = res["signals"][0]
    assert sig["shares"] == 83  # 125 / 1.5
    assert sig["position_value"] == pytest.approx(83 * 101.5)


def test_helpers():
    bars = orb_breakout()
    assert len(completed_bars(bars, at(9, 45), 5)) == 3
    assert session_bars(intraday([(1, 1, 1, 1, 1)], start=(9, 25)), SESSION) == []
    vw = running_vwap([{"h": 2, "l": 2, "c": 2, "v": 1}, {"h": 4, "l": 4, "c": 4, "v": 3}])
    assert vw == [2.0, 3.5]


def test_naive_timestamp_rejected():
    from datetime import datetime

    with pytest.raises(ValueError):
        run(
            [{"t": datetime(2026, 12, 7, 9, 30), "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}], at(10, 0)
        )
