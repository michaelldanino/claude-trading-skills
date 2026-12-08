#!/usr/bin/env python3
"""Backtest the intraday momentum scanner rules on historical 5-minute bars.

Replays every session bar by bar with the exact live rules and alert limits,
simulates next-bar-open entries with stop / target / end-of-day exits, costs
included, and reports expectancy in R by setup and by hour.

Examples:
  # Free Yahoo data (last ~60 days of 5-minute bars)
  python3 backtest_scanner.py --watchlist ../assets/watchlist_example.txt --days 59

  # IBKR (TWS running), 120 days, with the SPY VWAP market filter
  python3 backtest_scanner.py --provider ibkr --watchlist my.txt --days 120 --market-filter SPY

  # Offline fixture
  python3 backtest_scanner.py --provider fixture --fixture history.json --symbols AAA
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ims_backtest import TradeModel, replay, summarize_trades, verdict  # noqa: E402
from ims_core import ET, SETUPS, ScannerConfig  # noqa: E402
from ims_providers import (  # noqa: E402
    FixtureProvider,
    IBKRProvider,
    MissingDependency,
    ProviderError,
    YFinanceProvider,
)

REQUIREMENTS_HINT = (
    "install it with: pip install -r skills/intraday-momentum-scanner/requirements.txt"
)


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--provider", choices=["yfinance", "ibkr", "fixture"], default="yfinance")
    p.add_argument("--fixture")
    p.add_argument("--symbols")
    p.add_argument("--watchlist")
    p.add_argument("--days", type=int, default=59, help="calendar days of 5-minute history")
    p.add_argument("--start", type=date.fromisoformat, help="first session to test (YYYY-MM-DD)")
    p.add_argument("--end", type=date.fromisoformat, help="last session to test (YYYY-MM-DD)")
    p.add_argument("--setups", default=",".join(SETUPS))
    p.add_argument("--or-minutes", type=int, default=15)
    p.add_argument("--min-rvol", type=float, default=1.5)
    p.add_argument("--min-price", type=float, default=5.0)
    p.add_argument("--max-price", type=float, default=1000.0)
    p.add_argument("--min-avg-volume", type=float, default=1_000_000)
    p.add_argument("--max-stop-atr", type=float, default=0.6)
    p.add_argument("--target-r", type=float, default=2.0)
    p.add_argument("--slippage-bps", type=float, default=5.0)
    p.add_argument("--commission-per-share", type=float, default=0.005)
    p.add_argument("--max-alerts", type=int, default=10)
    p.add_argument("--max-per-symbol", type=int, default=2)
    p.add_argument("--no-new-after", default="15:30")
    p.add_argument("--no-new-before", help="ET time before which signals are ignored (e.g. 10:00)")
    p.add_argument("--market-filter", metavar="SYMBOL")
    p.add_argument("--min-trades", type=int, default=30)
    p.add_argument("--output-dir", default="reports")
    p.add_argument("--ibkr-host", default="127.0.0.1")
    p.add_argument("--ibkr-port", type=int, default=7497)
    p.add_argument("--ibkr-client-id", type=int, default=18)
    return p.parse_args(argv)


def _symbols(args) -> list[str]:
    syms = [s.strip().upper() for s in (args.symbols or "").split(",") if s.strip()]
    if args.watchlist:
        for line in Path(args.watchlist).read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip().upper()
            if line:
                syms.append(line)
    return list(dict.fromkeys(syms))


def _fmt(v, pct=False):
    if v is None:
        return "-"
    return f"{v * 100:.1f}%" if pct else f"{v}"


def write_report(out_dir: Path, result: dict) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = f"{result['first_session']}_{result['last_session']}"
    json_path = out_dir / f"intraday_backtest_{stamp}.json"
    md_path = out_dir / f"intraday_backtest_{stamp}.md"
    json_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")

    s = result["summary"]
    head = "| Group | Trades | Win rate | Avg win R | Avg loss R | Expectancy R | Total R | PF | Max DD R |"
    sep = "|---|---|---|---|---|---|---|---|---|"

    def row(name, st):
        return (
            f"| {name} | {st['trades']} | {_fmt(st['win_rate'], True)} | {_fmt(st['avg_win_r'])} "
            f"| {_fmt(st['avg_loss_r'])} | {_fmt(st['expectancy_r'])} | {st['total_r']} "
            f"| {_fmt(st['profit_factor'])} | {st['max_drawdown_r']} |"
        )

    lines = [
        f"# Intraday Scanner Backtest — {result['first_session']} to {result['last_session']}",
        "",
        f"Generated {result['generated_at']} · provider `{result['provider']}` · "
        f"{result['symbols']} symbols · {result['sessions']} sessions",
        "",
        f"**Verdict:** {result['verdict']}",
        "",
        "## Overall and by setup",
        "",
        head,
        sep,
        row("All", s["overall"]),
        *[row(k, v) for k, v in s["by_setup"].items()],
        "",
        "## By signal hour (ET)",
        "",
        head,
        sep,
        *[row(f"{k}:00", v) for k, v in s["by_hour_et"].items()],
        "",
        f"Exit reasons: {', '.join(f'{k} {v}' for k, v in s['exit_reasons'].items()) or '-'}",
        "",
        "## Assumptions",
        "",
        *[f"- {a}" for a in result["assumptions"]],
        "",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        symbols = _symbols(args)
        setups = tuple(s.strip() for s in args.setups.split(",") if s.strip())
        if set(setups) - set(SETUPS):
            raise ValueError(f"unknown setups: {set(setups) - set(SETUPS)}")
        cutoff = time.fromisoformat(args.no_new_after)
        start_time = time.fromisoformat(args.no_new_before) if args.no_new_before else None
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if not symbols:
        print("Error: no symbols given (use --symbols or --watchlist)", file=sys.stderr)
        return 1

    cfg = ScannerConfig(
        or_minutes=args.or_minutes,
        min_rvol=args.min_rvol,
        min_price=args.min_price,
        max_price=args.max_price,
        min_avg_volume=args.min_avg_volume,
        max_stop_atr=args.max_stop_atr,
        setups=setups,
    )
    model = TradeModel(
        target_r=args.target_r,
        slippage_bps=args.slippage_bps,
        commission_per_share=args.commission_per_share,
        max_alerts=args.max_alerts,
        max_per_symbol=args.max_per_symbol,
        no_new_after=cutoff,
        no_new_before=start_time,
    )
    try:
        if args.provider == "fixture":
            if not args.fixture:
                raise ValueError("--fixture is required with --provider fixture")
            provider = FixtureProvider(Path(args.fixture))
        elif args.provider == "ibkr":
            provider = IBKRProvider(args.ibkr_host, args.ibkr_port, args.ibkr_client_id)
        else:
            provider = YFinanceProvider()
    except MissingDependency as exc:
        print(f"Error: {exc}; {REQUIREMENTS_HINT}", file=sys.stderr)
        return 2
    except (ProviderError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    try:
        fetch = symbols + [args.market_filter] if args.market_filter else symbols
        print(f"Fetching {args.days} days of history for {len(fetch)} symbols...", file=sys.stderr)
        data = provider.fetch_history(list(dict.fromkeys(fetch)), args.days)
    except ProviderError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        if hasattr(provider, "close"):
            provider.close()

    if args.market_filter and args.market_filter not in data:
        print(f"Error: no history for market filter {args.market_filter}", file=sys.stderr)
        return 1
    sessions = sorted(
        {b["t"].astimezone(ET).date() for sym, body in data.items() for b in body["intraday"]}
    )
    sessions = [
        d
        for d in sessions
        if (not args.start or d >= args.start) and (not args.end or d <= args.end)
    ]
    if not sessions:
        print("Error: no intraday history in the requested range", file=sys.stderr)
        return 1

    trades = replay(data, cfg, model, args.market_filter, args.start, args.end)
    summary = summarize_trades(trades)
    result = {
        "generated_at": datetime.now(ET).isoformat(timespec="seconds"),
        "provider": provider.name,
        "symbols": len([s for s in symbols if s in data]),
        "sessions": len(sessions),
        "first_session": sessions[0].isoformat(),
        "last_session": sessions[-1].isoformat(),
        "verdict": verdict(summary, args.min_trades),
        "summary": summary,
        "parameters": {
            k: v for k, v in vars(args).items() if k not in {"fixture", "ibkr_host", "watchlist"}
        },
        "assumptions": [
            "Entry at the next 5-minute bar open after the signal bar, plus slippage and commission.",
            f"Exit at stop, at {args.target_r}R target, or at the last regular-session close; "
            "a bar touching both stop and target counts as a stop.",
            f"Costs: {args.slippage_bps} bps slippage per side, ${args.commission_per_share}/share per side.",
            "Same alert limits as the live scanner (once per symbol/setup per day, daily caps, cutoff).",
            "The watchlist is chosen today (survivorship bias); no morning posture gate is applied.",
            "Past results on a short window do not predict future results.",
        ],
        "trades": trades,
    }
    json_path, md_path = write_report(Path(args.output_dir), result)
    o = summary["overall"]
    print(
        f"{o['trades']} trades · win rate {_fmt(o['win_rate'], True)} · expectancy {_fmt(o['expectancy_r'])}R "
        f"· total {o['total_r']}R · PF {_fmt(o['profit_factor'])}\n{result['verdict']}\n"
        f"Report: {md_path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
