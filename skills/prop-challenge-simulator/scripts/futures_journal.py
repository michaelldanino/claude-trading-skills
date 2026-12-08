#!/usr/bin/env python3
"""Futures trade journal for simulator or prop-evaluation practice.

Each trade is one CSV row (date, symbol, side, setup, entry, stop, exit,
contracts, notes). Metrics are derived: points, R multiple (vs the planned
stop), gross and net dollars after round-trip commission.

Examples:
  python3 futures_journal.py add --date 2026-12-08 --symbol MNQ --side long \
      --setup absorption --entry 21000 --stop 20990 --exit 21022 --contracts 1
  python3 futures_journal.py summary --output-dir reports/
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fj_core import JournalError, append_trade, load_journal, summarize, trade_metrics  # noqa: E402

DEFAULT_JOURNAL = "state/futures_journal.csv"


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--journal", default=DEFAULT_JOURNAL, help="CSV journal path")
    p.add_argument(
        "--commission-per-side",
        type=float,
        default=0.62,
        help="all-in commission per contract per side (default 0.62, about IBKR micro index)",
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="append one closed trade")
    a.add_argument("--date", required=True, help="YYYY-MM-DD")
    a.add_argument("--symbol", default="MNQ")
    a.add_argument("--side", required=True, choices=["long", "short"])
    a.add_argument("--setup", default="unlabeled", help="pattern name, e.g. absorption")
    a.add_argument("--entry", required=True, type=float)
    a.add_argument("--stop", required=True, type=float, help="planned stop at entry time")
    a.add_argument("--exit", required=True, type=float)
    a.add_argument("--contracts", type=int, default=1)
    a.add_argument("--notes", default="")
    s = sub.add_parser("summary", help="statistics overall and by setup")
    s.add_argument("--from", dest="date_from", help="first date (YYYY-MM-DD)")
    s.add_argument("--to", dest="date_to", help="last date (YYYY-MM-DD)")
    s.add_argument("--output-dir", default="reports")
    return p.parse_args(argv)


def _fmt(v, pct=False, digits=2):
    if v is None:
        return "-"
    return f"{v * 100:.1f}%" if pct else f"{v:,.{digits}f}"


def render_markdown(summary: dict, journal: str) -> str:
    o = summary["overall"]
    lines = [
        "# Futures Journal Summary",
        "",
        f"Journal: `{journal}`  ",
        f"Period: {summary['first_date']} to {summary['last_date']}",
        "",
        "| Scope | Trades | Win rate | Expectancy (R) | Avg win (R) | Avg loss (R) "
        "| Profit factor | Net $ | Max DD $ | Max losing streak |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    def row(name, st):
        return (
            f"| {name} | {st['trades']} | {_fmt(st['win_rate'], pct=True)} "
            f"| {_fmt(st['expectancy_r'], digits=3)} | {_fmt(st['avg_win_r'])} "
            f"| {_fmt(st['avg_loss_r'])} | {_fmt(st['profit_factor'])} | {_fmt(st['net'])} "
            f"| {_fmt(st['max_drawdown'])} | {st['max_losing_streak']} |"
        )

    lines.append(row("**All**", o))
    for name, st in summary["by_setup"].items():
        lines.append(row(name, st))
    lines += [
        "",
        "R is measured against the planned stop. Net $ is after round-trip commission.",
    ]
    if o["trades"] < 100:
        lines.append(
            f"Only {o['trades']} trades: too few to judge an edge. Aim for 100-200+ per setup."
        )
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        if args.cmd == "add":
            t = append_trade(
                Path(args.journal),
                {
                    "date": args.date,
                    "symbol": args.symbol,
                    "side": args.side,
                    "setup": args.setup,
                    "entry": args.entry,
                    "stop": args.stop,
                    "exit": args.exit,
                    "contracts": args.contracts,
                    "notes": args.notes,
                },
            )
            m = trade_metrics(t, args.commission_per_side)
            print(
                f"Logged {m['date']} {m['symbol']} {m['side']} {m['setup']}: "
                f"{m['points']:+g} pts, {m['r']:+.2f}R, net ${m['net']:+,.2f}"
            )
            return 0

        trades = load_journal(Path(args.journal))
        if args.date_from:
            trades = [t for t in trades if t["date"] >= args.date_from]
        if args.date_to:
            trades = [t for t in trades if t["date"] <= args.date_to]
        summary = summarize(trades, args.commission_per_side)
    except JournalError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if not trades:
        print("Error: no trades in the selected range", file=sys.stderr)
        return 1
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"futures_journal_summary_{summary['last_date']}"
    summary["commission_per_side"] = args.commission_per_side
    (out / f"{stem}.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    md = render_markdown(summary, args.journal)
    (out / f"{stem}.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"Saved {out / stem}.json and .md", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
