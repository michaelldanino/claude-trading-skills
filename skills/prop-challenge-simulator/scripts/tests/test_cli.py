"""CLI tests for the challenge simulator and the futures journal."""

import json

import futures_journal
import prop_challenge_sim


def _add(journal, **kw):
    args = [
        "--journal",
        str(journal),
        "add",
        "--date",
        kw.get("date", "2026-12-01"),
        "--symbol",
        "MNQ",
        "--side",
        kw.get("side", "long"),
        "--setup",
        kw.get("setup", "absorption"),
        "--entry",
        "21000",
        "--stop",
        "20990",
        "--exit",
        kw.get("exit", "21020"),
        "--contracts",
        "1",
    ]
    return futures_journal.main(args)


def test_journal_add_and_summary(tmp_path, capsys):
    j = tmp_path / "journal.csv"
    assert _add(j) == 0
    assert _add(j, exit="20990", date="2026-12-02") == 0
    out_dir = tmp_path / "reports"
    assert futures_journal.main(["--journal", str(j), "summary", "--output-dir", str(out_dir)]) == 0
    data = json.loads((out_dir / "futures_journal_summary_2026-12-02.json").read_text())
    assert data["overall"]["trades"] == 2
    assert data["overall"]["expectancy_r"] == 0.5
    assert (out_dir / "futures_journal_summary_2026-12-02.md").exists()


def test_journal_rejects_bad_trade(tmp_path, capsys):
    j = tmp_path / "journal.csv"
    assert _add(j, side="short") == 1  # stop below entry on a short
    assert "stop must be" in capsys.readouterr().err
    assert not j.exists()


def test_journal_summary_missing_file(tmp_path, capsys):
    rc = futures_journal.main(["--journal", str(tmp_path / "none.csv"), "summary"])
    assert rc == 1
    assert "not found" in capsys.readouterr().err


def test_sim_parametric_sweep(tmp_path):
    rc = prop_challenge_sim.main(
        [
            "--preset",
            "example-50k-eod",
            "--win-rate",
            "0.5",
            "--avg-win-r",
            "1.5",
            "--symbol",
            "MNQ",
            "--stop-points",
            "20",
            "--contracts",
            "1,3,5",
            "--sims",
            "300",
            "--output-dir",
            str(tmp_path),
            "--as-of",
            "2026-12-08",
        ]
    )
    assert rc == 0
    data = json.loads((tmp_path / "prop_challenge_sim_2026-12-08.json").read_text())
    assert [row["contracts"] for row in data["levels"]] == [1, 3, 5]
    assert data["levels"][0]["risk_per_trade"] == 40.0
    assert data["levels"][0]["cost_per_trade"] == 1.24
    assert data["rules"]["consistency_pct"] == 50
    assert data["best"] is not None
    assert data["model"]["expectancy_r_before_costs"] == 0.25
    md = (tmp_path / "prop_challenge_sim_2026-12-08.md").read_text()
    assert "Pass rate" in md


def test_sim_flag_overrides_preset(tmp_path):
    rc = prop_challenge_sim.main(
        [
            "--preset",
            "example-50k-eod",
            "--profit-target",
            "2500",
            "--win-rate",
            "0.5",
            "--risk-dollars",
            "200",
            "--sims",
            "50",
            "--output-dir",
            str(tmp_path),
            "--as-of",
            "2026-12-08",
        ]
    )
    assert rc == 0
    data = json.loads((tmp_path / "prop_challenge_sim_2026-12-08.json").read_text())
    assert data["rules"]["profit_target"] == 2500


def test_sim_from_journal(tmp_path):
    j = tmp_path / "journal.csv"
    for i in range(6):
        _add(j, date=f"2026-12-0{i + 1}", exit="21020" if i % 2 else "20990")
    rc = prop_challenge_sim.main(
        [
            "--journal",
            str(j),
            "--bootstrap",
            "day",
            "--risk-dollars",
            "150,300",
            "--sims",
            "100",
            "--output-dir",
            str(tmp_path),
            "--as-of",
            "2026-12-08",
        ]
    )
    assert rc == 0
    data = json.loads((tmp_path / "prop_challenge_sim_2026-12-08.json").read_text())
    assert data["model"]["source"] == "journal"
    assert data["model"]["trades"] == 6
    assert any("small sample" in w for w in data["warnings"])


def test_sim_requires_an_outcome_model(tmp_path, capsys):
    rc = prop_challenge_sim.main(["--risk-dollars", "100", "--output-dir", str(tmp_path)])
    assert rc == 1
    assert "--journal or --win-rate" in capsys.readouterr().err


def test_sim_contracts_need_stop_points(tmp_path, capsys):
    rc = prop_challenge_sim.main(
        ["--win-rate", "0.5", "--contracts", "1", "--output-dir", str(tmp_path)]
    )
    assert rc == 1
    assert "--stop-points" in capsys.readouterr().err


def test_sim_warns_on_negative_expectancy(tmp_path):
    prop_challenge_sim.main(
        [
            "--win-rate",
            "0.3",
            "--avg-win-r",
            "1.5",
            "--risk-dollars",
            "200",
            "--sims",
            "50",
            "--output-dir",
            str(tmp_path),
            "--as-of",
            "2026-12-08",
        ]
    )
    data = json.loads((tmp_path / "prop_challenge_sim_2026-12-08.json").read_text())
    assert any("negative" in w for w in data["warnings"])
