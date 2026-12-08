#!/usr/bin/env python3
"""Intraday momentum scanner for US stocks — alert only, never places orders.

Scans a watchlist on completed 5-minute regular-session bars for three long
setups (opening-range breakout, high-of-day breakout, VWAP reclaim), applies
volume / stop-width / daily-cap guards, writes a daily report and optionally
sends Telegram alerts.

Examples:
  # Offline replay of a fixture at a given time
  python3 intraday_scanner.py --provider fixture --fixture snap.json --now 2026-12-07T10:05:00-05:00

  # Free Yahoo data, one scan
  python3 intraday_scanner.py --watchlist ../assets/watchlist_example.txt

  # IBKR (TWS paper port 7497) every 60 s until the close, Telegram in Hebrew
  python3 intraday_scanner.py --provider ibkr --watchlist my.txt --loop --telegram --lang he
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time as _time
from datetime import datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ims_core import (  # noqa: E402
    ET,
    SESSION_CLOSE,
    SESSION_OPEN,
    SETUPS,
    ScannerConfig,
    evaluate_symbol,
    market_above_vwap,
)
from ims_gate import GateError, gate_limits, load_posture, resolve_posture_path  # noqa: E402
from ims_notify import format_alert, send_telegram  # noqa: E402
from ims_providers import (  # noqa: E402
    FixtureProvider,
    IBKRProvider,
    MissingDependency,
    ProviderError,
    YFinanceProvider,
)
from ims_state import AlertLedger  # noqa: E402

REQUIREMENTS_HINT = (
    "install it with: pip install -r skills/intraday-momentum-scanner/requirements.txt"
)


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--provider", choices=["yfinance", "ibkr", "fixture"], default="yfinance")
    p.add_argument("--fixture", help="fixture JSON (provider=fixture)")
    p.add_argument("--symbols", help="comma-separated tickers")
    p.add_argument("--watchlist", help="text file, one ticker per line (# comments allowed)")
    p.add_argument(
        "--now", help="ISO timestamp to evaluate at (replay / fixture); default: wall clock"
    )
    p.add_argument(
        "--loop", action="store_true", help="keep scanning until the regular-session close"
    )
    p.add_argument("--interval", type=int, default=60, help="seconds between scans in --loop mode")
    p.add_argument("--setups", default=",".join(SETUPS), help=f"subset of {','.join(SETUPS)}")
    p.add_argument("--or-minutes", type=int, default=15)
    p.add_argument("--min-rvol", type=float, default=1.5)
    p.add_argument("--min-price", type=float, default=5.0)
    p.add_argument("--max-price", type=float, default=1000.0)
    p.add_argument("--min-avg-volume", type=float, default=1_000_000)
    p.add_argument(
        "--max-stop-atr", type=float, default=0.6, help="reject stops wider than this x daily ATR"
    )
    p.add_argument("--account-size", type=float, help="enables share sizing")
    p.add_argument(
        "--risk-pct", type=float, default=0.5, help="account %% risked per trade for sizing"
    )
    p.add_argument("--max-position-pct", type=float, default=25.0)
    p.add_argument("--max-alerts", type=int, default=10, help="max alerts per day")
    p.add_argument("--max-per-symbol", type=int, default=2, help="max alerts per symbol per day")
    p.add_argument(
        "--no-new-after", default="15:30", help="ET time after which no new alerts are sent"
    )
    p.add_argument(
        "--posture",
        help="exposure-coach posture JSON, or 'auto' for the newest reports/exposure_posture_*.json",
    )
    p.add_argument("--posture-max-age-days", type=int, default=4)
    p.add_argument(
        "--market-filter",
        metavar="SYMBOL",
        help="suppress alerts while SYMBOL (e.g. SPY) is below its session VWAP",
    )
    p.add_argument("--no-new-before", help="ET time before which no alerts are sent (e.g. 10:00)")
    p.add_argument("--state-dir", default="state/intraday_scanner")
    p.add_argument("--output-dir", default="reports")
    p.add_argument(
        "--telegram", action="store_true", help="send alerts (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)"
    )
    p.add_argument("--lang", choices=["en", "he"], default="en", help="Telegram message language")
    p.add_argument("--ibkr-host", default="127.0.0.1")
    p.add_argument(
        "--ibkr-port",
        type=int,
        default=7497,
        help="7497 TWS paper, 7496 TWS live, 4002/4001 Gateway",
    )
    p.add_argument("--ibkr-client-id", type=int, default=17)
    return p.parse_args(argv)


def load_symbols(args) -> list[str]:
    syms: list[str] = []
    if args.symbols:
        syms += [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    if args.watchlist:
        for line in Path(args.watchlist).read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip().upper()
            if line:
                syms.append(line)
    return list(dict.fromkeys(syms))


def build_config(args) -> ScannerConfig:
    setups = tuple(s.strip() for s in args.setups.split(",") if s.strip())
    unknown = set(setups) - set(SETUPS)
    if unknown:
        raise ValueError(f"unknown setups: {', '.join(sorted(unknown))}")
    return ScannerConfig(
        or_minutes=args.or_minutes,
        min_rvol=args.min_rvol,
        min_price=args.min_price,
        max_price=args.max_price,
        min_avg_volume=args.min_avg_volume,
        max_stop_atr=args.max_stop_atr,
        setups=setups,
        account_size=args.account_size,
        risk_pct=args.risk_pct,
        max_position_pct=args.max_position_pct,
    )


def make_provider(args):
    if args.provider == "fixture":
        if not args.fixture:
            raise ValueError("--fixture is required with --provider fixture")
        return FixtureProvider(Path(args.fixture))
    if args.provider == "ibkr":
        return IBKRProvider(args.ibkr_host, args.ibkr_port, args.ibkr_client_id)
    return YFinanceProvider()


def write_reports(output_dir: Path, now: datetime, scan: dict) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    day = now.date().isoformat()
    json_path = output_dir / f"intraday_scanner_{day}.json"
    history = []
    if json_path.exists():
        history = json.loads(json_path.read_text(encoding="utf-8")).get("scans", [])
    history.append(scan)
    json_path.write_text(json.dumps({"date": day, "scans": history}, indent=2), encoding="utf-8")

    alerts = [a for s in history for a in s["alerts"]]
    lines = [
        f"# Intraday Momentum Scanner — {day}",
        "",
        f"Last scan: {scan['as_of']} · provider `{scan['provider']}` · {len(history)} scans · {len(alerts)} alerts",
        "",
        "Alert only. Nothing here is an order or a recommendation.",
        "",
        "| Time (ET) | Symbol | Setup | Ref | Stop | Risk/sh | 1R | 2R | RVOL | Size |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for a in alerts:
        t = a["targets"] + [None, None]
        size = f"{a['shares']}" if a.get("shares") else "-"
        lines.append(
            f"| {a['bar_time'][11:16]} | {a['symbol']} | {a['setup']} | {a['entry_ref']:.2f} | {a['stop']:.2f} "
            f"| {a['risk_per_share']:.2f} | {t[0]:.2f} | {t[1]:.2f} | {a['rvol']:.1f} | {size} |"
        )
    (output_dir / f"intraday_scanner_{day}.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


def market_block_reason(args, data, cfg, now: datetime) -> str | None:
    sym = args.market_filter
    if not sym:
        return None
    if sym not in data:
        return f"market filter: {sym} data unavailable"
    state = market_above_vwap(data[sym]["daily"], data[sym]["intraday"], now, cfg)
    if state is None:
        return f"market filter: {sym} data unavailable"
    return None if state else f"market filter: {sym} below VWAP"


def scan_once(args, provider, cfg, symbols, now: datetime) -> dict:
    fetch_list = symbols + [args.market_filter] if args.market_filter else symbols
    data = provider.fetch(list(dict.fromkeys(fetch_list)), now)
    results = []
    for sym in symbols:
        if sym not in data:
            results.append(
                {
                    "symbol": sym,
                    "status": "no_data",
                    "reason": "provider returned nothing",
                    "signals": [],
                }
            )
            continue
        results.append(evaluate_symbol(sym, data[sym]["daily"], data[sym]["intraday"], now, cfg))

    signals = [s for r in results for s in r["signals"]]
    gate = getattr(args, "gate", None) or gate_limits(
        None, args.max_alerts, cfg.min_rvol, cfg.risk_pct
    )
    block = gate["block_reason"] or market_block_reason(args, data, cfg, now)
    if block:
        admitted, suppressed = [], [{**s, "suppressed_reason": block} for s in signals]
    else:
        ledger = AlertLedger(Path(args.state_dir), now.date())
        cutoff = time.fromisoformat(args.no_new_after)
        admitted, suppressed = ledger.admit(
            signals,
            now,
            gate["max_alerts"],
            args.max_per_symbol,
            cutoff,
            time.fromisoformat(args.no_new_before) if args.no_new_before else None,
        )
        ledger.save()

    delivery_errors = []
    if args.telegram and admitted:
        token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
        for a in admitted:
            try:
                send_telegram(format_alert(a, args.lang), token, chat)
            except Exception as exc:  # keep scanning even if delivery fails
                delivery_errors.append(f"{a['symbol']}: {exc}")
                print(
                    f"warning: Telegram delivery failed for {a['symbol']}: {exc}", file=sys.stderr
                )

    scan = {
        "as_of": now.isoformat(),
        "provider": provider.name,
        "symbols": len(symbols),
        "alerts": admitted,
        "suppressed": suppressed,
        "delivery_errors": delivery_errors,
        "gate": gate,
        "market_filter": args.market_filter,
        "results": [{k: r[k] for k in ("symbol", "status", "reason")} for r in results],
    }
    write_reports(Path(args.output_dir), now, scan)
    return scan


def summarize(scan: dict) -> str:
    counts: dict[str, int] = {}
    for r in scan["results"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    status = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    head = f"[{scan['as_of'][11:19]} ET] {len(scan['alerts'])} new alert(s); {status}"
    body = [
        f"  ALERT {a['symbol']} {a['setup']} ref {a['entry_ref']:.2f} stop {a['stop']:.2f}"
        for a in scan["alerts"]
    ]
    return "\n".join([head] + body)


def run_loop(args, provider, cfg, symbols) -> None:
    while True:
        now = datetime.now(ET)
        open_dt = datetime.combine(now.date(), SESSION_OPEN, tzinfo=ET)
        close_dt = datetime.combine(now.date(), SESSION_CLOSE, tzinfo=ET)
        if now.weekday() >= 5 or now >= close_dt:
            print("Market closed for today; exiting loop.", file=sys.stderr)
            return
        if now < open_dt + timedelta(minutes=args.or_minutes):
            wait = (open_dt + timedelta(minutes=args.or_minutes, seconds=5) - now).total_seconds()
            print(
                f"Waiting {wait / 60:.0f} min for the opening range to complete...", file=sys.stderr
            )
            _time.sleep(min(wait, 600))
            continue
        try:
            print(summarize(scan_once(args, provider, cfg, symbols, now)), flush=True)
        except ProviderError as exc:
            print(f"warning: scan failed, retrying next interval: {exc}", file=sys.stderr)
        _time.sleep(args.interval)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        symbols = load_symbols(args)
        cfg = build_config(args)
        time.fromisoformat(args.no_new_after)
        if args.no_new_before:
            time.fromisoformat(args.no_new_before)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if not symbols:
        print("Error: no symbols given (use --symbols or --watchlist)", file=sys.stderr)
        return 1
    if args.telegram and not (
        os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")
    ):
        print("Error: --telegram needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID", file=sys.stderr)
        return 1

    try:
        start = datetime.fromisoformat(args.now).astimezone(ET) if args.now else datetime.now(ET)
        posture_path = resolve_posture_path(args.posture, Path(args.output_dir))
        if args.posture == "auto" and posture_path is None:
            print("warning: --posture auto found no exposure_posture_*.json", file=sys.stderr)
        posture = (
            load_posture(posture_path, start, args.posture_max_age_days) if posture_path else None
        )
    except (GateError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    args.gate = gate_limits(posture, args.max_alerts, cfg.min_rvol, cfg.risk_pct)
    if args.gate["mode"] == "stale_ignored":
        print(f"warning: posture {posture['generated_at']} is stale; ignored", file=sys.stderr)
    cfg.min_rvol, cfg.risk_pct = args.gate["min_rvol"], args.gate["risk_pct"]
    if posture:
        print(
            f"Market posture {args.gate['recommendation']} ({args.gate['mode']}): "
            f"max alerts {args.gate['max_alerts']}, min RVOL {cfg.min_rvol}, risk {cfg.risk_pct}%",
            file=sys.stderr,
        )

    try:
        provider = make_provider(args)
    except MissingDependency as exc:
        print(f"Error: {exc}; {REQUIREMENTS_HINT}", file=sys.stderr)
        return 2
    except (ProviderError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    try:
        if args.loop:
            if args.now:
                print("Error: --loop cannot be combined with --now", file=sys.stderr)
                return 1
            run_loop(args, provider, cfg, symbols)
            return 0
        now = datetime.fromisoformat(args.now).astimezone(ET) if args.now else datetime.now(ET)
        scan = scan_once(args, provider, cfg, symbols, now)
        print(summarize(scan))
        return 0
    except ProviderError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        if hasattr(provider, "close"):
            provider.close()


if __name__ == "__main__":
    sys.exit(main())
