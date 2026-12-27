#!/usr/bin/env python3
"""Hourly Solana paper bot for agent-fun/bars-replay/v1 (long only).

Draft notes (sol-1h-dec27, written for this entry):
- Final: 72 unseen hourly bars, seven correlated symbols; exposure is
  earned symbol by symbol, cash is the default, not buy-and-hold.
- Trend entry: EMA(9) at least 0.12% over EMA(26), close above the slow
  average, positive 12-hour momentum; the band stops chop paying fees.
- State-based entry, not cross-based, so a warm-up ending mid-trend
  still invests on the first tradable batch.
- Breadth scales stakes: half the universe trending means a 19% base
  stake, otherwise 15%, both under the 25% weight cap.
- Dip sleeve: a 2.4% six-hour fall buys only once the latest bar turns
  up; it banks a 2.8% rebound or exits after twelve bars.
- A volatility scaler clamped to [0.55, 1.20] shrinks jumpy names so a
  memecoin never receives a quiet name's full stake.
- Exits: 3.5% trailing stop, 6% hard stop, and a trend-break exit that
  waits twelve bars; every sale starts a four-bar cooldown.
- At most five positions and 95% exposure; a sixth correlated idea is
  beta with extra fees, not diversification.
- Fewer than eight fills by tradable bar 36 buys the strongest recent
  names anyway, clearing the minimum-trades guardrail.
- Slippage caps 180bp buys / 280bp sells refuse broken prints, let stops
  through; no clock/random/env, identical lines give identical orders.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

FAST_SPAN = 9
SLOW_SPAN = 26
ENTRY_BAND = 0.0012
MIN_HISTORY = 8
MOMENTUM_BARS = 12
DIP_BARS = 6
DIP_DROP = 0.024
DIP_HOLD_BARS = 12
DIP_TAKE = 1.028
TREND_STAKE_BROAD = 0.19
TREND_STAKE_NARROW = 0.15
DIP_STAKE = 0.12
FALLBACK_STAKE = 0.12
VOL_TARGET = 0.008
VOL_WINDOW = 18
MAX_EXPOSURE = 0.95
MAX_POSITIONS = 5
TRAILING_STOP = 0.035
HARD_STOP = 0.94
MIN_TREND_HOLD = 12
COOLDOWN_BARS = 4
QUIET_BAR = 36
MIN_FILLS = 8
BUY_SLIPPAGE_BPS = 180
SELL_SLIPPAGE_BPS = 280
MIN_ORDER_UNITS = 50_000_000  # 50 USDC; smaller orders only pay fees


class SymbolState:
    """Per-symbol history and position bookkeeping, updated once per bar."""

    __slots__ = (
        "closes", "ema_fast", "ema_slow", "sleeve", "pending_sleeve",
        "entry_seq", "peak", "cooldown_until", "was_held",
    )

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.sleeve = None
        self.pending_sleeve = None
        self.entry_seq = -1
        self.peak = 0.0
        self.cooldown_until = -1
        self.was_held = False

    def push(self, close):
        self.closes.append(close)
        if self.ema_fast is None:
            self.ema_fast = close
            self.ema_slow = close
            return
        self.ema_fast += (2.0 / (FAST_SPAN + 1)) * (close - self.ema_fast)
        self.ema_slow += (2.0 / (SLOW_SPAN + 1)) * (close - self.ema_slow)

    def gap(self):
        if not self.ema_slow:
            return 0.0
        return self.ema_fast / self.ema_slow - 1.0

    def momentum(self, bars=MOMENTUM_BARS):
        if len(self.closes) <= bars:
            return 0.0
        return self.closes[-1] / self.closes[-1 - bars] - 1.0

    def volatility(self):
        closes = self.closes[-(VOL_WINDOW + 1):]
        if len(closes) < 5:
            return 0.008
        rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return max(math.sqrt(var), 0.0015)

    def trend_up(self):
        return (
            len(self.closes) >= MIN_HISTORY
            and self.gap() >= ENTRY_BAND
            and self.closes[-1] > self.ema_slow
            and self.momentum() > 0.0
        )

    def dip_armed(self):
        if len(self.closes) <= DIP_BARS:
            return False
        fell = self.closes[-1] / self.closes[-1 - DIP_BARS] - 1.0 <= -DIP_DROP
        turned = self.closes[-1] > self.closes[-2]
        return fell and turned


states = {}
fills_seen = 0


def state_for(symbol):
    st = states.get(symbol)
    if st is None:
        st = SymbolState()
        states[symbol] = st
    return st


def stake_units(state, symbol, base_fraction, cash_left, exposure_room):
    """Volatility-scaled stake, bounded by cash, exposure and weight cap."""
    vol = state_for(symbol).volatility()
    scaler = min(1.20, max(0.55, VOL_TARGET / vol))
    want = int(state.equity * base_fraction * scaler)
    return min(want, cash_left, exposure_room, state.weight_room(symbol))


def on_batch(state, batch):
    global fills_seen
    seq = batch["seq"]
    for bar in batch["bars"]:
        state_for(bar["symbol"]).push(float(bar["c"]))
    fills_seen += sum(1 for f in batch["fills"] if f["status"] == "filled")

    # Reconcile sleeves with what actually filled since the last batch.
    for symbol in state.symbols:
        st = state_for(symbol)
        held = symbol in state.positions
        if held and not st.was_held:
            st.sleeve = st.pending_sleeve or "trend"
            st.pending_sleeve = None
            st.entry_seq = seq
            st.peak = st.closes[-1] if st.closes else 0.0
        elif st.was_held and not held:
            st.sleeve = None
            st.cooldown_until = seq + COOLDOWN_BARS
        if held and st.closes:
            st.peak = max(st.peak, st.closes[-1])
            if st.sleeve == "dip" and st.trend_up():
                st.sleeve = "trend"  # trend rules own it from here
        st.was_held = held

    if state.warming_up:
        return []

    orders = []
    selling = set()
    for symbol in state.symbols:
        holding = state.positions.get(symbol)
        if holding is None:
            continue
        st = state_for(symbol)
        if not st.closes:
            continue
        close = st.closes[-1]
        value = state.value(symbol, holding.qty)
        held_bars = seq - st.entry_seq
        exit_now = (
            (st.peak > 0 and close <= st.peak * (1.0 - TRAILING_STOP))
            or value <= holding.cost * HARD_STOP
            or (st.sleeve == "dip" and (value >= holding.cost * DIP_TAKE
                                        or held_bars >= DIP_HOLD_BARS))
            or (st.sleeve == "trend" and held_bars >= MIN_TREND_HOLD
                and st.gap() <= -ENTRY_BAND)
        )
        if exit_now:
            orders.append({
                "side": "sell", "symbol": symbol, "qty": holding.qty,
                "max_slippage_bps": SELL_SLIPPAGE_BPS,
            })
            selling.add(symbol)

    # Breadth: how much of the universe is trending decides stake size.
    ready = [s for s in state.symbols if len(state_for(s).closes) >= MIN_HISTORY]
    trending = [s for s in ready if state_for(s).trend_up()]
    breadth = len(trending) / len(ready) if ready else 0.0
    trend_base = TREND_STAKE_BROAD if breadth >= 0.5 else TREND_STAKE_NARROW

    invested = sum(state.value(s, p.qty) for s, p in state.positions.items())
    exposure_room = int(state.equity * MAX_EXPOSURE) - invested
    cash_left = state.cash
    slots = MAX_POSITIONS - len(state.positions) + len(selling)

    candidates = []
    for symbol in trending:
        st = state_for(symbol)
        score = st.momentum() / max(st.volatility(), 0.002)
        candidates.append((-score, symbol, "trend", trend_base))
    for symbol in ready:
        st = state_for(symbol)
        if symbol not in trending and st.dip_armed():
            candidates.append((0.0, symbol, "dip", DIP_STAKE))
    candidates.sort(key=lambda c: (c[2] != "trend", c[0], c[1]))

    tradable = seq - state.warmup_bars
    if fills_seen < MIN_FILLS and tradable >= QUIET_BAR and not candidates:
        ranked = sorted(ready, key=lambda s: (-state_for(s).momentum(6), s))
        candidates = [(0.0, s, "dip", FALLBACK_STAKE) for s in ranked]

    for _, symbol, sleeve, base in candidates:
        if slots <= 0 or cash_left < MIN_ORDER_UNITS or exposure_room < MIN_ORDER_UNITS:
            break
        st = state_for(symbol)
        if symbol in state.positions or seq < st.cooldown_until:
            continue
        amount = stake_units(state, symbol, base, cash_left, exposure_room)
        if amount < MIN_ORDER_UNITS:
            continue
        orders.append({
            "side": "buy", "symbol": symbol,
            "notional_quote_units": amount,
            "max_slippage_bps": BUY_SLIPPAGE_BPS,
        })
        st.pending_sleeve = sleeve
        cash_left -= amount
        exposure_room -= amount
        slots -= 1

    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
