import sys
import io
from loguru import logger
from pathlib import Path

# Force UTF-8 output so ✓/✗ symbols work on Windows console under Wine
if hasattr(sys.stdout, 'buffer'):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'buffer'):
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

LOG_DIR = Path(__file__).parent.parent / "logs"
LOG_DIR.mkdir(exist_ok=True)

logger.remove()

# Only log to stdout when running in an interactive terminal.
# When launched by the watchdog, stdout is redirected to the log file and
# the file handler below also writes there — adding stdout would double every line.
try:
    _is_tty = sys.stdout.isatty()
except Exception:
    _is_tty = False

if _is_tty:
    logger.add(
        sys.stdout,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{line}</cyan> — <level>{message}</level>",
        level="INFO",
        colorize=True,
    )

logger.add(
    LOG_DIR / "bot_{time:YYYY-MM-DD}.log",
    rotation="00:00",
    retention="14 days",
    compression="zip",
    format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{line} — {message}",
    level="DEBUG",
)

logger.add(
    LOG_DIR / "trades.log",
    format="{time:YYYY-MM-DD HH:mm:ss} | {message}",
    filter=lambda r: "TRADE" in r["message"],
    rotation="1 week",
    retention="30 days",
)
