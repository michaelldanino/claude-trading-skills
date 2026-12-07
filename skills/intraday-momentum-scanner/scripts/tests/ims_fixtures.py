"""Synthetic bar builders shared by the scanner tests."""

from datetime import date, datetime, timedelta

from ims_core import ET

SESSION = date(2026, 12, 7)  # a Monday


def daily_bars(n=25, close=100.0, rng=3.0, volume=2_000_000, prev_high=None):
    bars = []
    d = SESSION - timedelta(days=2 * n + 5)
    while len(bars) < n:
        d += timedelta(days=1)
        if d.weekday() >= 5 or d >= SESSION:
            continue
        bars.append(
            {
                "d": d,
                "o": close,
                "h": close + rng / 2,
                "l": close - rng / 2,
                "c": close,
                "v": volume,
            }
        )
    if prev_high is not None:
        bars[-1]["h"] = prev_high
    return bars


def at(hh, mm, ss=0):
    return datetime(SESSION.year, SESSION.month, SESSION.day, hh, mm, ss, tzinfo=ET)


def intraday(rows, start=(9, 30)):
    """rows: list of (o, h, l, c, v) for consecutive 5-minute bars from 09:30."""
    t0 = at(*start)
    return [
        {"t": t0 + timedelta(minutes=5 * i), "o": o, "h": h, "l": lo, "c": c, "v": v}
        for i, (o, h, lo, c, v) in enumerate(rows)
    ]


OPENING_RANGE = [
    (100.2, 100.8, 100.0, 100.6, 60_000),
    (100.6, 101.0, 100.3, 100.7, 60_000),
    (100.7, 100.9, 100.4, 100.8, 60_000),
]


def orb_breakout(volume=60_000):
    return intraday(
        OPENING_RANGE
        + [(100.8, 100.95, 100.6, 100.8, volume), (100.8, 101.6, 100.7, 101.5, volume)]
    )
