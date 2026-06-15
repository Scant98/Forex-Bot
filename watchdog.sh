#!/bin/bash
# Watchdog — monitors MT5, the trading bot, and the dashboard.
# Restarts any component that has crashed. Runs every 30 seconds.

export WINEPREFIX=~/.wine_mt5
export WINEDEBUG=-all
export DISPLAY=${DISPLAY:-:0}

BOT_DIR="/home/daniel/forex_bot"
WINE_PATH="Z:\\home\\daniel\\forex_bot"
LOG="$BOT_DIR/logs/watchdog.log"
BOT_PID_FILE="/tmp/forex_bot.pid"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG"
}

bot_is_running() {
    [ -f "$BOT_PID_FILE" ] && kill -0 "$(cat "$BOT_PID_FILE")" 2>/dev/null
}

start_mt5() {
    log "MT5 not running — starting..."
    wine "C:/Program Files/MetaTrader 5/terminal64.exe" &
    sleep 15   # give MT5 time to connect to broker before starting bot
    log "MT5 launched"
}

start_bot() {
    log "Bot not running — starting..."
    bash "$BOT_DIR/start_bot.sh" >> "$BOT_DIR/logs/bot_$(date +%Y-%m-%d).log" 2>&1 &
    log "Bot launched"
}

start_dashboard() {
    log "Dashboard not running — starting..."
    source "$BOT_DIR/venv/bin/activate"
    python3 "$BOT_DIR/run_dashboard.py" >> "$BOT_DIR/logs/dashboard.log" 2>&1 &
    log "Dashboard launched (PID $!)"
}

log "========================================="
log "Watchdog started"
log "========================================="

# Startup: only launch what isn't already running
pgrep -f "terminal64.exe"    > /dev/null || start_mt5
bot_is_running               || start_bot
pgrep -f "run_dashboard.py"  > /dev/null || start_dashboard

while true; do
    sleep 30

    # ── MT5 ──────────────────────────────────────────────────────────────
    if ! pgrep -f "terminal64.exe" > /dev/null; then
        log "ALERT: MT5 crashed"
        # Kill the bot too — it can't run without MT5
        if [ -f "$BOT_PID_FILE" ]; then
            kill "$(cat "$BOT_PID_FILE")" 2>/dev/null
            rm -f "$BOT_PID_FILE"
        fi
        start_mt5
        start_bot
    fi

    # ── Bot ──────────────────────────────────────────────────────────────
    if ! bot_is_running; then
        log "ALERT: Bot crashed"
        start_bot
    fi

    # ── Dashboard ────────────────────────────────────────────────────────
    if ! pgrep -f "run_dashboard.py" > /dev/null; then
        log "ALERT: Dashboard crashed"
        start_dashboard
    fi
done
