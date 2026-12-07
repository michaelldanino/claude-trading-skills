import json
from datetime import timedelta

import intraday_scanner
import pytest
from ims_core import ScannerConfig, market_above_vwap
from ims_fixtures import at, daily_bars, intraday, orb_breakout
from ims_gate import GateError, gate_limits, load_posture, resolve_posture_path


def _posture(tmp_path, rec="NEW_ENTRY_ALLOWED", ceiling=70, generated=None, name="p.json"):
    generated = generated or at(7, 0).isoformat()
    path = tmp_path / name
    path.write_text(
        json.dumps(
            {
                "generated_at": generated,
                "recommendation": rec,
                "exposure_ceiling_pct": ceiling,
                "confidence": "HIGH",
            }
        )
    )
    return path


def test_load_posture_and_staleness(tmp_path):
    p = load_posture(_posture(tmp_path), at(10, 0))
    assert p["recommendation"] == "NEW_ENTRY_ALLOWED" and p["stale"] is False
    old = _posture(tmp_path, generated=(at(7, 0) - timedelta(days=5)).isoformat(), name="old.json")
    assert load_posture(old, at(10, 0))["stale"] is True


def test_load_posture_rejects_bad_input(tmp_path):
    with pytest.raises(GateError):
        load_posture(_posture(tmp_path, rec="BUY_EVERYTHING"), at(10, 0))
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(GateError):
        load_posture(bad, at(10, 0))


def test_resolve_auto_picks_latest(tmp_path):
    _posture(tmp_path, name="exposure_posture_2026-12-04_070000.json")
    latest = _posture(tmp_path, name="exposure_posture_2026-12-07_070000.json")
    assert resolve_posture_path("auto", tmp_path) == latest
    assert resolve_posture_path("auto", tmp_path / "empty") is None
    assert resolve_posture_path(None, tmp_path) is None


@pytest.mark.parametrize(
    "rec,ceiling,expected",
    [
        ("NEW_ENTRY_ALLOWED", 70, (10, 1.5, 0.5, None)),
        ("NEW_ENTRY_ALLOWED", 40, (5, 1.5, 0.5, None)),
        ("REDUCE_ONLY", 40, (3, 2.0, 0.25, None)),
        ("CASH_PRIORITY", 0, (10, 1.5, 0.5, "market posture CASH_PRIORITY")),
    ],
)
def test_gate_limits(rec, ceiling, expected):
    posture = {"recommendation": rec, "exposure_ceiling_pct": ceiling, "stale": False}
    g = gate_limits(posture, max_alerts=10, min_rvol=1.5, risk_pct=0.5)
    assert (g["max_alerts"], g["min_rvol"], g["risk_pct"], g["block_reason"]) == expected


def test_gate_ignores_missing_or_stale():
    assert gate_limits(None, 10, 1.5, 0.5)["mode"] == "none"
    stale = {"recommendation": "CASH_PRIORITY", "exposure_ceiling_pct": 0, "stale": True}
    g = gate_limits(stale, 10, 1.5, 0.5)
    assert g["mode"] == "stale_ignored" and g["block_reason"] is None


def test_market_above_vwap():
    cfg = ScannerConfig()
    up = orb_breakout()
    assert market_above_vwap(daily_bars(), up, at(9, 55, 30), cfg) is True
    down = intraday([(100, 100.2, 99, 99.1, 1000)] * 4)
    assert market_above_vwap(daily_bars(), down, at(9, 50, 30), cfg) is False
    assert market_above_vwap(daily_bars(), [], at(9, 50, 30), cfg) is None


def _fixture(path, spy_rows=None):
    def serialize(bars, key):
        return [
            {**{k: b[k] for k in ("o", "h", "l", "c", "v")}, key: b[key].isoformat()} for b in bars
        ]

    symbols = {
        "AAA": {"daily": serialize(daily_bars(), "d"), "intraday": serialize(orb_breakout(), "t")}
    }
    if spy_rows is not None:
        symbols["SPY"] = {
            "daily": serialize(daily_bars(), "d"),
            "intraday": serialize(intraday(spy_rows), "t"),
        }
    path.write_text(json.dumps({"symbols": symbols}))
    return path


def _run(tmp_path, *extra, spy_rows=None):
    fx = _fixture(tmp_path / "fx.json", spy_rows)
    argv = [
        "--provider", "fixture", "--fixture", str(fx), "--symbols", "AAA",
        "--now", "2026-12-07T09:55:30-05:00",
        "--state-dir", str(tmp_path / "state"), "--output-dir", str(tmp_path / "reports"),
        *extra,
    ]  # fmt: skip
    code = intraday_scanner.main(argv)
    report = tmp_path / "reports" / "intraday_scanner_2026-12-07.json"
    return code, (json.loads(report.read_text())["scans"][-1] if report.exists() else None)


def test_cli_cash_priority_blocks_alerts(tmp_path):
    posture = _posture(tmp_path, rec="CASH_PRIORITY", ceiling=0)
    code, scan = _run(tmp_path, "--posture", str(posture))
    assert code == 0 and scan["alerts"] == []
    assert scan["suppressed"][0]["suppressed_reason"] == "market posture CASH_PRIORITY"
    assert scan["gate"]["recommendation"] == "CASH_PRIORITY"


def test_cli_reduce_only_tightens_rvol(tmp_path):
    posture = _posture(tmp_path, rec="REDUCE_ONLY", ceiling=30)
    code, scan = _run(tmp_path, "--posture", str(posture), "--min-rvol", "2.5")
    assert code == 0 and scan["alerts"] == []  # fixture RVOL is 2.34
    code, scan = _run(tmp_path, "--posture", str(posture))
    assert len(scan["alerts"]) == 1 and scan["gate"]["min_rvol"] == 2.0


def test_cli_bad_posture_file_exits_1(tmp_path, capsys):
    code, _ = _run(tmp_path, "--posture", str(tmp_path / "missing.json"))
    assert code == 1 and "Error" in capsys.readouterr().err


def test_cli_market_filter(tmp_path):
    weak = [(100, 100.2, 99, 99.1, 1000)] * 5
    code, scan = _run(tmp_path, "--market-filter", "SPY", spy_rows=weak)
    assert code == 0 and scan["alerts"] == []
    assert "SPY below VWAP" in scan["suppressed"][0]["suppressed_reason"]


def test_cli_market_filter_missing_data_blocks(tmp_path):
    code, scan = _run(tmp_path, "--market-filter", "SPY")
    assert scan["alerts"] == [] and "unavailable" in scan["suppressed"][0]["suppressed_reason"]


def test_cli_market_filter_passes(tmp_path):
    strong = [(b["o"], b["h"], b["l"], b["c"], b["v"]) for b in orb_breakout()]
    code, scan = _run(tmp_path, "--market-filter", "SPY", spy_rows=strong)
    assert len(scan["alerts"]) == 1
    assert [r["symbol"] for r in scan["results"]] == ["AAA"]  # SPY is not scanned for setups
