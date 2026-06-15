"""
Learning Orchestrator.

Called once per bot cycle (every 15 minutes) to:
  1. Detect newly closed trades by comparing MT5 history against open journal entries
  2. Record exits and run post-trade analysis
  3. Update per-signal performance in the journal
  4. Refresh adaptive weights from latest data
  5. Log lessons and notify via Telegram if configured

The AdaptiveConfig returned from `run_learning_cycle()` is then passed to
`score_setup()` so that the next trade benefits from everything learned so far.
"""
from datetime import datetime, timezone
from utils.logger import logger
from utils.notifications import notify_bot_alert, notify_daily_loss_limit
from learning import trade_journal as journal
from learning.adaptive_config import AdaptiveConfig
from learning.post_trade import analyse_trade

# Module-level singleton so we don't reload from disk every cycle
_adaptive_config: AdaptiveConfig | None = None


def get_adaptive_config() -> AdaptiveConfig:
    """Return (or initialise) the module-level AdaptiveConfig singleton."""
    global _adaptive_config
    if _adaptive_config is None:
        _adaptive_config = AdaptiveConfig()
        _adaptive_config.print_status()
    return _adaptive_config


def run_learning_cycle(mt5_history_fn) -> AdaptiveConfig:
    """
    Main entry point called from main.py each cycle.

    Args:
        mt5_history_fn: callable that returns a list of recently closed
                        MT5 deal dicts for the bot's magic number.
                        Expected keys: ticket, exit_price, exit_time, outcome, pnl_pips.

    Returns the (possibly updated) AdaptiveConfig.
    """
    cfg = get_adaptive_config()

    # ── Step 1: Find newly closed trades ─────────────────────────────────────
    open_tickets = journal.get_open_ticket_ids()
    if not open_tickets:
        return cfg

    try:
        closed_deals = mt5_history_fn()
    except Exception as e:
        logger.warning(f"[LEARN] MT5 history fetch failed: {e}")
        return cfg

    closed_by_ticket = {d["ticket"]: d for d in closed_deals}

    for ticket in open_tickets:
        deal = closed_by_ticket.get(ticket)
        if deal is None:
            continue  # still open

        _process_closed_trade(ticket, deal, cfg)

    # ── Step 2: Refresh weights from full journal ─────────────────────────────
    sig_perf  = journal.get_signal_performance()
    overall   = journal.get_overall_stats()
    cfg.update(sig_perf, overall)

    # ── Step 3: Retrain ML predictor on latest trade history ──────────────────
    try:
        from learning.ml_predictor import retrain_predictor
        retrain_predictor()
    except Exception as e:
        logger.warning(f"[ML] Retrain failed: {e}")

    return cfg


def _process_closed_trade(ticket: int, deal: dict, cfg: AdaptiveConfig) -> None:
    """Record exit, analyse, update weights, log lesson."""
    trade = journal.get_trade_by_ticket(ticket)
    if not trade:
        return

    exit_price = deal.get("exit_price", 0.0)
    exit_time  = deal.get("exit_time",  datetime.now(timezone.utc).isoformat())
    outcome    = deal.get("outcome",    "MANUAL")
    pnl_pips   = deal.get("pnl_pips",  0.0)
    pnl_usd    = deal.get("pnl_usd",   0.0)
    won        = outcome == "TP"

    # ── Post-trade analysis ───────────────────────────────────────────────────
    full_trade = {**trade, "outcome": outcome}
    trade_type, lesson = analyse_trade(full_trade)

    # ── Persist exit + lesson ─────────────────────────────────────────────────
    journal.record_exit(ticket, exit_price, exit_time, outcome, pnl_pips, lesson, pnl_usd)
    journal.save_lesson(trade["id"], trade["symbol"], trade.get("regime", "normal"), outcome, lesson)

    # ── Update per-signal performance ─────────────────────────────────────────
    for sig_key in journal.SIGNAL_KEYS:
        if trade.get(f"sig_{sig_key}", 0):
            journal.update_signal_performance(sig_key, won)

    journal.update_regime_performance(trade.get("regime", "normal"), won)

    # ── Log ───────────────────────────────────────────────────────────────────
    emoji = "✅" if won else "❌"
    logger.info(
        f"[LEARN] {emoji} {trade['symbol']} {trade['direction']} {outcome} "
        f"{pnl_pips:+.1f}pips ${pnl_usd:+.2f} | type={trade_type}"
    )
    logger.info(f"[LEARN] Lesson: {lesson}")

    cfg.add_lesson(lesson)

    # ── Consecutive loss check ─────────────────────────────────────────────────
    consec = journal.get_consecutive_losses()
    if consec >= 3:
        notify_bot_alert(f"{consec} consecutive losses. Size reduced to {cfg.get_size_multiplier('normal', consec):.0%}.")
    if cfg.is_paused(consec):
        notify_daily_loss_limit()

    # ── Notify on significant weight shifts ───────────────────────────────────
    if not won:
        sig_perf = journal.get_signal_performance()
        overall  = journal.get_overall_stats()
        if overall["total"] >= 10:
            wr = overall["win_rate"]
            if wr < 0.45:
                msg = (
                    f"📊 Win rate dropped to {wr:.0%} over {overall['total']} trades. "
                    f"CONFLUENCE_MIN auto-raised. Review adaptive_config.json."
                )
                logger.warning(f"[LEARN] {msg}")


def record_trade_entry(
    ticket:        int,
    symbol:        str,
    direction:     str,
    entry_price:   float,
    sl:            float,
    tp:            float,
    lot_size:      float,
    confluence:    dict,
    regime:        str,
) -> None:
    """
    Called by order_manager.py immediately after a successful order placement.
    Extracts all signals from the confluence result dict and persists to journal.
    """
    from config.settings import MT5_LOGIN
    journal.record_entry(
        ticket        = ticket,
        symbol        = symbol,
        direction     = direction,
        entry_price   = entry_price,
        sl            = sl,
        tp            = tp,
        lot_size      = lot_size,
        score         = confluence.get("score", 0),
        signals_fired = confluence.get("signals_fired", {}),
        htf_trend     = confluence.get("htf_trend", ""),
        regime        = regime,
        reasons       = confluence.get("reasons", []),
        account       = MT5_LOGIN,
    )
    logger.info(f"[JOURNAL] Trade recorded: {symbol} {direction} ticket={ticket} score={confluence.get('score')}")
