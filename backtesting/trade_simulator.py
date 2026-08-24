"""
Simulates trade execution and SL/TP resolution on historical bars.
No partial fills, no slippage beyond spread — conservative simulation.
"""
import pandas as pd
from dataclasses import dataclass, field
from typing import Literal


@dataclass
class BacktestTrade:
    symbol:       str
    direction:    Literal["BUY", "SELL"]
    entry_time:   pd.Timestamp
    entry_price:  float
    sl:           float
    tp:           float
    lot_size:     float
    score:        int
    reasons:      list[str] = field(default_factory=list)

    exit_time:    pd.Timestamp | None = None
    exit_price:   float | None = None
    outcome:      Literal["TP", "SL", "TIMEOUT"] | None = None
    pnl_pips:     float = 0.0
    pnl_pct:      float = 0.0  # % of balance at entry


def resolve_trade(
    trade: BacktestTrade,
    future_df: pd.DataFrame,   # LTF bars AFTER entry
    symbol_info: dict,
    max_bars: int = 200,
) -> BacktestTrade:
    """
    Walk forward bar by bar. On each bar check if high/low triggered SL or TP.
    Bearish wicks are checked against SL first (conservative).
    """
    if future_df.empty:
        # No bars yet after entry (e.g. entry happened on the final bar of
        # the walk) — nothing to resolve against. Leave the trade open;
        # the caller's end-of-data handling marks it TIMEOUT using whatever
        # bars eventually arrive, or as-is if none ever do.
        return trade

    point  = symbol_info.get("point", 0.0001)
    digits = symbol_info.get("digits", 5)
    pip_f  = 10 if digits in (4, 5) else 1
    pip_sz = point * pip_f

    for i, (ts, bar) in enumerate(future_df.head(max_bars).iterrows()):
        if trade.direction == "BUY":
            # Check SL first (worst case)
            if bar["low"] <= trade.sl:
                trade.exit_time  = ts
                trade.exit_price = trade.sl
                trade.outcome    = "SL"
                trade.pnl_pips   = (trade.sl - trade.entry_price) / pip_sz
                break
            if bar["high"] >= trade.tp:
                trade.exit_time  = ts
                trade.exit_price = trade.tp
                trade.outcome    = "TP"
                trade.pnl_pips   = (trade.tp - trade.entry_price) / pip_sz
                break
        else:  # SELL
            if bar["high"] >= trade.sl:
                trade.exit_time  = ts
                trade.exit_price = trade.sl
                trade.outcome    = "SL"
                trade.pnl_pips   = (trade.entry_price - trade.sl) / pip_sz
                break
            if bar["low"] <= trade.tp:
                trade.exit_time  = ts
                trade.exit_price = trade.tp
                trade.outcome    = "TP"
                trade.pnl_pips   = (trade.entry_price - trade.tp) / pip_sz
                break
    else:
        last_bar = future_df.iloc[min(max_bars - 1, len(future_df) - 1)]
        trade.exit_time  = future_df.index[min(max_bars - 1, len(future_df) - 1)]
        trade.exit_price = last_bar["close"]
        trade.outcome    = "TIMEOUT"
        if trade.direction == "BUY":
            trade.pnl_pips = (last_bar["close"] - trade.entry_price) / pip_sz
        else:
            trade.pnl_pips = (trade.entry_price - last_bar["close"]) / pip_sz

    return trade
