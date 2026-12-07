"""Pure, deterministic setup detection for the intraday momentum scanner.

No network, no broker, no clock reads: every function takes its inputs
explicitly so a run can be replayed byte-for-byte from a fixture.

Bars are dicts with keys ``t`` (timezone-aware bar *start*, converted to
America/New_York by the caller), ``o``, ``h``, ``l``, ``c``, ``v``.
Daily bars use ``d`` (a ``datetime.date``) instead of ``t``.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
SESSION_OPEN = time(9, 30)
SESSION_CLOSE = time(16, 0)
SESSION_MINUTES = 390
SETUPS = ("orb", "hod", "vwap_reclaim")


@dataclass
class ScannerConfig:
    bar_minutes: int = 5
    or_minutes: int = 15
    min_rvol: float = 1.5
    min_price: float = 5.0
    max_price: float = 1000.0
    min_avg_volume: float = 1_000_000
    min_close_location: float = 0.5
    max_stop_atr: float = 0.6
    stale_minutes: int = 15
    setups: tuple[str, ...] = SETUPS
    target_r: tuple[float, ...] = (1.0, 2.0)
    account_size: float | None = None
    risk_pct: float = 0.5
    max_position_pct: float = 25.0


@dataclass
class Signal:
    symbol: str
    setup: str
    bar_time: str
    entry_ref: float
    stop: float
    risk_per_share: float
    targets: list[float]
    rvol: float
    vwap: float
    gap_pct: float | None
    change_pct: float | None
    day_high: float
    prev_close: float | None
    or_high: float
    or_low: float
    shares: int | None = None
    position_value: float | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------
# Bar helpers
# --------------------------------------------------------------------------


def to_et(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        raise ValueError("bar timestamps must be timezone-aware")
    return ts.astimezone(ET)


def session_bars(bars: list[dict], session_date: date) -> list[dict]:
    """Regular-session (09:30-16:00 ET) bars of one date, sorted by time."""
    out = []
    for b in bars:
        t = to_et(b["t"])
        if t.date() == session_date and SESSION_OPEN <= t.time() < SESSION_CLOSE:
            out.append({**b, "t": t})
    out.sort(key=lambda b: b["t"])
    return out


def completed_bars(bars: list[dict], now: datetime, bar_minutes: int) -> list[dict]:
    """Drop any bar that has not finished by ``now`` (providers return the live bar)."""
    width = timedelta(minutes=bar_minutes)
    return [b for b in bars if b["t"] + width <= now]


def running_vwap(bars: list[dict]) -> list[float]:
    out, pv, vol = [], 0.0, 0.0
    for b in bars:
        typical = (b["h"] + b["l"] + b["c"]) / 3.0
        pv += typical * b["v"]
        vol += b["v"]
        out.append(pv / vol if vol > 0 else b["c"])
    return out


def atr(daily: list[dict], n: int = 14) -> float | None:
    if len(daily) < n + 1:
        return None
    trs = []
    for prev, cur in zip(daily[-n - 1 : -1], daily[-n:]):
        trs.append(max(cur["h"] - cur["l"], abs(cur["h"] - prev["c"]), abs(cur["l"] - prev["c"])))
    return sum(trs) / n


def daily_context(daily: list[dict], session_date: date) -> dict | None:
    """Context from completed sessions strictly before ``session_date``."""
    prior = sorted((d for d in daily if d["d"] < session_date), key=lambda d: d["d"])
    if len(prior) < 2:
        return None
    last20 = prior[-20:]
    return {
        "prev_close": prior[-1]["c"],
        "prev_high": prior[-1]["h"],
        "avg_volume": sum(d["v"] for d in last20) / len(last20),
        "atr": atr(prior),
        "days": len(prior),
    }


def elapsed_fraction(last_bar_end: datetime) -> float:
    start = datetime.combine(last_bar_end.date(), SESSION_OPEN, tzinfo=ET)
    minutes = (last_bar_end - start).total_seconds() / 60.0
    return min(max(minutes / SESSION_MINUTES, 1e-6), 1.0)


def size_position(entry: float, stop: float, cfg: ScannerConfig) -> tuple[int | None, float | None]:
    if not cfg.account_size or entry <= stop:
        return None, None
    risk_budget = cfg.account_size * cfg.risk_pct / 100.0
    shares = math.floor(risk_budget / (entry - stop))
    cap = math.floor(cfg.account_size * cfg.max_position_pct / 100.0 / entry)
    shares = max(min(shares, cap), 0)
    return shares, round(shares * entry, 2)


# --------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------


def _result(symbol: str, status: str, reason: str = "", signals=None, metrics=None) -> dict:
    return {
        "symbol": symbol,
        "status": status,
        "reason": reason,
        "signals": [s.to_dict() for s in (signals or [])],
        "metrics": metrics or {},
    }


def evaluate_symbol(
    symbol: str,
    daily: list[dict],
    intraday: list[dict],
    now: datetime,
    cfg: ScannerConfig,
) -> dict:
    """Evaluate the latest completed 5-minute bar of ``symbol`` for long setups.

    Only the newest completed bar is tested, and every setup requires a *fresh*
    cross on that bar, so polling once per bar yields at most one alert per event.
    """
    now = to_et(now)
    ctx = daily_context(daily, now.date())
    if ctx is None:
        return _result(symbol, "insufficient_data", "fewer than 2 prior daily bars")

    bars = completed_bars(session_bars(intraday, now.date()), now, cfg.bar_minutes)
    or_bars = max(cfg.or_minutes // cfg.bar_minutes, 1)
    if len(bars) < or_bars + 1:
        return _result(symbol, "waiting", "opening range not complete yet")

    last = bars[-1]
    last_end = last["t"] + timedelta(minutes=cfg.bar_minutes)
    if now - last_end > timedelta(minutes=cfg.stale_minutes):
        return _result(symbol, "stale", f"latest completed bar ended {last_end.isoformat()}")

    price = last["c"]
    if not (cfg.min_price <= price <= cfg.max_price):
        return _result(symbol, "filtered", f"price {price:.2f} outside range")
    if ctx["avg_volume"] < cfg.min_avg_volume:
        return _result(
            symbol, "filtered", f"avg daily volume {ctx['avg_volume']:.0f} below minimum"
        )

    vw = running_vwap(bars)
    cum_vol = sum(b["v"] for b in bars)
    rvol = cum_vol / (ctx["avg_volume"] * elapsed_fraction(last_end))
    or_high = max(b["h"] for b in bars[:or_bars])
    or_low = min(b["l"] for b in bars[:or_bars])
    day_high = max(b["h"] for b in bars)
    prev_close = ctx["prev_close"]
    gap_pct = (bars[0]["o"] / prev_close - 1) * 100 if prev_close else None
    change_pct = (price / prev_close - 1) * 100 if prev_close else None
    rng = last["h"] - last["l"]
    close_loc = (last["c"] - last["l"]) / rng if rng > 0 else 1.0

    metrics = {
        "price": round(price, 4),
        "rvol": round(rvol, 2),
        "vwap": round(vw[-1], 4),
        "or_high": or_high,
        "or_low": or_low,
        "gap_pct": None if gap_pct is None else round(gap_pct, 2),
        "change_pct": None if change_pct is None else round(change_pct, 2),
        "atr": None if ctx["atr"] is None else round(ctx["atr"], 4),
        "bar_time": last["t"].isoformat(),
    }

    i = len(bars) - 1
    prev = bars[i - 1]
    recent_low = min(b["l"] for b in bars[max(i - 2, 0) : i + 1])
    candidates: list[tuple[str, float, list[str]]] = []

    if "orb" in cfg.setups and prev["c"] <= or_high < last["c"]:
        candidates.append(
            ("orb", or_low, [f"closed above {cfg.or_minutes}-min opening range high"])
        )

    prior_high = max(b["h"] for b in bars[:i])
    is_orb = any(c[0] == "orb" for c in candidates)
    if "hod" in cfg.setups and not is_orb and i > or_bars and prev["c"] <= prior_high < last["c"]:
        candidates.append(("hod", recent_low, ["new high of day on a closing basis"]))

    if (
        "vwap_reclaim" in cfg.setups
        and prev["c"] < vw[i - 1]
        and last["c"] > vw[i]
        and prev_close is not None
        and last["c"] > prev_close
    ):
        candidates.append(("vwap_reclaim", recent_low, ["reclaimed VWAP while green on the day"]))

    if not candidates:
        return _result(symbol, "no_signal", metrics=metrics)

    rejections = []
    if last["c"] <= vw[-1]:
        rejections.append("close not above VWAP")
    if rvol < cfg.min_rvol:
        rejections.append(f"RVOL {rvol:.2f} < {cfg.min_rvol}")
    if close_loc < cfg.min_close_location:
        rejections.append(f"weak close (location {close_loc:.2f})")

    signals: list[Signal] = []
    for setup, stop, notes in candidates:
        risk = price - stop
        if rejections:
            continue
        if risk <= 0:
            rejections.append(f"{setup}: stop not below entry")
            continue
        if ctx["atr"] and risk > cfg.max_stop_atr * ctx["atr"]:
            rejections.append(f"{setup}: stop {risk:.2f} wider than {cfg.max_stop_atr} x ATR")
            continue
        if gap_pct is not None and gap_pct >= 3:
            notes = notes + [f"gap up {gap_pct:.1f}%"]
        if price > ctx["prev_high"]:
            notes = notes + ["trading above prior day high"]
        shares, value = size_position(price, stop, cfg)
        signals.append(
            Signal(
                symbol=symbol,
                setup=setup,
                bar_time=last["t"].isoformat(),
                entry_ref=round(price, 4),
                stop=round(stop, 4),
                risk_per_share=round(risk, 4),
                targets=[round(price + r * risk, 4) for r in cfg.target_r],
                rvol=round(rvol, 2),
                vwap=round(vw[-1], 4),
                gap_pct=None if gap_pct is None else round(gap_pct, 2),
                change_pct=None if change_pct is None else round(change_pct, 2),
                day_high=day_high,
                prev_close=prev_close,
                or_high=or_high,
                or_low=or_low,
                shares=shares,
                position_value=value,
                notes=notes,
            )
        )

    if not signals:
        return _result(symbol, "rejected", "; ".join(rejections), metrics=metrics)
    return _result(symbol, "signal", signals=signals, metrics=metrics)


def market_above_vwap(
    daily: list[dict], intraday: list[dict], now: datetime, cfg: ScannerConfig
) -> bool | None:
    """True/False when the index proxy's last completed bar closed above/below VWAP; None if no data."""
    now = to_et(now)
    bars = completed_bars(session_bars(intraday, now.date()), now, cfg.bar_minutes)
    if not bars:
        return None
    last_end = bars[-1]["t"] + timedelta(minutes=cfg.bar_minutes)
    if now - last_end > timedelta(minutes=cfg.stale_minutes):
        return None
    return bars[-1]["c"] > running_vwap(bars)[-1]
