import time
import json
import MetaTrader5 as mt5
import pandas as pd
from datetime import datetime
from pathlib import Path
from utils.logger import logger
from config.settings import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER, SYMBOLS

_CACHE_FILE = Path(__file__).parent.parent / "data" / "market_closed_cache.json"

# Tracks symbols the broker confirmed are closed (retcode 10018).
# Persisted to disk so bot restarts inherit the cache and skip the first-cycle burst.
_market_closed_until: dict[str, float] = {}


def _load_cache() -> None:
    try:
        if _CACHE_FILE.exists():
            raw = json.loads(_CACHE_FILE.read_text())
            now = time.time()
            _market_closed_until.update({k: v for k, v in raw.items() if v > now})
    except Exception:
        pass


def _save_cache() -> None:
    try:
        _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _CACHE_FILE.write_text(json.dumps(_market_closed_until))
    except Exception:
        pass


_load_cache()

_TF_MAP = {
    "M1":  mt5.TIMEFRAME_M1,
    "M5":  mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
    "H1":  mt5.TIMEFRAME_H1,
    "H4":  mt5.TIMEFRAME_H4,
    "D1":  mt5.TIMEFRAME_D1,
}


def connect() -> bool:
    if not mt5.initialize():
        logger.error(f"MT5 initialize failed: {mt5.last_error()}")
        return False
    if MT5_LOGIN:
        ok = mt5.login(MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER)
        if not ok:
            logger.error(f"MT5 login failed: {mt5.last_error()}")
            mt5.shutdown()
            return False
    info = mt5.account_info()
    logger.info(f"Connected to MT5 | Account: {info.login} | Balance: {info.balance:.2f} {info.currency}")

    # Subscribe all trading symbols so the terminal loads their history
    for sym in SYMBOLS:
        if not mt5.symbol_select(sym, True):
            logger.warning(f"Could not subscribe {sym} to Market Watch")
        else:
            logger.debug(f"Subscribed {sym} to Market Watch")

    # Give the terminal a moment to sync price data after subscribing
    logger.info("Waiting 10 s for terminal to sync market data...")
    time.sleep(10)
    return True


def disconnect() -> None:
    mt5.shutdown()
    logger.info("MT5 disconnected")


def get_candles(symbol: str, timeframe: str, count: int, retries: int = 3) -> pd.DataFrame:
    tf = _TF_MAP.get(timeframe)
    if tf is None:
        raise ValueError(f"Unknown timeframe: {timeframe}")

    for attempt in range(retries):
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
        if rates is not None and len(rates) > 0:
            df = pd.DataFrame(rates)
            df["time"] = pd.to_datetime(df["time"], unit="s")
            df.set_index("time", inplace=True)
            df.rename(columns={"tick_volume": "volume"}, inplace=True)
            return df[["open", "high", "low", "close", "volume"]]
        if attempt < retries - 1:
            logger.debug(f"Candle retry {attempt+1}/{retries} for {symbol} {timeframe}")
            time.sleep(2)

    logger.warning(f"No data for {symbol} {timeframe}: {mt5.last_error()}")
    return pd.DataFrame()


def get_account_info() -> dict:
    info = mt5.account_info()
    if info is None:
        return {}
    return {
        "login":    info.login,
        "balance":  info.balance,
        "equity":   info.equity,
        "margin":   info.margin,
        "free_margin": info.margin_free,
        "currency": info.currency,
        "leverage": info.leverage,
    }


def get_symbol_info(symbol: str) -> dict:
    info = mt5.symbol_info(symbol)
    if info is None:
        return {}
    return {
        "point":        info.point,
        "digits":       info.digits,
        "trade_contract_size": info.trade_contract_size,
        "volume_min":   info.volume_min,
        "volume_max":   info.volume_max,
        "volume_step":  info.volume_step,
        "bid":          info.bid,
        "ask":          info.ask,
        "spread":       info.spread,
        "stops_level":  info.trade_stops_level,  # min SL/TP distance in points
    }


def is_market_open(symbol: str) -> bool:
    """
    Returns True when the broker allows trading on this symbol right now.
    Uses a cache populated by place_order() on retcode 10018 — more reliable
    than checking trade_mode or tick age because some brokers send synthetic
    weekend ticks and keep trade_mode=FULL even when trading is blocked.
    """
    if _market_closed_until.get(symbol, 0) > time.time():
        return False
    info = mt5.symbol_info(symbol)
    if info is None:
        return False
    # 0 = DISABLED, 3 = CLOSEONLY
    if info.trade_mode in (0, 3):
        return False
    return True


def get_open_positions(symbol: str = None, magic: int = None) -> list[dict]:
    positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
    if positions is None:
        return []
    result = []
    for p in positions:
        if magic and p.magic != magic:
            continue
        result.append({
            "ticket":        p.ticket,
            "symbol":        p.symbol,
            "type":          "BUY" if p.type == mt5.ORDER_TYPE_BUY else "SELL",
            "volume":        p.volume,
            "open_price":    p.price_open,
            "current_price": p.price_current,
            "sl":            p.sl,
            "tp":            p.tp,
            "profit":        p.profit,
            "magic":         p.magic,
            "open_time":     p.time,  # Unix timestamp — used for trade-timeout logic
        })
    return result


def _get_filling_mode(symbol: str) -> int:
    """Return the filling mode supported by this symbol (FOK > IOC > Return)."""
    info = mt5.symbol_info(symbol)
    if info is None:
        return mt5.ORDER_FILLING_IOC
    fm = info.filling_mode
    if fm & 1:
        return mt5.ORDER_FILLING_FOK
    if fm & 2:
        return mt5.ORDER_FILLING_IOC
    return mt5.ORDER_FILLING_RETURN


def place_order(
    symbol: str,
    direction: str,
    volume: float,
    sl: float,
    tp: float,
    magic: int,
    comment: str = "forex_bot",
) -> dict:
    info = mt5.symbol_info(symbol)
    if info is None:
        return {"success": False, "error": f"Symbol {symbol} not found"}

    order_type = mt5.ORDER_TYPE_BUY if direction == "BUY" else mt5.ORDER_TYPE_SELL
    price = info.ask if direction == "BUY" else info.bid
    filling_mode = _get_filling_mode(symbol)

    # Clamp SL/TP to broker's minimum stop distance
    stops_level = info.trade_stops_level
    if stops_level > 0:
        min_dist = stops_level * info.point
        if direction == "BUY":
            sl = min(sl, price - min_dist)
            tp = max(tp, price + min_dist)
        else:
            sl = max(sl, price + min_dist)
            tp = min(tp, price - min_dist)

    request = {
        "action":     mt5.TRADE_ACTION_DEAL,
        "symbol":     symbol,
        "volume":     volume,
        "type":       order_type,
        "price":      price,
        "sl":         round(sl, info.digits),
        "tp":         round(tp, info.digits),
        "deviation":  20,
        "magic":      magic,
        "comment":    comment,
        "type_time":  mt5.ORDER_TIME_GTC,
        "type_filling": filling_mode,
    }

    result = mt5.order_send(request)
    if result.retcode != mt5.TRADE_RETCODE_DONE:
        logger.error(f"Order failed {symbol} {direction}: retcode={result.retcode} comment={result.comment}")
        if result.retcode == 10018:  # market closed — skip for 1 hour
            _market_closed_until[symbol] = time.time() + 3600
            logger.info(f"[{symbol}] Marked as closed for 1 h")
            _save_cache()
        elif result.retcode == 10016:  # invalid stops — skip for 30 min; likely stop-distance issue
            _market_closed_until[symbol] = time.time() + 1800
            logger.info(f"[{symbol}] Invalid stops — skipping for 30 min")
            _save_cache()
        return {"success": False, "error": result.comment, "retcode": result.retcode}

    logger.info(f"Order placed | {symbol} {direction} vol={volume} @ {price:.5f} SL={sl:.5f} TP={tp:.5f} ticket={result.order}")
    return {"success": True, "ticket": result.order, "price": price}


def get_closed_deals(magic: int, lookback_hours: int = 1) -> list[dict]:
    """
    Fetch recently closed deals for the bot's magic number.
    Used by the learning system to detect trades that have been closed by MT5
    (hit SL, TP, or manually closed).
    Returns list of dicts with: ticket, exit_price, exit_time, outcome, pnl_pips.
    """
    from datetime import timedelta, timezone
    import datetime as _dt

    date_from = _dt.datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
    date_to   = _dt.datetime.now(timezone.utc) + timedelta(hours=1)

    deals = mt5.history_deals_get(date_from, date_to)
    if deals is None:
        return []

    result = []
    seen_positions = set()
    for d in deals:
        if d.magic != magic:
            continue
        if d.entry != mt5.DEAL_ENTRY_OUT:  # only closing deals
            continue
        if d.position_id in seen_positions:
            continue
        seen_positions.add(d.position_id)

        # Outcome from actual P&L first — a trailing stop that moved into
        # profit still shows "sl" in the MT5 deal comment (it's technically a
        # stop order), so comment text alone mislabels profitable trail-outs
        # as losses. P&L sign is the ground truth for win/loss.
        comment_lower = (d.comment or "").lower()
        if d.profit > 0:
            outcome = "TP"
        elif d.profit < 0:
            outcome = "SL"
        elif "tp" in comment_lower or "take profit" in comment_lower:
            outcome = "TP"
        elif "sl" in comment_lower or "stop loss" in comment_lower:
            outcome = "SL"
        else:
            outcome = "MANUAL"

        # Pip calculation using actual contract size (correct for BTC, XAU, etc.)
        sym_inf = mt5.symbol_info(d.symbol)
        point         = sym_inf.point         if sym_inf else 0.0001
        digits        = sym_inf.digits        if sym_inf else 5
        contract_size = sym_inf.trade_contract_size if sym_inf else 100_000
        pip_f  = 10 if digits in (4, 5) else 1
        pip_sz = point * pip_f
        lot_pip_value = pip_sz * contract_size  # USD per pip per 1 lot

        pnl_pips = (
            d.profit / (lot_pip_value * d.volume)
            if lot_pip_value > 0 and d.volume > 0
            else 0.0
        )

        result.append({
            "ticket":     d.position_id,
            "exit_price": d.price,
            "exit_time":  _dt.datetime.fromtimestamp(d.time, tz=timezone.utc).isoformat(),
            "outcome":    outcome,
            "pnl_pips":   round(pnl_pips, 2),
            "pnl_usd":    round(d.profit, 2),
        })

    return result


def modify_position_sltp(ticket: int, symbol: str, sl: float, tp: float) -> bool:
    """Modify SL/TP on an open position (for trailing stop / breakeven logic)."""
    info = mt5.symbol_info(symbol)
    if info is None:
        return False
    request = {
        "action":   mt5.TRADE_ACTION_SLTP,
        "position": ticket,
        "symbol":   symbol,
        "sl":       round(sl, info.digits),
        "tp":       round(tp, info.digits),
    }
    result = mt5.order_send(request)
    return result.retcode == mt5.TRADE_RETCODE_DONE


def close_partial_position(ticket: int, symbol: str, direction: str, volume: float) -> bool:
    """Close `volume` lots of an open position (partial take-profit)."""
    order_type = mt5.ORDER_TYPE_SELL if direction == "BUY" else mt5.ORDER_TYPE_BUY
    info = mt5.symbol_info(symbol)
    if info is None:
        return False
    price = info.bid if direction == "BUY" else info.ask
    request = {
        "action":    mt5.TRADE_ACTION_DEAL,
        "position":  ticket,
        "symbol":    symbol,
        "volume":    round(volume, 2),
        "type":      order_type,
        "price":     price,
        "deviation": 20,
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": _get_filling_mode(symbol),
    }
    result = mt5.order_send(request)
    success = result.retcode == mt5.TRADE_RETCODE_DONE
    if not success:
        logger.warning(f"[PARTIAL CLOSE] Failed ticket={ticket} vol={volume}: retcode={result.retcode}")
    return success


def close_position(ticket: int, symbol: str, direction: str, volume: float) -> bool:
    order_type = mt5.ORDER_TYPE_SELL if direction == "BUY" else mt5.ORDER_TYPE_BUY
    info = mt5.symbol_info(symbol)
    if info is None:
        logger.error(f"Close failed ticket={ticket}: symbol info unavailable")
        return False
    price = info.bid if direction == "BUY" else info.ask

    request = {
        "action":       mt5.TRADE_ACTION_DEAL,
        "position":     ticket,
        "symbol":       symbol,
        "volume":       volume,
        "type":         order_type,
        "price":        price,
        "deviation":    20,
        "type_time":    mt5.ORDER_TIME_GTC,
        "type_filling": _get_filling_mode(symbol),
    }
    result = mt5.order_send(request)
    success = result.retcode == mt5.TRADE_RETCODE_DONE
    if not success:
        logger.error(f"Close failed ticket={ticket}: {result.comment}")
    return success
