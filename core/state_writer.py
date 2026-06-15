"""
Writes a snapshot of bot state to data/live_state.json every cycle.
The dashboard process reads this file; the bot process writes it.
Keeping them in separate processes avoids any MT5 threading issues.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

STATE_PATH = Path(__file__).parent.parent / "data" / "live_state.json"


def write_live_state(
    account:             dict,
    open_positions:      list[dict],
    signal_scores:       dict,      # {symbol: {"BUY": float, "SELL": float}}
    regime:              str,
    in_kill_zone:        bool,
    session_name:        str,
    consecutive_losses:  int,
    paused:              bool,
    mode:                str = "normal",
    symbol_cooldowns:    dict | None = None,  # {symbol: unix_ts_until}
) -> None:
    import time as _time
    # Convert absolute timestamps to remaining seconds (easier for dashboard)
    cooldown_remaining = {}
    if symbol_cooldowns:
        now = _time.time()
        for sym, until in symbol_cooldowns.items():
            remaining = until - now
            if remaining > 0:
                cooldown_remaining[sym] = int(remaining)

    from config.settings import DAILY_PROFIT_TARGET_PCT, MAX_DAILY_LOSS_PCT
    state = {
        "updated_at":               datetime.now(timezone.utc).isoformat(),
        "account":                  account,
        "open_positions":           open_positions,
        "signal_scores":            signal_scores,
        "regime":                   regime,
        "in_kill_zone":             in_kill_zone,
        "session":                  session_name,
        "consecutive_losses":       consecutive_losses,
        "paused":                   paused,
        "mode":                     mode,
        "bot_running":              True,
        "symbol_cooldowns":         cooldown_remaining,
        "daily_profit_target_pct":  DAILY_PROFIT_TARGET_PCT,
        "daily_loss_limit_pct":     MAX_DAILY_LOSS_PCT,
    }
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(state, f)
    tmp.replace(STATE_PATH)   # atomic write — dashboard never reads a partial file


def mark_bot_stopped() -> None:
    if STATE_PATH.exists():
        try:
            with open(STATE_PATH) as f:
                s = json.load(f)
            s["bot_running"] = False
            s["updated_at"]  = datetime.now(timezone.utc).isoformat()
            with open(STATE_PATH, "w") as f:
                json.dump(s, f)
        except Exception:
            pass
