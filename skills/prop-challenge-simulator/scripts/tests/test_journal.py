"""Tests for the futures trade journal."""

import pytest
from fj_core import (
    CONTRACT_POINT_VALUE,
    JournalError,
    append_trade,
    load_journal,
    r_by_day,
    summarize,
    trade_metrics,
)


def row(**kw):
    base = dict(
        date="2026-12-01",
        symbol="MNQ",
        side="long",
        setup="absorption",
        entry=21000.0,
        stop=20990.0,
        exit=21020.0,
        contracts=1,
        notes="",
    )
    base.update(kw)
    return base


def test_long_winner_metrics():
    m = trade_metrics(row(), commission_per_side=0.62)
    assert m["points"] == 20
    assert m["r"] == pytest.approx(2.0)
    assert m["gross"] == 40.0
    assert m["net"] == pytest.approx(40.0 - 1.24)


def test_short_loser_metrics():
    m = trade_metrics(
        row(side="short", entry=21000, stop=21010, exit=21010, contracts=2), commission_per_side=0.5
    )
    assert m["points"] == -10
    assert m["r"] == pytest.approx(-1.0)
    assert m["gross"] == -40.0
    assert m["net"] == pytest.approx(-42.0)


def test_point_values_known():
    assert CONTRACT_POINT_VALUE["MNQ"] == 2.0
    assert CONTRACT_POINT_VALUE["NQ"] == 20.0
    assert CONTRACT_POINT_VALUE["MES"] == 5.0


@pytest.mark.parametrize(
    "bad",
    [
        dict(side="up"),
        dict(stop=21000.0),  # zero risk
        dict(stop=21010.0),  # long with stop above entry
        dict(symbol="ZZZ"),
        dict(contracts=0),
        dict(date="12/01/2026"),
    ],
)
def test_invalid_rows_rejected(bad):
    with pytest.raises(JournalError):
        trade_metrics(row(**bad), commission_per_side=0.62)


def test_append_and_load_roundtrip(tmp_path):
    path = tmp_path / "j.csv"
    append_trade(path, row())
    append_trade(path, row(exit=20990.0, setup="vwap"))
    trades = load_journal(path)
    assert len(trades) == 2
    assert trades[1]["setup"] == "vwap"
    assert trades[1]["entry"] == 21000.0


def test_append_validates_before_writing(tmp_path):
    path = tmp_path / "j.csv"
    with pytest.raises(JournalError):
        append_trade(path, row(side="up"))
    assert not path.exists()


def test_summary_stats():
    trades = [
        row(exit=21020.0),  # +2R
        row(exit=20990.0),  # -1R
        row(exit=20990.0),  # -1R
        row(exit=21030.0, setup="vwap", date="2026-12-02"),  # +3R
    ]
    s = summarize(trades, commission_per_side=0.0)
    assert s["overall"]["trades"] == 4
    assert s["overall"]["win_rate"] == 0.5
    assert s["overall"]["expectancy_r"] == pytest.approx(0.75)
    assert s["overall"]["max_losing_streak"] == 2
    assert s["overall"]["max_drawdown"] == pytest.approx(40.0)
    assert s["overall"]["profit_factor"] == pytest.approx(100 / 40)
    assert s["by_setup"]["vwap"]["trades"] == 1
    assert s["by_setup"]["absorption"]["expectancy_r"] == pytest.approx(0.0)


def test_summary_empty():
    s = summarize([], commission_per_side=0.62)
    assert s["overall"]["trades"] == 0
    assert s["overall"]["expectancy_r"] is None


def test_r_by_day_groups_in_date_order():
    trades = [row(date="2026-12-02", exit=21010.0), row(exit=21020.0), row(exit=20990.0)]
    days = r_by_day(trades)
    assert days == [[2.0, -1.0], [1.0]]
