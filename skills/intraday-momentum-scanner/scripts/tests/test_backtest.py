import json

import backtest_scanner
import pytest
from ims_backtest import TradeModel, replay, simulate_trade, summarize_trades, verdict
from ims_core import ScannerConfig
from ims_fixtures import daily_bars, intraday, orb_breakout

FREE = TradeModel(slippage_bps=0, commission_per_share=0)
SIG = {
    "symbol": "AAA",
    "setup": "orb",
    "stop": 100.0,
    "bar_time": "2026-12-07T09:50:00-05:00",
    "rvol": 2.0,
}


def bars(rows, start=(9, 55)):
    return intraday(rows, start=start)


def test_target_hit():
    t = simulate_trade(
        SIG, bars([(101.5, 102, 101, 101.8, 1), (101.8, 104.6, 101.7, 104, 1)]), FREE
    )
    assert t["exit_reason"] == "target" and t["r"] == pytest.approx(2.0)


def test_stop_hit_and_same_bar_ambiguity_is_a_stop():
    t = simulate_trade(SIG, bars([(101.5, 101.6, 99.9, 100.2, 1)]), FREE)
    assert t["exit_reason"] == "stop" and t["r"] == pytest.approx(-1.0)
    t = simulate_trade(SIG, bars([(101.5, 105, 99, 103, 1)]), FREE)
    assert t["exit_reason"] == "stop"


def test_gap_through_stop_fills_at_open():
    t = simulate_trade(
        SIG, bars([(101.5, 101.6, 101.2, 101.3, 1), (99.0, 99.5, 98.5, 99.2, 1)]), FREE
    )
    assert t["exit_reason"] == "stop_gap" and t["r"] == pytest.approx(
        (99.0 - 101.5) / 1.5, abs=1e-3
    )


def test_end_of_day_exit_and_skips():
    t = simulate_trade(
        SIG, bars([(101.5, 102, 101.2, 101.9, 1), (101.9, 102.5, 101.8, 102.2, 1)]), FREE
    )
    assert t["exit_reason"] == "close" and t["r"] == pytest.approx(0.7 / 1.5, abs=1e-3)
    assert simulate_trade(SIG, [], FREE) is None
    assert simulate_trade(SIG, bars([(99.5, 100, 99, 99.5, 1)]), FREE) is None


def test_costs_reduce_r():
    path = bars([(101.5, 102, 101, 101.8, 1), (101.8, 104.6, 101.7, 104, 1)])
    costly = simulate_trade(SIG, path, TradeModel(slippage_bps=10, commission_per_share=0.01))
    assert costly["r"] < 2.0


def _winning_day():
    return orb_breakout() + bars(
        [(101.5, 102, 101.2, 101.8, 60_000), (101.8, 105, 101.7, 104.8, 60_000)]
    )


def test_replay_uses_live_rules_and_limits():
    data = {"AAA": {"daily": daily_bars(), "intraday": _winning_day()}}
    trades = replay(data, ScannerConfig(), FREE)
    # ORB at 09:50, then a new closing high at 09:55 is a separate HOD signal.
    assert [(t["setup"], t["exit_reason"]) for t in trades] == [
        ("orb", "target"),
        ("hod", "target"),
    ]
    assert trades[0]["entry"] == 101.5
    assert len(replay(data, ScannerConfig(setups=("orb",)), FREE)) == 1
    assert replay(data, ScannerConfig(), TradeModel(max_alerts=0)) == []


def test_replay_market_filter_blocks():
    weak = intraday([(100, 100.2, 99, 99.1, 1000)] * 7)
    data = {
        "AAA": {"daily": daily_bars(), "intraday": _winning_day()},
        "SPY": {"daily": daily_bars(), "intraday": weak},
    }
    assert replay(data, ScannerConfig(), FREE, market_symbol="SPY") == []


def test_summary_and_verdict():
    trades = [
        {"r": 2.0, "setup": "orb", "signal_time": "2026-12-07T09:50:00-05:00", "entry_time": "a", "exit_reason": "target"},
        {"r": -1.0, "setup": "hod", "signal_time": "2026-12-07T10:30:00-05:00", "entry_time": "b", "exit_reason": "stop"},
        {"r": -1.0, "setup": "orb", "signal_time": "2026-12-07T10:05:00-05:00", "entry_time": "c", "exit_reason": "stop"},
    ]  # fmt: skip
    s = summarize_trades(trades)
    o = s["overall"]
    assert o["trades"] == 3 and o["win_rate"] == pytest.approx(0.333, abs=1e-3)
    assert o["profit_factor"] == 1.0 and o["max_drawdown_r"] == -2.0
    assert set(s["by_setup"]) == {"orb", "hod"} and set(s["by_hour_et"]) == {"09", "10"}
    assert verdict(s).startswith("INSUFFICIENT_SAMPLE")
    big = summarize_trades([{**trades[0], "entry_time": str(i)} for i in range(40)])
    assert verdict(big).startswith("PROMISING")
    flat = summarize_trades([{**trades[1], "entry_time": str(i)} for i in range(40)])
    assert verdict(flat).startswith("NO_EDGE")


def test_cli_fixture_backtest(tmp_path, capsys):
    def serialize(rows, key):
        return [
            {**{k: b[k] for k in ("o", "h", "l", "c", "v")}, key: b[key].isoformat()} for b in rows
        ]

    fx = tmp_path / "hist.json"
    fx.write_text(
        json.dumps(
            {
                "symbols": {
                    "AAA": {
                        "daily": serialize(daily_bars(), "d"),
                        "intraday": serialize(_winning_day(), "t"),
                    }
                }
            }
        )
    )
    code = backtest_scanner.main(
        ["--provider", "fixture", "--fixture", str(fx), "--symbols", "AAA", "--output-dir", str(tmp_path / "r"),
         "--slippage-bps", "0", "--commission-per-share", "0"]
    )  # fmt: skip
    assert code == 0
    out = capsys.readouterr().out
    assert "2 trades" in out and "INSUFFICIENT_SAMPLE" in out
    md = (tmp_path / "r" / "intraday_backtest_2026-12-07_2026-12-07.md").read_text()
    # Date-range flags must not break the JSON report.
    assert backtest_scanner.main(
        ["--provider", "fixture", "--fixture", str(fx), "--symbols", "AAA", "--output-dir", str(tmp_path / "r2"),
         "--start", "2026-12-07", "--end", "2026-12-07"]
    ) == 0  # fmt: skip
    assert "| All | 2 | 100.0% |" in md


def test_cli_backtest_errors(tmp_path, capsys):
    assert backtest_scanner.main(["--provider", "fixture", "--symbols", "AAA"]) == 1
    assert (
        backtest_scanner.main(
            ["--provider", "fixture", "--fixture", str(tmp_path / "x.json"), "--symbols", "A"]
        )
        == 1
    )
    assert "Error" in capsys.readouterr().err


def test_replay_no_new_before():
    from datetime import time

    data = {"AAA": {"daily": daily_bars(), "intraday": _winning_day()}}
    trades = replay(data, ScannerConfig(), TradeModel(no_new_before=time(10, 0)))
    # The 09:50 ORB (known at 09:55) is skipped; the 09:55 HOD bar completes at 10:00 and counts.
    assert [t["setup"] for t in trades] == ["hod"]
