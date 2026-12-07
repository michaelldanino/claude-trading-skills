"""Market gate: read the morning exposure-coach posture and tighten scanner limits.

Posture mapping (applied once per run):

- ``NEW_ENTRY_ALLOWED``: unchanged; if ``exposure_ceiling_pct`` < 50 the daily
  alert cap is halved.
- ``REDUCE_ONLY``: at most 3 alerts, RVOL floor at least 2.0, risk per trade halved.
- ``CASH_PRIORITY``: every signal is suppressed (still logged in the report).

A posture older than ``max_age_days`` is reported as stale and ignored.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from pathlib import Path

RECOMMENDATIONS = ("NEW_ENTRY_ALLOWED", "REDUCE_ONLY", "CASH_PRIORITY")


class GateError(ValueError):
    pass


def resolve_posture_path(arg: str | None, reports_dir: Path) -> Path | None:
    """``auto`` picks the newest ``exposure_posture_*.json`` in ``reports_dir``."""
    if not arg:
        return None
    if arg != "auto":
        return Path(arg)
    candidates = sorted(Path(reports_dir).glob("exposure_posture_*.json"))
    return candidates[-1] if candidates else None


def load_posture(path: Path, now: datetime, max_age_days: int = 4) -> dict:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GateError(f"cannot read posture file {path}: {exc}") from exc
    rec = raw.get("recommendation")
    if rec not in RECOMMENDATIONS:
        raise GateError(f"posture file {path} has unknown recommendation {rec!r}")
    try:
        generated = datetime.fromisoformat(str(raw["generated_at"]).replace("Z", "+00:00"))
        if generated.tzinfo is None:
            raise ValueError("generated_at has no timezone")
    except (KeyError, ValueError) as exc:
        raise GateError(f"posture file {path} has no valid generated_at: {exc}") from exc
    return {
        "source": str(path),
        "recommendation": rec,
        "exposure_ceiling_pct": raw.get("exposure_ceiling_pct"),
        "confidence": raw.get("confidence"),
        "generated_at": generated.isoformat(),
        "stale": now - generated > timedelta(days=max_age_days),
    }


def gate_limits(posture: dict | None, max_alerts: int, min_rvol: float, risk_pct: float) -> dict:
    out = {
        "mode": "none",
        "recommendation": None,
        "max_alerts": max_alerts,
        "min_rvol": min_rvol,
        "risk_pct": risk_pct,
        "block_reason": None,
    }
    if posture is None:
        return out
    out["recommendation"] = posture["recommendation"]
    if posture["stale"]:
        out["mode"] = "stale_ignored"
        return out
    out["mode"] = "applied"
    rec = posture["recommendation"]
    ceiling = posture.get("exposure_ceiling_pct")
    if rec == "CASH_PRIORITY":
        out["block_reason"] = "market posture CASH_PRIORITY"
    elif rec == "REDUCE_ONLY":
        out["max_alerts"] = min(max_alerts, 3)
        out["min_rvol"] = max(min_rvol, 2.0)
        out["risk_pct"] = risk_pct / 2
    elif isinstance(ceiling, (int, float)) and ceiling < 50:
        out["max_alerts"] = math.ceil(max_alerts / 2)
    return out
