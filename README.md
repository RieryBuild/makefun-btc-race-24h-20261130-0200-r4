# Momentum-core + up2-filler cbBTC race bot (r4)

[![make.fun · btc-race-24h-20261130-0200](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261130-0200/RieryBuild/makefun-btc-race-24h-20261130-0200-r4/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![reward](https://make.fun/badge/btc-race-24h-20261130-0200/RieryBuild/makefun-btc-race-24h-20261130-0200-r4/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)

A deterministic cbBTC trading bot for the make.fun 24-hour race
([btc-race-24h-20261130-0200](https://make.fun/bounty/btc-race-24h-20261130-0200)).
It trades 1-minute cbBTC/USDC bars on the bars-replay/v1 protocol, long only,
starting from $1,000 of paper money. Standard library only (Python 3.13).

## Strategy

* **Momentum core.** Buys in three tranches ($450/$320/$230, $1,000 total)
  when the 37-bar return clears +29 bps and the close sits above its EMA(20).
  Later tranches need the same momentum signal plus a 5-bar gap. A 240-bar
  downtrend filter blocks fresh core buys while the 240-bar return is below
  -150 bps, keeping the core out of sustained downtrends.
* **Up2 filler.** While fewer than 4 filler lots are open and at least 3 bars
  have passed since the last filler buy, buys $110 on three consecutive
  rising closes, provided the 120-bar return is at or above -80 bps.
* **Exits.** Every lot carries a trailing stop (core 90 bps + 20 bps per
  tranche, filler 100 bps), a take-profit (core 200 bps, filler 250 bps),
  a stop-loss (core 60 bps, filler 40 bps) and a max hold (core 240 bars,
  filler 180 bars). Sells are decided before any buy on the same bar, and
  the sell count (not the identity) decides which lots go: the front of the
  FIFO queue sells first. A 10-bar re-entry cool-down applies after the last
  lot is sold.

## Measured results (exact, on the submitted files)

| | dev (grade-local, official) | holdout (independent 24h window) |
|---|---:|---:|
| r3 incumbent | +$21.299654 | +$17.000267 |
| **r4** | **+$22.096806** | **+$17.095236** |
| delta | +$0.80 (+3.7%) | +$0.09 (+0.6%) |
| trades | 78 (win 0.571) | 70 |
| max DD | 1.20% | 0.85% |
| fees | $4.644979 | $4.341690 |
| at 2x fees | +$17.429543 | (positive) |
| rejected | 0 | 1 (see note) |

* r4 beats r3 on BOTH windows (dev +$0.80, holdout +$0.09), selected by
  maximin over ~200 configs across 5 sweeps. LIVE-RACE CONDITION satisfied:
  dev +$22.10 > r3 live PnL +$21.30.
* The holdout is the 4h race's dev data (1,440 bars = a full 24h window).
  Its 1 rejection is the 4h kit's $100 min-notional partial-sell edge; this
  competition's min notional is $1, so 0 are expected here (grade-local
  confirms 0 on dev).
* Per-block dev PnL: block 3 contributes $19.04 of $22.10 (86%). The
  holdout (+$17.10 on a wholly different window) is the transfer evidence.
* Live board at build time: top-50 cutoff $76.80 (173 entries at or above
  $76.70, all DP dev-schedule bots); r3 ranks 1,773/5,168 at +$21.30. r4
  at +$22.10 would rank ~1,650/5,168. r4 is a LOTTERY TICKET by the
  prizelist bar, submitted as the r3 supersede on the LIVE-RACE CONDITION,
  not as a top-50 contender. The DP cluster was not chased: a schedule
  tuned to the exact dev path cannot transfer to the unseen race window.

## Change set vs r3

1. **MOM_TRAIL 100 -> 90.** A tighter core trailing stop locks in gains
   earlier (dev +$21.30 -> +$22.67 at this step alone; holdout unchanged).
   Sharp peak (89 -> +$20.85, 91 -> +$21.46), but the holdout is identical
   across it, so the trail does not affect transfer.
2. **MOM_TRAIL_STEP 40 -> 20.** The per-tranche trail widening is halved
   (dev +$22.67 -> +$23.43 at STEP 15-25, a plateau; STEP 20 is mid-plateau).
3. **Tranches $400/$333/$267 -> $450/$320/$230.** A heavier first tranche
   lifts the holdout (+$17.00 -> +$17.09) while keeping the dev gain.
   Neighbouring splits (450/300/250, 440/310/250, 430/320/250) all land
   within $0.04, so this is a plateau, not a knife-edge.
4. **EMA_N 10 -> 20.** The tranche-0 entry gate uses a slower EMA
   (dev +$21.30 -> +$21.41 at this step alone; holdout unchanged).
5. **Rejected (measured):** FILL_SIZE 90-150M, FILL_TP 200/300,
   FILL_TRAIL 60-120, FILL_MAX 3/5/6, FILL_COOL 2/5, FILL_TIME 120/240,
   MOM_L/T grids, CORE_FILT -100/-125/-175/-200/None, MOM_TIME 180/300/360,
   REENTRY_COOL 5/20/30, TRANCHE_GAP 3/8/10, 4-tranche splits, dip sleeve
   (already dropped in r3). All worse on maximin or dev.

## Files

* `main.py` — the bot (Python 3.13, stdlib only: `os` + `sys`).
* `vendor/makefun_bars.py` — the kit's bars-replay/v1 shim, byte-for-byte.
* `.makefun/owner.json` — the entry wallet (6do8).
* `LICENSE` — MIT.

## Verify locally

```sh
# official grade (needs the kit):
node cli/makefun.mjs grade-local --kit <kit> --bot <this repo> --driver process
# expected: finished, net PnL +$22.096806, 78 trades, 0 rejected
```
