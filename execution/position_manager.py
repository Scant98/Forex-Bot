import time

from core.mt5_connector import (
    get_open_positions, close_position, close_partial_position,
    get_account_info, get_symbol_info, modify_position_sltp,
)
from utils.notifications import notify_trade_close
from utils.logger import logger
from config.settings import (
    BOT_MAGIC, MAX_DAILY_LOSS_USD, PARTIAL_CLOSE_RATIO,
    POSITION_TIMEOUT_HOURS, DAILY_PROFIT_TARGET_USD,
    BREAKEVEN_R, TRAIL_START_R, TRAIL_STEP_R,
)

# Remembers original SL distance (1R) per ticket so the trail always
# uses entry-based R — not the post-trail SL which shrinks toward zero.
_initial_sl_dist: dict[int, float] = {}

# Tickets where we already closed PARTIAL_CLOSE_RATIO of the position at 1R.
_partial_closed: set[int] = set()


def count_open_trades(symbol: str = None) -> int:
    return len(get_open_positions(symbol=symbol, magic=BOT_MAGIC))


def already_in_trade(symbol: str) -> bool:
    return count_open_trades(symbol) > 0


def check_daily_loss_limit() -> bool:
    """Returns True if daily loss limit is breached (stop trading)."""
    acc = get_account_info()
    if not acc:
        return False
    drawdown_usd = acc["balance"] - acc["equity"]
    if drawdown_usd >= MAX_DAILY_LOSS_USD:
        logger.warning(f"Daily loss limit hit: ${drawdown_usd:.2f} >= ${MAX_DAILY_LOSS_USD:.2f}")
        return True
    return False


def check_daily_profit_target() -> bool:
    """
    Returns True if today's CLOSED-trade net profit is ≥ DAILY_PROFIT_TARGET_PCT
    of the current account balance.
    """
    from datetime import datetime, timezone
    try:
        import sqlite3
        from pathlib import Path
        db = Path(__file__).parent.parent / "data" / "trade_journal.db"
        if not db.exists():
            return False
        acc = get_account_info()
        if not acc or not acc.get("balance") or acc["balance"] <= 0:
            return False
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        conn  = sqlite3.connect(str(db))
        row = conn.execute(
            "SELECT SUM(pnl_usd), SUM(pnl_pips) FROM trades WHERE status='CLOSED' AND date(exit_time)=?",
            (today,),
        ).fetchone()
        conn.close()
        daily_usd  = row[0] or 0.0
        daily_pips = row[1] or 0.0
        if daily_usd >= DAILY_PROFIT_TARGET_USD:
            logger.info(
                f"Daily profit target reached: ${daily_usd:.2f} ({daily_pips:.1f} pips) "
                f">= target ${DAILY_PROFIT_TARGET_USD:.2f}"
            )
            return True
    except Exception:
        pass
    return False


def manage_open_positions() -> None:
    """
    Trail-style position management — runs every cycle.

    Steps (in order):
      1. Partial close at 1R — lock in profit on half the position.
      2. SL → breakeven at BREAKEVEN_R (0.5R) — prevent loss on a winner.
      3. Trail SL at TRAIL_START_R (0.8R) with TRAIL_STEP_R (0.3R) step.
      4. Timeout: force-close stale positions open > POSITION_TIMEOUT_HOURS
         that have NOT yet been moved to breakeven.
    """
    positions    = get_open_positions(magic=BOT_MAGIC)
    open_tickets = {pos["ticket"] for pos in positions}

    # Evict stale tickets
    for t in list(_initial_sl_dist):
        if t not in open_tickets:
            del _initial_sl_dist[t]
    _partial_closed.intersection_update(open_tickets)

    _timeout_secs = POSITION_TIMEOUT_HOURS * 3600

    for pos in positions:
        logger.debug(
            f"Position {pos['ticket']} {pos['symbol']} {pos['type']} profit={pos['profit']:.2f}"
        )

        # Timeout: close stale positions that are not yet at breakeven
        open_time = pos.get("open_time", 0)
        if open_time and (time.time() - open_time) > _timeout_secs:
            sl    = pos.get("sl", 0)
            entry = pos.get("open_price", 0)
            direction = pos.get("type", "")
            at_breakeven = (
                (direction == "BUY"  and sl > entry) or
                (direction == "SELL" and sl < entry)
            ) if entry and sl else False
            if not at_breakeven:
                age_h = (time.time() - open_time) / 3600
                logger.warning(
                    f"[TIMEOUT] {pos['symbol']} ticket={pos['ticket']} "
                    f"open {age_h:.1f}h — force-closing (limit={POSITION_TIMEOUT_HOURS}h)"
                )
                ok = close_position(pos["ticket"], pos["symbol"], pos["type"], pos["volume"])
                if ok:
                    notify_trade_close(pos["symbol"], pos["type"], "timeout", 0.0, pos["profit"])
                continue

        sl = pos["sl"]
        tp = pos["tp"]
        if not sl or not pos["open_price"]:
            continue

        direction     = pos["type"]
        open_price    = pos["open_price"]
        current_price = pos["current_price"]
        ticket        = pos["ticket"]

        # Lock in original SL distance as "1R" on first encounter.
        if ticket not in _initial_sl_dist:
            sl_is_trailed = (
                (direction == "BUY"  and sl > open_price) or
                (direction == "SELL" and sl < open_price)
            )
            if sl_is_trailed:
                try:
                    from learning.trade_journal import get_trade_by_ticket
                    trade = get_trade_by_ticket(ticket)
                    journal_sl = trade.get("sl") if trade else None
                    if journal_sl and abs(open_price - float(journal_sl)) > 1e-8:
                        _initial_sl_dist[ticket] = abs(open_price - float(journal_sl))
                except Exception:
                    pass

            if ticket not in _initial_sl_dist:
                raw = abs(open_price - sl)
                if raw > 1e-8:
                    _initial_sl_dist[ticket] = raw

        sl_dist = _initial_sl_dist.get(ticket)
        if not sl_dist or sl_dist < 1e-8:
            continue

        price_excursion = (
            current_price - open_price if direction == "BUY"
            else open_price - current_price
        )

        new_sl = sl

        # Step 1 — partial close at 1R
        if price_excursion >= sl_dist and ticket not in _partial_closed:
            sym_info = get_symbol_info(pos["symbol"])
            min_lot  = sym_info.get("volume_min", 0.01) if sym_info else 0.01
            lot_step = sym_info.get("volume_step", 0.01) if sym_info else 0.01
            close_vol  = round(round(pos["volume"] * PARTIAL_CLOSE_RATIO / lot_step) * lot_step, 2)
            remain_vol = round(pos["volume"] - close_vol, 2)
            if close_vol >= min_lot and remain_vol >= min_lot:
                ok = close_partial_position(ticket, pos["symbol"], direction, close_vol)
                if ok:
                    _partial_closed.add(ticket)
                    logger.info(
                        f"[PARTIAL TP] {pos['symbol']} ticket={ticket} "
                        f"closed {close_vol} lots at 1R"
                    )

        # Step 2 — move to breakeven
        if price_excursion >= sl_dist * BREAKEVEN_R:
            be_sl = (open_price + sl_dist * 0.05) if direction == "BUY" \
                    else (open_price - sl_dist * 0.05)
            if direction == "BUY"  and be_sl > new_sl:
                new_sl = be_sl
            elif direction == "SELL" and be_sl < new_sl:
                new_sl = be_sl

        # Step 3 — trail SL
        if price_excursion >= sl_dist * TRAIL_START_R:
            trail_sl = (current_price - sl_dist * TRAIL_STEP_R) if direction == "BUY" \
                       else (current_price + sl_dist * TRAIL_STEP_R)
            if direction == "BUY"  and trail_sl > new_sl:
                new_sl = trail_sl
            elif direction == "SELL" and trail_sl < new_sl:
                new_sl = trail_sl

        if abs(new_sl - sl) > 1e-8:
            ok = modify_position_sltp(pos["ticket"], pos["symbol"], new_sl, tp)
            if ok:
                logger.info(
                    f"[TRAIL] {pos['symbol']} ticket={pos['ticket']} "
                    f"SL {sl:.5f} → {new_sl:.5f} (excursion={price_excursion:.5f} 1R={sl_dist:.5f})"
                )


def close_all_positions(reason: str = "manual") -> None:
    positions = get_open_positions(magic=BOT_MAGIC)
    for pos in positions:
        ok = close_position(pos["ticket"], pos["symbol"], pos["type"], pos["volume"])
        if ok:
            notify_trade_close(pos["symbol"], pos["type"], reason, 0.0, pos["profit"])
