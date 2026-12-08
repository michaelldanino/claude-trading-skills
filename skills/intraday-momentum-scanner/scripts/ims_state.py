"""Per-day alert ledger: de-duplication and daily alert caps."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime, time
from pathlib import Path


class AlertLedger:
    def __init__(self, state_dir: Path, session_date: date):
        self.path = Path(state_dir) / f"alerts_{session_date.isoformat()}.json"
        self.alerts: list[dict] = []
        if self.path.exists():
            self.alerts = json.loads(self.path.read_text(encoding="utf-8")).get("alerts", [])

    def keys(self) -> set[str]:
        return {f"{a['symbol']}:{a['setup']}" for a in self.alerts}

    def admit(
        self,
        signals: list[dict],
        now: datetime,
        max_alerts: int,
        max_per_symbol: int,
        no_new_after: time,
        no_new_before: time | None = None,
    ) -> tuple[list[dict], list[dict]]:
        """Split signals into (admitted, suppressed). Admitted ones are recorded."""
        admitted, suppressed = [], []
        seen = self.keys()
        per_symbol: dict[str, int] = {}
        for a in self.alerts:
            per_symbol[a["symbol"]] = per_symbol.get(a["symbol"], 0) + 1
        for s in sorted(signals, key=lambda s: -s["rvol"]):
            key = f"{s['symbol']}:{s['setup']}"
            reason = None
            if no_new_before and now.time() < no_new_before:
                reason = f"before no-new-alerts start {no_new_before.strftime('%H:%M')} ET"
            elif now.time() >= no_new_after:
                reason = f"after no-new-alerts cutoff {no_new_after.strftime('%H:%M')} ET"
            elif key in seen:
                reason = "already alerted today"
            elif len(self.alerts) >= max_alerts:
                reason = f"daily alert cap {max_alerts} reached"
            elif per_symbol.get(s["symbol"], 0) >= max_per_symbol:
                reason = f"per-symbol cap {max_per_symbol} reached"
            if reason:
                suppressed.append({**s, "suppressed_reason": reason})
                continue
            record = {**s, "alerted_at": now.isoformat()}
            self.alerts.append(record)
            seen.add(key)
            per_symbol[s["symbol"]] = per_symbol.get(s["symbol"], 0) + 1
            admitted.append(record)
        return admitted, suppressed

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"alerts": self.alerts}, fh, indent=2)
        os.replace(tmp, self.path)
