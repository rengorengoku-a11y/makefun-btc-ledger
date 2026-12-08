# Strategy — BTC Ledger bot

## The problem as scored

The bot starts with 1.0 BTC of paper money, trades ETH, SOL and RAY quoted in BTC on
15-minute candles for 288 steps (72 hours), pays a 0.3% fee on every filled trade,
and is scored on **final BTC × (1 − worst drawdown)**. Orders fill at the next
candle's open; position size is a whole percent of total holdings, 20–100. An entry
with no filled trade ranks below every entry that traded, so at least one real trade
is mandatory. The scored window is recorded after entries close: it is genuinely
out-of-sample, so the strategy uses round, principled parameters and no fitted
window.

Two consequences drive the design:

1. **Fees and the drawdown multiplier punish activity.** A round trip costs 0.6% of
   the position, and every dip in the equity curve multiplies the final result.
   Churning on 15-minute noise (the naive momentum baseline trades ~430 times and
   keeps ~0.79 BTC on the practice window) is the surest way to lose.
2. **Cash is BTC, and BTC is the score.** Holding nothing scores exactly 1.0 before
   the one-trade bar. A position must therefore earn its place: exposure is capped
   and entries are rare.

## How it decides

Default action is **hold** (stay in BTC). At most one alt position at a time, sized
at most 40% of total holdings (30% in high volatility, 20% after the equity curve
has already drawn down 1%, 20% for repeat entries).

- **Primary entry — 12h relative strength.** After 48 candles (12h) of context, the
  bot backs the strongest of ETH/SOL/RAY against BTC: positive 12h log return with
  the best volatility-normalised 12h score (`r48 / (σ·√48)`, σ = stdev of the last
  16 candle returns). Relative strength over half a day is a slower, less noisy
  signal than candle-to-candle momentum.
- **Repeat entries — strong multi-horizon trend only.** At most two signal entries
  in the whole window. A later entry needs a composite volatility-normalised
  momentum z ≥ 2.2 across 1h/2h/4h horizons, 4h and 8h returns above ~2%, price
  above the 6h EMA with the 2h EMA above it, a close near the 4h high, and no
  other asset looking much stronger. No entries after step 260 (fees need time to
  be earned back), none in dead or vertical tape (σ outside 0.05%–1.2% per candle,
  or a spike candle), and none after a 3% equity drawdown.
- **Exits protect BTC first.** The whole position is sold on: a wide
  volatility-scaled trailing stop (`clamp(8σ, 3%, 5%)` below the peak close,
  tightened to 3% once up 5%) so ordinary 15-minute noise does not shake the bot
  out; a hard stop (`clamp(7σ, 3%, 5%)`); a long-trend break (8h return below −1%
  and price under the 6h EMA, after at least 8h held); a time stop (32h held
  without making 1%, 48h maximum); an equity-drawdown brake (2.5% below the equity
  peak forces an exit and a 12h cooldown); or step 284, closing before the end
  rather than riding the final liquidation. Cooldowns are 6h after an exit, 8h
  after a losing exit.
- **Guaranteed minimum trade.** If no trade has filled by step 232, the bot buys
  20% of the calmest asset (lowest σ) and sells it at the first opportunity — the
  cheapest reliable way over the one-filled-trade bar.

## Ledger mirroring and robustness

The bot mirrors the ledger internally (BTC cash, position quantities, pending
orders settling at the next candle's open only when it is exactly the next step),
so it never asks for a buy its free BTC cannot pay for or a sell of a position it
does not hold. It is deterministic (no randomness, no clock, no network, Python
standard library only), answers every input line with exactly one decision line,
and answers any malformed, duplicate, out-of-order or unknown-asset line with a
hold instead of crashing — a crash scores nothing, a hold keeps the BTC.

## Validation

Built and checked with an exact-rules local simulator (integer pBTC accounting,
next-open fills, 0.3% fees, final liquidation, drawdown score) on synthetic
regimes — trend up/down, chop, crash-and-recover, spike-and-fade, volatility burst,
flat, random walk — with parameters fixed across regimes, plus the kit's practice
window. Typical synthetic outcome: ~3–4 filled trades, ~1.6% mean worst drawdown,
mean score ≈ 0.98 BTC-equivalent across deliberately harsh regimes (several with
negative alt-vs-BTC drift, where holding BTC is hard to beat), versus ≈ 0.59 for
naive candle momentum. On the practice window (alts +7–10% vs BTC) it finished
with ≈ 1.007 BTC, 0.72% worst drawdown, score ≈ 1.000, in 4 trades. These are
sanity checks, not a forecast: the scored window does not exist yet.
