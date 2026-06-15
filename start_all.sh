#!/bin/bash
# One-command launcher: starts MT5, the bot, and the dashboard together.
# Usage: ./start_all.sh

export WINEPREFIX=~/.wine_mt5
export WINEDEBUG=-all
export DISPLAY=${DISPLAY:-:0}

cd "$(dirname "$0")"
WINE_PATH="Z:\\home\\$(whoami)\\forex_bot"

# ── 1. Start MT5 terminal ────────────────────────────────────────────────────
echo "[1/3] Starting MetaTrader 5 terminal..."
wine "C:/Program Files/MetaTrader 5/terminal64.exe" &
MT5_PID=$!

echo "      Waiting 15 seconds for MT5 to connect to broker..."
sleep 15

# ── 2. Start the dashboard (Linux native Python — no Wine needed) ────────────
echo "[2/3] Starting dashboard on http://localhost:8080 ..."
source "$(dirname "$0")/venv/bin/activate"
python3 run_dashboard.py &
DASH_PID=$!
sleep 2

# ── 3. Start the bot (Wine Python + MT5 package) ────────────────────────────
echo "[3/3] Starting trading bot..."
echo ""
echo "  Dashboard → http://localhost:8080"
echo "  Press Ctrl+C to stop everything."
echo ""

cleanup() {
    echo ""
    echo "Stopping all processes..."
    kill $DASH_PID 2>/dev/null
    kill $MT5_PID  2>/dev/null
    exit 0
}
trap cleanup SIGINT SIGTERM

wine python "$WINE_PATH\\main.py"
cleanup
