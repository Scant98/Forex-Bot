"""
Forex Trading Bot — Auto Mode (single unified loop)

How it works every 3-minute cycle:
  1. Manage open positions (trail SL, partial TP, timeout stale trades)
  2. Run learning: detect closed trades, retrain ML, update signal weights
  3. Fetch news state and currency strength
  4. Detect market regime for each symbol
  5. Score potential setups with full confluence engine
  6. Execute trades that pass threshold + ML gate

Session control:
  - All symbols trade 24/5 (24/7 for crypto) — no UTC-hour restriction.
    Real liquidity gating comes from is_market_open() (broker trade_mode,
    catches weekend/holiday closures per-symbol) and the spread-ratio
    filter in analyse_symbol() (skips when spread is too wide relative to
    ATR, which is what actually makes thin-liquidity hours unsafe).

No manual mode switching — the bot self-adapts via the learning engine.
"""
import time
import signal
import sys
from datetime import datetime, timezone

from utils.logger import logger
from core.mt5_connector     import connect, disconnect, get_candles, get_symbol_info, get_closed_deals, get_account_info, get_open_positions, is_market_open
from core.session_filter    import get_active_session
from core.currency_strength import calculate_strength
from core.state_writer      import write_live_state, mark_bot_stopped
from learning.learner       import run_learning_cycle, get_adaptive_config
from learning.regime_detector import detect_regime
from news.filter            import build_news_state
from execution.order_manager    import execute_trade
from execution.position_manager import (
    count_open_trades, check_daily_loss_limit,
    check_daily_profit_target, manage_open_positions,
)
from strategies.confluence import score_setup
from config.settings import (
    SYMBOLS, HTF, MTF, LTF, LOOKBACK,
    MAX_OPEN_TRADES, MAX_PER_SYMBOL, BOT_MAGIC,
    CYCLE_MINUTES, SESSION_START_UTC, SESSION_END_UTC,
    MAX_SPREAD_RATIO,
)

_running = True

# Symbols excluded from currency strength (commodities + crypto)
_NON_FX = {"XAUUSD", "XAUUSD.m", "XAGUSD", "XAGUSD.m", "BTCUSD", "BTCUSD.m"}

# Per-symbol cooldown after consecutive losses (in-memory, resets on restart)
_symbol_cooldown_until: dict[str, float] = {}

# Only block XAUUSD↔XAGUSD (identical trade, not worth doubling up).
# EURUSD↔GBPUSD removed so both can trade concurrently if setups are independent.
_CORRELATION: dict[str, str] = {
    "XAUUSD.m": "XAGUSD.m",
    "XAGUSD.m": "XAUUSD.m",
}


def shutdown(sig, frame):
    global _running
    logger.info("Shutdown signal received — stopping bot gracefully")
    _running = False


signal.signal(signal.SIGINT,  shutdown)
signal.signal(signal.SIGTERM, shutdown)


def _in_session() -> bool:
    """True during the EU + US trading sessions (07:00–22:00 UTC)."""
    return SESSION_START_UTC <= datetime.now(timezone.utc).hour < SESSION_END_UTC


def analyse_symbol(
    symbol:            str,
    news_state,
    currency_strength: dict,
    adaptive_cfg,
    consecutive_losses: int,
) -> dict:
    """
    Analyse one symbol and attempt a trade if signals align.
    Returns {BUY: score, SELL: score} for the dashboard.
    """
    scores = {"BUY": 0.0, "SELL": 0.0}

    if not is_market_open(symbol):
        logger.debug(f"[{symbol}] Market closed — skipping")
        return scores

    # Per-symbol cap
    open_count = count_open_trades(symbol)
    if open_count >= MAX_PER_SYMBOL:
        logger.debug(f"[{symbol}] Already in trade")
        return scores

    if adaptive_cfg.is_paused(consecutive_losses):
        logger.warning(f"Trading PAUSED — {consecutive_losses} consecutive losses")
        return scores

    blocked, reason = news_state.is_blocked(symbol)
    if blocked:
        logger.info(f"[{symbol}] News block — {reason}")
        return scores

    htf_df = get_candles(symbol, HTF, LOOKBACK[HTF])
    mtf_df = get_candles(symbol, MTF, LOOKBACK[MTF])
    ltf_df = get_candles(symbol, LTF, LOOKBACK[LTF])

    if htf_df.empty or mtf_df.empty or ltf_df.empty:
        logger.warning(f"Insufficient data for {symbol}")
        return scores

    sym_info = get_symbol_info(symbol)

    # Spread gate: skip if spread is too expensive relative to ATR
    if sym_info:
        from strategies.indicators import add_indicators as _add_ind
        _ltf_ind  = _add_ind(ltf_df)
        _atr_val  = _ltf_ind["atr"].iloc[-1]
        _spread_price = sym_info.get("spread", 0) * sym_info.get("point", 0.00001)
        if _atr_val > 0 and _spread_price / _atr_val > MAX_SPREAD_RATIO:
            logger.debug(
                f"[{symbol}] Spread too wide "
                f"({_spread_price:.5f} = {_spread_price/_atr_val:.0%} of ATR) — skipping"
            )
            return scores

    from strategies.indicators import add_indicators
    regime    = detect_regime(add_indicators(mtf_df), symbol=symbol)
    size_mult = adaptive_cfg.get_size_multiplier(regime, consecutive_losses)

    # Per-symbol win-rate sizing: scale up/down based on historical performance
    try:
        from learning.trade_journal import get_symbol_stats
        sym_stats = get_symbol_stats(symbol)
        if sym_stats["total"] >= 10:
            if sym_stats["win_rate"] >= 0.65:
                size_mult = min(size_mult * 1.15, 1.5)
            elif sym_stats["win_rate"] < 0.35:
                size_mult = size_mult * 0.75
    except Exception:
        pass

    if size_mult < 1.0:
        logger.info(f"[{symbol}] Position size {size_mult:.0%} (regime={regime} streak={consecutive_losses})")

    from learning import trade_journal as _j
    for direction in ("BUY", "SELL"):
        # Correlation filter: skip if correlated pair already in same direction
        corr_sym = _CORRELATION.get(symbol)
        if corr_sym:
            corr_pos = [p for p in get_open_positions(symbol=corr_sym, magic=BOT_MAGIC)
                        if p["type"] == direction]
            if corr_pos:
                logger.debug(f"[{symbol}] Correlated pair {corr_sym} in {direction} — skipping")
                continue

        result = score_setup(
            symbol, direction,
            htf_df, mtf_df, ltf_df,
            sym_info,
            news_state=news_state,
            currency_strength=currency_strength,
            adaptive_cfg=adaptive_cfg,
            regime=regime,
        )
        scores[direction] = round(result["score"], 2)
        scores[f"{direction}_signals"] = list(result.get("signals_fired", {}).keys())

        if result["passes"]:
            # ML gate: veto low-probability setups
            from learning.ml_predictor import get_predictor
            _ml = get_predictor()
            _allow, _win_prob = _ml.should_trade(
                symbol=symbol,
                direction=direction,
                regime=regime,
                score=result["score"],
                signals_fired=result.get("signals_fired", {}),
            )
            if _ml.is_active and not _allow:
                logger.info(
                    f"[ML] {symbol} {direction} vetoed — "
                    f"win prob {_win_prob:.1%} (score={result['score']:.1f} regime={regime})"
                )
                continue
            if _ml.is_active:
                logger.debug(f"[ML] {symbol} {direction} approved — win prob {_win_prob:.1%}")

            logger.info(f"Signal confirmed: {symbol} {direction} score={result['score']:.1f}")
            execute_trade(
                symbol, direction, result,
                adaptive_cfg=adaptive_cfg,
                regime=regime,
                size_mult=size_mult,
            )
            break

    return scores


def run() -> None:
    if not connect():
        logger.error("Failed to connect to MT5. Exiting.")
        sys.exit(1)

    adaptive_cfg = get_adaptive_config()

    signal_scores:      dict = {}
    current_regime:     str  = "normal"
    consecutive_losses: int  = 0

    logger.info("=" * 60)
    logger.info("Forex Trading Bot — Auto Mode")
    logger.info(f"Symbols : {SYMBOLS}")
    logger.info("Sessions: all symbols 24/5 (24/7 crypto) — no UTC-hour gate")
    logger.info(f"Cycle   : {CYCLE_MINUTES} min | TF: {HTF}/{MTF}/{LTF}")
    logger.info("=" * 60)

    try:
        while _running:
            # ── Manage open positions every cycle ─────────────────────────────
            manage_open_positions()

            # ── Learning cycle ─────────────────────────────────────────────────
            try:
                adaptive_cfg = run_learning_cycle(
                    lambda: get_closed_deals(BOT_MAGIC, lookback_hours=72)
                )
            except Exception as e:
                logger.warning(f"Learning cycle error: {e}")

            from learning import trade_journal as _j
            consecutive_losses = _j.get_consecutive_losses()

            account   = get_account_info()
            positions = get_open_positions(magic=BOT_MAGIC)
            session   = get_active_session()
            in_kz     = _in_session()
            paused    = adaptive_cfg.is_paused(consecutive_losses)

            # ── New trade gate ─────────────────────────────────────────────────
            if check_daily_loss_limit():
                logger.warning("Daily loss limit — skipping new trades")
            elif check_daily_profit_target():
                logger.info("Daily profit target reached — protecting gains")
            elif count_open_trades() >= MAX_OPEN_TRADES:
                logger.info(f"Max open trades ({MAX_OPEN_TRADES}) reached")
            else:
                # All symbols run every cycle — analyse_symbol()'s own
                # is_market_open() + spread-ratio checks are what actually
                # gate out weekend closures and thin-liquidity hours.
                symbols_to_run = list(SYMBOLS)

                if symbols_to_run:
                    logger.info(f"── Analysis cycle ──  session={session}  regime={current_regime}")

                    try:
                        news_state = build_news_state(SYMBOLS)
                    except Exception as e:
                        logger.warning(f"News state failed: {e}")
                        from news.filter import NewsState
                        news_state = NewsState()

                    try:
                        strength_candles = {
                            s: get_candles(s, MTF, 50)
                            for s in SYMBOLS if s not in _NON_FX
                        }
                        currency_strength = calculate_strength(strength_candles, period=14)
                    except Exception as e:
                        logger.warning(f"Currency strength failed: {e}")
                        currency_strength = {}

                    for symbol in symbols_to_run:
                        if not _running:
                            break
                        if count_open_trades() >= MAX_OPEN_TRADES:
                            logger.debug(f"Max trades ({MAX_OPEN_TRADES}) reached mid-loop")
                            break
                        try:
                            sym_scores = analyse_symbol(
                                symbol, news_state, currency_strength,
                                adaptive_cfg, consecutive_losses,
                            )
                            signal_scores[symbol] = sym_scores
                        except Exception as e:
                            logger.exception(f"Error analysing {symbol}: {e}")

                    # Update regime from first symbol's MTF data
                    try:
                        from strategies.indicators import add_indicators
                        _mtf = get_candles(SYMBOLS[0], MTF, LOOKBACK[MTF])
                        if not _mtf.empty:
                            current_regime = detect_regime(add_indicators(_mtf), symbol=SYMBOLS[0])
                    except Exception:
                        pass

            # ── Write live state ───────────────────────────────────────────────
            try:
                write_live_state(
                    account            = account,
                    open_positions     = positions,
                    signal_scores      = signal_scores,
                    regime             = current_regime,
                    in_kill_zone       = in_kz,
                    session_name       = session,
                    consecutive_losses = consecutive_losses,
                    paused             = paused,
                    mode               = "auto",
                    symbol_cooldowns   = _symbol_cooldown_until,
                )
            except Exception as e:
                logger.warning(f"Failed to write live state: {e}")

            # ── Sleep, refreshing account state every 60s ──────────────────────
            for _ in range(CYCLE_MINUTES):
                if not _running:
                    break
                time.sleep(60)
                try:
                    write_live_state(
                        account            = get_account_info(),
                        open_positions     = get_open_positions(magic=BOT_MAGIC),
                        signal_scores      = signal_scores,
                        regime             = current_regime,
                        in_kill_zone       = _in_session(),
                        session_name       = get_active_session(),
                        consecutive_losses = consecutive_losses,
                        paused             = paused,
                        mode               = "auto",
                        symbol_cooldowns   = _symbol_cooldown_until,
                    )
                except Exception:
                    pass

    finally:
        mark_bot_stopped()
        disconnect()
        logger.info("Bot stopped")


if __name__ == "__main__":
    run()
