"""
Only trade during high-liquidity kill zones (UTC times):
  Asian:   00:00 – 03:00
  London:  07:00 – 10:00  (highest volume)
  NY:      13:00 – 16:00
  Overlap: 12:00 – 15:00 (London/NY — best for majors)
"""
from datetime import datetime, timezone

KILL_ZONES = [
    (0,  3),   # Asian
    (7,  10),  # London open
    (12, 16),  # NY / overlap
]


def in_kill_zone() -> bool:
    hour = datetime.now(timezone.utc).hour
    return any(start <= hour < end for start, end in KILL_ZONES)


def is_friday_close() -> bool:
    now = datetime.now(timezone.utc)
    return now.weekday() == 4 and now.hour >= 20


def can_trade() -> bool:
    if is_friday_close():
        return False
    return in_kill_zone()


def get_active_session() -> str:
    """Return the name of the currently active kill zone, or 'Off-session'."""
    hour = datetime.now(timezone.utc).hour
    if 0 <= hour < 3:
        return "Asian"
    if 7 <= hour < 10:
        return "London"
    if 12 <= hour < 16:
        return "NY / Overlap"
    return "Off-session"
