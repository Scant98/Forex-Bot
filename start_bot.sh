#!/bin/bash
# Runs the trading bot using Wine's Python (which has MetaTrader5 package).
# MT5 terminal must already be running (start_mt5.sh) before this.

PID_FILE="/tmp/forex_bot.pid"

# Prevent duplicate instances
if [ -f "$PID_FILE" ]; then
    OLD_PID=$(cat "$PID_FILE")
    if kill -0 "$OLD_PID" 2>/dev/null; then
        echo "Bot already running (PID $OLD_PID). Exiting."
        exit 1
    fi
fi

export WINEPREFIX=~/.wine_mt5
export WINEDEBUG=-all
export DISPLAY=${DISPLAY:-:0}
export PYTHONIOENCODING=utf-8

UNIX_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BOT_DIR="Z:$(echo "$UNIX_DIR" | sed 's/\//\\/g')"

echo ""
echo "  Starting Forex Bot (Wine Python)..."
echo "  Logs: tail -f ~/Projects/forex_bot/logs/bot_$(date +%Y-%m-%d).log"
echo "  Press Ctrl+C to stop."
echo ""

# Write PID and clean up on exit
echo $$ > "$PID_FILE"
trap "rm -f $PID_FILE" EXIT

wine python -c "
import sys, os
sys.path.insert(0, r'$BOT_DIR')
os.chdir(r'$BOT_DIR')
exec(open(r'$BOT_DIR\\main.py').read())
"
