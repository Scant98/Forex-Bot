"""
Confluence engine — scores a potential trade setup from 0 to ~20.
Trade fires only when score >= effective CONFLUENCE_MIN (adaptive).

Signal groups:
  ① Structure   — HTF trend, MTF BOS/CHoCH                (max 3)
  ② SMC zones   — Order Block, FVG, Breaker Block          (max 5)
  ③ Liquidity   — Sweep                                    (max 2)
  ④ Momentum    — RSI, MA stack, Breakout, Divergence      (max 4)
  ⑤ Trend tools — ADX strength, Supertrend direction       (max 2)
  ⑥ ICT entry   — OTE / Premium-Discount zone              (max 1)
  ⑦ Pattern     — Candle pattern at key level              (max 1)
  ⑧ Macro       — Currency strength, News sentiment        (max 3)

When an AdaptiveConfig is passed, each signal's base score is multiplied by
  journal_weight × regime_weight before accumulation.
The effective CONFLUENCE_MIN is also dynamic (regime + win-rate adjusted).
"""
import pandas as pd
from utils.logger import logger
from config.settings import (
    CONFLUENCE_MIN, SYMBOL_CONFLUENCE_MIN,
    SCORE_MARKET_STRUCTURE, SCORE_ORDER_BLOCK, SCORE_FVG,
    SCORE_LIQUIDITY_SWEEP, SCORE_RSI, SCORE_MA_TREND, SCORE_BREAKOUT,
    SCORE_OTE, SCORE_PATTERN, SCORE_DIVERGENCE,
    SCORE_ADX, SCORE_SUPERTREND, SCORE_BREAKER,
    SCORE_CURRENCY_STR, SCORE_NEWS_SENTIMENT,
    SCORE_VWAP, SCORE_EMA_RIBBON, SCORE_VOLUME_SPIKE,
)
from analysis.market_structure  import detect_structure
from analysis.order_blocks      import find_order_blocks, price_at_order_block
from analysis.fvg               import find_fvg, price_in_fvg
from analysis.liquidity         import find_liquidity_pools, detect_liquidity_sweep
from analysis.ote               import in_favorable_zone
from analysis.patterns          import detect_pattern
from analysis.divergence        import has_divergence
from analysis.volatility_filter import check_adx, check_supertrend
from analysis.breaker_blocks    import find_breaker_blocks, price_at_breaker
from strategies.indicators      import (
    add_indicators, check_ma_trend, check_rsi, check_breakout,
    check_vwap, check_ema_ribbon, check_volume_spike,
)


def score_setup(
    symbol:       str,
    direction:    str,
    htf_df:       pd.DataFrame,
    mtf_df:       pd.DataFrame,
    ltf_df:       pd.DataFrame,
    symbol_info:  dict,
    news_state    = None,             # news.filter.NewsState | None
    currency_strength: dict | None = None,
    adaptive_cfg  = None,             # learning.adaptive_config.AdaptiveConfig | None
    regime:       str = "normal",
    min_override: float | None = None,  # force a specific confluence threshold
    scalping_mode: bool = False,
) -> dict:
    """
    Evaluate all confluence factors and return a scoring dict.
    direction: 'BUY' or 'SELL'
    """
    score        = 0.0   # float so weighted partial scores accumulate correctly
    reasons      = []
    signals_fired: dict[str, int] = {}
    current_price = ltf_df["close"].iloc[-1]

    def _add(signal: str, base: float, reason: str) -> None:
        """Apply adaptive weighting and accumulate score."""
        nonlocal score
        effective = (
            adaptive_cfg.get_effective_score(signal, base, regime)
            if adaptive_cfg else base
        )
        score += effective
        signals_fired[signal] = 1
        reasons.append(reason)

    # ══ GROUP ①  STRUCTURE ═══════════════════════════════════════════════════

    htf_structure = detect_structure(htf_df)
    htf_trend     = htf_structure["trend"]
    ms_aligned    = (direction == "BUY" and htf_trend == "bullish") or \
                    (direction == "SELL" and htf_trend == "bearish")

    if ms_aligned:
        _add("market_structure", SCORE_MARKET_STRUCTURE, f"HTF trend={htf_trend}")
    elif htf_structure["last_choch"]:
        choch_type = htf_structure["last_choch"]["type"]
        if (direction == "BUY"  and choch_type == "bullish") or \
           (direction == "SELL" and choch_type == "bearish"):
            _add("market_structure", SCORE_MARKET_STRUCTURE - 1, f"HTF CHoCH {choch_type}")

    mtf_structure = detect_structure(mtf_df)
    if mtf_structure["last_bos"]:
        bos_type = mtf_structure["last_bos"]["type"]
        if (direction == "BUY"  and bos_type == "bullish") or \
           (direction == "SELL" and bos_type == "bearish"):
            _add("mtf_bos", 1, f"MTF BOS {bos_type}")

    # ══ GROUP ②  SMC ZONES ═══════════════════════════════════════════════════

    ltf_obs  = find_order_blocks(ltf_df)
    mtf_obs  = find_order_blocks(mtf_df)
    ob_hit   = price_at_order_block(current_price, ltf_obs + mtf_obs, direction)
    if ob_hit:
        _add("order_block", SCORE_ORDER_BLOCK,
             f"{ob_hit['type']} OB [{ob_hit['bottom']:.5f}–{ob_hit['top']:.5f}]")

    ltf_fvgs = find_fvg(ltf_df, symbol_info)
    fvg_hit  = price_in_fvg(current_price, ltf_fvgs, direction)
    if fvg_hit:
        _add("fvg", SCORE_FVG,
             f"{fvg_hit['type']} FVG [{fvg_hit['bottom']:.5f}–{fvg_hit['top']:.5f}]")

    ltf_breakers = find_breaker_blocks(ltf_df)
    mtf_breakers = find_breaker_blocks(mtf_df)
    breaker_hit  = price_at_breaker(current_price, ltf_breakers + mtf_breakers, direction)
    if breaker_hit:
        _add("breaker", SCORE_BREAKER,
             f"{direction.lower()} Breaker [{breaker_hit['bottom']:.5f}–{breaker_hit['top']:.5f}]")

    # ══ GROUP ③  LIQUIDITY ════════════════════════════════════════════════════

    ltf_pools = find_liquidity_pools(ltf_df)
    if detect_liquidity_sweep(ltf_df, ltf_pools, direction):
        _add("liquidity_sweep", SCORE_LIQUIDITY_SWEEP, "Liquidity sweep")

    # ══ GROUP ④  MOMENTUM ════════════════════════════════════════════════════

    ltf_ind = add_indicators(ltf_df)
    mtf_ind = add_indicators(mtf_df)

    # ══ GROUP ⑨  SCALPING SIGNALS (VWAP · EMA RIBBON · VOLUME) ══════════════
    # Only scored in scalping mode; these three signals replace the loose
    # momentum cluster that was enabling "sweep-only" low-quality entries.
    if scalping_mode:
        if check_vwap(mtf_ind, direction):
            side = "above" if direction == "BUY" else "below"
            _add("vwap", SCORE_VWAP, f"Price {side} VWAP")

        if check_ema_ribbon(mtf_ind, direction):
            _add("ema_ribbon", SCORE_EMA_RIBBON, f"EMA{9}/{21} ribbon {direction.lower()}")

        if check_volume_spike(ltf_ind):
            _add("volume_spike", SCORE_VOLUME_SPIKE, "Volume spike on entry")

    if check_rsi(ltf_ind, direction):
        _add("rsi", SCORE_RSI, f"RSI={ltf_ind['rsi'].iloc[-1]:.1f}")

    if check_ma_trend(mtf_ind, direction):
        _add("ma_trend", SCORE_MA_TREND, "MA stack aligned")

    if check_breakout(ltf_ind, direction):
        _add("breakout", SCORE_BREAKOUT, "Range breakout")

    div_found, div_source = has_divergence(ltf_ind, direction)
    if div_found:
        _add("divergence", SCORE_DIVERGENCE, f"{div_source} divergence")

    # ══ GROUP ⑤  TREND TOOLS ════════════════════════════════════════════════

    if check_adx(ltf_ind, direction):
        adx_col = next((c for c in ltf_ind.columns if c.startswith("ADX_")), "ADX")
        _add("adx", SCORE_ADX, f"ADX={ltf_ind[adx_col].iloc[-1]:.1f} trending")

    if check_supertrend(ltf_ind, direction):
        _add("supertrend", SCORE_SUPERTREND, "Supertrend aligned")

    # ══ GROUP ⑥  ICT ENTRY ZONE ══════════════════════════════════════════════

    in_zone, in_ote, ote_result = in_favorable_zone(mtf_df, direction)
    if in_ote:
        _add("ote", SCORE_OTE,
             f"In OTE zone ({ote_result['ote_low']:.5f}–{ote_result['ote_high']:.5f})")
    elif in_zone:
        zone_name = "discount" if direction == "BUY" else "premium"
        _add("ote", max(0, SCORE_OTE - 1), f"Price in {zone_name} zone")

    # ══ GROUP ⑦  CANDLE PATTERN ══════════════════════════════════════════════

    pattern = detect_pattern(ltf_df, direction)
    if pattern and (ob_hit or fvg_hit or breaker_hit):
        _add("pattern", SCORE_PATTERN, f"Pattern: {pattern}")

    # ══ GROUP ⑧  MACRO ════════════════════════════════════════════════════════

    if currency_strength:
        from core.currency_strength import strength_aligns
        if strength_aligns(symbol, direction, currency_strength):
            _add("currency_strength", SCORE_CURRENCY_STR, "Currency strength aligned")

    if news_state is not None:
        news_pts = news_state.sentiment_score(symbol, direction)
        if news_pts > 0:
            _add("news_sentiment", news_pts,
                 f"News: {news_state.get_sentiment(symbol).get('label','?')}")

    # ══ EFFECTIVE THRESHOLD (adaptive) ════════════════════════════════════════

    if min_override is not None:
        from learning.regime_detector import REGIME_CONFLUENCE_DELTA
        eff_min = float(min_override) + REGIME_CONFLUENCE_DELTA.get(regime, 0)
    elif symbol in SYMBOL_CONFLUENCE_MIN:
        eff_min = float(SYMBOL_CONFLUENCE_MIN[symbol])
    elif adaptive_cfg:
        from learning import trade_journal as _j
        overall_wr = _j.get_overall_stats().get("win_rate", 0.5)
        eff_min = adaptive_cfg.get_confluence_min(regime, overall_wr)
    else:
        eff_min = float(CONFLUENCE_MIN)

    passes = score >= eff_min

    # ── Scalping structural veto ───────────────────────────────────────────────
    # In scalping mode a trade must have at least one structural or SMC-zone
    # signal. Pure momentum (sweep + RSI + ADX only) has statistically poor
    # edge on M1 — the learner has confirmed this repeatedly with FALSE_SWEEP.
    if scalping_mode and passes:
        zone_signals = {"market_structure", "mtf_bos", "order_block", "breaker", "fvg"}
        has_zone = any(s in signals_fired for s in zone_signals)
        # Sweep + directional filter (VWAP or EMA ribbon) = confirmed structural entry.
        # Pure sweep without directional confirmation is still vetoed (FALSE_SWEEP pattern).
        has_confirmed_sweep = (
            "liquidity_sweep" in signals_fired and
            ("vwap" in signals_fired or "ema_ribbon" in signals_fired)
        )
        if not has_zone and not has_confirmed_sweep:
            passes = False
            logger.debug(
                f"[{symbol} {direction}] Scalp veto: score={score:.1f} but no "
                f"structure/zone signal and no confirmed sweep — momentum-only skipped"
            )

    atr     = ltf_ind["atr"].iloc[-1]
    mtf_atr = mtf_ind["atr"].iloc[-1]

    mode_tag = " [SCALP]" if scalping_mode else ""
    logger.info(
        f"Confluence [{symbol} {direction}]{mode_tag} score={score:.1f}/{eff_min:.0f} "
        f"{'✓ PASS' if passes else '✗ fail'} regime={regime} | {' | '.join(reasons)}"
    )

    return {
        "score":         round(score, 2),
        "passes":        passes,
        "reasons":       reasons,
        "signals_fired": signals_fired,
        "current_price": current_price,
        "htf_trend":     htf_trend,
        "atr":           atr,
        "mtf_atr":       mtf_atr,
        "ob_hit":        ob_hit,
        "fvg_hit":       fvg_hit,
        "breaker_hit":   breaker_hit,
        "ote":           ote_result,
    }


def _session_tp_multiplier() -> float:
    """Return TP ATR multiplier based on current UTC session volatility profile."""
    from datetime import datetime, timezone
    hour = datetime.now(timezone.utc).hour
    if 13 <= hour < 16:
        return 4.0   # London-NY overlap: high volatility, reach for bigger targets
    if 22 <= hour or hour < 7:
        return 2.5   # Asian session: lower volatility, take profit earlier
    return 3.0       # London alone or NY alone: standard


def determine_sl_tp(
    direction:     str,
    current_price: float,
    atr:           float,
    ob_hit:        dict | None,
    fvg_hit:       dict | None,
    symbol_info:   dict,
    breaker_hit:   dict | None = None,
    ote:           dict | None = None,
    mtf_atr:       float | None = None,
    scalping_mode: bool = False,
) -> tuple[float, float]:
    """
    SL: OB/Breaker/FVG edge (+ small buffer) or ATR fallback.
    TP: Session-aware ATR multiplier — wider during London-NY overlap, tighter during Asian.
    Scalping SL is tighter (0.5× ATR buffer vs 1.5× in normal) because entries are
    at confirmed zones.
    """
    zone     = ob_hit or breaker_hit or fvg_hit
    tp_atr   = (mtf_atr if mtf_atr and scalping_mode else atr)
    sl_mult  = 0.5 if scalping_mode else 1.5
    sl_buf   = 0.2 if scalping_mode else 0.3
    tp_mult  = _session_tp_multiplier()

    if direction == "BUY":
        sl = (zone["bottom"] - atr * sl_buf) if zone else (current_price - atr * sl_mult)
        tp = current_price + tp_atr * tp_mult
        if ote and ote.get("equilibrium") and ote["equilibrium"] > current_price + atr:
            tp = max(tp, ote["equilibrium"])
    else:
        sl = (zone["top"] + atr * sl_buf) if zone else (current_price + atr * sl_mult)
        tp = current_price - tp_atr * tp_mult
        if ote and ote.get("equilibrium") and ote["equilibrium"] < current_price - atr:
            tp = min(tp, ote["equilibrium"])

    digits = symbol_info.get("digits", 5)
    return round(sl, digits), round(tp, digits)
