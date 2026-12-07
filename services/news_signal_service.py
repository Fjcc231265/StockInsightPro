"""Derive key risks and market catalysts from live news only.

Never invents bullets. Conclusions are grounded in Alpha Vantage headlines,
summaries, topics, and (for catalysts) the live earnings calendar.
"""

from __future__ import annotations

import re
from typing import Any

import pandas as pd

from data.providers import alpha_vantage_provider
from services.settings_service import should_use_alpha_vantage

_RISK_KEYWORDS = (
    "lawsuit",
    "litigation",
    "investigation",
    "probe",
    "regulatory",
    "regulation",
    "fine",
    "penalty",
    "sanction",
    "ban",
    "downgrade",
    "price target cut",
    "cuts price target",
    "guidance cut",
    "cuts guidance",
    "misses estimates",
    "missed estimates",
    "earnings miss",
    "shortfall",
    "recall",
    "data breach",
    "cyberattack",
    "layoff",
    "job cut",
    "restructuring",
    "tariff",
    "headwind",
    "fraud",
    "default",
    "bankruptcy",
    "antitrust",
    "sec charge",
    "subpoena",
    "margin concern",
    "margin pressure",
    "supply concern",
    "export curb",
    "plunge",
    "slump",
)

_CATALYST_KEYWORDS = (
    "earnings",
    "results",
    "guidance raise",
    "raises guidance",
    "beats estimates",
    "beat estimates",
    "upgrade",
    "product launch",
    "unveils",
    "fda approval",
    "contract win",
    "partnership",
    "strategic deal",
    "buyback",
    "share repurchase",
    "dividend increase",
    "acquisition",
    "merger",
    "takeover",
    "ipo",
    "expansion",
    "wins appeal",
    "breakthrough",
)

_RISK_TOPICS = {
    "economy - monetary",
    "economy - fiscal",
    "economy - macro",
    "financial markets",
    "energy & transportation",
}

_CATALYST_TOPICS = {
    "earnings",
    "ipo",
    "mergers and acquisitions",
    "mergers & acquisitions",
}

_TICKER_NAME_HINTS = {
    "AAPL": ("apple",),
    "MSFT": ("microsoft",),
    "GOOGL": ("alphabet", "google"),
    "GOOG": ("alphabet", "google"),
    "AMZN": ("amazon",),
    "META": ("meta", "facebook"),
    "NVDA": ("nvidia",),
    "TSLA": ("tesla",),
    "TME": ("tencent music",),
    "BABA": ("alibaba",),
    "JD": ("jd.com", "jingdong"),
}


def filter_ticker_news(news: pd.DataFrame, ticker: str) -> pd.DataFrame:
    """Return live news rows that clearly mention the selected ticker/company."""
    if news is None or news.empty:
        return news
    aliases = _ticker_aliases(ticker)
    mask = []
    for _, row in news.iterrows():
        mask.append(
            _is_ticker_relevant(
                ticker,
                headline=str(row.get("Headline") or ""),
                summary=str(row.get("Summary") or ""),
                relevance=row.get("Relevance"),
                aliases=aliases,
            )
        )
    filtered = news.loc[mask].copy()
    if hasattr(news, "attrs"):
        filtered.attrs.update(dict(news.attrs))
    return filtered


def get_key_risks(ticker: str, *, news_limit: int = 30, max_items: int = 8) -> dict[str, Any]:
    """Return live-derived risk bullets for a ticker (never mock)."""
    news, news_error = _load_live_news(ticker, news_limit)
    if news is None or news.empty:
        return {
            "items": [],
            "source": "Unavailable",
            "message": news_error
            or f"No live key risks available for {ticker}. Mock risks are disabled.",
        }

    items = _extract_bullets(
        news,
        ticker=ticker,
        mode="risk",
        max_items=max_items,
    )
    if not items:
        return {
            "items": [],
            "source": news.attrs.get("source", "Alpha Vantage News Sentiment"),
            "message": (
                f"No clear risk signals found in recent live news for {ticker}. "
                "Mock risks are disabled."
            ),
        }

    return {
        "items": items,
        "source": news.attrs.get("source", "Alpha Vantage News Sentiment"),
        "message": None,
    }


def get_market_catalysts(ticker: str, *, news_limit: int = 30, max_items: int = 8) -> dict[str, Any]:
    """Return live-derived catalyst bullets for a ticker (never mock)."""
    news, news_error = _load_live_news(ticker, news_limit)
    items: list[str] = []
    sources: list[str] = []

    earnings_bullet = _live_earnings_catalyst(ticker)
    if earnings_bullet:
        items.append(earnings_bullet)
        sources.append("Alpha Vantage Earnings Calendar")

    if news is not None and not news.empty:
        sources.append(news.attrs.get("source", "Alpha Vantage News Sentiment"))
        remaining = max(0, max_items - len(items))
        items.extend(
            _extract_bullets(news, ticker=ticker, mode="catalyst", max_items=remaining)
        )

    if items:
        return {
            "items": items[:max_items],
            "source": " · ".join(dict.fromkeys(sources)) or "Live market data",
            "message": None,
        }

    if news_error and (news is None or news.empty):
        message = news_error
    else:
        message = (
            f"No clear market catalysts found in recent live news/earnings for {ticker}. "
            "Mock catalysts are disabled."
        )
    return {
        "items": [],
        "source": "Unavailable",
        "message": message,
    }


def _load_live_news(ticker: str, limit: int) -> tuple[pd.DataFrame | None, str | None]:
    if not should_use_alpha_vantage("news") or not alpha_vantage_provider.is_configured():
        return None, (
            f"Live news is not configured for {ticker}, so key risks/catalysts cannot be derived. "
            "Mock content is disabled."
        )
    try:
        return alpha_vantage_provider.get_news_sentiment(ticker, limit), None
    except alpha_vantage_provider.AlphaVantageError as exc:
        return None, (
            f"No live news available for {ticker} ({exc}). "
            "Mock risks/catalysts are disabled."
        )


def _live_earnings_catalyst(ticker: str) -> str | None:
    if not should_use_alpha_vantage("fundamentals") or not alpha_vantage_provider.is_configured():
        return None
    try:
        calendar = alpha_vantage_provider.get_earnings_calendar(ticker, "3month")
    except alpha_vantage_provider.AlphaVantageError:
        return None
    if calendar is None or calendar.empty:
        return None

    row = calendar.iloc[0]
    report_date = str(row.get("Report Date") or "").strip()
    eps = str(row.get("EPS Estimate") or "").strip()
    if not report_date or report_date.lower() == "nan":
        return None
    eps_text = f" · EPS estimate {eps}" if eps and eps.lower() not in {"", "nan", "none", "-"} else ""
    return (
        f"Upcoming earnings report on {report_date}{eps_text} "
        "(Alpha Vantage Earnings Calendar)."
    )


def _extract_bullets(news: pd.DataFrame, *, ticker: str, mode: str, max_items: int) -> list[str]:
    if max_items <= 0 or news.empty:
        return []

    aliases = _ticker_aliases(ticker)
    ranked: list[tuple[float, str, str]] = []
    for _, row in news.iterrows():
        headline = str(row.get("Headline") or "").strip()
        if not headline:
            continue
        summary = str(row.get("Summary") or "").strip()
        topics = str(row.get("Topics") or "").strip()
        sentiment = str(row.get("Sentiment") or "Neutral")
        score = row.get("Score")
        relevance = row.get("Relevance")
        source = str(row.get("Source") or "Unknown")
        published = str(row.get("Published") or "").strip()

        if not _is_ticker_relevant(
            ticker,
            headline=headline,
            summary=summary,
            relevance=relevance,
            aliases=aliases,
        ):
            continue

        matched, weight = _match_signal(
            mode=mode,
            headline=headline,
            summary=summary,
            topics=topics,
            sentiment=sentiment,
            score=score,
        )
        if not matched:
            continue

        relevance_boost = float(relevance) if _is_number(relevance) else 0.0
        ranked.append((weight + relevance_boost, headline, _format_bullet(headline, summary, source, published)))

    ranked.sort(key=lambda item: item[0], reverse=True)
    bullets: list[str] = []
    seen: set[str] = set()
    for _, headline, bullet in ranked:
        key = _normalize_key(headline)
        if key in seen:
            continue
        seen.add(key)
        bullets.append(bullet)
        if len(bullets) >= max_items:
            break
    return bullets


def _is_ticker_relevant(
    ticker: str,
    *,
    headline: str,
    summary: str,
    relevance: Any,
    aliases: list[str] | None = None,
) -> bool:
    """Keep articles that clearly relate to the selected ticker."""
    symbol = (ticker or "").upper().strip()
    if not symbol:
        return False
    blob = f"{headline}\n{summary}"
    blob_lower = blob.lower()
    pattern = re.compile(rf"(?<![A-Z0-9]){re.escape(symbol)}(?![A-Z0-9])", re.IGNORECASE)
    if pattern.search(blob):
        return True
    for alias in aliases if aliases is not None else _ticker_aliases(symbol):
        if alias and alias in blob_lower:
            return True
    # Do not accept AV relevance alone — co-mentions create too much noise.
    del relevance
    return False


def _ticker_aliases(symbol: str) -> list[str]:
    aliases = [hint.lower() for hint in _TICKER_NAME_HINTS.get(symbol.upper(), ())]
    if not should_use_alpha_vantage("fundamentals") or not alpha_vantage_provider.is_configured():
        return aliases
    try:
        overview = alpha_vantage_provider.get_company_overview(symbol)
    except alpha_vantage_provider.AlphaVantageError:
        return aliases
    name = str(overview.get("Name") or overview.get("name") or "").strip()
    if not name:
        return aliases
    aliases.append(name.lower())
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", name) if part]
    if len(parts) >= 2:
        aliases.append(" ".join(parts[:2]).lower())
    return list(dict.fromkeys(aliases))


def _match_signal(
    *,
    mode: str,
    headline: str,
    summary: str,
    topics: str,
    sentiment: str,
    score: Any,
) -> tuple[bool, float]:
    text = f"{headline} {summary}".lower()
    topic_text = topics.lower()
    weight = 0.0

    if mode == "risk":
        keyword_hit = _has_keyword(text, _RISK_KEYWORDS)
        strong_negative = sentiment == "Negative" and _is_number(score) and float(score) < -0.2
        if keyword_hit:
            weight += 2.5
        if strong_negative:
            weight += 2.0
        elif sentiment == "Negative":
            weight += 0.5
        if any(topic in topic_text for topic in _RISK_TOPICS) and (keyword_hit or strong_negative):
            weight += 0.75
        return weight >= 2.0, weight

    # catalyst — require an explicit event keyword in the article text
    keyword_hit = _has_keyword(text, _CATALYST_KEYWORDS)
    if not keyword_hit:
        return False, 0.0
    weight += 2.5
    if any(topic in topic_text for topic in _CATALYST_TOPICS):
        weight += 1.5
    if sentiment == "Positive":
        weight += 1.0
    if _is_number(score) and float(score) > 0.15:
        weight += 0.75
    return weight >= 2.0, weight


def _has_keyword(text: str, keywords: tuple[str, ...]) -> bool:
    """Word-boundary keyword search so 'ban' does not match 'BIGBANG'."""
    for keyword in keywords:
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", re.IGNORECASE)
        if pattern.search(text):
            return True
    return False


def _format_bullet(headline: str, summary: str, source: str, published: str) -> str:
    meta_bits = [bit for bit in (source, published) if bit and bit.lower() != "unknown"]
    meta = f" ({' · '.join(meta_bits)})" if meta_bits else ""
    snippet = _summary_snippet(summary)
    if snippet:
        return f"{headline}{meta}. {snippet}"
    return f"{headline}{meta}."


def _summary_snippet(summary: str, max_chars: int = 180) -> str:
    cleaned = re.sub(r"\s+", " ", summary).strip()
    if not cleaned:
        return ""
    if len(cleaned) <= max_chars:
        return cleaned
    truncated = cleaned[: max_chars - 1].rsplit(" ", 1)[0].rstrip(",;:")
    return f"{truncated}…"


def _normalize_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _is_number(value: Any) -> bool:
    try:
        if value is None:
            return False
        float(value)
        return True
    except (TypeError, ValueError):
        return False
