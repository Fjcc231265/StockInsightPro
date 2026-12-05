"""Reusable metric and info card components."""

from __future__ import annotations

from typing import Optional

import streamlit as st

from utils.helpers import change_color_class, format_currency, format_large_number, format_percent


def render_metric_card(
    label: str,
    value: str,
    delta: Optional[str] = None,
    delta_value: float = 0,
    secondary_delta: Optional[str] = None,
    secondary_delta_value: float = 0,
) -> None:
    """Render a styled KPI metric card, optionally with day + YTD deltas."""
    delta_parts: list[str] = []
    if delta:
        delta_parts.append(f'<div class="delta {change_color_class(delta_value)}">{delta}</div>')
    if secondary_delta:
        delta_parts.append(
            f'<div class="delta {change_color_class(secondary_delta_value)}">{secondary_delta}</div>'
        )
    delta_html = "".join(delta_parts)

    st.markdown(
        f"""
        <div class="sip-metric-card">
            <div class="label">{label}</div>
            <div class="value">{value}</div>
            {delta_html}
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_quote_cards(quote: dict) -> None:
    """Render standard quote summary KPI row."""
    if quote.get("price_source", "").startswith("Mock"):
        st.warning("Live quote unavailable right now. Showing mock fallback values for price/change/volume.")
    else:
        st.caption(f"Price source: {quote.get('price_source', 'Unknown')}")

    cols = st.columns(4)
    with cols[0]:
        render_metric_card("Last Price", format_currency(quote["price"]), delta_value=0)
    with cols[1]:
        render_metric_card(
            "Day Change",
            format_percent(quote["change_pct"]),
            delta=format_currency(quote["change_abs"]),
            delta_value=quote["change_pct"],
        )
    with cols[2]:
        render_metric_card("Volume", format_large_number(quote["volume"]), delta_value=0)
    with cols[3]:
        render_metric_card("Sector", quote["sector"], delta_value=0)

def render_section_header(title: str, subtitle: str = "") -> None:
    """Render page section title with optional subtitle."""
    st.markdown(f"### {title}")
    if subtitle:
        st.caption(subtitle)
