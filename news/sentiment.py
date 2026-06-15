"""
Forex-aware news sentiment analyser.

Combines VADER (general NLP sentiment) with domain-specific keyword boosters for
each major currency. A generic negative/positive sentence about "the Fed" or
"NFP beats" means very different things for USD than for EUR.

Usage:
    score = analyse_pair_sentiment("EURUSD", articles)
    # score in [-1.0, +1.0]; positive = bullish for base (EUR), negative = bearish
"""
from __future__ import annotations

from utils.logger import logger

try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    _vader = SentimentIntensityAnalyzer()
    _VADER_AVAILABLE = True
except ImportError:
    _vader = None
    _VADER_AVAILABLE = False
    logger.warning("vaderSentiment not installed — using keyword-only sentiment")

# ── Currency keyword boosters ─────────────────────────────────────────────────
# Phrases that are BULLISH for a given currency
_BULLISH: dict[str, list[str]] = {
    "USD": [
        "fed rate hike", "hawkish fed", "dollar strength", "nfp beats", "strong jobs",
        "us gdp beat", "inflation beats", "fed tightening", "strong retail sales",
        "dollar rallies", "rate hike expectations", "dxy rises",
    ],
    "EUR": [
        "ecb rate hike", "hawkish ecb", "eurozone gdp beat", "euro strength",
        "ecb tightening", "german gdp", "eurozone inflation beats",
    ],
    "GBP": [
        "boe rate hike", "hawkish boe", "uk gdp beat", "sterling strength",
        "pound rallies", "uk employment beat", "boe tightening",
    ],
    "JPY": [
        "boj rate hike", "boj tightening", "yen strength", "risk off",
        "safe haven demand", "yen rallies", "japan inflation beats",
    ],
    "AUD": [
        "rba rate hike", "hawkish rba", "australia gdp beat", "aussie strength",
        "iron ore rises", "china growth", "commodity prices rise", "rba tightening",
    ],
    "CAD": [
        "boc rate hike", "hawkish boc", "oil prices rise", "canada employment beat",
        "loonie strength", "wti rises", "crude oil rally",
    ],
    "NZD": [
        "rbnz rate hike", "hawkish rbnz", "nzd strength", "new zealand gdp beat",
    ],
    "CHF": [
        "snb rate hike", "swiss franc strength", "safe haven", "risk off",
        "geopolitical risk", "snb tightening",
    ],
    "XAU": [
        "gold rally", "safe haven demand", "inflation fears", "rate cut expectations",
        "dollar weakness", "geopolitical tension", "gold prices rise", "bullion gains",
    ],
}

_BEARISH: dict[str, list[str]] = {
    "USD": [
        "fed rate cut", "dovish fed", "dollar weakness", "nfp misses", "weak jobs",
        "us recession fears", "inflation misses", "fed easing", "dxy falls",
        "rate cut expectations", "dollar selloff",
    ],
    "EUR": [
        "ecb rate cut", "dovish ecb", "eurozone recession", "euro weakness",
        "ecb easing", "eurozone gdp miss", "eu debt crisis", "euro falls",
    ],
    "GBP": [
        "boe rate cut", "dovish boe", "uk recession", "sterling weakness",
        "pound falls", "uk gdp miss", "hard brexit", "boe easing",
    ],
    "JPY": [
        "boj easing", "yen weakness", "risk on", "yen falls", "boj stimulus",
        "japan deflation", "boj negative rates",
    ],
    "AUD": [
        "rba rate cut", "dovish rba", "australia recession", "aussie falls",
        "china slowdown", "commodity selloff", "iron ore falls",
    ],
    "CAD": [
        "boc rate cut", "dovish boc", "oil prices fall", "canada recession",
        "loonie weakness", "wti falls", "crude oil selloff",
    ],
    "NZD": [
        "rbnz rate cut", "dovish rbnz", "nzd weakness", "new zealand recession",
    ],
    "CHF": [
        "snb rate cut", "swiss franc weakness", "risk on", "snb intervention",
    ],
    "XAU": [
        "gold falls", "gold selloff", "risk on rally", "rate hike fears",
        "dollar strength", "gold bear", "bullion drops",
    ],
}


def _keyword_score(text: str, currency: str) -> float:
    """
    Score how bullish/bearish a text chunk is for a specific currency.
    Returns a value in approximately [-1, +1].
    """
    text_lower = text.lower()
    bull = sum(1 for kw in _BULLISH.get(currency, []) if kw in text_lower)
    bear = sum(1 for kw in _BEARISH.get(currency, []) if kw in text_lower)
    total = bull + bear
    if total == 0:
        return 0.0
    return (bull - bear) / total


def _vader_score(text: str) -> float:
    if not _VADER_AVAILABLE or _vader is None:
        return 0.0
    return _vader.polarity_scores(text)["compound"]  # -1 to +1


def score_article(article: dict, currency: str) -> float:
    """
    Combined sentiment score for a single article and target currency.
    Blends VADER (general tone) 40% + forex keyword score 60%.
    """
    text = f"{article.get('title', '')} {article.get('summary', '')}"
    if not text.strip():
        return 0.0

    vader_s   = _vader_score(text)
    keyword_s = _keyword_score(text, currency)

    return 0.4 * vader_s + 0.6 * keyword_s


def analyse_pair_sentiment(
    symbol: str,
    articles: list[dict],
    av_data: dict | None = None,
    top_n: int = 10,
) -> dict:
    """
    Compute sentiment for a forex pair by scoring its base and quote currencies.

    Returns:
        {
          "base_score":   float,   # bullish = positive, bearish = negative
          "quote_score":  float,
          "net_score":    float,   # base_score - quote_score (+ve = bullish pair)
          "label":        str,     # Bullish / Slightly Bullish / Neutral / Slightly Bearish / Bearish
          "direction":    str | None,  # 'BUY', 'SELL', or None
          "article_count": int,
        }
    """
    # Strip XAUUSD → "XAU", "USD"
    if len(symbol) == 6:
        base, quote = symbol[:3], symbol[3:]
    else:
        base, quote = symbol, "USD"

    # ── Priority: Alpha Vantage (ticker-specific) ─────────────────────────────
    if av_data and "feed" in av_data:
        scores = []
        for item in av_data["feed"][:top_n]:
            for ts in item.get("ticker_sentiment", []):
                if ts.get("ticker", "") == f"FOREX:{symbol}":
                    try:
                        scores.append(float(ts["ticker_sentiment_score"]))
                    except (ValueError, KeyError):
                        pass
        if scores:
            avg = sum(scores) / len(scores)
            label, direction = _label(avg, 0.0)
            return {
                "base_score": avg, "quote_score": 0.0, "net_score": avg,
                "label": label, "direction": direction,
                "article_count": len(scores), "source": "alphavantage",
            }

    # ── Fallback: RSS keyword/VADER scoring ───────────────────────────────────
    if not articles:
        return _neutral(symbol)

    base_scores  = [score_article(a, base)  for a in articles[:top_n]]
    quote_scores = [score_article(a, quote) for a in articles[:top_n]]

    base_avg  = sum(base_scores)  / len(base_scores)  if base_scores  else 0.0
    quote_avg = sum(quote_scores) / len(quote_scores) if quote_scores else 0.0
    net       = base_avg - quote_avg

    label, direction = _label(net, base_avg)
    return {
        "base_score":    round(base_avg, 4),
        "quote_score":   round(quote_avg, 4),
        "net_score":     round(net, 4),
        "label":         label,
        "direction":     direction,
        "article_count": len(articles[:top_n]),
        "source":        "rss+vader",
    }


def _label(net: float, base: float) -> tuple[str, str | None]:
    if   net >  0.15: return "Bullish",          "BUY"
    elif net >  0.05: return "Slightly Bullish",  "BUY"
    elif net < -0.15: return "Bearish",           "SELL"
    elif net < -0.05: return "Slightly Bearish",  "SELL"
    else:             return "Neutral",            None


def _neutral(symbol: str) -> dict:
    return {
        "base_score": 0.0, "quote_score": 0.0, "net_score": 0.0,
        "label": "Neutral", "direction": None, "article_count": 0, "source": "none",
    }
