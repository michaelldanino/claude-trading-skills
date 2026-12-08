"""Futures trade journal: CSV storage, per-trade metrics and summary statistics."""

from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

# Dollar value of one full index/commodity point per contract (CME specs).
CONTRACT_POINT_VALUE = {
    "MNQ": 2.0,
    "NQ": 20.0,
    "MES": 5.0,
    "ES": 50.0,
    "MYM": 0.5,
    "YM": 5.0,
    "M2K": 5.0,
    "RTY": 50.0,
    "MGC": 10.0,
    "GC": 100.0,
    "MCL": 100.0,
    "CL": 1000.0,
}

FIELDS = ["date", "symbol", "side", "setup", "entry", "stop", "exit", "contracts", "notes"]


class JournalError(ValueError):
    pass


def _parse(row: dict) -> dict:
    try:
        out = {
            "date": dt.date.fromisoformat(str(row["date"]).strip()).isoformat(),
            "symbol": str(row["symbol"]).strip().upper(),
            "side": str(row["side"]).strip().lower(),
            "setup": str(row.get("setup") or "unlabeled").strip() or "unlabeled",
            "entry": float(row["entry"]),
            "stop": float(row["stop"]),
            "exit": float(row["exit"]),
            "contracts": int(float(row["contracts"])),
            "notes": str(row.get("notes") or "").strip(),
        }
    except (KeyError, ValueError, TypeError) as exc:
        raise JournalError(f"invalid journal row {row!r}: {exc}") from exc
    if out["side"] not in ("long", "short"):
        raise JournalError(f"side must be long or short, got {out['side']!r}")
    if out["symbol"] not in CONTRACT_POINT_VALUE:
        raise JournalError(
            f"unknown symbol {out['symbol']!r}; known: {', '.join(CONTRACT_POINT_VALUE)}"
        )
    if out["contracts"] < 1:
        raise JournalError("contracts must be >= 1")
    direction = 1 if out["side"] == "long" else -1
    if (out["entry"] - out["stop"]) * direction <= 0:
        raise JournalError("stop must be below entry for longs and above entry for shorts")
    return out


def trade_metrics(row: dict, commission_per_side: float) -> dict:
    t = _parse(row)
    direction = 1 if t["side"] == "long" else -1
    risk_pts = abs(t["entry"] - t["stop"])
    points = (t["exit"] - t["entry"]) * direction
    pv = CONTRACT_POINT_VALUE[t["symbol"]]
    gross = points * pv * t["contracts"]
    commission = 2 * commission_per_side * t["contracts"]
    return {
        **t,
        "points": round(points, 6),
        "r": points / risk_pts,
        "risk_dollars": risk_pts * pv * t["contracts"],
        "gross": round(gross, 6),
        "commission": commission,
        "net": gross - commission,
    }


def append_trade(path: Path, row: dict) -> dict:
    """Validate and append one trade; creates the file with a header if missing."""
    t = _parse(row)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        if new:
            writer.writeheader()
        writer.writerow({k: t[k] for k in FIELDS})
    return t


def load_journal(path: Path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        raise JournalError(f"journal not found: {path}")
    with path.open(newline="", encoding="utf-8") as fh:
        return [_parse(r) for r in csv.DictReader(fh)]


def _stats(metrics: list[dict]) -> dict:
    n = len(metrics)
    if n == 0:
        return {
            "trades": 0,
            "win_rate": None,
            "expectancy_r": None,
            "avg_win_r": None,
            "avg_loss_r": None,
            "profit_factor": None,
            "net": 0.0,
            "max_drawdown": 0.0,
            "max_losing_streak": 0,
        }
    rs = [m["r"] for m in metrics]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    gains = sum(m["net"] for m in metrics if m["net"] > 0)
    pains = -sum(m["net"] for m in metrics if m["net"] < 0)
    equity = peak = dd = 0.0
    streak = worst = 0
    for m in metrics:
        equity += m["net"]
        peak = max(peak, equity)
        dd = max(dd, peak - equity)
        streak = streak + 1 if m["r"] <= 0 else 0
        worst = max(worst, streak)
    return {
        "trades": n,
        "win_rate": len(wins) / n,
        "expectancy_r": sum(rs) / n,
        "avg_win_r": sum(wins) / len(wins) if wins else None,
        "avg_loss_r": -sum(losses) / len(losses) if losses else None,
        "profit_factor": (gains / pains) if pains > 0 else None,
        "net": sum(m["net"] for m in metrics),
        "max_drawdown": dd,
        "max_losing_streak": worst,
    }


def summarize(trades: list[dict], commission_per_side: float) -> dict:
    metrics = [trade_metrics(t, commission_per_side) for t in trades]
    by_setup: dict[str, list[dict]] = {}
    for m in metrics:
        by_setup.setdefault(m["setup"], []).append(m)
    return {
        "overall": _stats(metrics),
        "by_setup": {k: _stats(v) for k, v in sorted(by_setup.items())},
        "first_date": min((m["date"] for m in metrics), default=None),
        "last_date": max((m["date"] for m in metrics), default=None),
    }


def r_by_day(trades: list[dict]) -> list[list[float]]:
    """R multiples grouped by date (dates ascending, journal order within a day)."""
    days: dict[str, list[float]] = {}
    for t in trades:
        m = trade_metrics(t, 0.0)
        days.setdefault(m["date"], []).append(m["r"])
    return [days[d] for d in sorted(days)]
