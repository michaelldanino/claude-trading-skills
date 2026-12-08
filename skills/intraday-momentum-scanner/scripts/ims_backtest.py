"""Historical replay of the scanner rules with a simple, conservative trade model.

Replay: for every session and every completed 5-minute bar, run the same
``evaluate_symbol`` the live scanner uses (only the latest bar, fresh cross),
then apply the same daily alert limits.

Trade model (long only, flat by the close):
- Entry at the NEXT bar's open plus slippage. Skipped if that open is at or
  below the stop, or if there is no next bar.
- Exit at the stop or the target (``target_r`` x initial risk). If a bar
  touches both, the stop is assumed to fill first. A gap through the stop
  fills at the bar open.
- Otherwise exit at the last regular-session bar's close.
- Slippage (bps) on both sides and per-share commission on both sides.
Results are in R (multiples of the planned risk per share).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from ims_core import ET, ScannerConfig, evaluate_symbol, market_above_vwap, session_bars


@dataclass
class TradeModel:
    target_r: float = 2.0
    slippage_bps: float = 5.0
    commission_per_share: float = 0.005
    max_alerts: int = 10
    max_per_symbol: int = 2
    no_new_after: time = time(15, 30)
    no_new_before: time | None = None


def group_sessions(intraday: list[dict]) -> dict[date, list[dict]]:
    days: dict[date, list[dict]] = defaultdict(list)
    for b in intraday:
        days[b["t"].astimezone(ET).date()].append(b)
    return {d: session_bars(bars, d) for d, bars in sorted(days.items())}


def simulate_trade(signal: dict, after: list[dict], model: TradeModel) -> dict | None:
    """Simulate one long trade on the bars after the signal bar (same session)."""
    if not after:
        return None
    slip = model.slippage_bps / 10_000
    entry = after[0]["o"] * (1 + slip) + model.commission_per_share
    stop = signal["stop"]
    if after[0]["o"] <= stop:
        return None
    risk = entry - stop
    target = entry + model.target_r * risk
    exit_price, reason, exit_time = None, "close", after[-1]["t"]
    for b in after:
        if b["o"] <= stop:
            exit_price, reason, exit_time = b["o"], "stop_gap", b["t"]
            break
        if b["l"] <= stop:
            exit_price, reason, exit_time = stop, "stop", b["t"]
            break
        if b["h"] >= target:
            exit_price, reason, exit_time = max(target, b["o"]), "target", b["t"]
            break
    if exit_price is None:
        exit_price = after[-1]["c"]
    net_exit = exit_price * (1 - slip) - model.commission_per_share
    return {
        "symbol": signal["symbol"],
        "setup": signal["setup"],
        "signal_time": signal["bar_time"],
        "entry_time": after[0]["t"].isoformat(),
        "exit_time": exit_time.isoformat(),
        "entry": round(entry, 4),
        "stop": stop,
        "target": round(target, 4),
        "exit": round(net_exit, 4),
        "exit_reason": reason,
        "r": round((net_exit - entry) / risk, 3),
        "rvol": signal["rvol"],
    }


def replay(
    data: dict,
    cfg: ScannerConfig,
    model: TradeModel,
    market_symbol: str | None = None,
    start: date | None = None,
    end: date | None = None,
) -> list[dict]:
    """Replay every session in ``data`` and return the simulated trades."""
    sessions = {sym: group_sessions(body["intraday"]) for sym, body in data.items()}
    all_days = sorted({d for s in sessions.values() for d in s})
    width = timedelta(minutes=cfg.bar_minutes)
    trades: list[dict] = []
    for day in all_days:
        if (start and day < start) or (end and day > end):
            continue
        day_signals: list[tuple[datetime, dict, list[dict]]] = []
        for sym, by_day in sessions.items():
            if sym == market_symbol or day not in by_day:
                continue
            bars = by_day[day]
            daily = data[sym]["daily"]
            for i in range(len(bars)):
                now = bars[i]["t"] + width + timedelta(seconds=1)
                res = evaluate_symbol(sym, daily, bars[: i + 1], now, cfg)
                for sig in res["signals"]:
                    day_signals.append((now, sig, bars[i + 1 :]))

        market_bars = sessions.get(market_symbol, {}).get(day, []) if market_symbol else []
        alerts = 0
        per_symbol: dict[str, int] = defaultdict(int)
        seen: set[str] = set()
        for now, sig, after in sorted(day_signals, key=lambda x: (x[0], -x[1]["rvol"])):
            key = f"{sig['symbol']}:{sig['setup']}"
            t = now.astimezone(ET).time()
            if t >= model.no_new_after or key in seen:
                continue
            if model.no_new_before and t < model.no_new_before:
                continue
            if alerts >= model.max_alerts or per_symbol[sig["symbol"]] >= model.max_per_symbol:
                continue
            if market_symbol:
                upto = [b for b in market_bars if b["t"] + width <= now]
                daily_m = data.get(market_symbol, {}).get("daily", [])
                if not market_above_vwap(daily_m, upto, now, cfg):
                    continue
            trade = simulate_trade(sig, after, model)
            seen.add(key)
            alerts += 1
            per_symbol[sig["symbol"]] += 1
            if trade:
                trades.append(trade)
    return trades


def _max_drawdown(rs: list[float]) -> float:
    peak = equity = dd = 0.0
    for r in rs:
        equity += r
        peak = max(peak, equity)
        dd = min(dd, equity - peak)
    return round(dd, 2)


def summarize_trades(trades: list[dict]) -> dict:
    def stats(group: list[dict]) -> dict:
        rs = [t["r"] for t in group]
        wins = [r for r in rs if r > 0]
        losses = [r for r in rs if r <= 0]
        gross_loss = -sum(losses)
        return {
            "trades": len(rs),
            "win_rate": round(len(wins) / len(rs), 3) if rs else None,
            "avg_win_r": round(sum(wins) / len(wins), 3) if wins else None,
            "avg_loss_r": round(sum(losses) / len(losses), 3) if losses else None,
            "expectancy_r": round(sum(rs) / len(rs), 3) if rs else None,
            "total_r": round(sum(rs), 2),
            "profit_factor": round(sum(wins) / gross_loss, 2) if gross_loss > 0 else None,
            "max_drawdown_r": _max_drawdown(rs),
        }

    ordered = sorted(trades, key=lambda t: t["entry_time"])
    by_setup = defaultdict(list)
    by_hour = defaultdict(list)
    for t in ordered:
        by_setup[t["setup"]].append(t)
        by_hour[t["signal_time"][11:13]].append(t)
    exits = defaultdict(int)
    for t in ordered:
        exits[t["exit_reason"]] += 1
    return {
        "overall": stats(ordered),
        "by_setup": {k: stats(v) for k, v in sorted(by_setup.items())},
        "by_hour_et": {k: stats(v) for k, v in sorted(by_hour.items())},
        "exit_reasons": dict(sorted(exits.items())),
    }


def verdict(summary: dict, min_trades: int = 30) -> str:
    o = summary["overall"]
    if o["trades"] < min_trades:
        return f"INSUFFICIENT_SAMPLE: {o['trades']} trades (< {min_trades}); no conclusion"
    pf = o["profit_factor"] if o["profit_factor"] is not None else float("inf")
    if o["expectancy_r"] is not None and o["expectancy_r"] > 0.1 and pf > 1.2:
        return (
            "PROMISING: positive expectancy after costs; confirm out-of-sample and in paper trading"
        )
    if o["expectancy_r"] is not None and o["expectancy_r"] > 0:
        return "MARGINAL: barely positive after costs; likely not robust"
    return "NO_EDGE: non-positive expectancy after costs on this sample"
