from core.mt5_connector import place_order, get_symbol_info, get_account_info
from core.risk_manager  import calculate_lot_size, validate_rr, pips
from strategies.confluence import determine_sl_tp
from utils.notifications import notify_trade_open
from utils.logger import logger
from config.settings import BOT_MAGIC


def execute_trade(
    symbol:        str,
    direction:     str,
    confluence:    dict,
    adaptive_cfg   = None,   # learning.adaptive_config.AdaptiveConfig | None
    regime:        str = "normal",
    size_mult:     float = 1.0,
    scalping_mode: bool = False,
) -> dict | None:
    """
    Validates RR, calculates position size, places order, records to journal.
    Returns trade result dict or None if rejected.
    """
    sym_info = get_symbol_info(symbol)
    if not sym_info:
        logger.error(f"Cannot get symbol info for {symbol}")
        return None

    acc_info = get_account_info()
    if not acc_info:
        logger.error("Cannot get account info")
        return None

    price = sym_info["ask"] if direction == "BUY" else sym_info["bid"]
    atr   = confluence["atr"]

    sl, tp = determine_sl_tp(
        direction, price, atr,
        confluence.get("ob_hit"), confluence.get("fvg_hit"),
        sym_info,
        breaker_hit=confluence.get("breaker_hit"),
        ote=confluence.get("ote"),
        mtf_atr=confluence.get("mtf_atr"),
        scalping_mode=scalping_mode,
    )

    if not validate_rr(price, sl, tp, direction):
        logger.info(f"Trade rejected: insufficient R:R for {symbol} {direction}")
        return None

    sl_pips = pips(abs(price - sl), sym_info)
    volume  = calculate_lot_size(acc_info["balance"], sym_info, sl_pips)

    # Apply adaptive size multiplier (regime + loss streak)
    volume = round(max(sym_info.get("volume_min", 0.01), volume * size_mult), 2)

    result = place_order(
        symbol=symbol,
        direction=direction,
        volume=volume,
        sl=sl,
        tp=tp,
        magic=BOT_MAGIC,
        comment=f"score={confluence['score']:.0f}",
    )

    if result.get("success"):
        notify_trade_open(symbol, direction, price, sl, tp, confluence["score"])

        # Record to learning journal
        ticket = result.get("ticket")
        if ticket:
            try:
                from learning.learner import record_trade_entry
                record_trade_entry(
                    ticket=ticket,
                    symbol=symbol,
                    direction=direction,
                    entry_price=price,
                    sl=sl,
                    tp=tp,
                    lot_size=volume,
                    confluence=confluence,
                    regime=regime,
                )
            except Exception as e:
                logger.warning(f"Journal entry failed: {e}")

    return result
