#!/bin/bash
# Watchdog — monitors MT5, the trading bot, and the dashboard.
# Restarts any component that has crashed OR hung. Runs every 30 seconds.

export WINEPREFIX=~/.wine_mt5
export WINEDEBUG=-all
export DISPLAY=${DISPLAY:-:0}

BOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG="$BOT_DIR/logs/watchdog.log"
BOT_PID_FILE="/tmp/forex_bot.pid"
BOT_START_FILE="/tmp/forex_bot_start_ts"

# A hung bot (process alive, but stuck — e.g. lost MT5 IPC and never
# recovered, as happened 2026-07-05: the process sat idle for 3 days
# because bot_is_running() only checks the PID, not progress) is detected
# by log staleness instead. Grace period covers normal startup time
# (MT5 sync ~4-5 min) so we don't flag a freshly-started bot as hung.
STALE_MINUTES=15
STARTUP_GRACE_MINUTES=8

# Dashboard disabled to save RAM on the server (2.5GB total, tight with
# Wine + MT5 + Xvfb + bot already running). Flip to true to re-enable.
RUN_DASHBOARD=false

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG"
}

bot_is_running() {
    [ -f "$BOT_PID_FILE" ] && kill -0 "$(cat "$BOT_PID_FILE")" 2>/dev/null
}

bot_within_startup_grace() {
    [ -f "$BOT_START_FILE" ] || return 1
    local started_at now age_min
    started_at=$(cat "$BOT_START_FILE" 2>/dev/null) || return 1
    now=$(date +%s)
    age_min=$(( (now - started_at) / 60 ))
    [ "$age_min" -lt "$STARTUP_GRACE_MINUTES" ]
}

bot_log_stale() {
    local latest age_min
    latest=$(ls -t "$BOT_DIR"/logs/bot_*.log 2>/dev/null | head -1)
    [ -z "$latest" ] && return 1   # no log yet — let startup grace handle it
    age_min=$(( ( $(date +%s) - $(stat -c %Y "$latest") ) / 60 ))
    [ "$age_min" -ge "$STALE_MINUTES" ]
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
    date +%s > "$BOT_START_FILE"
    log "Bot launched"
}

# Kills the whole wine process chain (start.exe + python.exe), not just the
# start_bot.sh wrapper — python.exe gets reparented under wine and is not a
# child of the bash wrapper's PID, so a plain `kill $BOT_PID` leaves it running.
kill_bot() {
    pkill -f "start\.exe /exec python"        2>/dev/null
    pkill -f "python\.exe -c"                 2>/dev/null
    if [ -f "$BOT_PID_FILE" ]; then
        kill "$(cat "$BOT_PID_FILE")" 2>/dev/null
        rm -f "$BOT_PID_FILE"
    fi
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
if [ "$RUN_DASHBOARD" = true ]; then
    pgrep -f "run_dashboard.py"  > /dev/null || start_dashboard
fi

# Counts rapid bot-restart cycles (e.g. bot exiting immediately with an
# MT5 IPC timeout right after the machine wakes from suspend, because MT5
# itself hasn't finished reconnecting yet). If the bot can't even survive
# through the startup grace period several times in a row, restarting the
# bot alone is pointless — restart MT5 too. Resets whenever the bot is
# confirmed alive past its grace period.
BOT_CRASH_STREAK=0
CRASH_STREAK_MT5_RESTART=3

while true; do
    sleep 30

    # ── MT5 ──────────────────────────────────────────────────────────────
    if ! pgrep -f "terminal64.exe" > /dev/null; then
        log "ALERT: MT5 crashed"
        # Kill the bot too — it can't run without MT5
        kill_bot
        start_mt5
        start_bot
        BOT_CRASH_STREAK=0
    fi

    # ── Bot ──────────────────────────────────────────────────────────────
    if ! bot_is_running; then
        log "ALERT: Bot crashed"
        BOT_CRASH_STREAK=$((BOT_CRASH_STREAK + 1))
        if [ "$BOT_CRASH_STREAK" -ge "$CRASH_STREAK_MT5_RESTART" ]; then
            log "ALERT: Bot crashed $BOT_CRASH_STREAK times in a row — MT5 IPC likely stuck, restarting MT5 too"
            kill_bot
            pkill -f "terminal64.exe" 2>/dev/null
            start_mt5
            BOT_CRASH_STREAK=0
        fi
        start_bot
    elif ! bot_within_startup_grace && bot_log_stale; then
        log "ALERT: Bot log has not been written to in ${STALE_MINUTES}+ min — hung, restarting"
        kill_bot
        start_bot
    elif bot_is_running && ! bot_within_startup_grace; then
        # Alive and past grace period without being flagged stale — healthy.
        BOT_CRASH_STREAK=0
    fi

    # ── Dashboard ────────────────────────────────────────────────────────
    if [ "$RUN_DASHBOARD" = true ] && ! pgrep -f "run_dashboard.py" > /dev/null; then
        log "ALERT: Dashboard crashed"
        start_dashboard
    fi
done
