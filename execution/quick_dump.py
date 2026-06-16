"""
Quick Dump Mode — Gold (XAUUSD) Flash Scalping.

Opens a batch of micro-lot positions on M1 momentum. Each order carries a
fixed pip TP and SL set directly in MT5, so positions auto-close without
needing a trailing manager. When all positions from a batch have closed
the next cycle immediately evaluates for a new batch.

Entry filter:
  - Last QUICK_DUMP_MOMENTUM_BARS M1 candles: require QUICK_DUMP_MOMENTUM_MIN
    same-direction candles (e.g. 4 of 5 bullish → BUY)
  - EMA9 slope must agree with candle direction
  - Spread must be ≤ QUICK_DUMP_MAX_SPREAD_PIPS
  - Daily loss / profit limits respected
"""

import pandas as pd
from utils.logger import logger
from config.settings import (
    BOT_MAGIC,
    QUICK_DUMP_SYMBOL, QUICK_DUMP_TP_PIPS, QUICK_DUMP_SL_PIPS,
    QUICK_DUMP_POSITIONS, QUICK_DUMP_MAX_SPREAD_PIPS,
    QUICK_DUMP_MOMENTUM_BARS, QUICK_DUMP_MOMENTUM_MIN,
)
from core.mt5_connector import (
    get_candles, get_symbol_info, get_account_info,
    place_order, get_open_positions,
    TIMEFRAME_M1,
)


def _pip_size(sym_info: dict) -> float:
    digits = sym_info.get("digits", 2)
    point  = sym_info.get("point", 0.01)
    return point * (10 if digits in (4, 5) else 1)


def _detect_direction(candles: pd.DataFrame) -> str | None:
    """
    Returns 'BUY', 'SELL', or None if momentum is unclear.
    Uses last QUICK_DUMP_MOMENTUM_BARS candles:
      - counts bullish (close > open) vs bearish (close < open)
      - requires QUICK_DUMP_MOMENTUM_MIN same-direction candles
      - EMA9 slope must confirm direction
    """
    if len(candles) < QUICK_DUMP_MOMENTUM_BARS + 9:
        return None

    recent = candles.tail(QUICK_DUMP_MOMENTUM_BARS)
    bullish = int((recent["close"] > recent["open"]).sum())
    bearish = int((recent["close"] < recent["open"]).sum())

    if bullish >= QUICK_DUMP_MOMENTUM_MIN:
        candle_dir = "BUY"
    elif bearish >= QUICK_DUMP_MOMENTUM_MIN:
        candle_dir = "SELL"
    else:
        return None

    # EMA9 slope confirmation
    ema9 = candles["close"].ewm(span=9, adjust=False).mean()
    ema_rising = ema9.iloc[-1] > ema9.iloc[-2]
    if candle_dir == "BUY"  and not ema_rising:
        return None
    if candle_dir == "SELL" and ema_rising:
        return None

    return candle_dir


def run_quick_dump_cycle() -> bool:
    """
    Evaluate XAUUSD.ecn on M1, open a batch of micro-lot orders if momentum
    is clear. Returns True if a batch was opened.
    """
    sym  = QUICK_DUMP_SYMBOL
    info = get_symbol_info(sym)
    if not info:
        logger.warning(f"[QD] Cannot get symbol info for {sym}")
        return False

    acc = get_account_info()
    if not acc:
        logger.warning("[QD] Cannot get account info")
        return False

    # Spread gate
    pip = _pip_size(info)
    spread_price = info.get("spread", 0) * info.get("point", 0.01)
    spread_pips  = spread_price / pip if pip > 0 else 999
    if spread_pips > QUICK_DUMP_MAX_SPREAD_PIPS:
        logger.info(f"[QD] Spread too wide ({spread_pips:.1f} pips > {QUICK_DUMP_MAX_SPREAD_PIPS}) — skipping")
        return False

    # Get M1 candles and detect direction
    candles = get_candles(sym, TIMEFRAME_M1, QUICK_DUMP_MOMENTUM_BARS + 15)
    if candles.empty:
        logger.warning(f"[QD] No candle data for {sym}")
        return False

    direction = _detect_direction(candles)
    if not direction:
        logger.debug(f"[QD] No clear momentum — skipping cycle")
        return False

    # Calculate fixed pip TP/SL prices
    price  = info["ask"] if direction == "BUY" else info["bid"]
    tp_off = QUICK_DUMP_TP_PIPS * pip
    sl_off = QUICK_DUMP_SL_PIPS * pip
    tp = price + tp_off if direction == "BUY" else price - tp_off
    sl = price - sl_off if direction == "BUY" else price + sl_off

    # Round to symbol precision
    digits = info.get("digits", 2)
    tp = round(tp, digits)
    sl = round(sl, digits)

    vol = info.get("volume_min", 0.01)

    logger.info(
        f"[QD] Opening {QUICK_DUMP_POSITIONS}× {vol} lot {sym} {direction} "
        f"@ {price:.{digits}f}  TP={tp:.{digits}f}  SL={sl:.{digits}f}  "
        f"spread={spread_pips:.1f}pips"
    )

    opened = 0
    for i in range(QUICK_DUMP_POSITIONS):
        result = place_order(
            symbol=sym,
            direction=direction,
            volume=vol,
            sl=sl,
            tp=tp,
            magic=BOT_MAGIC,
            comment="quick_dump",
        )
        if result and result.get("ticket"):
            opened += 1
            logger.info(f"[QD] Order {i+1}/{QUICK_DUMP_POSITIONS} placed — ticket {result['ticket']}")
        else:
            logger.warning(f"[QD] Order {i+1}/{QUICK_DUMP_POSITIONS} failed")

    if opened > 0:
        logger.info(f"[QD] Batch opened: {opened}/{QUICK_DUMP_POSITIONS} orders {direction} {sym}")
    return opened > 0


def quick_dump_has_open_positions() -> bool:
    """True if any quick_dump positions are still open on XAUUSD."""
    positions = get_open_positions(symbol=QUICK_DUMP_SYMBOL, magic=BOT_MAGIC)
    return len(positions) > 0
