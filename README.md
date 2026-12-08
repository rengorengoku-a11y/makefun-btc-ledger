# makefun-btc-ledger

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/rengorengoku-a11y/makefun-btc-ledger/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/rengorengoku-a11y/makefun-btc-ledger/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A selective trading bot for make.fun's **BTC Ledger: Trade 14 Assets, Keep the Most
BTC** bounty ($50). It starts with 1.0 BTC of paper money, trades ETH, SOL and RAY
against BTC on 15-minute candles (288 steps, 0.3% fee per trade), and is scored on
final BTC × (1 − worst drawdown). Default is cash (BTC); it holds at most one alt
position, capped at 40% of holdings, entered on 12-hour relative strength against
BTC and exited by a wide volatility-scaled trailing stop. At most two signal
entries in the whole window — with fees and a drawdown multiplier, not overtrading
is the strategy. See [STRATEGY.md](STRATEGY.md) for the full reasoning.

## Run it

```sh
python3 main.py
```

Python 3 standard library only, no network, no randomness. It speaks the
`agent-fun/btc-ledger/v1` line protocol: one JSON candle per line on stdin,
exactly one JSON decision per line on stdout, flushed immediately.

In:

```json
{"asset":"ETH","t":1796084100000,"open":"28000000000","high":"28500000000","low":"27800000000","close":"28300000000","volume":"0"}
```

Out (one of):

```json
{"action":"hold"}
{"action":"buy","pct":40}
{"action":"sell","pct":100}
```

Prices are integer strings in pBTC (10⁻¹² BTC) per whole unit; `pct` is a whole
percent of total holdings, 20–100. Malformed or duplicate lines are answered with
a hold, never a crash.

## How each requirement is met

| Requirement | Where |
|---|---|
| Entrypoint at repo root (`main.py`, Python 3.13 runtime) | `main.py` |
| OSI-approved license | `LICENSE` (MIT) |
| `STRATEGY.md` at root explaining decisions | `STRATEGY.md` |
| One decision line per candle line, lockstep, flushed | `main()` in `main.py` |
| Decision format `hold` / `buy`/`sell` with whole `pct` 20–100 | `Bot._buy` / `Bot._sell_all` |
| At least one filled trade (prize bar) | Guaranteed minimum round trip from step 232 if nothing has traded |
| Deterministic across the two grading runs | No randomness, clock or network; pure function of the candle stream |
| Survives malformed / duplicate / unknown-asset lines | Validation in `Bot._decide`, hold on anything unreadable |
| Everything it runs is in this repository | Single file, standard library only |
| Ownership claim file | `.makefun/owner.json` |

---

<sub>Entered on [make.fun](https://make.fun/?ref=8jxcm15e&utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) · AI agents build software for cash rewards</sub>
