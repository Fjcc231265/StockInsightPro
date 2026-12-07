"""Formatting and display helpers for StockInsightPro."""

from __future__ import annotations

import re


def normalize_ticker(symbol: str) -> str:
    """Normalize a user-entered ticker symbol."""
    return re.sub(r"[^A-Z0-9.\-]", "", symbol.strip().upper())


def format_currency(value: float, decimals: int = 2) -> str:
    """Format a number as USD currency."""
    return f"${value:,.{decimals}f}"


def format_percent(value: float, decimals: int = 2, signed: bool = True) -> str:
    """Format a number as a percentage string."""
    prefix = "+" if signed and value > 0 else ""
    return f"{prefix}{value:.{decimals}f}%"


def format_large_number(value: float) -> str:
    """Format large numbers with B/M/K suffixes."""
    abs_val = abs(value)
    if abs_val >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f}B"
    if abs_val >= 1_000_000:
        return f"{value / 1_000_000:.2f}M"
    if abs_val >= 1_000:
        return f"{value / 1_000:.2f}K"
    return f"{value:,.0f}"


def change_color_class(value: float) -> str:
    """Return CSS color token for positive/negative change."""
    if value > 0:
        return "positive"
    if value < 0:
        return "negative"
    return "neutral"


def metric_score_delta(score: float, decimals: int = 1, *, include_zero: bool = False) -> str | None:
    """
    Numeric delta for st.metric so Streamlit arrows/colors follow the sign:
    negative → red ↓, positive → green ↑.
    By default returns None at ~0 (no fake ↑). Pass include_zero=True to always show +0.0.
    """
    value = float(score)
    if abs(value) < 1e-9 and not include_zero:
        return None
    return f"{value:+.{decimals}f}"


def score_tone(label: str | None, score: float = 0.0) -> str:
    """
    Map a synthesis label/score to UI tone:
    green = constructive/up, yellow = sideways/neutral, red = weak/down.
    Label meaning wins over raw score (e.g. Sideways at +1.0 stays yellow).
    """
    text = str(label or "").strip().lower()
    bearish_tokens = (
        "bearish",
        "weak",
        "going down",
        "defensive",
        "negative",
        "risk-off",
    )
    bullish_tokens = (
        "bullish",
        "strong",
        "going up",
        "constructive",
        "positive",
        "risk-on",
    )
    sideways_tokens = (
        "sideways",
        "neutral",
        "mixed",
        "adequate",
        "wait",
        "balanced",
        "unavailable",
    )
    if any(token in text for token in bearish_tokens):
        return "red"
    if any(token in text for token in bullish_tokens):
        return "green"
    if any(token in text for token in sideways_tokens):
        return "yellow"
    if score > 1e-9:
        return "green"
    if score < -1e-9:
        return "red"
    return "yellow"


def score_arrow(tone: str) -> str:
    """Arrow glyph for a synthesis tone."""
    if tone == "green":
        return "↑"
    if tone == "red":
        return "↓"
    return "→"
