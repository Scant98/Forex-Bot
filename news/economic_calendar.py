"""
Economic Calendar — ForexFactory JSON feed.

Endpoint: https://nfs.faireconomy.media/ff_calendar_thisweek.json
Times are in Eastern Time (America/New_York). We convert to UTC for comparison.

Events are cached for NEWS_CACHE_SECONDS (default 15 min) to avoid hammering the
endpoint on every 15-min bot cycle.
"""
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from utils.logger import logger
from config.settings import NEWS_CACHE_SECONDS, NEWS_BLOCK_MINUTES, NEWS_CAUTION_MINUTES

_CALENDAR_URLS = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
]

_NY_TZ   = ZoneInfo("America/New_York")
_UTC_TZ  = timezone.utc

_cache: list[dict] = []
_cache_ts: float   = 0.0


def _fetch_raw() -> list[dict]:
    events = []
    for url in _CALENDAR_URLS:
        try:
            resp = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
            if resp.status_code == 200:
                events.extend(resp.json())
        except Exception as e:
            logger.warning(f"Calendar fetch failed ({url}): {e}")
    return events


def _parse_event_time(date_str: str, time_str: str) -> datetime | None:
    """Parse 'Jun 06, 2025' + '8:30am' → UTC datetime."""
    try:
        # Handle 'All Day' / 'Tentative' events with no fixed time
        if not time_str or time_str.lower() in ("all day", "tentative", ""):
            dt_naive = datetime.strptime(date_str, "%b %d, %Y")
            return dt_naive.replace(hour=0, tzinfo=_NY_TZ).astimezone(_UTC_TZ)
        dt_naive = datetime.strptime(f"{date_str} {time_str}", "%b %d, %Y %I:%M%p")
        return dt_naive.replace(tzinfo=_NY_TZ).astimezone(_UTC_TZ)
    except Exception:
        return None


def _get_events() -> list[dict]:
    global _cache, _cache_ts
    if _cache_ts > 0 and time.time() - _cache_ts < NEWS_CACHE_SECONDS:
        return _cache

    raw = _fetch_raw()
    parsed = []
    for ev in raw:
        dt = _parse_event_time(ev.get("date", ""), ev.get("time", ""))
        if dt is None:
            continue
        parsed.append({
            "title":    ev.get("title", ""),
            "currency": ev.get("country", "").upper(),
            "impact":   ev.get("impact", "").capitalize(),  # High / Medium / Low
            "dt_utc":   dt,
            "forecast": ev.get("forecast", ""),
            "previous": ev.get("previous", ""),
        })
    _cache    = parsed
    _cache_ts = time.time()
    logger.debug(f"Calendar refreshed: {len(parsed)} events loaded")
    return parsed


def get_upcoming_events(currencies: list[str], minutes_ahead: int = 60) -> list[dict]:
    """Return events affecting any of the given currencies within the next N minutes."""
    now    = datetime.now(_UTC_TZ)
    cutoff = now + timedelta(minutes=minutes_ahead)
    events = _get_events()
    return [
        e for e in events
        if e["currency"] in currencies
        and now <= e["dt_utc"] <= cutoff
    ]


def get_recent_events(currencies: list[str], minutes_past: int = 15) -> list[dict]:
    """Return high/medium impact events that fired in the last N minutes."""
    now   = datetime.now(_UTC_TZ)
    since = now - timedelta(minutes=minutes_past)
    events = _get_events()
    return [
        e for e in events
        if e["currency"] in currencies
        and since <= e["dt_utc"] <= now
        and e["impact"] in ("High", "Medium")
    ]


def should_block_trading(currencies: list[str]) -> tuple[bool, str]:
    """
    Returns (blocked: bool, reason: str).
    Blocks if:
      - A HIGH impact event for one of the currencies is within NEWS_BLOCK_MINUTES.
      - A HIGH impact event just fired within the last 15 min (volatility spike risk).
    """
    upcoming_high = [
        e for e in get_upcoming_events(currencies, NEWS_BLOCK_MINUTES)
        if e["impact"] == "High"
    ]
    if upcoming_high:
        names = [e["title"] for e in upcoming_high]
        return True, f"High-impact event imminent: {', '.join(names)}"

    recent_high = [
        e for e in get_recent_events(currencies, 15)
        if e["impact"] == "High"
    ]
    if recent_high:
        names = [e["title"] for e in recent_high]
        return True, f"High-impact event just released: {', '.join(names)}"

    return False, ""


def is_caution_period(currencies: list[str]) -> bool:
    """True if a medium-impact event is within NEWS_CAUTION_MINUTES."""
    medium = [
        e for e in get_upcoming_events(currencies, NEWS_CAUTION_MINUTES)
        if e["impact"] == "Medium"
    ]
    return len(medium) > 0
