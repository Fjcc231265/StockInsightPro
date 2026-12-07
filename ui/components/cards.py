"""Reusable metric and info card components."""

from __future__ import annotations

from typing import Optional

import streamlit as st

from utils.helpers import (
    change_color_class,
    format_currency,
    format_large_number,
    format_percent,
    score_arrow,
    score_tone,
)


def render_metric_card(
    label: str,
    value: str,
    delta: Optional[str] = None,
    delta_value: float = 0,
    secondary_delta: Optional[str] = None,
    secondary_delta_value: float = 0,
    momentum: Optional[str] = None,
    *,
    equalize: bool = False,
    clickable: bool = False,
) -> None:
    """Render a styled KPI metric card, optionally with day + YTD deltas.

    When equalize=True, reserves fixed label/momentum slots so sibling cards
    (and their Open buttons) stay vertically aligned across a row.
    When clickable=True, applies the celeste affordance used for Open actions.
    """
    delta_parts: list[str] = []
    if delta:
        delta_parts.append(f'<div class="delta {change_color_class(delta_value)}">{delta}</div>')
    elif equalize:
        # Keep a reserved delta row so sibling cards stay level with Day Change, etc.
        delta_parts.append('<div class="delta delta-spacer">&nbsp;</div>')
    if secondary_delta:
        delta_parts.append(
            f'<div class="delta {change_color_class(secondary_delta_value)}">{secondary_delta}</div>'
        )
    delta_html = "".join(delta_parts)

    classes = ["sip-metric-card"]
    if equalize:
        classes.append("sip-metric-card--equal")
        # Quote KPI row has no momentum line — use the compact equalizer.
        if momentum is None:
            classes.append("sip-metric-card--quote")
    if clickable:
        classes.append("sip-metric-card--clickable")
    card_class = " ".join(classes)
    if momentum is not None:
        momentum_txt = momentum if momentum else "&nbsp;"
        momentum_html = f'<div class="momentum">{momentum_txt}</div>'
    else:
        momentum_html = ""

    st.markdown(
        f"""
        <div class="{card_class}">
            <div class="label">{label}</div>
            <div class="value">{value}</div>
            {delta_html}
            {momentum_html}
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_score_metric(
    label: str,
    adjective: str,
    score: float,
    *,
    tone_label: str | None = None,
) -> None:
    """Render a synthesis metric with green/yellow/red tone (not Streamlit's default delta colors)."""
    tone = score_tone(tone_label or adjective, float(score))
    arrow = score_arrow(tone)
    score_txt = f"{float(score):+.1f}"
    st.markdown(
        f"""
        <div class="sip-score-metric sip-score-metric--{tone}">
            <div class="label">{label}</div>
            <div class="value">{adjective}</div>
            <div class="score">{arrow} {score_txt}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_quote_cards(quote: dict) -> None:
    """Render standard quote summary KPI row with equal card heights."""
    if quote.get("price_source", "").startswith("Mock"):
        st.warning("Live quote unavailable right now. Showing mock fallback values for price/change/volume.")
    else:
        st.caption(f"Price source: {quote.get('price_source', 'Unknown')}")

    cols = st.columns(4)
    with cols[0]:
        render_metric_card(
            "Last Price",
            format_currency(quote["price"]),
            delta_value=0,
            equalize=True,
        )
    with cols[1]:
        render_metric_card(
            "Day Change",
            format_percent(quote["change_pct"]),
            delta=format_currency(quote["change_abs"]),
            delta_value=quote["change_pct"],
            equalize=True,
        )
    with cols[2]:
        render_metric_card(
            "Volume",
            format_large_number(quote["volume"]),
            delta_value=0,
            equalize=True,
        )
    with cols[3]:
        render_metric_card(
            "Sector",
            quote["sector"],
            delta_value=0,
            equalize=True,
        )

def render_section_header(title: str, subtitle: str = "") -> None:
    """Render page section title with optional subtitle."""
    st.markdown(f"### {title}")
    if subtitle:
        st.caption(subtitle)
