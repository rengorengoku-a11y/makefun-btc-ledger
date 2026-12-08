#!/usr/bin/env python3
"""BTC Ledger bot: selective multi-horizon trend following, long alt vs BTC or cash (BTC).

Protocol (agent-fun/btc-ledger/v1): one JSON candle line per asset per 15-minute step on
stdin, exactly one JSON decision line on stdout per input line, flushed before the next
line is read.  In:  {"asset":"ETH","t":<ms>,"open":"<pBTC>","high":"...","low":"...",
"close":"...","volume":"0"}   Out: {"action":"hold"} | {"action":"buy","pct":N} |
{"action":"sell","pct":N} with N a whole number 20..100 (percent of total holdings).
Orders fill at the asset's next candle open with a 0.3% fee; score is
final BTC x (1 - worst drawdown) over 288 steps, and at least one filled trade is
required to be prize-eligible.

Strategy in one paragraph: default to BTC.  Hold at most one alt position at a time,
capped at 40% of holdings.  The primary entry backs the strongest asset against BTC
over the first 12 hours (positive volatility-normalised 12h relative strength,
strongest of the three assets); later or repeat entries need a much stronger
multi-horizon trend (1h/2h/4h/8h returns all agreeing, near the 4h high).  At most
two signal entries in the whole window.  Exit the whole position on a wide
volatility-scaled trailing stop, a hard stop, a long-trend break, a time stop, an
equity-drawdown brake, or near the end of the window.  Long cooldowns after exits
stop churn: at a 0.3% fee per trade and a drawdown multiplier in the score,
overtrading and oversizing are the surest ways to bleed BTC.  If no trade has filled
by step 232, a minimum 20% round trip in the calmest asset guarantees the one-trade
bar.

Deterministic: no randomness, no clock, no network, standard library only.  Any line
that cannot be read as a valid candle is answered with a hold, so the bot stays in
lockstep whatever arrives.
"""

import json
import math
import sys

STEP_MS = 15 * 60_000
HOLD = {"action": "hold"}
START_PBTC = 1_000_000_000_000

# --- strategy constants (round, principled values; not fitted to any window) ---
WARMUP = 24            # candles per asset before a signal entry (6h of context)
LAST_ENTRY_STEP = 260  # no new entries in the last ~7h: fees need time to be earned back
EXIT_BY_STEP = 284     # close any position here (fills next open) rather than ride the end
FORCE_STEP = 232       # if nothing has traded by here, force the minimum qualifying trade
COOLDOWN = 24          # steps after an exit before re-entry (6h)
LOSS_COOLDOWN = 32     # steps after a losing exit (8h)
MAX_HOLD = 192         # steps (48h) maximum holding period
TIME_STOP = 128        # steps (32h): exit a position that has not made 1% by then
DD_BRAKE = 0.025       # equity drawdown that forces an exit + long cooldown
DD_STOP = 0.030        # equity drawdown beyond which no new entries are taken


def _ema(values, span):
    """Exponential moving average of the last values, seeded with their mean."""
    if not values:
        return None
    k = 2.0 / (span + 1.0)
    out = values[0]
    for v in values[1:]:
        out += k * (v - out)
    return out


def _stdev(values):
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


class Asset:
    __slots__ = ("closes", "last_t", "last_close", "qty", "pending",
                 "entry_price", "entry_step", "peak_close", "score", "sigma", "rs")

    def __init__(self):
        self.closes = []          # close prices (float pBTC), oldest first
        self.last_t = None
        self.last_close = 0       # int pBTC
        self.qty = 0              # position, 10^-12 units
        self.pending = None       # (side, pct, decided_t, spend_pbtc, qty)
        self.entry_price = 0.0
        self.entry_step = -1
        self.peak_close = 0.0
        self.score = None         # last composite momentum z-score
        self.sigma = None         # last per-candle return stdev
        self.rs = None            # last 12h relative-strength z-score


class Bot:
    """Stateful decision maker.  Mirrors the ledger closely enough to know its cash,
    positions and pending orders, so it never asks for a buy it cannot pay for or a
    sell of something it does not hold."""

    def __init__(self):
        self.assets = {}
        self.cash = START_PBTC
        self.step = -1            # index of the current distinct timestamp
        self.current_t = None
        self.filled_trades = 0
        self.cooldown_until = -1
        self.peak_equity = float(START_PBTC)
        self.max_drawdown = 0.0
        self.forced_asset = None  # asset chosen for the guaranteed minimum trade
        self.forced_exit = False  # sell the forced position at the first chance
        self.entries_taken = 0    # signal entries decided (capped: fees punish churn)

    # -- ledger mirror -----------------------------------------------------
    def _equity(self):
        total = float(self.cash)
        for a in self.assets.values():
            if a.qty and a.last_close:
                total += a.qty * a.last_close / 1e12
        return total

    def _pending_buy_spend(self):
        return sum(a.pending[3] for a in self.assets.values()
                   if a.pending and a.pending[0] == "buy")

    def _settle_pending(self, asset, t, open_price):
        """Apply (or drop) this asset's pending order now that its next line is here.
        It filled at this candle's open iff this is exactly the next step."""
        pend = asset.pending
        if pend is None:
            return
        asset.pending = None
        side, _pct, decided_t, spend, qty = pend
        if t != decided_t + STEP_MS or open_price <= 0:
            return  # no candle at the next step: rejected, nothing changed
        if side == "buy":
            bought = (spend * 9970 // 10000) * 10**12 // open_price
            if bought <= 0:
                return
            self.cash -= spend
            if asset.qty == 0:
                asset.entry_price = float(open_price)
                asset.entry_step = self.step
                asset.peak_close = float(open_price)
            asset.qty += bought
            self.filled_trades += 1
        else:
            sold = min(qty, asset.qty)
            if sold <= 0:
                return
            proceeds = (sold * open_price // 10**12) * 9970 // 10000
            self.cash += proceeds
            asset.qty -= sold
            self.filled_trades += 1
            if asset.qty == 0:
                asset.entry_price = 0.0
                asset.entry_step = -1

    # -- signals ------------------------------------------------------------
    def _signals(self, asset):
        """Return (composite_z, r1, r4, r8, r16, sigma, ema8, ema24, r32) or None."""
        closes = asset.closes
        if len(closes) < WARMUP:
            return None
        logc = [math.log(c) for c in closes[-33:]]
        rets = [logc[i + 1] - logc[i] for i in range(len(logc) - 1)]
        sigma = _stdev(rets[-16:])
        if sigma <= 0:
            return None
        r1 = rets[-1]
        r4 = logc[-1] - logc[-5]
        r8 = logc[-1] - logc[-9]
        r16 = logc[-1] - logc[-17]
        r32 = logc[-1] - logc[0] if len(logc) > 32 else r16
        # Volatility-normalised momentum at three horizons; agreement across
        # horizons is the point, so no single horizon can trigger an entry alone.
        z = (0.30 * r4 / (sigma * 2.0)
             + 0.35 * r8 / (sigma * math.sqrt(8.0))
             + 0.35 * r16 / (sigma * 4.0))
        ema8 = _ema(closes[-24:], 8)
        ema24 = _ema(closes[-48:], 24)
        return z, r1, r4, r8, r16, sigma, ema8, ema24, r32

    def _entry_size(self, z, sigma):
        # Exposure is capped at 40%: with a drawdown multiplier in the score, a
        # bigger position needs a proportionally bigger edge to be worth its tail.
        pct = 40 if sigma <= 0.007 else 30
        if self.max_drawdown > 0.010:
            pct = min(pct, 20)  # already given some back: trade smaller
        return pct

    def _buy(self, name, asset, t, pct):
        equity = self._equity()
        available = self.cash - self._pending_buy_spend()
        if equity <= 0 or available <= 0:
            return HOLD
        # Never ask for more than the free BTC can pay for (that buy is rejected).
        pct = min(pct, int(available * 100 // equity))
        if pct < 20:
            return HOLD
        spend = int(equity) * pct // 100
        if spend <= 0 or spend > available:
            return HOLD
        asset.pending = ("buy", pct, t, spend, 0)
        return {"action": "buy", "pct": pct}

    def _sell_all(self, asset, t):
        if asset.qty <= 0 or asset.last_close <= 0:
            return HOLD
        equity = self._equity()
        if equity <= 0:
            return HOLD
        # pct of total holdings; 100 always closes the whole position.
        asset.pending = ("sell", 100, t, 0, asset.qty)
        return {"action": "sell", "pct": 100}

    # -- main decision -------------------------------------------------------
    def decide(self, candle):
        try:
            return self._decide(candle)
        except Exception:
            return HOLD  # never crash: a crash scores nothing, a hold keeps the BTC

    def _decide(self, candle):
        if not isinstance(candle, dict):
            return HOLD
        name = candle.get("asset")
        t = candle.get("t")
        if not isinstance(name, str) or not name or type(t) is not int:
            return HOLD
        prices = {}
        for key in ("open", "high", "low", "close"):
            v = candle.get(key)
            if not (isinstance(v, str) and v.isascii() and v.isdigit()
                    and 1 <= len(v) <= 20):
                return HOLD
            prices[key] = int(v)
        if prices["close"] <= 0 or prices["open"] <= 0:
            return HOLD

        asset = self.assets.get(name)
        if asset is None:
            asset = self.assets[name] = Asset()
        if asset.last_t is not None and t <= asset.last_t:
            return HOLD  # duplicate / out-of-order line: do not double-count it

        if self.current_t is None or t != self.current_t:
            if self.current_t is None or t > self.current_t:
                self.step += 1
                self.current_t = t

        self._settle_pending(asset, t, prices["open"])
        asset.last_t = t
        asset.last_close = prices["close"]
        asset.closes.append(float(prices["close"]))
        if len(asset.closes) > 96:
            del asset.closes[:-96]

        equity = self._equity()
        if equity > self.peak_equity:
            self.peak_equity = equity
        if self.peak_equity > 0:
            dd = 1.0 - equity / self.peak_equity
            if dd > self.max_drawdown:
                self.max_drawdown = dd

        sig = self._signals(asset)
        if sig is not None:
            asset.score, asset.sigma = sig[0], sig[5]
            if len(asset.closes) > 48:
                r48 = math.log(asset.closes[-1] / asset.closes[-49])
                asset.rs = r48 / (sig[5] * math.sqrt(48.0)) if sig[5] > 0 else None

        holding = asset.qty > 0
        any_position = any(a.qty > 0 or a.pending is not None
                           for a in self.assets.values())

        # --- exits first: protecting BTC outranks looking for more ---
        if holding:
            if asset.peak_close < prices["close"]:
                asset.peak_close = float(prices["close"])
            gain = (prices["close"] / asset.entry_price - 1.0
                    if asset.entry_price > 0 else 0.0)
            from_peak = (prices["close"] / asset.peak_close - 1.0
                         if asset.peak_close > 0 else 0.0)
            held = self.step - asset.entry_step if asset.entry_step >= 0 else 0
            sigma = sig[5] if sig else 0.004
            trail = min(max(8.0 * sigma, 0.030), 0.050)
            if gain > 0.05:
                trail = min(trail, 0.030)  # a good winner: lock more of it in
            hard_stop = -min(max(7.0 * sigma, 0.030), 0.050)
            trend_break = bool(sig and held >= 32 and sig[8] < -0.010
                               and prices["close"] < sig[7])
            reason = None
            if self.forced_exit and name == self.forced_asset:
                reason = "forced"
            elif self.step >= EXIT_BY_STEP:
                reason = "end"
            elif equity < self.peak_equity * (1.0 - DD_BRAKE):
                reason = "brake"
            elif from_peak <= -trail:
                reason = "trail"
            elif gain <= hard_stop:
                reason = "stop"
            elif trend_break and gain < 0.02:
                reason = "trend"
            elif held >= MAX_HOLD:
                reason = "maxhold"
            elif held >= TIME_STOP and gain < 0.01:
                reason = "time"
            if reason is not None:
                if reason == "forced":
                    self.forced_exit = False
                wait = LOSS_COOLDOWN if gain < 0 else COOLDOWN
                if reason == "brake":
                    wait = 48
                self.cooldown_until = max(self.cooldown_until, self.step + wait)
                return self._sell_all(asset, t)
            return HOLD  # holding this asset: let the exit rules do their work

        if any_position:
            return HOLD  # one position at a time; other assets wait

        # --- guaranteed minimum trade (the one-filled-trade bar) ---
        if self.filled_trades == 0 and self.step >= FORCE_STEP:
            if self.forced_asset is None:
                candidates = [(a.sigma if a.sigma is not None else 1.0, n)
                              for n, a in self.assets.items() if a.closes]
                if candidates:
                    self.forced_asset = min(candidates)[1]
            if name == self.forced_asset and self.step <= EXIT_BY_STEP - 2:
                decision = self._buy(name, asset, t, 20)
                if decision is not HOLD:
                    self.forced_exit = True
                    return decision
            return HOLD

        # --- signal entry ---
        if sig is None or self.step > LAST_ENTRY_STEP or self.entries_taken >= 2:
            return HOLD
        if self.step <= self.cooldown_until or self.max_drawdown > DD_STOP:
            return HOLD
        z, r1, r4, r8, r16, sigma, ema8, ema24, r32 = sig
        close = float(prices["close"])
        if not (0.0005 <= sigma <= 0.012) or r1 >= min(0.020, 3.5 * sigma):
            return HOLD  # dead or vertical tape: no edge worth the fee
        # Primary entry: after 12h of context, back the strongest asset against
        # BTC (12h relative strength) while its shorter trends still agree.  One
        # position, held through ordinary noise by the wide trailing stop.
        if self.entries_taken == 0 and self.step >= 48 and asset.rs is not None:
            others = [a.rs for n, a in self.assets.items()
                      if n != name and a.rs is not None]
            r48 = math.log(close / asset.closes[-49]) if len(asset.closes) > 48 else 0.0
            if (asset.rs > 0 and r48 > 0
                    and (not others or asset.rs >= max(others) - 0.05)):
                decision = self._buy(name, asset, t, self._entry_size(z, sigma))
                if decision is not HOLD:
                    self.entries_taken += 1
                return decision
            if self.step <= 140:
                return HOLD  # wait for the relative-strength entry first
        # Later / repeat entries need a much stronger multi-horizon trend.
        near_high = close >= 0.995 * max(asset.closes[-16:])
        others = [a.score for n, a in self.assets.items()
                  if n != name and a.score is not None]
        strongest_enough = not others or z >= max(others) - 0.15
        if (z >= 2.20 and r4 > 0 and r8 > 0.004 and r16 > max(0.018, 2.5 * sigma)
                and r32 > 0.020 and close > ema24 and ema8 > ema24 and near_high
                and r1 > -2.0 * sigma and strongest_enough):
            decision = self._buy(name, asset, t, 20)
            if decision is not HOLD:
                self.entries_taken += 1
            return decision
        return HOLD


def main():
    bot = Bot()
    out = sys.stdout
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", errors="replace").strip()
        try:
            candle = json.loads(line) if line else None
        except (ValueError, RecursionError):
            candle = None
        decision = bot.decide(candle) if candle is not None else HOLD
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
