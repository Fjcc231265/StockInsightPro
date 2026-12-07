"""News & Sentiment page."""

from __future__ import annotations

import streamlit as st

from ui.components.cards import render_score_metric
from ui.components.charts import sentiment_gauge
from ui.components.page_router import render_ticker_submenu_page
from ai.market_interpreter import summarize_news_and_sentiment
from services.direction_criteria import DIRECTION_CAPTION, SIDEWAYS
from services.news_data_service import (
    get_insider_transactions,
    get_key_risks,
    get_market_catalysts,
    get_news_items,
    get_news_sentiment_summary,
)


def render(submenu: str) -> None:
    """Route news and sentiment submenu."""
    ticker = st.session_state.selected_ticker
    handlers = {
        "Latest news": lambda: _latest_news(ticker),
        "Sentiment score": lambda: _sentiment_score(ticker),
        "Insider transactions": lambda: _insider_transactions(ticker),
        "Key risks": lambda: _key_risks(ticker),
        "Market catalysts": lambda: _catalysts(ticker),
        "AI summary": lambda: _ai_summary(ticker),
        # Legacy submenu label after rename.
        "AI summary placeholder": lambda: _ai_summary(ticker),
    }
    render_ticker_submenu_page(
        "News & Sentiment",
        submenu,
        handlers,
        default_handler=lambda: _latest_news(ticker),
        show_quote_cards=True,
    )


def _latest_news(ticker: str, *, key_suffix: str = "") -> None:
    """Recent news with sentiment badges."""
    slider_key = f"news_headline_limit_{ticker}{('_' + key_suffix) if key_suffix else ''}"
    limit = st.slider(
        "Number of recent headlines",
        min_value=5,
        max_value=30,
        value=12,
        step=5,
        key=slider_key,
    )
    news = get_news_items(ticker, limit=limit)
    summary = get_news_sentiment_summary(ticker, limit=limit)

    st.caption(f"Source: {news.attrs.get('source', summary['source'])}")
    _render_sentiment_summary(summary)

    for _, row in news.iterrows():
        _render_news_card(row)


def _sentiment_score(ticker: str | None = None) -> None:
    """Sentiment breakdown and gauge."""
    symbol = ticker or st.session_state.selected_ticker
    summary = get_news_sentiment_summary(symbol, limit=20)
    live_scores = [
        {"Source": "Recent News Composite", "Score": summary["composite"], "Trend": _sentiment_trend(summary["composite"])},
        {"Source": "Positive Headlines", "Score": summary["positive"], "Trend": "count"},
        {"Source": "Neutral Headlines", "Score": summary["neutral"], "Trend": "count"},
        {"Source": "Negative Headlines", "Score": summary["negative"], "Trend": "count"},
    ]
    col1, col2 = st.columns([1, 2])
    with col1:
        st.plotly_chart(sentiment_gauge(summary["composite"]), use_container_width=True)
    with col2:
        st.caption(f"Source: {summary['source']}")
        st.dataframe(live_scores, use_container_width=True, hide_index=True)


def render_full_news_sentiment_analysis(ticker: str, *, key_suffix: str = "") -> None:
    """Public entry: same news + sentiment views used under News & Sentiment (ETF-friendly)."""
    st.markdown("##### Sentiment score")
    _sentiment_score(ticker)

    st.markdown("##### Latest news")
    _latest_news(ticker, key_suffix=key_suffix or "full")

    st.markdown("##### AI news & sentiment summary")
    _ai_summary(ticker)


def _insider_transactions(ticker: str) -> None:
    """Recent insider transactions from live filings only."""
    st.markdown("**Insider Transactions**")
    st.caption(
        "Uses Alpha Vantage when available, then SEC EDGAR Form 4. "
        "Never shows synthetic/mock insider prices."
    )

    limit = st.slider("Number of insider transactions", min_value=10, max_value=100, value=50, step=10)
    transactions_key = f"show_insider_transactions_{ticker}_{limit}"
    if st.button("Load insider transactions", key=f"insider_transactions_button_{ticker}_{limit}", type="primary"):
        st.session_state[transactions_key] = True

    if not st.session_state.get(transactions_key):
        st.info("Click the button to fetch recent insider transactions for the selected ticker.")
        return

    with st.spinner("Loading insider transactions..."):
        transactions = get_insider_transactions(ticker, limit)

    source = transactions.attrs.get("source", "Unknown")
    st.caption(f"Source: {source}")

    if transactions.empty:
        message = transactions.attrs.get("message") or f"No insider transactions returned for {ticker}."
        st.warning(message)
        st.info(
            "Foreign issuers and ADRs (for example many China-listed names) often do not file U.S. Form 4, "
            "so no reliable insider tape may exist."
        )
        return

    _render_insider_summary(transactions)
    st.dataframe(transactions, use_container_width=True, hide_index=True)


def _render_insider_summary(transactions) -> None:
    """Render acquisition/disposal counts for insider transactions."""
    type_counts = transactions["Type"].value_counts()
    cols = st.columns(3)
    with cols[0]:
        st.metric("Total Transactions", len(transactions))
    with cols[1]:
        st.metric("Acquisitions", int(type_counts.get("Acquisition", 0)))
    with cols[2]:
        st.metric("Disposals", int(type_counts.get("Disposal", 0)))


def _key_risks(ticker: str) -> None:
    """Key risks derived from live news only."""
    st.markdown("**Identified Risks**")
    st.caption(
        "Conclusions drawn from live Alpha Vantage news headlines, summaries, and topics. "
        "Mock risks are disabled."
    )
    with st.spinner("Analyzing live news for risk signals..."):
        result = get_key_risks(ticker)
    st.caption(f"Source: {result.get('source', 'Unknown')}")
    items = result.get("items") or []
    if not items:
        st.warning(result.get("message") or f"No live key risks available for {ticker}.")
        return
    for risk in items:
        st.markdown(f"- {risk}")


def _catalysts(ticker: str) -> None:
    """Market catalysts derived from live news and earnings calendar."""
    st.markdown("**Upcoming Catalysts**")
    st.caption(
        "Conclusions drawn from live Alpha Vantage news and the earnings calendar. "
        "Mock catalysts are disabled."
    )
    with st.spinner("Analyzing live news and earnings for catalysts..."):
        result = get_market_catalysts(ticker)
    st.caption(f"Source: {result.get('source', 'Unknown')}")
    items = result.get("items") or []
    if not items:
        st.warning(result.get("message") or f"No live market catalysts available for {ticker}.")
        return
    for cat in items:
        st.markdown(f"- {cat}")


def _ai_summary(ticker: str) -> None:
    """Live news & sentiment wrap-up built from the same inputs as the panels above."""
    st.markdown("**AI Summary**")
    st.caption(
        "Built from live Alpha Vantage news, sentiment, key risks, and market catalysts. "
        f"Mock summaries are disabled. {DIRECTION_CAPTION}"
    )
    with st.spinner("Building live news & sentiment summary..."):
        summary = summarize_news_and_sentiment(ticker)

    if not summary.get("available"):
        st.warning(summary.get("message") or f"No live AI summary available for {ticker}.")
        return

    recommendation = summary.get("recommendation") or SIDEWAYS
    render_score_metric(
        "Recommendation",
        recommendation,
        float(summary.get("score") or 0.0),
        tone_label=recommendation,
    )
    st.markdown(summary.get("markdown") or "")


def _render_news_card(row) -> None:
    """Render one recent news item."""
    sentiment = row.get("Sentiment", "Neutral")
    color = _sentiment_color(sentiment)
    headline = row.get("Headline", "Untitled")
    url = row.get("URL", "")
    headline_html = f'<a href="{url}" target="_blank">{headline}</a>' if url else headline
    score = row.get("Score")
    score_text = "" if score is None else f" · Score: {score}"
    st.markdown(
        f"""
        <div style="border:1px solid #d8dee6;border-radius:10px;padding:10px 12px;margin-bottom:10px;background:#ffffff;">
            <span style="display:inline-block;background:{color};color:white;border-radius:999px;padding:3px 11px;font-size:12px;font-weight:700;">
                {sentiment}
            </span>
            <span style="font-size:12px;color:#6b7c93;margin-left:8px;">
                {row.get('Published', row.get('Date', 'Unknown'))} · {row.get('Source', 'Unknown')}{score_text}
            </span>
            <div style="margin-top:7px;font-weight:650;line-height:1.35;">{headline_html}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _sentiment_color(sentiment: str) -> str:
    """Return color for sentiment badge."""
    if sentiment == "Positive":
        return "#1a7f4e"
    if sentiment == "Negative":
        return "#c0392b"
    return "#c9a227"


def _sentiment_trend(score: float) -> str:
    """Return simple trend label for sentiment score."""
    if score >= 65:
        return "Positive"
    if score <= 35:
        return "Negative"
    return "Neutral"


def _render_sentiment_summary(summary: dict) -> None:
    """Render green/yellow/red sentiment summary badges."""
    composite_label = _sentiment_trend(summary["composite"])
    cols = st.columns(4)
    with cols[0]:
        _render_sentiment_tile("Composite", f"{summary['composite']:.0f}/100", composite_label)
    with cols[1]:
        _render_sentiment_tile("Positive", str(summary["positive"]), "Positive")
    with cols[2]:
        _render_sentiment_tile("Neutral", str(summary["neutral"]), "Neutral")
    with cols[3]:
        _render_sentiment_tile("Negative", str(summary["negative"]), "Negative")


def _render_sentiment_tile(title: str, value: str, sentiment: str) -> None:
    """Render one sentiment summary tile."""
    color = _sentiment_color(sentiment)
    st.markdown(
        f"""
        <div style="border:1px solid #d8dee6;border-radius:10px;padding:10px 12px;background:white;margin-bottom:12px;">
            <div style="font-size:12px;color:#6b7c93;font-weight:700;text-transform:uppercase;">{title}</div>
            <div style="font-size:22px;font-weight:800;color:{color};line-height:1.4;">{value}</div>
            <span style="display:inline-block;background:{color};color:white;border-radius:999px;padding:2px 9px;font-size:11px;font-weight:700;">
                {sentiment}
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )
