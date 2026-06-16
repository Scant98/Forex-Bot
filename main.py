"""
Forex Trading Bot — Main Loop

Modes:
  normal   — H4/H1/M15, confluence ≥7, 15-min cycle, kill-zone gated
  scalping — M15/M5/M1, confluence ≥3,  1-min cycle, always-on

Each cycle:
  1. Read trading mode
  2. Run learning: detect newly closed trades, update signal weights
  3. Fetch news state and currency strength
  4. Detect market regime for each symbol
  5. Score potential setups with confluence engine
  6. Execute trades that pass threshold
"""
import time
import signal
import sys

from utils.logger import logger
from core.mt5_connector     import connect, disconnect, get_candles, get_symbol_info, get_closed_deals, get_account_info, get_open_positions, is_market_open
from core.session_filter    import can_trade, in_kill_zone, get_active_session
from core.currency_strength import calculate_strength
from core.state_writer      import write_live_state, mark_bot_stopped
from core.mode_manager      import get_mode
from learning.learner       import run_learning_cycle, get_adaptive_config
from learning.regime_detector import detect_regime
from news.filter            import build_news_state
from execution.order_manager    import execute_trade
from execution.position_manager import (
    already_in_trade, count_open_trades,
    check_daily_loss_limit, check_daily_profit_target, manage_open_positions,
)
from execution.quick_dump import run_quick_dump_cycle, quick_dump_has_open_positions
from strategies.confluence import score_setup
from config.settings import (
    SYMBOLS, HTF, MTF, LTF, LOOKBACK, MAX_OPEN_TRADES, BOT_MAGIC,
    SCALPING_HTF, SCALPING_MTF, SCALPING_LTF,
    SCALPING_CONFLUENCE_MIN, SCALPING_CYCLE_MINUTES, SCALPING_RR_MIN,
    SCALPING_MAX_OPEN_TRADES, SCALPING_MAX_PER_SYMBOL, MIN_RR_RATIO,
    SCALPING_MAX_SPREAD_RATIO, SCALPING_SESSION_START_UTC, SCALPING_SESSION_END_UTC,
    SCALPING_SYMBOL_COOLDOWN_LOSSES,
)

_running = True

# Symbols that bypass the kill zone gate in normal mode (trade 24/7)
_ALWAYS_ON = {"BTCUSD.ecn", "BTCUSD"}

# Symbols excluded from currency strength (commodities + crypto)
_NON_FX = {"XAUUSD", "XAUUSD.ecn", "XAGUSD", "XAGUSD.ecn", "BTCUSD", "BTCUSD.ecn"}

# Per-symbol cooldown after consecutive scalping losses (in-memory, resets on restart)
_symbol_cooldown_until: dict[str, float] = {}

# Pairs that are strongly correlated. In scalping mode, avoid stacking both in same direction.
_CORRELATION: dict[str, str] = {
    "EURUSD.ecn": "GBPUSD.ecn",
    "GBPUSD.ecn": "EURUSD.ecn",
    "XAUUSD.ecn": "XAGUSD.ecn",
    "XAGUSD.ecn": "XAUUSD.ecn",
}


def shutdown(sig, frame):
    global _running
    logger.info("Shutdown signal received — stopping bot gracefully")
    _running = False


signal.signal(signal.SIGINT,  shutdown)
signal.signal(signal.SIGTERM, shutdown)


def analyse_symbol(
    symbol:            str,
    news_state,
    currency_strength: dict,
    adaptive_cfg,
    consecutive_losses: int,
    htf:               str,
    mtf:               str,
    ltf:               str,
    min_override:      float | None = None,
    skip_news:         bool = False,
    allow_multiple:    bool = False,
    max_per_symbol:    int  = 1,
    scalping_mode:     bool = False,
) -> dict:
    """
    Analyse one symbol and attempt a trade if signals align.
    Returns {BUY: score, SELL: score} for the dashboard.
    """
    from datetime import datetime, timezone
    scores = {"BUY": 0.0, "SELL": 0.0}

    if not is_market_open(symbol):
        logger.debug(f"[{symbol}] Market closed — skipping")
        return scores

    # ── Scalping-specific pre-flight gates ───────────────────────────────────
    if scalping_mode:
        # Session hours gate: only scalp during EU + US sessions (07:00–22:00 UTC).
        # Crypto (_ALWAYS_ON) trades 24/7 — skip the session gate for those.
        if symbol not in _ALWAYS_ON:
            utc_hour = datetime.now(timezone.utc).hour
            if not (SCALPING_SESSION_START_UTC <= utc_hour < SCALPING_SESSION_END_UTC):
                logger.debug(f"[{symbol}] Outside scalping session ({utc_hour:02d}:xx UTC) — skipping")
                return scores

        # Per-symbol cooldown after consecutive losses
        if _symbol_cooldown_until.get(symbol, 0) > time.time():
            remaining = int(_symbol_cooldown_until[symbol] - time.time()) // 60
            logger.debug(f"[{symbol}] Symbol cooldown active ({remaining}m remaining)")
            return scores

    open_count = count_open_trades(symbol)
    if not allow_multiple and open_count > 0:
        logger.debug(f"Already in trade on {symbol}")
        return scores
    if allow_multiple and open_count >= max_per_symbol:
        logger.debug(f"[{symbol}] Per-symbol cap reached ({open_count}/{max_per_symbol})")
        return scores

    if adaptive_cfg.is_paused(consecutive_losses):
        logger.warning(f"Trading PAUSED — {consecutive_losses} consecutive losses")
        return scores

    # News blocking: always check even in scalping (high-impact events cause huge spreads).
    # skip_news only disables the positive sentiment scoring in score_setup, not the block.
    blocked, reason = news_state.is_blocked(symbol)
    if blocked:
        logger.info(f"[{symbol}] News block — {reason}")
        return scores

    htf_df = get_candles(symbol, htf, LOOKBACK[htf])
    mtf_df = get_candles(symbol, mtf, LOOKBACK[mtf])
    ltf_df = get_candles(symbol, ltf, LOOKBACK[ltf])

    if htf_df.empty or mtf_df.empty or ltf_df.empty:
        logger.warning(f"Insufficient data for {symbol}")
        return scores

    sym_info = get_symbol_info(symbol)

    # ── Spread gate (scalping only) ──────────────────────────────────────────
    # Skip symbols where the current spread is a large fraction of the ATR — the
    # trade would be dead on arrival from spread costs alone.
    if scalping_mode and sym_info:
        from strategies.indicators import add_indicators as _add_ind
        _ltf_ind  = _add_ind(ltf_df)
        _atr_val  = _ltf_ind["atr"].iloc[-1]
        _spread_price = sym_info.get("spread", 0) * sym_info.get("point", 0.00001)
        if _atr_val > 0 and _spread_price / _atr_val > SCALPING_MAX_SPREAD_RATIO:
            logger.debug(
                f"[{symbol}] Spread too wide for scalping "
                f"({_spread_price:.5f} = {_spread_price/_atr_val:.0%} of ATR) — skipping"
            )
            return scores

    from strategies.indicators import add_indicators
    regime    = detect_regime(add_indicators(mtf_df))
    size_mult = adaptive_cfg.get_size_multiplier(regime, consecutive_losses)

    # Per-symbol win-rate sizing: scale up/down based on historical performance
    # (only applied when we have enough data — ≥10 trades for that symbol)
    try:
        from learning.trade_journal import get_symbol_stats
        sym_stats = get_symbol_stats(symbol)
        if sym_stats["total"] >= 10:
            if sym_stats["win_rate"] >= 0.65:
                size_mult = min(size_mult * 1.15, 1.5)  # proven performer → +15% (capped at 1.5×)
            elif sym_stats["win_rate"] < 0.35:
                size_mult = size_mult * 0.75             # poor performer → -25%
    except Exception:
        pass

    if size_mult < 1.0:
        logger.info(f"[{symbol}] Position size reduced to {size_mult:.0%} (regime={regime} streak={consecutive_losses})")

    for direction in ("BUY", "SELL"):
        # Correlation filter: skip if a correlated pair already has the same direction open.
        # Avoids doubling exposure on highly correlated instruments (e.g. EURUSD + GBPUSD BUY).
        if scalping_mode:
            corr_sym = _CORRELATION.get(symbol)
            if corr_sym:
                corr_pos = [p for p in get_open_positions(symbol=corr_sym, magic=BOT_MAGIC)
                            if p["type"] == direction]
                if corr_pos:
                    logger.debug(
                        f"[{symbol}] Correlated pair {corr_sym} already in {direction} — skipping"
                    )
                    continue

        result = score_setup(
            symbol, direction,
            htf_df, mtf_df, ltf_df,
            sym_info,
            news_state=news_state,
            currency_strength=currency_strength,
            adaptive_cfg=adaptive_cfg,
            regime=regime,
            min_override=min_override,
            scalping_mode=scalping_mode,
        )
        scores[direction] = round(result["score"], 2)
        # Persist which signals fired so the dashboard can display them
        scores[f"{direction}_signals"] = list(result.get("signals_fired", {}).keys())
        if result["passes"]:
            # ── ML gate: veto low-probability setups ──────────────────────────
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
                    f"win prob {_win_prob:.1%} below threshold "
                    f"(score={result['score']:.1f} regime={regime})"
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
                scalping_mode=scalping_mode,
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
    current_mode:       str  = "normal"

    logger.info("=" * 60)
    logger.info("Forex Trading Bot  —  Adaptive Learning Edition")
    logger.info(f"Symbols: {SYMBOLS}")
    logger.info("=" * 60)

    try:
        while _running:
            # ── Read trading mode ─────────────────────────────────────────────
            current_mode  = get_mode()
            is_scalping   = current_mode == "scalping"
            is_trail      = current_mode == "trail"
            is_quick_dump = current_mode == "quick_dump"

            manage_open_positions(
                trail_mode=is_trail,
                quick_dump_mode=is_quick_dump,
            )

            # ── Quick Dump mode: separate fast cycle, skip normal analysis ────
            if is_quick_dump:
                if check_daily_loss_limit():
                    logger.warning("[QD] Daily loss limit — pausing quick dump")
                elif check_daily_profit_target():
                    logger.info("[QD] Daily profit target reached — pausing quick dump")
                elif not quick_dump_has_open_positions():
                    run_quick_dump_cycle()
                else:
                    logger.debug("[QD] Positions still open — waiting for close")
                try:
                    write_live_state(
                        account            = get_account_info(),
                        open_positions     = get_open_positions(magic=BOT_MAGIC),
                        signal_scores      = {},
                        regime             = "normal",
                        in_kill_zone       = False,
                        session_name       = "Quick Dump",
                        consecutive_losses = 0,
                        paused             = False,
                        mode               = current_mode,
                        symbol_cooldowns   = {},
                    )
                except Exception:
                    pass
                time.sleep(30)
                continue

            htf = SCALPING_HTF if (is_scalping or is_trail) else HTF
            mtf = SCALPING_MTF if (is_scalping or is_trail) else MTF
            ltf = SCALPING_LTF if (is_scalping or is_trail) else LTF
            cycle_mins  = SCALPING_CYCLE_MINUTES if (is_scalping or is_trail) else 15
            # Adaptive confluence min applies to scalping too: SCALPING base + win-rate delta.
            # This raises the bar during drawdown (e.g. 5→7 at 43% win rate) and resets
            # when performance recovers.
            if is_scalping or is_trail:
                from learning import trade_journal as _tj_main
                _wr = _tj_main.get_overall_stats().get("win_rate", 0.5)
                min_thresh = adaptive_cfg.get_scalping_confluence_min(_wr)
            else:
                min_thresh = None

            if is_scalping or is_trail:
                _mode_tag = "Trail" if is_trail else "Scalping"
                logger.debug(f"[MODE] {_mode_tag} — TF={htf}/{mtf}/{ltf} min={min_thresh} cycle={cycle_mins}m")

            # ── Learning cycle ────────────────────────────────────────────────
            try:
                adaptive_cfg = run_learning_cycle(
                    lambda: get_closed_deals(BOT_MAGIC, lookback_hours=72)
                )
            except Exception as e:
                logger.warning(f"Learning cycle error: {e}")

            from learning import trade_journal as _j
            consecutive_losses = _j.get_consecutive_losses()

            # Per-symbol cooldown in scalping/trail — pause symbols with N consecutive SLs
            if is_scalping or is_trail:
                for _sym in SYMBOLS:
                    if _symbol_cooldown_until.get(_sym, 0) > time.time():
                        continue  # already cooling
                    _streak = _j.get_symbol_consecutive_losses(_sym)
                    if _streak >= SCALPING_SYMBOL_COOLDOWN_LOSSES:
                        _symbol_cooldown_until[_sym] = time.time() + 1800
                        logger.info(
                            f"[{_sym}] {_streak} consecutive losses — symbol cooling down 30 min"
                        )

            account   = get_account_info()
            positions = get_open_positions(magic=BOT_MAGIC)
            in_kz     = can_trade()
            session   = get_active_session()
            paused    = adaptive_cfg.is_paused(consecutive_losses)

            # Scalping/trail: all symbols always-on (no kill zone gate)
            if is_scalping or is_trail:
                always_on_symbols = list(SYMBOLS)
                kz_symbols        = []
            else:
                always_on_symbols = [s for s in SYMBOLS if s in _ALWAYS_ON]
                kz_symbols        = [s for s in SYMBOLS if s not in _ALWAYS_ON]

            max_trades      = SCALPING_MAX_OPEN_TRADES if (is_scalping or is_trail) else MAX_OPEN_TRADES
            allow_multi     = is_scalping or is_trail
            max_per_symbol  = SCALPING_MAX_PER_SYMBOL if (is_scalping or is_trail) else 1

            if check_daily_loss_limit():
                logger.warning("Daily loss limit reached — skipping new trades")
            elif check_daily_profit_target():
                logger.info("Daily profit target reached — protecting gains, no new trades")
            elif count_open_trades() >= max_trades:
                logger.info(f"Max open trades ({max_trades}) reached")
            else:
                symbols_to_run = always_on_symbols[:]
                if not (is_scalping or is_trail):
                    if in_kz:
                        symbols_to_run += kz_symbols
                    elif kz_symbols:
                        logger.info("Outside kill zone — forex pairs waiting")

                if symbols_to_run:
                    logger.info(f"── Analysis cycle [{current_mode.upper()}] ──")

                    try:
                        news_state = build_news_state(SYMBOLS)
                    except Exception as e:
                        logger.warning(f"News state failed: {e}")
                        from news.filter import NewsState
                        news_state = NewsState()

                    try:
                        strength_candles = {
                            s: get_candles(s, mtf, 50)
                            for s in SYMBOLS if s not in _NON_FX
                        }
                        currency_strength = calculate_strength(strength_candles, period=14)
                    except Exception as e:
                        logger.warning(f"Currency strength failed: {e}")
                        currency_strength = {}

                    for symbol in symbols_to_run:
                        if not _running:
                            break
                        # Re-check global cap each iteration so we don't open more
                        # trades than allowed when earlier symbols in the loop traded.
                        if count_open_trades() >= max_trades:
                            logger.debug(f"Max open trades ({max_trades}) reached mid-loop — stopping")
                            break
                        try:
                            sym_scores = analyse_symbol(
                                symbol, news_state, currency_strength,
                                adaptive_cfg, consecutive_losses,
                                htf, mtf, ltf,
                                min_override=min_thresh,
                                skip_news=False,
                                allow_multiple=allow_multi,
                                max_per_symbol=max_per_symbol,
                                scalping_mode=is_scalping or is_trail,
                            )
                            signal_scores[symbol] = sym_scores
                        except Exception as e:
                            logger.exception(f"Error analysing {symbol}: {e}")

                try:
                    from strategies.indicators import add_indicators
                    _mtf = get_candles(SYMBOLS[0], mtf, LOOKBACK[mtf])
                    if not _mtf.empty:
                        current_regime = detect_regime(add_indicators(_mtf))
                except Exception:
                    pass

            # ── Write live state ──────────────────────────────────────────────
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
                    mode               = current_mode,
                    symbol_cooldowns   = _symbol_cooldown_until,
                )
            except Exception as e:
                logger.warning(f"Failed to write live state: {e}")

            # ── Sleep (refresh account every 60s regardless of cycle length) ──
            for _ in range(cycle_mins):
                if not _running:
                    break
                time.sleep(60)
                try:
                    write_live_state(
                        account            = get_account_info(),
                        open_positions     = get_open_positions(magic=BOT_MAGIC),
                        signal_scores      = signal_scores,
                        regime             = current_regime,
                        in_kill_zone       = in_kz,
                        session_name       = session,
                        consecutive_losses = consecutive_losses,
                        paused             = paused,
                        mode               = current_mode,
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
