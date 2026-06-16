import os
from dotenv import load_dotenv

load_dotenv()

# MT5 Connection
MT5_LOGIN = int(os.getenv("MT5_LOGIN", 0))
MT5_PASSWORD = os.getenv("MT5_PASSWORD", "")
MT5_SERVER = os.getenv("MT5_SERVER", "")

# Trading pairs and timeframes
# JustMarkets uses .ecn suffix — update this if you switch brokers
SYMBOLS = ["EURUSD.ecn", "GBPUSD.ecn", "USDJPY.ecn", "AUDUSD.ecn", "USDCAD.ecn", "XAUUSD.ecn", "BTCUSD.ecn", "GBPJPY.ecn", "XAGUSD.ecn"]

# Timeframe constants (MT5 values set in connector)
TIMEFRAME_M1  = "M1"
TIMEFRAME_M5  = "M5"
TIMEFRAME_M15 = "M15"
TIMEFRAME_H1  = "H1"
TIMEFRAME_H4  = "H4"
TIMEFRAME_D1  = "D1"

# HTF for bias / structure, LTF for entry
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

# --- Risk Management ---
RISK_PERCENT         = float(os.getenv("RISK_PERCENT", 1.0))
MAX_DAILY_LOSS_PCT   = float(os.getenv("MAX_DAILY_LOSS_PERCENT", 3.0))
MAX_OPEN_TRADES      = int(os.getenv("MAX_OPEN_TRADES", 5))
MIN_RR_RATIO         = 1.5   # Minimum reward:risk required to take a trade
BOT_MAGIC            = int(os.getenv("BOT_MAGIC_NUMBER", 20260615))

# --- Scalping Mode ---
SCALPING_HTF            = TIMEFRAME_M15   # structure / trend bias
SCALPING_MTF            = TIMEFRAME_M5    # SMC zones + EMA ribbon
SCALPING_LTF            = TIMEFRAME_M1    # entry timing (OTE / FVG / pattern)
SCALPING_CONFLUENCE_MIN = 5               # raised from 3 — sweeps alone can't pass
SCALPING_CYCLE_MINUTES  = 1              # analyse every 1 minute
SCALPING_RR_MIN         = 1.5            # raised from 1.0 — need room above spread
SCALPING_MAX_OPEN_TRADES = 10            # reduced from 20
SCALPING_MAX_PER_SYMBOL  = 2            # reduced from 3 — stop stacking into losers

# Scalping quality gates
SCALPING_MAX_SPREAD_RATIO = 0.20         # skip if spread > 20% of ATR (too expensive)
SCALPING_SESSION_START_UTC = 7           # only scalp from 07:00 UTC (EU open)
SCALPING_SESSION_END_UTC   = 22          # until 22:00 UTC (covers EU + US sessions)
SCALPING_SYMBOL_COOLDOWN_LOSSES = 2      # consecutive SLs on same symbol → 30 min pause
SCALPING_TIMEOUT_HOURS          = 4      # auto-close scalping positions open longer than this
DAILY_PROFIT_TARGET_PCT         = 3.0    # stop new trades once daily profit ≥ this % of balance

# Partial take-profit: close this fraction of the position at 1R profit
PARTIAL_CLOSE_RATIO = 0.5

# ── Trail (protected scalping) mode ─────────────────────────────────────────
# Same entry signals as scalping but SL trails much earlier to protect gains.
TRAIL_BREAKEVEN_R  = 0.5    # move SL to breakeven at 0.5R profit (scalping uses 1.0R)
TRAIL_START_R      = 0.3    # begin trailing SL at 0.3R profit
TRAIL_STEP_R       = 0.25   # trail SL this many R-multiples behind price

# ── Quick Dump mode (Gold flash scalping) ────────────────────────────────────
# Opens a batch of micro-lot XAUUSD positions on M1 momentum.
# Fixed TP/SL in pips; closes and immediately reopens on next signal.
QUICK_DUMP_SYMBOL        = "XAUUSD.ecn"
QUICK_DUMP_TP_PIPS       = 15       # take-profit distance in pips
QUICK_DUMP_SL_PIPS       = 10       # stop-loss distance in pips
QUICK_DUMP_POSITIONS     = 3        # how many simultaneous micro-lot orders per batch
QUICK_DUMP_CYCLE_SECS    = 30       # analysis cycle in seconds
QUICK_DUMP_MAX_SPREAD_PIPS = 4      # skip batch if spread exceeds this (too expensive)
QUICK_DUMP_MOMENTUM_BARS   = 5      # candles used for direction detection
QUICK_DUMP_MOMENTUM_MIN    = 4      # minimum same-direction candles required out of 5

# Scalping EMA ribbon (M5 confirmation)
EMA_SCALP_FAST = 9
EMA_SCALP_SLOW = 21

# --- Strategy Thresholds ---
RSI_PERIOD      = 14
RSI_OVERSOLD    = 30
RSI_OVERBOUGHT  = 70
MA_FAST         = 20
MA_SLOW         = 50
MA_TREND        = 200
BREAKOUT_PERIOD = 20    # bars for high/low breakout detection

# --- Liquidity / SMC Settings ---
OB_LOOKBACK         = 50    # bars to look back for order blocks
FVG_MIN_SIZE_PIPS   = 3.0   # minimum FVG size in pips to be considered
SWING_LOOKBACK      = 5     # bars each side to define a swing high/low
LIQUIDITY_BUFFER    = 0.0002  # price buffer above/below liquidity levels

# --- Confluence Scoring ---
# Max achievable score ~20. Trade fires when total >= CONFLUENCE_MIN.
CONFLUENCE_MIN = 7  # raised from 5 — more selective with more signals available

# Per-symbol overrides — bypasses the adaptive min for that symbol only
SYMBOL_CONFLUENCE_MIN: dict[str, int] = {
    "BTCUSD.ecn": 4,
    "BTCUSD":     4,
}

# Original signals (max 10)
SCORE_MARKET_STRUCTURE  = 2   # BOS or CHoCH in direction
SCORE_ORDER_BLOCK       = 2   # price at order block
SCORE_FVG               = 1   # fair value gap present
SCORE_LIQUIDITY_SWEEP   = 2   # recent liquidity grab
SCORE_RSI               = 1   # RSI not extreme against direction
SCORE_MA_TREND          = 1   # EMA stack aligned
SCORE_BREAKOUT          = 1   # breakout of recent range

# New signals (max +10)
SCORE_OTE               = 1   # price in premium/discount zone or OTE (62-79% fib)
SCORE_PATTERN           = 1   # engulfing / pin bar / morning-evening star at key level
SCORE_DIVERGENCE        = 1   # RSI or MACD divergence supports direction
SCORE_ADX               = 1   # ADX > threshold and +DI/-DI aligned
SCORE_SUPERTREND        = 1   # Supertrend direction matches trade direction
SCORE_BREAKER           = 2   # price at breaker block (failed OB flipped)
SCORE_CURRENCY_STR      = 1   # base/quote currency strength aligned
SCORE_NEWS_SENTIMENT    = 2   # news sentiment supports direction

# Scalping-specific signals
SCORE_VWAP              = 2   # price on correct side of daily VWAP
SCORE_EMA_RIBBON        = 2   # 9/21 EMA ribbon aligned with direction on M5
SCORE_VOLUME_SPIKE      = 1   # entry candle volume > 1.5× 20-bar average

# --- ICT / Fibonacci ---
OTE_FIBO_LOW    = 0.62    # OTE zone start (62% retracement)
OTE_FIBO_HIGH   = 0.786   # OTE zone end   (78.6% retracement)
EQUILIBRIUM     = 0.5     # 50% level — premium/discount boundary

# --- ADX ---
ADX_PERIOD    = 14
ADX_THRESHOLD = 25        # below this = ranging, skip ADX trend trades

# --- Supertrend ---
ST_PERIOD     = 10
ST_MULTIPLIER = 3.0

# --- News ---
NEWS_BLOCK_MINUTES    = 30   # block new trades N mins before/after high-impact event
NEWS_CAUTION_MINUTES  = 60   # caution window for medium-impact events
ALPHA_VANTAGE_KEY     = os.getenv("ALPHA_VANTAGE_KEY", "")
NEWS_CACHE_SECONDS    = 900  # cache news/calendar for 15 minutes

# Currencies relevant to each symbol (for news filtering)
SYMBOL_CURRENCIES = {
    "EURUSD.ecn": ["EUR", "USD"],
    "GBPUSD.ecn": ["GBP", "USD"],
    "USDJPY.ecn": ["USD", "JPY"],
    "AUDUSD.ecn": ["AUD", "USD"],
    "USDCAD.ecn": ["USD", "CAD"],
    "XAUUSD.ecn": ["USD"],
    "BTCUSD.ecn": ["USD"],
    "GBPJPY.ecn": ["GBP", "JPY"],
    "XAGUSD.ecn": ["USD"],
    # plain names kept as fallback for other brokers
    "EURUSD": ["EUR", "USD"],
    "GBPUSD": ["GBP", "USD"],
    "USDJPY": ["USD", "JPY"],
    "AUDUSD": ["AUD", "USD"],
    "USDCAD": ["USD", "CAD"],
    "NZDUSD": ["NZD", "USD"],
    "USDCHF": ["USD", "CHF"],
    "XAUUSD": ["USD"],
}

# --- Telegram ---
TELEGRAM_TOKEN   = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# --- WhatsApp (Green API) ---
GREENAPI_URL      = os.getenv("GREENAPI_URL", "")
GREENAPI_INSTANCE = os.getenv("GREENAPI_INSTANCE", "")
GREENAPI_TOKEN    = os.getenv("GREENAPI_TOKEN", "")
GREENAPI_PHONE    = os.getenv("GREENAPI_PHONE", "")
