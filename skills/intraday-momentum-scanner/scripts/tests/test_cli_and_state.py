import json
from datetime import time

import ims_notify
import intraday_scanner
import pytest
from ims_fixtures import at, daily_bars, orb_breakout
from ims_state import AlertLedger


def _write_fixture(path, symbols=("AAA",)):
    def serialize(bars, key):
        return [
            {**{k: b[k] for k in ("o", "h", "l", "c", "v")}, key: b[key].isoformat()} for b in bars
        ]

    payload = {
        "symbols": {
            s: {"daily": serialize(daily_bars(), "d"), "intraday": serialize(orb_breakout(), "t")}
            for s in symbols
        }
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _args(tmp_path, *extra):
    fx = _write_fixture(tmp_path / "fx.json", ("AAA", "BBB"))
    return [
        "--provider", "fixture", "--fixture", str(fx), "--symbols", "AAA,BBB,ZZZ",
        "--now", "2026-12-07T09:55:30-05:00",
        "--state-dir", str(tmp_path / "state"), "--output-dir", str(tmp_path / "reports"),
        *extra,
    ]  # fmt: skip


def test_cli_fixture_end_to_end(tmp_path, capsys):
    assert intraday_scanner.main(_args(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "2 new alert(s)" in out and "no_data=1" in out
    report = json.loads((tmp_path / "reports" / "intraday_scanner_2026-12-07.json").read_text())
    assert len(report["scans"][0]["alerts"]) == 2
    assert (tmp_path / "reports" / "intraday_scanner_2026-12-07.md").exists()

    # Second identical run: alerts are de-duplicated via the ledger.
    assert intraday_scanner.main(_args(tmp_path)) == 0
    report = json.loads((tmp_path / "reports" / "intraday_scanner_2026-12-07.json").read_text())
    assert report["scans"][1]["alerts"] == []
    assert {s["suppressed_reason"] for s in report["scans"][1]["suppressed"]} == {
        "already alerted today"
    }


def test_cli_daily_cap(tmp_path):
    assert intraday_scanner.main(_args(tmp_path, "--max-alerts", "1")) == 0
    report = json.loads((tmp_path / "reports" / "intraday_scanner_2026-12-07.json").read_text())
    assert len(report["scans"][0]["alerts"]) == 1
    assert "cap" in report["scans"][0]["suppressed"][0]["suppressed_reason"]


def test_cli_input_errors(tmp_path, capsys):
    assert intraday_scanner.main(["--provider", "fixture", "--fixture", "x.json"]) == 1
    assert intraday_scanner.main(_args(tmp_path, "--setups", "bogus")) == 1
    assert "Error" in capsys.readouterr().err


def test_cli_telegram_requires_env(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert intraday_scanner.main(_args(tmp_path, "--telegram")) == 1
    assert "TELEGRAM_BOT_TOKEN" in capsys.readouterr().err


def test_cli_telegram_sends_each_alert(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "c")
    monkeypatch.setattr(
        intraday_scanner, "send_telegram", lambda text, tok, chat: sent.append(text)
    )
    assert intraday_scanner.main(_args(tmp_path, "--telegram", "--lang", "he")) == 0
    assert len(sent) == 2 and "פריצת טווח פתיחה" in sent[0]


def test_missing_optional_dependency_exits_2(tmp_path, monkeypatch, capsys):
    """Absence of the optional yfinance / ib_async packages exits 2 with a hint."""
    import ims_providers

    monkeypatch.setattr(ims_providers, "yf", None)
    assert intraday_scanner.main(["--symbols", "AAA", "--state-dir", str(tmp_path)]) == 2
    assert "requirements.txt" in capsys.readouterr().err
    monkeypatch.setattr(ims_providers, "IB", None)
    assert intraday_scanner.main(["--provider", "ibkr", "--symbols", "AAA"]) == 2


def _sig(symbol, setup="orb", rvol=2.0):
    return {"symbol": symbol, "setup": setup, "rvol": rvol}


def test_ledger_cutoff_and_per_symbol(tmp_path):
    ledger = AlertLedger(tmp_path, at(15, 0).date())
    admitted, suppressed = ledger.admit(
        [_sig("A"), _sig("A", "hod"), _sig("A", "vwap_reclaim")], at(10, 0), 10, 2, time(15, 30)
    )
    assert len(admitted) == 2 and "per-symbol" in suppressed[0]["suppressed_reason"]
    admitted, suppressed = ledger.admit([_sig("B")], at(15, 31), 10, 2, time(15, 30))
    assert admitted == [] and "cutoff" in suppressed[0]["suppressed_reason"]
    ledger.save()
    assert len(AlertLedger(tmp_path, at(15, 0).date()).alerts) == 2


def test_format_alert_languages():
    sig = {
        "symbol": "AAA", "setup": "orb", "entry_ref": 101.5, "stop": 100.0, "risk_per_share": 1.5,
        "targets": [103.0, 104.5], "rvol": 2.34, "change_pct": 1.5, "shares": 83, "position_value": 8424.5,
        "notes": ["closed above 15-min opening range high"], "bar_time": "2026-12-07T09:50:00-05:00",
    }  # fmt: skip
    en = ims_notify.format_alert(sig, "en")
    assert "AAA — Opening Range Breakout" in en and "103.00 / 104.50" in en and "09:50 ET" in en
    assert "not an order" in en
    assert "סטופ: 100.00" in ims_notify.format_alert(sig, "he")


def test_send_telegram_uses_timeout(monkeypatch):
    calls = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": false, "description": "chat not found"}'

    def fake_urlopen(req, timeout):
        calls["timeout"] = timeout
        return Resp()

    monkeypatch.setattr(ims_notify.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match="chat not found"):
        ims_notify.send_telegram("hi", "tok", "chat")
    assert calls["timeout"] == 10.0


def test_yfinance_frame_conversion():
    pd = pytest.importorskip("pandas")
    from ims_providers import YFinanceProvider, _frame_to_bars

    idx = pd.DatetimeIndex(["2026-12-07 09:30", "2026-12-07 09:35"]).tz_localize("America/New_York")
    frame = pd.DataFrame(
        {
            "Open": [1.0, None],
            "High": [2.0, 2.0],
            "Low": [0.5, 0.5],
            "Close": [1.5, 1.5],
            "Volume": [10, 10],
        },
        index=idx,
    )
    (bar,) = _frame_to_bars(frame, daily=False)
    assert bar["t"].hour == 9 and bar["c"] == 1.5 and bar["v"] == 10.0
    multi = pd.concat({"AAA": frame}, axis=1)
    assert YFinanceProvider._pick(multi, "AAA", True) is not None
    assert YFinanceProvider._pick(multi, "BBB", True) is None


def test_ledger_no_new_before(tmp_path):
    ledger = AlertLedger(tmp_path, at(9, 50).date())
    admitted, suppressed = ledger.admit([_sig("A")], at(9, 55), 10, 2, time(15, 30), time(10, 0))
    assert (
        admitted == [] and "before no-new-alerts start 10:00" in suppressed[0]["suppressed_reason"]
    )
    admitted, _ = ledger.admit([_sig("A")], at(10, 5), 10, 2, time(15, 30), time(10, 0))
    assert len(admitted) == 1


def test_cli_no_new_before(tmp_path):
    assert intraday_scanner.main(_args(tmp_path, "--no-new-before", "10:00")) == 0
    report = json.loads((tmp_path / "reports" / "intraday_scanner_2026-12-07.json").read_text())
    assert report["scans"][0]["alerts"] == []
    assert intraday_scanner.main(_args(tmp_path, "--no-new-before", "bogus")) == 1
