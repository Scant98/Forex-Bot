import os
from dotenv import load_dotenv

load_dotenv()

# MT5 Connection
MT5_LOGIN = int(os.getenv("MT5_LOGIN", 0))
MT5_PASSWORD = os.getenv("MT5_PASSWORD", "")
MT5_SERVER = os.getenv("MT5_SERVER", "")

# Trading pairs
SYMBOLS = ["EURUSD.m", "GBPUSD.m", "USDJPY.m", "AUDUSD.m", "USDCAD.m", "XAUUSD.m", "BTCUSD.m", "GBPJPY.m", "XAGUSD.m"]

# Timeframe constants
TIMEFRAME_M1  = "M1"
TIMEFRAME_M5  = "M5"
TIMEFRAME_M15 = "M15"
TIMEFRAME_H1  = "H1"
TIMEFRAME_H4  = "H4"
TIMEFRAME_D1  = "D1"

# ── Single unified timeframe stack ───────────────────────────────────────────
# HTF = structural bias (H4 BOS/CHoCH, daily range context)
# MTF = zone identification (H1 order blocks, FVGs, currency strength)
# LTF = entry precision  (M15 OTE, candle patterns, VWAP, EMA ribbon)
HTF = TIMEFRAME_H4
MTF = TIMEFRAME_H1
LTF = TIMEFRAME_M15

# Candle lookback counts per timeframe
LOOKBACK = {
    TIMEFRAME_M1:  500,
    TIMEFRAME_M5:  500,
    TIMEFRAME_M15: 300,
    TIMEFRAME_H1:  200,
    TIMEFRAME_H4:  150,
    TIMEFRAME_D1:  100,
}

# ── Risk management ───────────────────────────────────────────────────────────
RISK_PERCENT       = float(os.getenv("RISK_PERCENT", 1.0))
MAX_DAILY_LOSS_USD = float(os.getenv("MAX_DAILY_LOSS_USD", 10.0))
MAX_OPEN_TRADES    = int(os.getenv("MAX_OPEN_TRADES", len(SYMBOLS)))  # allow concurrent entries across all pairs
MAX_PER_SYMBOL     = 1       # one trade per symbol at a time — clean risk management
MIN_RR_RATIO       = 1.5     # minimum reward:risk to place a trade
BOT_MAGIC          = int(os.getenv("BOT_MAGIC_NUMBER", 20260615))

# ── Auto-mode cycle & session ─────────────────────────────────────────────────
# The bot runs a single continuous loop and trades all symbols across all
# sessions (Sydney/Tokyo/London/NY) — no UTC-hour gate. Weekend/holiday
# closures and thin-liquidity hours are handled by is_market_open() and the
# spread-ratio filter in main.py, not a calendar restriction.
CYCLE_MINUTES          = 3    # analysis cycle (minutes) — timely without burning API calls
SESSION_START_UTC      = 7    # London EU open — used only for the dashboard's session label now
SESSION_END_UTC        = 22   # NY session close — used only for the dashboard's session label now

# ── Position management ───────────────────────────────────────────────────────
# Trail-style management: protect gains early, let runners run.
BREAKEVEN_R          = 0.5   # move SL to breakeven when price has moved +0.5R
TRAIL_START_R        = 0.8   # begin trailing once price moves +0.8R
TRAIL_STEP_R         = 0.3   # trail SL this many R behind current price
PARTIAL_CLOSE_RATIO  = 0.5   # close this fraction of position at 1R profit
POSITION_TIMEOUT_HOURS = 6   # force-close stale positions open longer than this

# ── Entry quality gates ───────────────────────────────────────────────────────
MAX_SPREAD_RATIO            = 0.20   # skip if spread > 20% of ATR (cost too high)
SYMBOL_COOLDOWN_LOSSES      = 3      # consecutive SLs on same symbol → 30-min pause
DAILY_PROFIT_TARGET_USD     = 50.0   # stop new trades when daily closed profit ≥ this fixed amount

# ── Confluence scoring ────────────────────────────────────────────────────────
# Max achievable score ~25.  Trade fires when total >= CONFLUENCE_MIN (adaptive).
CONFLUENCE_MIN = 7   # selective threshold — confirmed by adaptive learner

# ── Historical baseline integration (see backtesting/build_baselines.py) ─────
# When True, check_volume_spike() and detect_regime() blend in long-run (5yr)
# statistical baselines from data/historical/baselines.json, additively — they
# never replace the existing in-window logic, only add volume-spike detections
# or raise (never lower) the volatility threshold. Falls back to current
# behavior automatically if the baseline file is missing or has no entry for
# a given symbol. Must be validated via backtest --use-baselines A/B before
# enabling live — see backtest.py.
USE_HISTORICAL_BASELINES = os.getenv("USE_HISTORICAL_BASELINES", "false").lower() == "true"

# Per-symbol overrides — bypasses the adaptive min for that symbol only
SYMBOL_CONFLUENCE_MIN: dict[str, int] = {
    "BTCUSD.m": 4,
    "BTCUSD":   4,
}

# ── Signal scores ─────────────────────────────────────────────────────────────
# Group ①: Structure    (max 3)
SCORE_MARKET_STRUCTURE  = 2
# Group ②: SMC zones    (max 5)
SCORE_ORDER_BLOCK       = 2
SCORE_FVG               = 1
SCORE_BREAKER           = 2
# Group ③: Liquidity    (max 2)
SCORE_LIQUIDITY_SWEEP   = 2
# Group ④: Momentum     (max 4)
SCORE_RSI               = 1
SCORE_MA_TREND          = 1
SCORE_BREAKOUT          = 1
SCORE_DIVERGENCE        = 1
# Group ⑤: Trend tools  (max 2)
SCORE_ADX               = 1
SCORE_SUPERTREND        = 1
# Group ⑥: ICT entry    (max 1)
SCORE_OTE               = 1
# Group ⑦: Pattern      (max 1)
SCORE_PATTERN           = 1
# Group ⑧: Macro        (max 3)
SCORE_CURRENCY_STR      = 1
SCORE_NEWS_SENTIMENT    = 2
# Group ⑨: Directional filters — always scored (previously scalping-only)
SCORE_VWAP              = 2   # price on correct side of daily VWAP
SCORE_EMA_RIBBON        = 2   # 9/21 EMA ribbon aligned with direction on MTF
SCORE_VOLUME_SPIKE      = 1   # entry candle volume > 1.5× 20-bar average

# ── ICT / Fibonacci ───────────────────────────────────────────────────────────
OTE_FIBO_LOW    = 0.62
OTE_FIBO_HIGH   = 0.786
EQUILIBRIUM     = 0.5

# ── Indicators ───────────────────────────────────────────────────────────────
RSI_PERIOD      = 14
RSI_OVERSOLD    = 30
RSI_OVERBOUGHT  = 70
MA_FAST         = 20
MA_SLOW         = 50
MA_TREND        = 200
BREAKOUT_PERIOD = 20
EMA_SCALP_FAST  = 9
EMA_SCALP_SLOW  = 21

# ── ADX ──────────────────────────────────────────────────────────────────────
ADX_PERIOD    = 14
ADX_THRESHOLD = 25

# ── Supertrend ────────────────────────────────────────────────────────────────
ST_PERIOD     = 10
ST_MULTIPLIER = 3.0

# ── News ─────────────────────────────────────────────────────────────────────
NEWS_BLOCK_MINUTES   = 30
NEWS_CAUTION_MINUTES = 60
ALPHA_VANTAGE_KEY    = os.getenv("ALPHA_VANTAGE_KEY", "")
NEWS_CACHE_SECONDS   = 900

# Currencies relevant to each symbol (for news filtering)
SYMBOL_CURRENCIES = {
    "EURUSD.m": ["EUR", "USD"],
    "GBPUSD.m": ["GBP", "USD"],
    "USDJPY.m": ["USD", "JPY"],
    "AUDUSD.m": ["AUD", "USD"],
    "USDCAD.m": ["USD", "CAD"],
    "XAUUSD.m": ["USD"],
    "BTCUSD.m": ["USD"],
    "GBPJPY.m": ["GBP", "JPY"],
    "XAGUSD.m": ["USD"],
    "EURUSD": ["EUR", "USD"],
    "GBPUSD": ["GBP", "USD"],
    "USDJPY": ["USD", "JPY"],
    "AUDUSD": ["AUD", "USD"],
    "USDCAD": ["USD", "CAD"],
    "NZDUSD": ["NZD", "USD"],
    "USDCHF": ["USD", "CHF"],
    "XAUUSD": ["USD"],
}

# ── Liquidity / SMC ───────────────────────────────────────────────────────────
OB_LOOKBACK       = 50
FVG_MIN_SIZE_PIPS = 3.0
SWING_LOOKBACK    = 5
LIQUIDITY_BUFFER  = 0.0002

# ── Notifications ─────────────────────────────────────────────────────────────
TELEGRAM_TOKEN   = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

GREENAPI_URL      = os.getenv("GREENAPI_URL", "")
GREENAPI_INSTANCE = os.getenv("GREENAPI_INSTANCE", "")
GREENAPI_TOKEN    = os.getenv("GREENAPI_TOKEN", "")
GREENAPI_PHONE    = os.getenv("GREENAPI_PHONE", "")
