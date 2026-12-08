#!/usr/bin/env python3
"""Monte Carlo odds of passing a futures prop-firm evaluation.

Replays thousands of challenges under the firm's rules (profit target,
static / end-of-day / intraday trailing drawdown, daily loss limit,
consistency rule, minimum days, time limit) using either your own journal's
R multiples or an assumed win rate and payoff, at several position sizes.

Examples:
  # What edge would I need? Assumed 50% winners at 1.5R, MNQ, 20-point stop
  python3 prop_challenge_sim.py --preset example-50k-eod --win-rate 0.5 --avg-win-r 1.5 \
      --symbol MNQ --stop-points 20 --contracts 1,2,3,5

  # From my simulator journal, resampling whole trading days
  python3 prop_challenge_sim.py --preset example-50k-eod --journal state/futures_journal.csv \
      --bootstrap day --symbol MNQ --stop-points 20 --contracts 1,2,3

  # Explicit rules copied from a firm's current terms
  python3 prop_challenge_sim.py --profit-target 3000 --max-drawdown 2000 \
      --drawdown-mode eod_trailing --consistency-pct 50 --fee 49 \
      --win-rate 0.45 --avg-win-r 2 --risk-dollars 100,200,300
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fj_core import (  # noqa: E402
    CONTRACT_POINT_VALUE,
    JournalError,
    load_journal,
    r_by_day,
    trade_metrics,
)
from pcs_core import (  # noqa: E402
    DAILY_LOSS_ACTIONS,
    DRAWDOWN_MODES,
    ChallengeRules,
    bootstrap_day_sampler,
    bootstrap_trade_sampler,
    parametric_sampler,
    rules_dict,
    simulate,
)

PRESETS_PATH = Path(__file__).resolve().parents[1] / "assets" / "rule_presets.json"
RULE_FIELDS = [
    "account_size",
    "profit_target",
    "max_drawdown",
    "drawdown_mode",
    "trail_stop_offset",
    "daily_loss_limit",
    "daily_loss_action",
    "consistency_pct",
    "min_days",
    "max_days",
    "fee",
]


def _opt_float(text: str) -> float | None:
    if str(text).strip().lower() in ("none", "off", ""):
        return None
    return float(text)


def _float_list(text: str) -> list[float]:
    return [float(x) for x in text.split(",") if x.strip()]


def _int_list(text: str) -> list[int]:
    return [int(x) for x in text.split(",") if x.strip()]


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    r = p.add_argument_group("challenge rules (override --preset)")
    r.add_argument("--preset", help=f"rule preset name from {PRESETS_PATH.name}")
    r.add_argument("--account-size", type=float)
    r.add_argument("--profit-target", type=float)
    r.add_argument("--max-drawdown", type=float)
    r.add_argument("--drawdown-mode", choices=DRAWDOWN_MODES)
    r.add_argument(
        "--trail-stop-offset",
        type=_opt_float,
        help="trailing floor stops at account size + this ('none' = keeps trailing)",
    )
    r.add_argument("--daily-loss-limit", type=_opt_float, help="dollars, or 'none'")
    r.add_argument("--daily-loss-action", choices=DAILY_LOSS_ACTIONS)
    r.add_argument("--consistency-pct", type=_opt_float, help="best day max %% of profit")
    r.add_argument("--min-days", type=int)
    r.add_argument("--max-days", type=int, help="trading-day limit (cap when the firm has none)")
    r.add_argument("--fee", type=float, help="cost of one evaluation attempt")

    m = p.add_argument_group("trade outcome model")
    m.add_argument("--journal", help="futures_journal.py CSV to resample")
    m.add_argument("--setup", help="only use journal trades with this setup label")
    m.add_argument("--bootstrap", choices=["day", "trade"], default="day")
    m.add_argument("--win-rate", type=float, help="assumed share of winners (0-1)")
    m.add_argument("--avg-win-r", type=float, default=2.0)
    m.add_argument("--avg-loss-r", type=float, default=1.0)
    m.add_argument(
        "--trades-per-day",
        type=int,
        help="default 2, or the journal's average for --bootstrap trade",
    )

    s = p.add_argument_group("position size levels to compare")
    s.add_argument("--symbol", default="MNQ", choices=sorted(CONTRACT_POINT_VALUE))
    s.add_argument("--stop-points", type=float, help="typical stop distance in points")
    s.add_argument("--contracts", type=_int_list, help="comma list, e.g. 1,2,3")
    s.add_argument("--risk-dollars", type=_float_list, help="comma list of $ risk per trade")
    s.add_argument("--commission-per-side", type=float, default=0.62)
    s.add_argument("--cost-per-trade", type=float, default=1.24, help="with --risk-dollars")

    p.add_argument("--sims", type=int, default=5000)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--output-dir", default="reports")
    p.add_argument("--as-of", help="report date (YYYY-MM-DD), default today")
    return p.parse_args(argv)


def build_rules(args) -> tuple[ChallengeRules, str | None]:
    base: dict = {}
    if args.preset:
        presets = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
        if args.preset not in presets or args.preset.startswith("_"):
            names = ", ".join(k for k in presets if not k.startswith("_"))
            raise ValueError(f"unknown preset {args.preset!r}; available: {names}")
        base.update(presets[args.preset])
    for name in RULE_FIELDS:
        val = getattr(args, name)
        if val is not None:
            base[name] = val
    return ChallengeRules(**base), args.preset


def build_levels(args) -> list[dict]:
    if args.contracts:
        if not args.stop_points or args.stop_points <= 0:
            raise ValueError("--contracts needs a positive --stop-points")
        pv = CONTRACT_POINT_VALUE[args.symbol]
        return [
            {
                "contracts": c,
                "risk_per_trade": round(c * args.stop_points * pv, 2),
                "cost_per_trade": round(2 * args.commission_per_side * c, 2),
            }
            for c in args.contracts
            if c > 0
        ]
    if args.risk_dollars:
        return [
            {"contracts": None, "risk_per_trade": r, "cost_per_trade": args.cost_per_trade}
            for r in args.risk_dollars
            if r > 0
        ]
    raise ValueError("give position sizes with --contracts (and --stop-points) or --risk-dollars")


def build_model(args) -> dict:
    if args.journal:
        trades = load_journal(Path(args.journal))
        if args.setup:
            trades = [t for t in trades if t["setup"] == args.setup]
        if not trades:
            raise ValueError("no journal trades match")
        rs = [trade_metrics(t, 0.0)["r"] for t in trades]
        days = r_by_day(trades)
        tpd = args.trades_per_day or max(1, round(len(rs) / len(days)))
        return {
            "source": "journal",
            "journal": args.journal,
            "setup": args.setup,
            "bootstrap": args.bootstrap,
            "trades": len(rs),
            "days": len(days),
            "trades_per_day": tpd if args.bootstrap == "trade" else len(rs) / len(days),
            "expectancy_r_before_costs": round(sum(rs) / len(rs), 4),
            "_r": rs,
            "_days": days,
        }
    if args.win_rate is None:
        raise ValueError("give an outcome model: --journal or --win-rate")
    if not 0 <= args.win_rate <= 1:
        raise ValueError("--win-rate must be between 0 and 1")
    w = args.win_rate
    return {
        "source": "parametric",
        "win_rate": w,
        "avg_win_r": args.avg_win_r,
        "avg_loss_r": args.avg_loss_r,
        "trades_per_day": args.trades_per_day or 2,
        "expectancy_r_before_costs": round(w * args.avg_win_r - (1 - w) * args.avg_loss_r, 4),
    }


def sampler_factory(model: dict, risk: float, cost: float):
    if model["source"] == "parametric":
        return lambda rng: parametric_sampler(
            model["win_rate"],
            model["avg_win_r"],
            model["avg_loss_r"],
            model["trades_per_day"],
            risk,
            cost,
            rng,
        )
    if model["bootstrap"] == "day":
        return lambda rng: bootstrap_day_sampler(model["_days"], risk, cost, rng)
    return lambda rng: bootstrap_trade_sampler(
        model["_r"], model["trades_per_day"], risk, cost, rng
    )


def warnings_for(model: dict, rules: ChallengeRules, preset: str | None) -> list[str]:
    out = []
    if model["expectancy_r_before_costs"] <= 0:
        out.append(
            "Expectancy is zero or negative before costs: any pass is luck, and repeated "
            "attempts lose the fees on average."
        )
    if model["source"] == "journal" and model["trades"] < 100:
        out.append(
            f"Journal has only {model['trades']} trades: small sample, the pass odds are "
            "unreliable. Aim for 100-200+ trades of the same setup."
        )
    if model["source"] == "parametric":
        out.append(
            "Outcome model is assumed, not measured: real results have fatter loss streaks "
            "and slippage. Re-run with --journal once you have trades."
        )
    if rules.drawdown_mode == "intraday_trailing":
        out.append(
            "Intraday trailing is checked on closed-trade equity; real firms trail open "
            "profit, so the true pass rate is lower."
        )
    if preset:
        out.append(
            f"Preset {preset!r} is an illustrative rule shape; check the firm's current terms."
        )
    return out


def render_markdown(report: dict) -> str:
    rules, model = report["rules"], report["model"]
    dd = rules["drawdown_mode"].replace("_", " ")
    lines = [
        "# Prop Challenge Simulation",
        "",
        f"Date: {report['as_of']}  ",
        f"Simulations per level: {report['sims']} (seed {report['seed']})",
        "",
        "## Rules",
        "",
        f"- Account {rules['account_size']:,.0f}, target +{rules['profit_target']:,.0f}, "
        f"max drawdown {rules['max_drawdown']:,.0f} ({dd})",
        f"- Daily loss limit: {rules['daily_loss_limit'] or 'none'}"
        + (f" ({rules['daily_loss_action']})" if rules["daily_loss_limit"] else ""),
        f"- Consistency: {rules['consistency_pct'] or 'none'}"
        + ("% max best day" if rules["consistency_pct"] else ""),
        f"- Days: min {rules['min_days']}, max {rules['max_days']}; fee {rules['fee']:,.2f}",
        "",
        "## Outcome model",
        "",
    ]
    if model["source"] == "parametric":
        lines.append(
            f"Assumed: win rate {model['win_rate']:.0%}, +{model['avg_win_r']}R / "
            f"-{model['avg_loss_r']}R, {model['trades_per_day']} trades/day"
        )
    else:
        lines.append(
            f"Journal `{model['journal']}`"
            + (f" setup `{model['setup']}`" if model["setup"] else "")
            + f": {model['trades']} trades over {model['days']} days, "
            f"bootstrap by {model['bootstrap']}"
        )
    lines += [
        f"Expectancy before costs: {model['expectancy_r_before_costs']:+.3f}R per trade",
        "",
        "## Results by position size",
        "",
        "| Contracts | Risk/trade $ | Exp. after costs (R) | Pass rate | Fail rate "
        "| Timeout | Median days to pass | Expected attempts | Expected fee cost |",
        "|---|---|---|---|---|---|---|---|---|",
    ]

    def f(v, fmt):
        return "-" if v is None else format(v, fmt)

    for lv in report["levels"]:
        lines.append(
            f"| {lv['contracts'] if lv['contracts'] is not None else '-'} "
            f"| {lv['risk_per_trade']:,.0f} | {lv['expectancy_r_after_costs']:+.3f} "
            f"| {lv['pass_rate']:.1%} | {lv['fail_rate']:.1%} | {lv['timeout_rate']:.1%} "
            f"| {f(lv['median_days_to_pass'], 'g')} | {f(lv['expected_attempts'], '.1f')} "
            f"| {f(lv['expected_fee_cost'], ',.0f')} |"
        )
    best = report["best"]
    if best:
        lines += [
            "",
            f"Highest pass rate: {best['pass_rate']:.1%} at ${best['risk_per_trade']:,.0f} "
            "risk per trade.",
        ]
    if report["warnings"]:
        lines += ["", "## Warnings", ""] + [f"- {w}" for w in report["warnings"]]
    lines += [
        "",
        "Passing an evaluation is not a payout: funded accounts keep similar drawdown rules, "
        "and most firms' funded accounts are still simulated.",
    ]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        model = build_model(args)
        rules, preset = build_rules(args)
        levels = build_levels(args)
        if args.sims < 1:
            raise ValueError("--sims must be >= 1")
        as_of = dt.date.fromisoformat(args.as_of) if args.as_of else dt.date.today()
    except (ValueError, JournalError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    rows = []
    for lv in levels:
        stats = simulate(
            rules,
            sampler_factory(model, lv["risk_per_trade"], lv["cost_per_trade"]),
            n=args.sims,
            seed=args.seed,
        )
        exp_after = model["expectancy_r_before_costs"] - lv["cost_per_trade"] / lv["risk_per_trade"]
        rows.append({**lv, "expectancy_r_after_costs": round(exp_after, 4), **stats})
    best = max(rows, key=lambda r: (r["pass_rate"], -r["risk_per_trade"])) if rows else None
    report = {
        "as_of": as_of.isoformat(),
        "sims": args.sims,
        "seed": args.seed,
        "rules": rules_dict(rules),
        "preset": preset,
        "model": {k: v for k, v in model.items() if not k.startswith("_")},
        "levels": rows,
        "best": best,
        "warnings": warnings_for(model, rules, preset),
    }
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"prop_challenge_sim_{report['as_of']}"
    (out / f"{stem}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    md = render_markdown(report)
    (out / f"{stem}.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"Saved {out / stem}.json and .md", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
