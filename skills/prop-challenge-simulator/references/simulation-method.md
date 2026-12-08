# Simulation Method

## Rule semantics

| Rule | Engine behavior |
|------|-----------------|
| Profit target | Pass at the end of a trading day when closed P&L >= target and the other pass conditions hold. |
| `static` drawdown | Fail when balance <= account size - max drawdown. |
| `eod_trailing` drawdown | The floor is the highest end-of-day balance - max drawdown, checked after every trade. It moves only at the close. |
| `intraday_trailing` drawdown | The floor follows the highest closed-trade balance during the day. Real firms trail open (unrealized) profit, which is tighter, so this mode overstates the pass rate. |
| `trail_stop_offset` | The trailing floor stops rising at account size + offset. 0 means it stops at the starting balance; `none` means it keeps trailing. |
| Daily loss limit | When the day's P&L reaches -limit: `stop_day` ends trading for the day, `fail` fails the account. The breaching trade is taken in full, so a gap through the limit is modeled. |
| Consistency | The best single day must be <= this percent of total profit when passing; otherwise keep trading until it is. |
| Minimum days | Counts days with at least one trade. |
| Maximum days | Trading days before a timeout. Use a cap of 30-60 days even when the firm has no time limit, because monthly fees keep running. |

## Outcome models

- **Parametric:** each trade wins `avg_win_r` with probability `win_rate`, otherwise loses `avg_loss_r`, with a fixed number of trades per day. Useful to ask what edge a rule set demands. Real results have variable win sizes, clustered losses and slippage, so treat it as optimistic.
- **Journal, `--bootstrap day`** (preferred): draws whole historical days with replacement. Keeps the number of trades per day, intraday loss clustering and tilt-driven overtrading days.
- **Journal, `--bootstrap trade`:** draws single trades independently. Removes clustering, so it understates streak risk.

R multiples are scaled by the chosen risk per trade, and a round-trip commission is subtracted from each trade. Journal R uses the actual exit, so slippage on exits is included; slippage on entries is not.

## Reading the results

- **Pass rate vs size.** With a real edge, the pass rate peaks at a moderate size: too small and the target is not reached in time, too large and normal streaks hit the drawdown. With zero edge, larger size *raises* the pass rate toward 15-25% because variance alone sometimes hits the target first, which matches published industry pass rates.
- **Expected attempts** is 1 / pass rate, and **expected fee cost** is fee / pass rate, the average spend to get one funded account. Resets and monthly fees add to it.
- **Expectancy after costs** subtracts commission in R. Small stops on micro contracts can lose a meaningful share of the edge to commission.

## What this does not model

- Funded-account phase: payout buffers, payout caps and the same drawdown continuing after passing. Published data show only a minority of funded traders receive any payout.
- Rule changes, news trading bans, contract limits that scale with profit, or firm solvency.
- Behavioral change under real stakes.

## Minimum evidence before paying for an evaluation

1. 100-200+ simulator trades of the same written setup, logged with planned stops.
2. Positive expectancy after costs, also in the second half of the sample alone.
3. A journal-bootstrapped pass rate that is clearly above the zero-edge baseline at the size you intend to trade.
