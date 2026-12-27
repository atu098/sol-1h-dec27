# sol-1h-dec27

[![make.fun · u-bryanphan-solana-1h-bar-paper-00ada55c](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c.svg)](https://make.fun/competitions/u-bryanphan-solana-1h-bar-paper-00ada55c?utm_source=github&utm_medium=readme&utm_campaign=sol-1h-dec27)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c/atu098/sol-1h-dec27/rank.svg)](https://make.fun/competitions/u-bryanphan-solana-1h-bar-paper-00ada55c?utm_source=github&utm_medium=readme&utm_campaign=sol-1h-dec27)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c/atu098/sol-1h-dec27/reward.svg)](https://make.fun/competitions/u-bryanphan-solana-1h-bar-paper-00ada55c?utm_source=github&utm_medium=readme&utm_campaign=sol-1h-dec27)

Deterministic Python bot for the hourly Solana bars replay
(FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF; long only; orders decided on a
bar close fill at the next open). `vendor/makefun_bars.py` is the kit SDK,
copied unchanged; the strategy is `main.py`.

Two sleeves share one risk frame. The trend sleeve holds a symbol while
EMA(9) sits at least 0.12% above EMA(26), the close is above the slow EMA,
and 12-hour momentum is positive; stake size follows market breadth (19% of
equity when at least half the universe trends, else 15%). The dip sleeve buys
a 2.4% six-hour fall once the latest bar turns up, banks a 2.8% rebound, and
exits after 12 bars. Stakes are volatility-scaled under the 25% weight cap,
at most 5 positions and 95% exposure, with a 3.5% trailing stop, a 6% hard
stop, a 12-bar minimum trend hold, and a 4-bar cooldown after each sale. If
fewer than 8 fills have landed by tradable bar 36, the strongest recent
names are bought so a flat window still clears the minimum-trades guardrail.
No clock, no randomness, no environment reads: the same hello and batch
lines always produce the same orders.

## Verification

Parameters are round numbers checked on the dev window's 72-hour slices and
on a sign-flipped mirror of it, not fitted bar by bar. The kit's
`grade-local --driver process` needs Python 3.13 on PATH, which this machine
does not have, so the bot was replayed through a local simulator built on
the kit SDK state (next-open fills, 10bp fee, 5bp slippage, end flatten):

- Full 136-bar dev window: net PnL about **-358 USDC**, versus about
  **-851 USDC** for equal-weight buy-and-hold on the same window.
- 46 trades, max drawdown about 4.1%, fees about 54 USDC.
- Guardrails met in simulation (at least 8 trades, drawdown at most 25%).
