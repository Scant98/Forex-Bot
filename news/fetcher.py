"""
Real-time news fetcher.

Sources (all free, no auth required):
  - ForexLive RSS
  - FXStreet RSS
  - Reuters Business RSS

Falls back gracefully when feeds are unreachable.
Results are cached for NEWS_CACHE_SECONDS.
"""
import time
from datetime import datetime, timezone
from typing import Any

import feedparser
import requests

from utils.logger import logger
from config.settings import NEWS_CACHE_SECONDS, ALPHA_VANTAGE_KEY

_RSS_FEEDS = {
    "ForexLive": "https://www.forexlive.com/feed/news",
    "FXStreet":  "https://www.fxstreet.com/rss/news",
    "Reuters":   "https://feeds.reuters.com/reuters/businessNews",
}

_rss_cache: list[dict]  = []
_rss_cache_ts: float    = 0.0

_av_cache: dict[str, dict] = {}   # keyed by symbol
_av_cache_ts: dict[str, float] = {}


def _fetch_rss() -> list[dict]:
    """Fetch and merge all RSS feeds into a flat list of article dicts."""
    global _rss_cache, _rss_cache_ts
    if time.time() - _rss_cache_ts < NEWS_CACHE_SECONDS and _rss_cache:
        return _rss_cache

    articles = []
    for source, url in _RSS_FEEDS.items():
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries[:20]:  # last 20 articles per feed
                articles.append({
                    "source":  source,
                    "title":   entry.get("title", ""),
                    "summary": entry.get("summary", entry.get("description", "")),
                    "link":    entry.get("link", ""),
                    "published": entry.get("published", ""),
                })
        except Exception as e:
            logger.debug(f"RSS fetch failed ({source}): {e}")

    _rss_cache    = articles
    _rss_cache_ts = time.time()
    logger.debug(f"RSS cache refreshed: {len(articles)} articles from {len(_RSS_FEEDS)} feeds")
    return articles


def _fetch_alpha_vantage(symbol: str) -> dict:
    """
    Fetch news sentiment for a forex pair from Alpha Vantage.
    Returns the raw API response dict, or {} on failure / no key.
    Rate limit: 5 calls/min, 500/day on free tier.
    """
    if not ALPHA_VANTAGE_KEY:
        return {}

    if time.time() - _av_cache_ts.get(symbol, 0) < NEWS_CACHE_SECONDS:
        return _av_cache.get(symbol, {})

    av_ticker = f"FOREX:{symbol}"
    url = (
        f"https://www.alphavantage.co/query"
        f"?function=NEWS_SENTIMENT&tickers={av_ticker}"
        f"&sort=LATEST&limit=20&apikey={ALPHA_VANTAGE_KEY}"
    )
    try:
        resp = requests.get(url, timeout=15)
        if resp.status_code == 200:
            data = resp.json()
            _av_cache[symbol]    = data
            _av_cache_ts[symbol] = time.time()
            return data
    except Exception as e:
        logger.debug(f"Alpha Vantage fetch failed ({symbol}): {e}")

    return {}


def get_rss_articles() -> list[dict]:
    """Public accessor for the merged RSS article list."""
    return _fetch_rss()


def get_av_sentiment(symbol: str) -> dict:
    """
    Return Alpha Vantage sentiment summary for a symbol, or empty dict.
    Keys: overall_sentiment_score, overall_sentiment_label, feed (list of articles).
    """
    return _fetch_alpha_vantage(symbol)
