"""
News filter — single entry point for the confluence engine.

Builds a `NewsState` object once per bot cycle, then answers questions like:
  - Is trading blocked for EURUSD right now?
  - What is the sentiment score for GBPUSD?
  - Is there caution warranted for USDJPY?

All network calls happen lazily on first access and are cached inside the
fetcher and calendar modules.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from utils.logger import logger
from config.settings import SYMBOL_CURRENCIES, SCORE_NEWS_SENTIMENT
from news.economic_calendar import should_block_trading, is_caution_period
from news.fetcher import get_rss_articles, get_av_sentiment
from news.sentiment import analyse_pair_sentiment


@dataclass
class NewsState:
    """Snapshot of news conditions at the time of the bot cycle."""
    blocked:   dict[str, tuple[bool, str]] = field(default_factory=dict)  # symbol → (blocked, reason)
    caution:   dict[str, bool]             = field(default_factory=dict)  # symbol → bool
    sentiment: dict[str, dict]             = field(default_factory=dict)  # symbol → sentiment dict
    fetched_at: float = field(default_factory=time.time)

    def is_blocked(self, symbol: str) -> tuple[bool, str]:
        return self.blocked.get(symbol, (False, ""))

    def is_caution(self, symbol: str) -> bool:
        return self.caution.get(symbol, False)

    def get_sentiment(self, symbol: str) -> dict:
        return self.sentiment.get(symbol, {})

    def sentiment_score(self, symbol: str, direction: str) -> int:
        """
        Returns the news sentiment score contribution (0 to SCORE_NEWS_SENTIMENT).
        Full score if sentiment strongly agrees, partial if slightly agrees.
        """
        s = self.get_sentiment(symbol)
        if not s or s.get("direction") is None:
            return 0
        if s["direction"] == direction:
            net = abs(s.get("net_score", 0))
            if net > 0.15:
                return SCORE_NEWS_SENTIMENT          # strong signal
            return max(1, SCORE_NEWS_SENTIMENT - 1)  # slight signal
        return 0


def build_news_state(symbols: list[str]) -> NewsState:
    """
    Fetch all news data needed for a bot cycle and return a NewsState.
    Called once per cycle in main.py, result passed to score_setup().
    """
    state = NewsState()
    articles = get_rss_articles()  # cached

    for symbol in symbols:
        currencies = SYMBOL_CURRENCIES.get(symbol, [])

        # Calendar block check
        blocked, reason = should_block_trading(currencies)
        state.blocked[symbol] = (blocked, reason)
        if blocked:
            logger.info(f"[NEWS] {symbol} BLOCKED — {reason}")

        # Caution check
        state.caution[symbol] = is_caution_period(currencies)

        # Sentiment
        av_data = get_av_sentiment(symbol)
        state.sentiment[symbol] = analyse_pair_sentiment(symbol, articles, av_data)
        sent = state.sentiment[symbol]
        if sent.get("direction"):
            logger.info(
                f"[NEWS] {symbol} sentiment={sent['label']} "
                f"({sent['direction']}) net={sent['net_score']:+.3f} "
                f"source={sent.get('source','?')} articles={sent['article_count']}"
            )

    return state
