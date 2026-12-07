"""News and sentiment data service facade."""

from __future__ import annotations

import pandas as pd

from data import mock_data
from data.providers import alpha_vantage_provider, sec_edgar_provider
from services.settings_service import should_use_alpha_vantage

_INSIDER_COLUMNS = [
    "Date",
    "Executive",
    "Title",
    "Security",
    "Type",
    "Shares",
    "Share Price",
    "Value",
]


def get_news_items(ticker: str, limit: int = 8) -> pd.DataFrame:
    """Return latest news items."""
    if should_use_alpha_vantage("news") and alpha_vantage_provider.is_configured():
        try:
            return alpha_vantage_provider.get_news_sentiment(ticker, limit)
        except alpha_vantage_provider.AlphaVantageError:
            pass

    news = mock_data.get_news_items(ticker, limit=limit)
    news.attrs["source"] = "Mock fallback"
    return news


def get_sentiment_scores() -> pd.DataFrame:
    """Return sentiment source scores."""
    # TODO: Replace with NLP sentiment pipeline output.
    return mock_data.get_sentiment_scores()


def get_insider_transactions(ticker: str, limit: int = 50) -> pd.DataFrame:
    """Return recent insider transactions from live sources only (never mock prices).

    Order: Alpha Vantage when configured, then SEC EDGAR Form 4.
    If neither has usable data, returns an empty frame with an explanatory message.
    """
    errors: list[str] = []

    if should_use_alpha_vantage("news") and alpha_vantage_provider.is_configured():
        try:
            return alpha_vantage_provider.get_insider_transactions(ticker, limit)
        except alpha_vantage_provider.AlphaVantageError as exc:
            errors.append(f"Alpha Vantage: {exc}")

    try:
        return sec_edgar_provider.get_insider_transactions(ticker, limit)
    except sec_edgar_provider.SecEdgarError as exc:
        errors.append(f"SEC EDGAR: {exc}")

    empty = pd.DataFrame(columns=_INSIDER_COLUMNS)
    empty.attrs["source"] = "Unavailable"
    empty.attrs["message"] = (
        "No live insider transactions available. "
        + (" · ".join(errors) if errors else "No provider returned data.")
        + " Synthetic/mock insider prices are disabled."
    )
    return empty


def get_news_sentiment_summary(ticker: str, limit: int = 20) -> dict:
    """Return aggregate sentiment metrics from recent ticker news."""
    news = get_news_items(ticker, limit)
    if news.empty:
        return {
            "source": news.attrs.get("source", "Unknown"),
            "positive": 0,
            "neutral": 0,
            "negative": 0,
            "composite": 50,
        }

    counts = news["Sentiment"].value_counts()
    score_map = {"Positive": 80, "Neutral": 50, "Negative": 20}
    scored = news["Sentiment"].map(score_map).fillna(50)
    return {
        "source": news.attrs.get("source", "Unknown"),
        "positive": int(counts.get("Positive", 0)),
        "neutral": int(counts.get("Neutral", 0)),
        "negative": int(counts.get("Negative", 0)),
        "composite": round(float(scored.mean()), 2),
    }


def get_key_risks(ticker: str, *, news_limit: int = 30, max_items: int = 8) -> dict:
    """Return live-derived key risk bullets (never mock)."""
    from services.news_signal_service import get_key_risks as derive_key_risks

    return derive_key_risks(ticker, news_limit=news_limit, max_items=max_items)


def get_market_catalysts(ticker: str, *, news_limit: int = 30, max_items: int = 8) -> dict:
    """Return live-derived market catalyst bullets (never mock)."""
    from services.news_signal_service import get_market_catalysts as derive_market_catalysts

    return derive_market_catalysts(ticker, news_limit=news_limit, max_items=max_items)
