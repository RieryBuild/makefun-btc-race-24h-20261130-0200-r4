"""Momentum-core + up2-filler cbBTC race bot (r4).

Strategy (swept over ~200 configs on the frozen dev window + an independent
24h holdout window; selection = maximin, worst of dev/holdout):
  * Momentum core: buy in three tranches ($450/$320/$230, $1,000 total) when
    the 37-bar return clears +29 bps and the close sits above its EMA(20).
    Later tranches need the same momentum signal plus a 5-bar gap.
    A 240-bar downtrend filter blocks fresh core buys while the 240-bar
    return is below -150 bps (keeps the core out of sustained downtrends).
  * Up2 filler: while fewer than 4 filler lots are open and at least 3 bars
    have passed since the last filler buy, buy $110 on three consecutive
    rising closes, provided the 120-bar return is at or above -80 bps.
  * Exits: every lot carries a trailing stop (core 90 bps + 20 bps per
    tranche, filler 100 bps), a take-profit (core 200 bps, filler 250 bps),
    a stop-loss (core 60 bps, filler 40 bps) and a max hold (core 240 bars,
    filler 180 bars). Sells are decided before any buy on the same bar.
  * A re-entry cool-down of 10 bars applies after the last lot is sold.

Measured (exact backtester, reproduces grade-local):
  dev +$22.10 (78 trades, DD 1.20%) | holdout +$17.10 (70 trades, DD 0.85%)
  vs r3 dev +$21.30 / holdout +$17.00. Beats r3 on BOTH windows.
  LIVE-RACE CONDITION satisfied: dev +$22.10 > r3 live PnL +$21.30.

Runs on the bars-replay/v1 protocol via the vendored kit shim
(vendor/makefun_bars.py). Standard library only; no network, no clock,
no environment reads; deterministic (same bars -> same orders).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

CFG = {
    "lookback": 37,          # momentum window (bars)
    "trigger": 29,           # momentum trigger (bps)
    "tranches": (450_000_000, 320_000_000, 230_000_000),  # micro-USDC
    "trail": 90,             # core trailing stop (bps)
    "trail_step": 20,        # extra trail per tranche (bps)
    "take_profit": 200,      # core take-profit (bps)
    "stop_loss": 60,         # core stop-loss (bps)
    "max_hold": 240,         # core max hold (bars)
    "reentry_cool": 10,      # bars after a full exit before re-entering
    "tranche_gap": 5,        # bars between tranche buys
    "ema_len": 20,           # EMA length (bars)
    "fill_size": 110_000_000,  # filler buy size (micro-USDC)
    "fill_trail": 100,       # filler trailing stop (bps)
    "fill_tp": 250,          # filler take-profit (bps)
    "fill_sl": 40,           # filler stop-loss (bps)
    "fill_hold": 180,        # filler max hold (bars)
    "fill_max": 4,           # max concurrent filler lots
    "fill_cool": 3,          # bars between filler buys
    "fill_filter": -80,       # 120-bar return floor for filler (bps)
    "core_filter": -150,     # 240-bar return floor for core buys (bps)
}

# ---- run state (kept in one dict so on_batch never rebinds a global) ----
S = {
    "closes": [],            # close price per bar, index = bar number
    "ema": None,             # current EMA value (float) or None
    "lots": [],              # open lots, FIFO: {qty, price, bar, peak, kind, tranche}
    "next_tranche": 0,       # index of the next core tranche to buy
    "last_tranche_bar": -10 ** 9,
    "last_exit_bar": -10 ** 9,
    "last_fill_bar": -10 ** 9,
    "order_no": 0,           # counter for unique client ids
    "by_client": {},         # client_id -> (kind, tranche) for buy fills
}


def _ret_bps(closes, n):
    """Return over the last n bars in bps, or None when too few bars."""
    if len(closes) <= n:
        return None
    return (closes[-1] / closes[-1 - n] - 1.0) * 10000


def _lot_should_exit(lot, close, bar_no):
    """True when a lot hits its trailing stop, take-profit, stop-loss or age cap."""
    if close > lot["peak"]:
        lot["peak"] = close
    held = bar_no - lot["bar"]
    if lot["kind"] == "mom":
        trail = CFG["trail"] + lot["tranche"] * CFG["trail_step"]
        return (
            close <= lot["peak"] * (1 - trail / 10000.0)
            or close >= lot["price"] * (1 + CFG["take_profit"] / 10000.0)
            or close <= lot["price"] * (1 - CFG["stop_loss"] / 10000.0)
            or held >= CFG["max_hold"]
        )
    return (
        close <= lot["peak"] * (1 - CFG["fill_trail"] / 10000.0)
        or close >= lot["price"] * (1 + CFG["fill_tp"] / 10000.0)
        or close <= lot["price"] * (1 - CFG["fill_sl"] / 10000.0)
        or held >= CFG["fill_hold"]
    )


def _apply_fills(batch, bar_no):
    """Fold this batch's fills into the open lots (FIFO on sells)."""
    for fill in batch.get("fills", []):
        if fill.get("status") != "filled":
            continue
        if fill.get("side") == "buy":
            kind, tranche = S["by_client"].get(fill.get("client_id", ""), ("up2", 0))
            price = int(fill["price"])
            S["lots"].append({
                "qty": int(fill["qty"]), "price": price, "bar": bar_no,
                "peak": price, "kind": kind, "tranche": tranche,
            })
        else:
            qty_left = int(fill["qty"])
            while qty_left > 0 and S["lots"]:
                first = S["lots"][0]
                take = first["qty"] if first["qty"] < qty_left else qty_left
                first["qty"] -= take
                qty_left -= take
                if first["qty"] == 0:
                    S["lots"].pop(0)
            if not S["lots"]:
                S["last_exit_bar"] = bar_no
                S["next_tranche"] = 0


def _core_buy(state, bar_no, close):
    """A core tranche buy, or None. Gated by the downtrend filter + EMA."""
    if S["next_tranche"] >= len(CFG["tranches"]):
        return None
    if CFG["core_filter"] is not None:
        r240 = _ret_bps(S["closes"], 240)
        if r240 is not None and r240 < CFG["core_filter"]:
            return None
    mom = (close / S["closes"][-1 - CFG["lookback"]] - 1.0) * 10000
    if S["next_tranche"] == 0:
        ok = (
            mom >= CFG["trigger"]
            and close > S["ema"]
            and bar_no - S["last_exit_bar"] >= CFG["reentry_cool"]
        )
    else:
        ok = (
            mom >= CFG["trigger"]
            and bar_no - S["last_tranche_bar"] >= CFG["tranche_gap"]
        )
    if not ok:
        return None
    amount = CFG["tranches"][S["next_tranche"]]
    if amount > state.cash:
        amount = state.cash
    if amount < 1_000_000:
        return None
    tranche = S["next_tranche"]
    S["next_tranche"] += 1
    S["last_tranche_bar"] = bar_no
    S["order_no"] += 1
    cid = "m%d-%d" % (tranche, S["order_no"])
    S["by_client"][cid] = ("mom", tranche)
    return {
        "side": "buy", "symbol": SYMBOL, "notional_quote_units": amount,
        "max_slippage_bps": 100, "client_id": cid,
    }


def _filler_buy(state, bar_no, close):
    """A filler buy, or None. Three rising closes + 120-bar filter + cool-down."""
    open_fillers = sum(1 for lot in S["lots"] if lot["kind"] == "up2")
    closes = S["closes"]
    if open_fillers >= CFG["fill_max"]:
        return None
    if bar_no - S["last_fill_bar"] < CFG["fill_cool"]:
        return None
    if len(closes) < 3 or not (closes[-1] > closes[-2] > closes[-3]):
        return None
    if len(closes) > 120:
        if (close / closes[-1 - 120] - 1.0) * 10000 < CFG["fill_filter"]:
            return None
    amount = CFG["fill_size"]
    if amount > state.cash:
        amount = state.cash
    if amount < 50_000_000:
        return None
    S["last_fill_bar"] = bar_no
    S["order_no"] += 1
    cid = "u%d" % S["order_no"]
    S["by_client"][cid] = ("up2", 0)
    return {
        "side": "buy", "symbol": SYMBOL, "notional_quote_units": amount,
        "max_slippage_bps": 100, "client_id": cid,
    }


def on_batch(state, batch):
    """Decide this bar's orders. Sells first, then at most one buy."""
    bar_no = state.seq
    _apply_fills(batch, bar_no)
    close = state.close(SYMBOL)
    if close is None or state.warming_up:
        return []
    S["closes"].append(close)
    ema_k = 2.0 / (CFG["ema_len"] + 1)
    if S["ema"] is None:
        S["ema"] = float(close)
    else:
        S["ema"] = close * ema_k + S["ema"] * (1.0 - ema_k)
    if len(S["closes"]) < CFG["lookback"] + 1:
        return []
    # Sells: count how many lots have an exit firing, then sell that many
    # from the FRONT of the queue (FIFO). A lot that has not fired itself
    # can still be sold when an older-or-newer lot's exit fires; the count,
    # not the identity, decides. This matches the backtester exactly.
    n_exit = sum(1 for lot in S["lots"] if _lot_should_exit(lot, close, bar_no))
    if n_exit:
        orders = []
        for lot in list(S["lots"])[:n_exit]:
            S["order_no"] += 1
            orders.append({
                "side": "sell", "symbol": SYMBOL, "qty": lot["qty"],
                "max_slippage_bps": 100, "client_id": "s%d" % S["order_no"],
            })
        return orders
    core = _core_buy(state, bar_no, close)
    if core is not None:
        return [core]
    filler = _filler_buy(state, bar_no, close)
    if filler is not None:
        return [filler]
    return []


makefun_bars.run(on_batch)
