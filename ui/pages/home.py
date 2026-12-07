"""Market Snapshot and Symbol Dashboard pages."""

from __future__ import annotations

import math

import streamlit as st

from services.market_data_service import (
    get_market_data_status,
    get_market_overview,
    get_price_history,
    get_quote_summary,
    get_top_movers_by_direction,
    get_vix_market_read,
)
from services.report_summary_service import (
    build_etf_directional_summary,
    build_market_net_takeaway,
    build_symbol_net_takeaway,
)
from ui.components.cards import render_metric_card, render_score_metric
from ui.components.charts import price_line_chart, vix_fear_gauge, vix_regime_history_chart
from ui.components.layout import render_panel
from ui.pages.fundamental import render_full_fundamental_analysis
from ui.pages.news import render_full_news_sentiment_analysis
from ui.pages.options_intelligence import render_full_options_analysis
from ui.pages.technical import render_full_technical_price_analysis
from utils.helpers import format_large_number, format_percent, metric_score_delta

_VIX_SYMBOLS = {"VIX", "VIXY"}

INDEX_SYMBOL_FALLBACK = {
    "S&P 500": "SPY",
    "S&P 500 ETF": "SPY",
    "NASDAQ": "QQQ",
    "Nasdaq 100 ETF": "QQQ",
    "DOW": "DIA",
    "Dow Jones ETF": "DIA",
    "VIX": "VIXY",
    "VIX Futures ETF": "VIXY",
}

_DIRECTION_COLORS = {
    "green": "#1a7f4e",
    "yellow": "#c9a227",
    "red": "#c0392b",
}


def render_market_snapshot() -> None:
    """Top-level Market Snapshot page."""
    _render_market_snapshot()


def render_symbol_dashboard() -> None:
    """Top-level Symbol Dashboard page."""
    _render_symbol_dashboard()


def render(submenu: str | None = None) -> None:
    """Backward-compatible router for older callers."""
    selected = submenu or st.session_state.get("main_section") or "Market Snapshot"
    if selected == "Symbol Dashboard":
        render_symbol_dashboard()
    else:
        render_market_snapshot()


def _render_market_snapshot() -> None:
    """Market-only page: index ETFs, movers, and focused ETF analysis — no stock symbol panel."""
    st.markdown("#### Market Snapshot")
    st.caption(f"Broad market view — source: {get_market_data_status()}")

    # Warm ETF daily histories for YTD cards first so the takeaway can reuse disk/memory cache.
    overview = get_market_overview()
    _render_market_net_takeaway()
    _render_index_cards(overview)

    if "Source" in overview.columns:
        sources = ", ".join(sorted(overview["Source"].unique()))
        st.caption(f"Index source: {sources}")
    elif overview.attrs.get("source"):
        st.caption(f"Index source: {overview.attrs['source']}")

    with st.expander("Top Market Movers", expanded=False):
        _render_movers_panel()

    selected_index_symbol = st.session_state.get("home_selected_index_symbol")
    if not selected_index_symbol:
        st.info(
            "Open SPY / QQQ / DIA for technical + options synthesis, or Open VIX for the fear/volatility thermometer."
        )
        return

    st.divider()
    if _is_vix_selection(selected_index_symbol):
        _render_vix_detail()
    else:
        _render_selected_index_detail(selected_index_symbol)


def _render_symbol_dashboard() -> None:
    """Symbol-only page for the ticker chosen in the sidebar."""
    ticker = st.session_state.selected_ticker
    quote = get_quote_summary(ticker)

    st.markdown("#### Symbol Dashboard")
    st.caption(
        "Focused view for one ticker: quote, company overview, four-pillar net takeaway, "
        "price chart, and optional deep analysis."
    )
    render_panel(f"Selected Symbol — {ticker}", lambda: _render_symbol_panel(ticker, quote))


def _render_market_net_takeaway() -> None:
    """One-screen market lean from SPY/QQQ/DIA tech+options plus VIX, before opening any card."""
    cache_key = "home_market_net_takeaway"
    st.markdown("##### Net market takeaway")
    st.caption(
        "Synthesizes technical + near-term options leans for SPY, QQQ, and DIA together with the VIX fear read — "
        "so you can see the market message before opening any ETF."
    )

    col_load, col_refresh = st.columns([2, 1])
    with col_load:
        load_clicked = st.button(
            "Build market takeaway",
            key="home_build_market_takeaway",
            type="primary",
            use_container_width=True,
        )
    with col_refresh:
        refresh_clicked = st.button(
            "Refresh",
            key="home_refresh_market_takeaway",
            use_container_width=True,
            disabled=cache_key not in st.session_state,
        )

    if refresh_clicked:
        st.session_state.pop(cache_key, None)
        # Also clear per-ETF caches so Open detail stays consistent with this takeaway.
        for symbol in ("SPY", "QQQ", "DIA"):
            st.session_state.pop(f"home_etf_summary_{symbol}", None)
        st.rerun()

    if load_clicked or cache_key in st.session_state:
        if cache_key not in st.session_state:
            status = st.empty()
            try:
                def _progress(message: str) -> None:
                    status.caption(message)

                status.caption("Building full market takeaway (technical + options + VIX)...")
                takeaway = build_market_net_takeaway(progress_callback=_progress)
                st.session_state[cache_key] = takeaway
                # Seed ETF detail caches so Open SPY/QQQ/DIA reuse the same full synthesis.
                for report in takeaway.get("etfs", []):
                    ticker = str(report.get("ticker", "")).upper()
                    if ticker and report.get("direction") != "Unavailable":
                        st.session_state[f"home_etf_summary_{ticker}"] = report
                status.empty()
            except Exception as exc:  # noqa: BLE001
                status.empty()
                st.error(f"Could not build market takeaway: {exc}")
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
                    · ETF avg {float(takeaway.get("etf_avg", 0)):+.2f}
                    · VIX contrib {float(takeaway.get("vix_score", 0)):+.2f}
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        etfs = takeaway.get("etfs") or []
        if etfs:
            cols = st.columns(len(etfs) + 1)
            for i, report in enumerate(etfs):
                with cols[i]:
                    tech = report.get("technical") or {}
                    opts = report.get("options") or {}
                    st.metric(
                        str(report.get("ticker", "ETF")),
                        str(report.get("direction", "—")),
                        metric_score_delta(float(report.get("score", 0.0))),
                        delta_color="normal",
                    )
                    st.caption(
                        f"Tech {str(tech.get('label', 'Sideways'))} · "
                        f"Opt {str(opts.get('label', 'Sideways'))}"
                    )
            with cols[-1]:
                vix = takeaway.get("vix") or {}
                st.metric("VIX", str(vix.get("regime", "—")))
                if vix.get("is_spot_vix"):
                    st.caption(str(takeaway.get("vix_note", "")))
                else:
                    pct = vix.get("percentile")
                    pct_txt = f"{float(pct):.0f}th pct of recent VIXY" if pct is not None else "relative VIXY history"
                    hint = vix.get("spot_band_hint") or "n/a"
                    st.caption(
                        f"{takeaway.get('vix_note', '')} · Rank: {pct_txt}. "
                        f"Absolute spot-VIX bands do not apply to proxy "
                        f"(level {vix.get('level', '—')} would be {hint} only if it were spot VIX)."
                    )
    else:
        st.info("Click **Build market takeaway** for the SPY·QQQ·DIA·VIX net read before opening any card.")


def _render_index_cards(overview) -> None:
    """Render clickable market ETF / VIX cards."""
    st.caption(
        "SPY / QQQ / DIA open index-ETF analysis. VIX opens a separate fear/volatility view (not technical/options)."
    )
    cols = st.columns(len(overview))
    for i, row in overview.iterrows():
        symbol = _index_symbol_from_row(row)
        label = str(row["Index"])
        is_vix = _is_vix_selection(symbol) or "VIX" in label.upper()
        with cols[i]:
            day_change = float(row["Change %"])
            ytd_raw = row["YTD %"] if "YTD %" in overview.columns else None
            try:
                ytd_change = float(ytd_raw) if ytd_raw is not None and not (isinstance(ytd_raw, float) and math.isnan(ytd_raw)) else None
            except (TypeError, ValueError):
                ytd_change = None
            # For VIX/vol: rising readings are stress (red), falling is calming (green).
            day_delta_value = (-day_change) if is_vix else day_change
            ytd_delta_value = (-ytd_change) if (is_vix and ytd_change is not None) else (ytd_change or 0.0)
            render_metric_card(
                f"{label} · {symbol}",
                f"{row['Value']:,.2f}" if not is_vix else f"{row['Value']:.2f}",
                delta=f"Day {format_percent(day_change)}",
                delta_value=day_delta_value,
                secondary_delta=None if ytd_change is None else f"YTD {format_percent(ytd_change)}",
                secondary_delta_value=ytd_delta_value,
                clickable=True,
            )
            button_label = "Open VIX" if is_vix else f"Open {symbol}"
            if st.button(
                button_label,
                key=f"home_index_{symbol}",
                use_container_width=True,
                type="primary" if st.session_state.get("home_selected_index_symbol") == symbol else "secondary",
            ):
                st.session_state.home_selected_index_symbol = symbol
                st.session_state.pop(f"home_index_analysis_{symbol}", None)
                st.session_state.pop(f"home_etf_summary_{symbol}", None)
                st.rerun()


def _index_symbol_from_row(row) -> str:
    """Resolve the tradable ETF/proxy symbol for an overview row."""
    symbol = str(row.get("Symbol") or "").strip().upper()
    if symbol:
        return symbol
    return INDEX_SYMBOL_FALLBACK.get(str(row.get("Index", "")), "SPY")


def _is_vix_selection(symbol: str | None) -> bool:
    """True when the Market Snapshot selection is the VIX / VIXY card."""
    return str(symbol or "").strip().upper() in _VIX_SYMBOLS


def _render_vix_detail() -> None:
    """Fear/volatility thermometer — not the ETF technical/options flow."""
    with st.spinner("Loading VIX / volatility read..."):
        read = get_vix_market_read(periods=90)

    level = float(read["level"])
    change_pct = float(read["change_pct"])
    color = str(read["regime_color"])
    is_spot = bool(read["is_spot_vix"])

    st.markdown("##### VIX / market fear thermometer")
    st.caption(
        f"Source: {read['source']} · "
        + (
            "Spot VIX level (expected S&P 500 volatility)."
            if is_spot
            else "Spot VIX unavailable — showing VIXY futures ETF as a relative volatility proxy."
        )
    )

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric(
            "VIX level" if is_spot else "VIXY level",
            f"{level:.2f}",
            format_percent(change_pct),
            # Rising VIX = more stress → show as negative/red via inverse color.
            delta_color="inverse",
        )
    with c2:
        st.metric("Regime", str(read["regime"]))
        if not is_spot and read.get("percentile") is not None:
            st.caption(
                f"{float(read['percentile']):.0f}th percentile of recent VIXY — "
                f"not the absolute spot band (that would be {read.get('spot_band_hint', 'n/a')})."
            )
    with c3:
        direction = "Rising (more stress)" if change_pct > 0 else "Falling (calming)" if change_pct < 0 else "Flat"
        # inverse: rising VIX → red ↑ (stress), falling → green ↓ (calm)
        st.metric(
            "Direction",
            direction,
            None if abs(change_pct) < 1e-9 else format_percent(change_pct),
            delta_color="inverse",
        )
    with c4:
        if st.button("Close VIX detail", key="home_close_vix"):
            st.session_state.pop("home_selected_index_symbol", None)
            st.rerun()

    st.markdown(
        f"""
        <div style="border:1px solid #d8dee6;border-left:6px solid {color};border-radius:8px;
                    padding:12px 14px;margin:8px 0 12px 0;background:#ffffff;">
            <div style="font-size:18px;font-weight:700;color:{color};">{read['regime']}</div>
            <div style="margin-top:4px;font-weight:600;">{read['market_lean']}</div>
            <div style="margin-top:8px;color:#5a6a7a;">{read['interpretation']}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    history = read["history"]
    gauge_col, hist_col = st.columns([1, 1.4])
    with gauge_col:
        if is_spot:
            st.plotly_chart(
                vix_fear_gauge(level, title="Spot VIX thermometer", bar_color=color),
                use_container_width=True,
            )
        else:
            closes = history["Close"].astype(float)
            percentile = float((closes <= level).mean() * 100) if not closes.empty else 50.0
            st.plotly_chart(
                vix_fear_gauge(
                    percentile,
                    title="Relative vol stress (vs recent history)",
                    bar_color=color,
                    relative=True,
                ),
                use_container_width=True,
            )
            st.caption(f"VIXY price **{level:.2f}** ≈ **{percentile:.0f}th** percentile of the recent window.")
    with hist_col:
        st.plotly_chart(
            vix_regime_history_chart(
                history,
                title="Spot VIX history with fear zones" if is_spot else "VIXY proxy history",
                spot_zones=is_spot,
            ),
            use_container_width=True,
        )

    _render_vix_absolute_guide(level if is_spot else None)

    with st.expander("How to read this VIX view", expanded=False):
        st.markdown(
            """
            - **Green / calm:** low expected volatility — markets usually tolerate more risk.
            - **Yellow / elevated:** protection demand is rising — be more selective.
            - **Red / high–extreme:** stress regime — larger swings are priced; equity risk appetite typically falls.
            - **Rising VIX** often accompanies downside pressure or hedging demand; **falling VIX** often accompanies calming risk appetite.
            - This view is **not** the same as SPY/QQQ/DIA technical + options analysis.
            """
        )
    st.caption("Analytical commentary only — not investment advice.")


def _render_vix_absolute_guide(spot_level: float | None) -> None:
    """Absolute spot-VIX cheat sheet: when the number is constructive vs stressful."""
    highlight = ""
    if spot_level is not None:
        if spot_level < 15:
            band, band_color, verdict = "< 15 Calm", "#1a7f4e", "Generally constructive / risk-tolerant"
        elif spot_level < 20:
            band, band_color, verdict = "15–20 Normal", "#5a9e6f", "Acceptable — neither complacent nor stressed"
        elif spot_level < 25:
            band, band_color, verdict = "20–25 Elevated", "#c9a227", "Caution — above 20 is no longer “easy” risk-on"
        elif spot_level < 30:
            band, band_color, verdict = "25–30 High fear", "#d35400", "Unfavorable for casual risk — hedge demand is high"
        else:
            band, band_color, verdict = "≥ 30 Extreme", "#c0392b", "Stress regime — treat as defensive backdrop"
        highlight = (
            f'<div style="margin-top:10px;padding:8px 10px;border-radius:6px;background:#f7f9fc;'
            f'border:1px solid #d8dee6;">Current spot VIX <b>{spot_level:.2f}</b> → '
            f'<span style="color:{band_color};font-weight:700;">{band}</span> · {verdict}</div>'
        )
    else:
        highlight = (
            '<div style="margin-top:10px;padding:8px 10px;border-radius:6px;background:#f7f9fc;'
            'border:1px solid #d8dee6;">Right now you are on the <b>VIXY proxy</b>. '
            "Use the bands below for <b>spot VIX</b> (typical ~12–40 scale), not for the VIXY dollar price.</div>"
        )

    st.markdown(
        f"""
        <div style="border:1px solid #d8dee6;border-radius:8px;padding:14px 16px;margin:10px 0 6px 0;background:#ffffff;">
            <div style="font-size:15px;font-weight:700;color:#1e3a5f;margin-bottom:8px;">
                Spot VIX — when the absolute number is good vs bad
            </div>
            <div style="font-size:13px;color:#5a6a7a;margin-bottom:10px;">
                Rule of thumb: <b>below ~20 is usually manageable</b>; <b>above 20 starts to look less friendly</b>
                for equities (more hedging, wider swings). Above 25–30 is clearly stressful.
            </div>
            <table style="width:100%;border-collapse:collapse;font-size:13px;">
                <tr>
                    <td style="padding:6px 8px;border-bottom:1px solid #eef2f6;width:110px;">
                        <span style="color:#1a7f4e;font-weight:700;">&lt; 15</span>
                    </td>
                    <td style="padding:6px 8px;border-bottom:1px solid #eef2f6;">
                        <b>Calm / good for risk appetite</b> — low fear, markets often tolerate more equity risk.
                    </td>
                </tr>
                <tr>
                    <td style="padding:6px 8px;border-bottom:1px solid #eef2f6;">
                        <span style="color:#5a9e6f;font-weight:700;">15 – 20</span>
                    </td>
                    <td style="padding:6px 8px;border-bottom:1px solid #eef2f6;">
                        <b>Normal</b> — balanced backdrop. Still watch whether VIX is rising toward 20+.
                    </td>
                </tr>
                <tr>
                    <td style="padding:6px 8px;border-bottom:1px solid #eef2f6;">
                        <span style="color:#c9a227;font-weight:700;">20 – 25</span>
                    </td>
                    <td style="padding:6px 8px;border-bottom:1px solid #eef2f6;">
                        <b>Elevated / less good</b> — above 20 is the common “no longer easy” threshold; be selective.
                    </td>
                </tr>
                <tr>
                    <td style="padding:6px 8px;border-bottom:1px solid #eef2f6;">
                        <span style="color:#d35400;font-weight:700;">25 – 30</span>
                    </td>
                    <td style="padding:6px 8px;border-bottom:1px solid #eef2f6;">
                        <b>High fear / unfavorable</b> — protection demand is strong; casual risk-on is usually a poor fit.
                    </td>
                </tr>
                <tr>
                    <td style="padding:6px 8px;">
                        <span style="color:#c0392b;font-weight:700;">≥ 30</span>
                    </td>
                    <td style="padding:6px 8px;">
                        <b>Extreme / bad for risk appetite</b> — crisis-style volatility; defensive posture dominates.
                    </td>
                </tr>
            </table>
            {highlight}
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_selected_index_detail(symbol: str) -> None:
    """ETF-only detail: synthesis first, then optional full technical + options."""
    quote = get_quote_summary(symbol)
    st.markdown(f"##### ETF focus — {symbol}")
    st.caption(
        f"{quote.get('name', symbol)} · "
        f"Price source: {quote.get('price_source', 'Unknown')} · "
        "Fundamentals omitted for ETFs."
    )

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("Price", f"${quote['price']:.2f}", format_percent(quote["change_pct"]))
    with c2:
        st.metric("Volume", format_large_number(quote["volume"]))
    with c3:
        st.metric("Sector", quote.get("sector") or "Index ETF")
    with c4:
        if st.button("Close ETF detail", key=f"home_close_index_{symbol}"):
            st.session_state.pop("home_selected_index_symbol", None)
            st.session_state.pop(f"home_index_analysis_{symbol}", None)
            st.session_state.pop(f"home_etf_summary_{symbol}", None)
            st.rerun()

    _render_etf_synthesis(symbol)

    analysis_key = f"home_index_analysis_{symbol}"
    if st.button(
        "Open full Technical, Options & Sentiment analysis",
        key=f"home_analyze_index_{symbol}",
        type="primary",
    ):
        st.session_state[analysis_key] = True

    if not st.session_state.get(analysis_key):
        st.caption(
            "Need more detail? Open Technical Analysis, Options Intelligence, and News & Sentiment for this ETF."
        )
        return

    technical_tab, options_tab, sentiment_tab = st.tabs(
        ["Technical Analysis", "Options Intelligence", "News & Sentiment"]
    )
    with technical_tab:
        render_full_technical_price_analysis(symbol, key_suffix=f"home_etf_{symbol}")
    with options_tab:
        render_full_options_analysis(symbol)
    with sentiment_tab:
        render_full_news_sentiment_analysis(symbol, key_suffix=f"home_etf_{symbol}")

    st.caption("This is analytical commentary only, not financial advice.")

def _render_etf_synthesis(symbol: str) -> None:
    """Show invest/wait lean from technical + options scores before deep dive."""
    cache_key = f"home_etf_summary_{symbol}"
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

    if st.button("Refresh synthesis", key=f"home_refresh_etf_summary_{symbol}"):
        st.session_state.pop(cache_key, None)
        st.rerun()


def _render_symbol_panel(ticker: str, quote: dict) -> None:
    """Symbol quote, overview, net takeaway, chart, and optional deep analysis."""
    st.write(f"**{quote['name']}** · {quote['sector']}")
    st.caption(
        f"Price source: {quote.get('price_source', 'Unknown')} · "
        f"Profile source: {quote.get('metadata_source', 'Unknown')}"
    )
    if quote.get("price_source", "").startswith("Mock"):
        st.warning("Live quote unavailable right now. Showing mock fallback values for price/change/volume.")
    c1, c2, c3 = st.columns(3)
    with c1:
        st.metric("Price", f"${quote['price']:.2f}", format_percent(quote["change_pct"]))
    with c2:
        st.metric("Volume", format_large_number(quote["volume"]))
    with c3:
        st.metric("Mkt Cap (B)", f"${quote['market_cap']:.2f}B")

    _render_company_overview(quote)
    _render_symbol_net_takeaway(ticker)

    prices = get_price_history(ticker)
    st.plotly_chart(price_line_chart(prices, ticker), use_container_width=True)

    _render_symbol_deep_analysis(ticker)


def _render_company_overview(quote: dict) -> None:
    """Render company profile details above the takeaway and chart."""
    st.markdown("**Company Overview**")
    overview_cols = st.columns(4)
    with overview_cols[0]:
        st.caption("Exchange")
        st.write(f"**{quote.get('exchange', 'Unknown')}**")
    with overview_cols[1]:
        st.caption("Industry")
        st.write(f"**{quote.get('industry', 'Unknown')}**")
    with overview_cols[2]:
        st.caption("P/E")
        st.write(f"**{_format_optional_number(quote.get('pe_ratio'))}**")
    with overview_cols[3]:
        st.caption("Beta")
        st.write(f"**{_format_optional_number(quote.get('beta'))}**")

    extra_cols = st.columns(4)
    with extra_cols[0]:
        st.caption("52W High")
        st.write(f"**{_format_optional_currency(quote.get('52_week_high'))}**")
    with extra_cols[1]:
        st.caption("52W Low")
        st.write(f"**{_format_optional_currency(quote.get('52_week_low'))}**")
    with extra_cols[2]:
        st.caption("Dividend Yield")
        st.write(f"**{_format_optional_ratio_percent(quote.get('dividend_yield'))}**")
    with extra_cols[3]:
        st.caption("Profit Margin")
        st.write(f"**{_format_optional_ratio_percent(quote.get('profit_margin'))}**")

    st.write(quote.get("description", "No company description available."))


def _render_symbol_net_takeaway(ticker: str) -> None:
    """Four-pillar net takeaway before the price chart."""
    cache_key = f"symbol_net_takeaway_{ticker}"
    st.markdown("##### Net symbol takeaway")
    st.caption(
        "Synthesizes technical, fundamental, near-term options, and news sentiment for this ticker "
        "before you open the deep-dive tabs."
    )

    col_load, col_refresh = st.columns([2, 1])
    with col_load:
        load_clicked = st.button(
            "Build symbol takeaway",
            key=f"symbol_build_takeaway_{ticker}",
            type="primary",
            use_container_width=True,
        )
    with col_refresh:
        refresh_clicked = st.button(
            "Refresh",
            key=f"symbol_refresh_takeaway_{ticker}",
            use_container_width=True,
            disabled=cache_key not in st.session_state,
        )

    if refresh_clicked:
        st.session_state.pop(cache_key, None)
        st.rerun()

    if not (load_clicked or cache_key in st.session_state):
        st.info(
            "Click **Build symbol takeaway** for the Technical · Fundamental · Options · Sentiment net read."
        )
        return

    if cache_key not in st.session_state:
        with st.spinner(f"Building full symbol takeaway for {ticker}..."):
            try:
                st.session_state[cache_key] = build_symbol_net_takeaway(ticker)
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not build symbol takeaway: {exc}")
                return

    takeaway = st.session_state[cache_key]
    color = _DIRECTION_COLORS.get(str(takeaway.get("color", "yellow")), "#c9a227")
    st.markdown(
        f"""
        <div style="border:1px solid #d8dee6;border-left:6px solid {color};border-radius:8px;
                    padding:14px 16px;margin:8px 0 12px 0;background:#ffffff;">
            <div style="font-size:18px;font-weight:700;color:{color};">{takeaway.get("headline", "")}</div>
            <div style="margin-top:4px;font-weight:600;">{takeaway.get("stance", "")}</div>
            <div style="margin-top:8px;font-size:14px;color:#2d3a4a;line-height:1.45;">
                {takeaway.get("recommendation", takeaway.get("opinion", ""))}
            </div>
            <div style="margin-top:10px;font-size:12px;color:#6b7c93;">
                Composite {float(takeaway.get("score", 0)):+.2f}
                · Tech {float((takeaway.get("technical") or {}).get("score", 0)):+.1f}
                · Fund {float((takeaway.get("fundamental") or {}).get("score", 0)):+.1f}
                · Opt {float((takeaway.get("options") or {}).get("score", 0)):+.1f}
                · Sent {float((takeaway.get("sentiment") or {}).get("score", 0)):+.1f}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    tech = takeaway.get("technical") or {}
    fund = takeaway.get("fundamental") or {}
    opts = takeaway.get("options") or {}
    sent = takeaway.get("sentiment") or {}
    composite = float(takeaway.get("score", 0.0))
    direction = str(takeaway.get("direction", "—"))
    m0, m1, m2, m3, m4 = st.columns(5)
    with m0:
        render_score_metric("Composite", direction, composite, tone_label=direction)
    with m1:
        render_score_metric(
            "Technical",
            str(tech.get("label", "Sideways")),
            float(tech.get("score", 0.0)),
            tone_label=str(tech.get("label", "Sideways")),
        )
    with m2:
        render_score_metric(
            "Fundamental",
            str(fund.get("label", "Sideways")),
            float(fund.get("score", 0.0)),
            tone_label=str(fund.get("label", "Sideways")),
        )
    with m3:
        render_score_metric(
            "Options",
            str(opts.get("label", "Sideways")),
            float(opts.get("score", 0.0)),
            tone_label=str(opts.get("label", "Sideways")),
        )
    with m4:
        render_score_metric(
            "Sentiment",
            str(sent.get("label", "Sideways")),
            float(sent.get("score", 0.0)),
            tone_label=str(sent.get("label", "Sideways")),
        )

    with st.expander("Why this lean?", expanded=False):
        st.write(f"**Technical ({float(tech.get('score', 0.0)):+.1f}):** {tech.get('takeaway', '')}")
        st.write(f"**Fundamental ({float(fund.get('score', 0.0)):+.1f}):** {fund.get('takeaway', '')}")
        st.write(f"**Options ({float(opts.get('score', 0.0)):+.1f}):** {opts.get('takeaway', '')}")
        st.write(f"**News & sentiment ({float(sent.get('score', 0.0)):+.1f}):** {sent.get('takeaway', '')}")
        st.caption(
            f"Composite {composite:+.1f} = Technical + Fundamental + Options + Sentiment. Analytical commentary only."
        )


def _render_symbol_deep_analysis(ticker: str) -> None:
    """Optional full technical / fundamental / options / news deep dive."""
    analysis_key = f"symbol_dashboard_analysis_{ticker}"
    if st.button(
        "Open full Technical, Fundamental, Options & Sentiment analysis",
        key=f"symbol_analyze_{ticker}",
        type="primary",
    ):
        st.session_state[analysis_key] = True

    if not st.session_state.get(analysis_key):
        st.caption(
            "Need more detail? Open Technical Analysis, Fundamental Analysis, Options Intelligence, "
            "and News & Sentiment for this symbol."
        )
        return

    technical_tab, fundamental_tab, options_tab, sentiment_tab = st.tabs(
        ["Technical Analysis", "Fundamental Analysis", "Options Intelligence", "News & Sentiment"]
    )
    with technical_tab:
        render_full_technical_price_analysis(ticker, key_suffix=f"symbol_dash_{ticker}")
    with fundamental_tab:
        render_full_fundamental_analysis(ticker, key_suffix=f"symbol_dash_{ticker}")
    with options_tab:
        render_full_options_analysis(ticker)
    with sentiment_tab:
        render_full_news_sentiment_analysis(ticker, key_suffix=f"symbol_dash_{ticker}")

    st.caption("This is analytical commentary only, not financial advice.")


def _format_optional_number(value: object) -> str:
    """Format optional numeric values."""
    return "-" if value is None else f"{float(value):.2f}"


def _format_optional_currency(value: object) -> str:
    """Format optional currency values."""
    return "-" if value is None else f"${float(value):.2f}"


def _format_optional_ratio_percent(value: object) -> str:
    """Format optional ratio values from Alpha Vantage as percentages."""
    return "-" if value is None else f"{float(value) * 100:.2f}%"


def _render_movers_panel() -> None:
    """Top movers table."""
    if not st.session_state.get("home_show_top_movers", False):
        if st.button("Load top movers", key="home_load_top_movers"):
            st.session_state.home_show_top_movers = True
            st.rerun()
        st.caption("Top movers are loaded on demand to avoid live API calls during simple navigation.")
        return

    movers = get_top_movers_by_direction(limit=10)
    st.caption(f"Source: {movers['source']} · Last updated: {movers['last_updated']}")
    if movers.get("source", "").startswith("Mock") and movers.get("error"):
        st.warning(f"Live top movers unavailable: {movers['error']}")
    elif movers.get("warning"):
        st.warning(f"Using cached top movers because live refresh failed: {movers['warning']}")

    st.markdown("**Top 10 Gainers**")
    st.dataframe(movers["gainers"], use_container_width=True, hide_index=True)

    st.markdown("**Top 10 Losers**")
    st.dataframe(movers["losers"], use_container_width=True, hide_index=True)
