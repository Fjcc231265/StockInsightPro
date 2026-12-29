"""Sector analysis page."""

from __future__ import annotations

import math

import plotly.graph_objects as go
import streamlit as st

from services.market_data_service import (
    get_market_breadth,
    get_market_data_status,
    get_quote_summary,
    get_sector_performance,
    get_sector_rotation_history,
    get_top_movers_by_direction,
)
from services.report_summary_service import DEFAULT_SECTOR_ETFS, build_etf_directional_summary, build_sector_net_takeaway
import time

from ui.components.cards import render_metric_card, render_score_metric
from ui.components.search_clock import SearchClock, format_search_duration, progress_clock_callback
from ui.components.page_router import render_submenu_page
from ui.pages.news import render_full_news_sentiment_analysis
from ui.pages.options_intelligence import render_full_options_analysis
from ui.pages.technical import render_full_technical_price_analysis
from utils.constants import COLORS
from utils.helpers import change_color_class, format_large_number, format_percent, metric_score_delta

_DIRECTION_COLORS = {
    "green": "#1a7f4e",
    "yellow": "#c9a227",
    "red": "#c0392b",
}


def render(submenu: str) -> None:
    """Route sector analysis submenu."""
    handlers = {
        "Sector performance": _sector_performance,
        "Sector rotation": _sector_rotation,
        "Breadth and movers": _breadth_and_movers,
    }
    render_submenu_page(
        "Sector Analysis",
        submenu,
        handlers,
        default_handler=_sector_performance,
        subtitle=f"View: {submenu or 'Sector performance'} · Source: {get_market_data_status()}",
    )


def _load_sector_performance(force_refresh: bool = False) -> None:
    """Load sector performance with optional refresh."""
    with st.spinner("Loading sector performance..."):
        st.session_state.sector_performance_df = get_sector_performance(force_refresh=force_refresh)


def _load_sector_rotation(force_refresh: bool = False) -> None:
    """Load sector rotation with optional refresh."""
    with st.spinner("Loading sector rotation..."):
        st.session_state.sector_rotation_df = get_sector_rotation_history(force_refresh=force_refresh)


def _sector_performance() -> None:
    """Sector ETF cards + net takeaway, then ranked performance chart/table."""
    if "sector_performance_df" not in st.session_state:
        _load_sector_performance()

    sector_df = _format_sector_performance(st.session_state.sector_performance_df)

    _render_sector_net_takeaway(sector_df)
    _render_sector_etf_cards(sector_df)

    selected = st.session_state.get("sector_selected_etf")
    if selected:
        st.divider()
        _render_selected_sector_detail(str(selected), sector_df)
    else:
        st.info(
            "Open a sector ETF card for technical + options synthesis, then deepen into full "
            "Technical, Options, and News & Sentiment analysis."
        )

    st.divider()
    st.markdown("##### Sector performance chart")
    refresh_col, source_col = st.columns([1, 3])
    with refresh_col:
        if st.button("Refresh sector performance", key="sector_refresh_performance"):
            _load_sector_performance(force_refresh=True)
            st.session_state.pop("sector_net_takeaway", None)
            st.rerun()
    with source_col:
        st.caption(f"Sector source: {sector_df.attrs.get('source', 'Unknown')}")

    timeframe_options = [column for column in ["1D %", "1W %", "1M %", "YTD %", "1Y %", "3Y %"] if column in sector_df]
    selected_timeframe = st.selectbox(
        "Performance timeframe",
        timeframe_options,
        index=0,
        help="Choose which return period to plot in the sector performance chart.",
    )
    chart_df = sector_df.sort_values(selected_timeframe, ascending=True)
    st.plotly_chart(_sector_performance_chart(chart_df, selected_timeframe), use_container_width=True)
    _render_sector_momentum_explanation()
    sector_columns = _sector_display_columns(sector_df)
    sorted_sector_df = sector_df.sort_values(selected_timeframe, ascending=False).reset_index(drop=True)
    _render_sector_dataframe(sorted_sector_df, sector_columns)


def _render_sector_net_takeaway(sector_df) -> None:
    """One-screen sector lean from performance leadership + optional tech/options tape."""
    cache_key = "sector_net_takeaway"
    st.markdown("##### Net sector takeaway")
    st.caption(
        "Synthesizes Alpha Vantage sector-ETF performance leadership with technical + near-term options "
        "leans for XLK, XLC, XLY, XLF, XLV, XLI, XLE, XLP, XLU, XLRE, and XLB — before opening any card. "
        "This can take a few minutes on a cold cache."
    )
    st.caption(
        f"Estimated sector takeaway time: about {format_search_duration(len(DEFAULT_SECTOR_ETFS) * 12)} "
        f"for {len(DEFAULT_SECTOR_ETFS)} sector ETFs."
    )

    col_load, col_refresh = st.columns([2, 1])
    with col_load:
        load_clicked = st.button(
            "Build sector takeaway",
            key="sector_build_takeaway",
            type="primary",
            use_container_width=True,
        )
    with col_refresh:
        refresh_clicked = st.button(
            "Refresh",
            key="sector_refresh_takeaway",
            use_container_width=True,
            disabled=cache_key not in st.session_state,
        )

    if refresh_clicked:
        st.session_state.pop(cache_key, None)
        for symbol in DEFAULT_SECTOR_ETFS:
            st.session_state.pop(f"sector_etf_summary_{symbol}", None)
        st.rerun()

    if load_clicked or cache_key in st.session_state:
        if cache_key not in st.session_state:
            clock = SearchClock(label="Sector takeaway")
            started = time.perf_counter()
            try:
                _progress = progress_clock_callback(
                    clock,
                    estimated_steps=len(DEFAULT_SECTOR_ETFS) + 1,
                    phase="Building sector takeaway",
                )
                clock.update(
                    done=0,
                    total=len(DEFAULT_SECTOR_ETFS) + 1,
                    phase="Building sector takeaway",
                    detail="Building full sector takeaway (performance + technical D/W/M + options) for 11 ETFs...",
                    remaining_override=float(len(DEFAULT_SECTOR_ETFS) * 12),
                )
                takeaway = build_sector_net_takeaway(sector_df, progress_callback=_progress, deep=True)
                st.session_state[cache_key] = takeaway
                for report in takeaway.get("etfs", []):
                    ticker = str(report.get("ticker", "")).upper()
                    if ticker and report.get("direction") != "Unavailable":
                        st.session_state[f"sector_etf_summary_{ticker}"] = report
                clock.finish(time.perf_counter() - started)
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not build sector takeaway: {exc}")
                return

        takeaway = st.session_state[cache_key]
        color = _DIRECTION_COLORS.get(str(takeaway.get("color", "yellow")), "#c9a227")
        st.markdown(
            f"""
            <div style="border:1px solid #d8dee6;border-left:6px solid {color};border-radius:8px;
                        padding:14px 16px;margin:8px 0 12px 0;background:#ffffff;">
                <div style="font-size:18px;font-weight:700;color:{color};">{takeaway.get("headline", "")}</div>
                <div style="margin-top:8px;font-size:14px;color:#2d3a4a;line-height:1.45;">
                    {takeaway.get("recommendation", "")}
                </div>
                <div style="margin-top:10px;font-size:12px;color:#6b7c93;">
                    Composite {float(takeaway.get("composite", 0)):+.2f}
                    · Performance {float(takeaway.get("performance_score", 0)):+.2f}
                    · ETF avg {float(takeaway.get("etf_avg", 0)):+.2f}
                    · Deep {int(takeaway.get("deep_ok", 0))}/{int(takeaway.get("deep_total", 0))}
                    · {float(takeaway.get("elapsed_seconds", 0)):.0f}s
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        performance = takeaway.get("performance") or {}
        if performance.get("summary"):
            st.caption(str(performance["summary"]))
        if takeaway.get("coverage_note"):
            st.caption(str(takeaway["coverage_note"]))

        etfs = takeaway.get("etfs") or []
        if etfs:
            # Equal-height chips so Tech/Opt captions share one baseline across the row.
            for start in range(0, len(etfs), 4):
                chunk = etfs[start : start + 4]
                cols = st.columns(4)
                for i, report in enumerate(chunk):
                    with cols[i]:
                        _render_takeaway_direction_chip(report)
        elif takeaway.get("deep") is False:
            st.warning(
                "Deep technical + options tape did not return usable ETF reports. "
                "The headline above is based mainly on sector performance leadership."
            )
    else:
        st.info(
            "Click **Build sector takeaway** for the net sector read (performance + tech/options) "
            "before opening any card."
        )


def _render_takeaway_direction_chip(report: dict) -> None:
    """Compact equal-height chip for sector takeaway tech/options lean."""
    tech = report.get("technical") or {}
    opts = report.get("options") or {}
    ticker = str(report.get("ticker", "ETF"))
    sector_name = str(report.get("sector") or "")
    label = f"{ticker}" + (f" · {sector_name.split()[0]}" if sector_name else "")
    direction = str(report.get("direction", "—"))
    score = float(report.get("score", 0.0))
    delta_txt = metric_score_delta(score) or "0.0"
    tape = (
        f"Tech {str(tech.get('label', 'Sideways'))} · "
        f"Opt {str(opts.get('label', 'Sideways'))}"
    )
    st.markdown(
        f"""
        <div class="sip-takeaway-chip">
            <div class="label">{label}</div>
            <div class="value">{direction}</div>
            <div class="delta {change_color_class(score)}">{delta_txt}</div>
            <div class="tape">{tape}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_sector_etf_cards(sector_df) -> None:
    """Render clickable sector ETF cards (same style as Market Snapshot index cards)."""
    st.markdown("<div style='height:1.25rem;'></div>", unsafe_allow_html=True)
    st.markdown("##### Sector ETF cards")
    st.caption(
        "Each card is an Alpha Vantage sector ETF proxy used in the chart below. "
        "Open one for technical + options synthesis and optional full analysis."
    )
    if sector_df is None or sector_df.empty:
        st.warning("No sector ETF performance rows available.")
        return

    rows = sector_df.to_dict(orient="records")
    for start in range(0, len(rows), 4):
        chunk = rows[start : start + 4]
        cols = st.columns(4)
        for i, row_map in enumerate(chunk):
            symbol = str(row_map.get("ETF", "")).strip().upper()
            sector = str(row_map.get("Sector", symbol))
            price = row_map.get("Price")
            day_change = _safe_float(row_map.get("1D %"))
            ytd_change = _safe_float(row_map.get("YTD %"))
            momentum = str(row_map.get("Momentum", "") or "")
            with cols[i]:
                try:
                    price_txt = f"{float(price):,.2f}"
                except (TypeError, ValueError):
                    price_txt = "—"
                render_metric_card(
                    f"{sector} · {symbol}",
                    price_txt,
                    delta=None if day_change is None else f"Day {format_percent(day_change)}",
                    delta_value=day_change or 0.0,
                    secondary_delta=None if ytd_change is None else f"YTD {format_percent(ytd_change)}",
                    secondary_delta_value=ytd_change or 0.0,
                    momentum=f"Momentum: {momentum}" if momentum else "Momentum: —",
                    equalize=True,
                    clickable=True,
                )
                selected = st.session_state.get("sector_selected_etf") == symbol
                if st.button(
                    f"Open {symbol}",
                    key=f"sector_open_{symbol}",
                    use_container_width=True,
                    type="primary" if selected else "secondary",
                ):
                    st.session_state.sector_selected_etf = symbol
                    st.session_state.pop(f"sector_etf_analysis_{symbol}", None)
                    # Keep synthesis if takeaway already seeded it; otherwise rebuild on open.
                    st.rerun()


def _render_selected_sector_detail(symbol: str, sector_df) -> None:
    """Sector ETF detail: synthesis first, then optional full technical / options / sentiment."""
    quote = get_quote_summary(symbol)
    sector_name = _sector_label(sector_df, symbol)
    st.markdown(f"##### Sector ETF focus — {symbol}")
    st.caption(
        f"{sector_name} · {quote.get('name', symbol)} · "
        f"Price source: {quote.get('price_source', 'Unknown')} · "
        "Fundamentals omitted for ETFs."
    )

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("Price", f"${quote['price']:.2f}", format_percent(quote["change_pct"]))
    with c2:
        st.metric("Volume", format_large_number(quote["volume"]))
    with c3:
        st.metric("Sector", sector_name)
    with c4:
        if st.button("Close sector detail", key=f"sector_close_{symbol}"):
            st.session_state.pop("sector_selected_etf", None)
            st.session_state.pop(f"sector_etf_analysis_{symbol}", None)
            st.rerun()

    _render_sector_etf_synthesis(symbol)

    analysis_key = f"sector_etf_analysis_{symbol}"
    if st.button(
        "Open full Technical, Options & Sentiment analysis",
        key=f"sector_analyze_{symbol}",
        type="primary",
    ):
        st.session_state[analysis_key] = True

    if not st.session_state.get(analysis_key):
        st.caption(
            "Need more detail? Open Technical Analysis, Options Intelligence, and News & Sentiment for this sector ETF."
        )
        return

    technical_tab, options_tab, sentiment_tab = st.tabs(
        ["Technical Analysis", "Options Intelligence", "News & Sentiment"]
    )
    with technical_tab:
        render_full_technical_price_analysis(symbol, key_suffix=f"sector_etf_{symbol}")
    with options_tab:
        render_full_options_analysis(symbol)
    with sentiment_tab:
        render_full_news_sentiment_analysis(symbol, key_suffix=f"sector_etf_{symbol}")

    st.caption("This is analytical commentary only, not financial advice.")


def _render_sector_etf_synthesis(symbol: str) -> None:
    """Show invest/wait lean from technical + options scores before deep dive."""
    cache_key = f"sector_etf_summary_{symbol}"
    if cache_key not in st.session_state:
        with st.spinner(f"Building technical + options synthesis for {symbol}..."):
            try:
                st.session_state[cache_key] = build_etf_directional_summary(symbol)
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not build ETF synthesis for {symbol}: {exc}")
                return

    summary = st.session_state[cache_key]
    color = _DIRECTION_COLORS.get(str(summary.get("color", "yellow")), "#c9a227")
    direction = summary.get("direction", "Sideways")
    tech = summary.get("technical") or {}
    opts = summary.get("options") or {}
    composite = float(summary.get("score", 0.0))
    tech_score = float(tech.get("score", 0.0))
    opts_score = float(opts.get("score", 0.0))

    st.markdown("**Directional synthesis (Technical + Options)**")
    st.markdown(
        f"""
        <div style="border:1px solid #d8dee6;border-left:6px solid {color};border-radius:8px;
                    padding:12px 14px;margin:8px 0 12px 0;background:#ffffff;">
            <div style="font-size:18px;font-weight:700;color:{color};">{direction}</div>
            <div style="margin-top:4px;font-weight:600;">{summary.get("stance", "")}</div>
            <div style="margin-top:8px;color:#5a6a7a;">{summary.get("opinion", "")}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    m1, m2, m3 = st.columns(3)
    with m1:
        render_score_metric(
            "Technical",
            str(tech.get("label", "Sideways")),
            tech_score,
            tone_label=str(tech.get("label", "Sideways")),
        )
    with m2:
        render_score_metric(
            "Options",
            str(opts.get("label", "Sideways")),
            opts_score,
            tone_label=str(opts.get("label", "Sideways")),
        )
    with m3:
        render_score_metric("Composite", direction, composite, tone_label=direction)
    with st.expander("Why this lean?", expanded=False):
        st.write(f"**Technical ({tech_score:+.1f}):** {tech.get('takeaway', '')}")
        st.write(f"**Options ({opts_score:+.1f}):** {opts.get('takeaway', '')}")
        st.caption(
            f"Composite {composite:+.1f} = Technical + Options. Fundamentals are not used for ETFs."
        )

    if st.button("Refresh synthesis", key=f"sector_refresh_etf_summary_{symbol}"):
        st.session_state.pop(cache_key, None)
        st.rerun()


def _sector_label(sector_df, symbol: str) -> str:
    """Human sector name for an ETF proxy."""
    if sector_df is None or sector_df.empty or "ETF" not in sector_df.columns:
        return symbol
    matches = sector_df[sector_df["ETF"].astype(str).str.upper() == symbol.upper()]
    if matches.empty or "Sector" not in matches.columns:
        return symbol
    return str(matches.iloc[0]["Sector"])


def _safe_float(value) -> float | None:
    """Parse a numeric cell, treating NaN as missing."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number):
        return None
    return number


def _sector_display_columns(sector_df) -> list[str]:
    """Return columns available for sector leader/laggard tables."""
    preferred_columns = ["Sector", "ETF", "Price", "1D %", "1W %", "1M %", "YTD %", "1Y %", "3Y %", "Momentum"]
    return [column for column in preferred_columns if column in sector_df.columns]


def _format_sector_performance(sector_df):
    """Round sector display metrics to two decimals while preserving metadata."""
    formatted = sector_df.copy()
    formatted.attrs.update(sector_df.attrs)
    numeric_columns = ["Price", "1D %", "1W %", "1M %", "YTD %", "1Y %", "3Y %"]
    for column in numeric_columns:
        if column in formatted.columns:
            formatted[column] = formatted[column].astype(float).round(2)
    return formatted


def _sector_column_config(columns: list[str]) -> dict:
    """Build Streamlit column config so tables sort numerically and display two decimals."""
    config: dict = {}
    if "Price" in columns:
        config["Price"] = st.column_config.NumberColumn("Price", format="%.2f")
    for column in ["1D %", "1W %", "1M %", "YTD %", "1Y %", "3Y %"]:
        if column in columns:
            config[column] = st.column_config.NumberColumn(column, format="%.2f%%")
    return config


def _render_sector_dataframe(sector_df, columns: list[str]) -> None:
    """Render a sector table with numeric sorting and two-decimal formatting."""
    st.dataframe(
        sector_df[columns],
        use_container_width=True,
        hide_index=True,
        column_config=_sector_column_config(columns),
    )


def _render_sector_momentum_explanation() -> None:
    """Explain sector momentum classification."""
    st.info(
        "**Momentum calculation:** Momentum is based on each sector ETF proxy's 1-month performance. "
        "If `1M %` is above `+1.00%`, the sector is labeled **Going up**. "
        "If `1M %` is between `-1.00%` and `+1.00%`, it is labeled **Sideways**. "
        "If `1M %` is below `-1.00%`, it is labeled **Going down**. "
        "Sector data is cached on disk for faster navigation (22 compact API calls: daily + monthly per ETF)."
    )


def _sector_rotation() -> None:
    """Render sector rotation relative strength lines."""
    if "sector_rotation_df" not in st.session_state:
        _load_sector_rotation()

    refresh_col, _ = st.columns([1, 3])
    with refresh_col:
        if st.button("Refresh sector rotation"):
            _load_sector_rotation(force_refresh=True)
            st.rerun()

    rotation = st.session_state.sector_rotation_df
    st.caption(f"Rotation source: {rotation.attrs.get('source', 'Unknown')} · Daily 14-period RSI")
    if rotation.attrs.get("source", "").startswith("Mock") and rotation.attrs.get("error"):
        st.warning(f"Live sector rotation unavailable: {rotation.attrs['error']}")
    if rotation.empty or len(rotation.columns) <= 1:
        st.info("No sector rotation data is available yet.")
        return
    st.plotly_chart(_sector_rotation_chart(rotation), use_container_width=True)
    st.caption("Click a sector in the legend to add it to the chart; click again to hide it.")
    st.info(
        "RSI above 70 can indicate overbought momentum, RSI below 30 can indicate oversold momentum, "
        "and crosses around 50 often show a shift between strengthening and weakening sector trends."
    )


def _breadth_and_movers() -> None:
    """Render market breadth indicators and top mover tables."""
    _render_breadth_and_movers()


def _render_breadth_and_movers() -> None:
    """Render market breadth and top mover content."""
    breadth = get_market_breadth()
    st.caption(
        f"Breadth source: {breadth.attrs.get('source', 'Unknown')}"
        f" · Last updated: {breadth.attrs.get('last_updated', 'Unknown')}"
    )
    if breadth.attrs.get("source", "").startswith("Mock") and breadth.attrs.get("error"):
        st.warning(f"Live top movers/breadth unavailable: {breadth.attrs['error']}")
    elif breadth.attrs.get("warning"):
        st.warning(f"Using cached breadth because live refresh failed: {breadth.attrs['warning']}")
    st.dataframe(breadth, use_container_width=True, hide_index=True)
    st.info(
        "Alpha Vantage does not provide full exchange breadth like stocks above 50D/200D here, "
        "so these live breadth readings are derived from its top gainers, top losers, and most-active lists."
    )

    movers = get_top_movers_by_direction(limit=10)
    st.caption(f"Movers source: {movers['source']} · Last updated: {movers['last_updated']}")
    if movers.get("source", "").startswith("Mock") and movers.get("error"):
        st.warning(f"Live top movers unavailable: {movers['error']}")
    elif movers.get("warning"):
        st.warning(f"Using cached top movers because live refresh failed: {movers['warning']}")
    left, right = st.columns(2)
    with left:
        st.markdown("**Top Gainers**")
        st.dataframe(movers["gainers"], use_container_width=True, hide_index=True)
    with right:
        st.markdown("**Top Losers**")
        st.dataframe(movers["losers"], use_container_width=True, hide_index=True)
    if "most_active" in movers and not movers["most_active"].empty:
        st.markdown("**Most Active**")
        st.dataframe(movers["most_active"], use_container_width=True, hide_index=True)


def _sector_performance_chart(sector_df, timeframe: str = "1D %") -> go.Figure:
    """Build a sector performance bar chart."""
    colors = [COLORS["positive"] if value >= 0 else COLORS["negative"] for value in sector_df[timeframe]]
    fig = go.Figure(
        go.Bar(
            x=sector_df[timeframe],
            y=sector_df["Sector"],
            orientation="h",
            marker_color=colors,
            name=timeframe,
        )
    )
    fig.update_layout(
        title=dict(text=f"Sector Performance — {timeframe}", font=dict(size=14, color=COLORS["primary"])),
        height=430,
        margin=dict(l=30, r=30, t=50, b=35),
        paper_bgcolor="white",
        plot_bgcolor="#fafbfc",
        xaxis=dict(title="Change %", showgrid=True, gridcolor="#e8ecf0"),
        yaxis=dict(showgrid=False),
    )
    fig.add_vline(x=0, line_color=COLORS["neutral"], line_dash="dash")
    return fig


def _sector_rotation_chart(rotation) -> go.Figure:
    """Build a sector rotation RSI chart."""
    fig = go.Figure()
    line_colors = [
        COLORS["secondary"],
        COLORS["accent"],
        COLORS["positive"],
        COLORS["negative"],
        COLORS["neutral"],
        "#7b3f98",
        "#00a3a3",
        "#f39c12",
        "#8e6e53",
        "#34495e",
        "#27ae60",
    ]
    sector_columns = [column for column in rotation.columns if column != "Date"]
    for index, column in enumerate(sector_columns):
        fig.add_trace(
            go.Scatter(
                x=rotation["Date"],
                y=rotation[column],
                mode="lines",
                name=column,
                line=dict(color=line_colors[index % len(line_colors)], width=2),
                visible=True if index == 0 else "legendonly",
            )
        )
    fig.update_layout(
        title=dict(
            text="Sector ETF RSI Rotation",
            font=dict(size=14, color=COLORS["primary"]),
            x=0.01,
            xanchor="left",
        ),
        height=500,
        margin=dict(l=40, r=30, t=60, b=110),
        paper_bgcolor="white",
        plot_bgcolor="#fafbfc",
        xaxis=dict(showgrid=True, gridcolor="#e8ecf0"),
        yaxis=dict(title="RSI", range=[0, 100], showgrid=True, gridcolor="#e8ecf0"),
        legend=dict(orientation="h", yanchor="top", y=-0.18, xanchor="center", x=0.5),
    )
    fig.add_hline(y=70, line_color=COLORS["negative"], line_dash="dash", opacity=0.55)
    fig.add_hline(y=50, line_color=COLORS["neutral"], line_dash="dot", opacity=0.45)
    fig.add_hline(y=30, line_color=COLORS["positive"], line_dash="dash", opacity=0.55)
    return fig
