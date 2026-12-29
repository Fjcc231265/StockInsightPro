"""Reports generation page — Market/Sector and Current Symbol PDF reports."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from services.pdf_report_service import (
    DEPTH_COMPLETE,
    DEPTH_LIGHT,
    DEPTH_MEDIUM,
    DEPTH_OPTIONS,
    build_market_sector_pdf_report,
    build_symbol_pdf_report,
    default_exports_dir,
    save_pdf_to_directory,
)
import time

from ui.components.cards import render_score_metric
from ui.components.search_clock import SearchClock, format_search_duration, progress_clock_callback
from ui.components.page_router import render_submenu_page
from utils.constants import COLORS

_MARKET_CACHE_KEY = "reports_market_pdf"
_SYMBOL_CACHE_KEY = "reports_symbol_pdf"


def render(submenu: str) -> None:
    """Route reports submenu."""
    ticker = st.session_state.selected_ticker
    handlers = {
        "Market & Sector Analysis": _market_sector_report,
        "Current Symbol": lambda: _current_symbol_report(ticker),
        # Legacy labels after menu rename.
        "AI summary report": lambda: _current_symbol_report(ticker),
        "Export placeholder": lambda: _current_symbol_report(ticker),
    }
    render_submenu_page(
        "Reports",
        submenu,
        handlers,
        default_handler=_market_sector_report,
    )


def _market_sector_report() -> None:
    """Generate Market & Sector Analysis PDF report."""
    st.markdown("### Market & Sector Analysis Report")
    st.caption(
        "Executive summary plus chapter-by-chapter market/sector analysis using "
        "Technical, Options, and News & Sentiment (no fundamentals for index/sector ETFs)."
    )

    depth_key = "reports_depth_market_sector"
    if depth_key not in st.session_state or st.session_state[depth_key] not in DEPTH_OPTIONS:
        st.session_state[depth_key] = DEPTH_MEDIUM

    st.caption(
        "Estimated build time: Light about "
        f"{format_search_duration(45)}, Medium about {format_search_duration(90)}, "
        f"Complete about {format_search_duration(240)}."
    )

    with st.form("market_sector_report_form", clear_on_submit=False):
        depth = st.radio(
            "Report depth",
            options=list(DEPTH_OPTIONS),
            horizontal=True,
            key=depth_key,
            help=_depth_help(),
        )
        generate = st.form_submit_button(
            "Generate market & sector PDF",
            type="primary",
        )

    if generate:
        # Always replace cache with the depth chosen in this submit.
        st.session_state.pop(_MARKET_CACHE_KEY, None)
        st.session_state.pop(f"{_MARKET_CACHE_KEY}_stale", None)
        clock = SearchClock(label="Market & sector PDF")
        started = time.perf_counter()
        estimated_steps = 8 if depth == DEPTH_LIGHT else 16 if depth == DEPTH_MEDIUM else 24
        _progress = progress_clock_callback(
            clock,
            estimated_steps=estimated_steps,
            phase="Building market & sector PDF",
        )

        try:
            report = build_market_sector_pdf_report(
                depth,
                progress_callback=_progress,
            )
            st.session_state[_MARKET_CACHE_KEY] = report
            clock.finish(time.perf_counter() - started)
            st.success(
                f"Built **{report.get('depth')}** market & sector PDF "
                f"({len(report.get('chapter_titles') or [])} chapters)."
            )
        except Exception as exc:  # noqa: BLE001
            st.error(f"Could not build market & sector report: {exc}")
            return

    report = st.session_state.get(_MARKET_CACHE_KEY)
    selected_depth = st.session_state.get("reports_depth_market_sector", DEPTH_MEDIUM)
    if not report:
        st.info("Choose a depth and click Generate to build the PDF.")
        return
    if str(report.get("depth")) != str(selected_depth):
        st.warning(
            f"Cached PDF is **{report.get('depth')}**, but the last selected depth is "
            f"**{selected_depth}**. Submit Generate again to rebuild."
        )
        return
    _render_report_preview(report)
    _render_pdf_actions(report, key_prefix="market_sector")


def _current_symbol_report(ticker: str) -> None:
    """Generate Current Symbol PDF report."""
    st.markdown(f"### Current Symbol Report — {ticker}")
    st.caption(
        "Research PDF mirrors every Symbol Dashboard submenu: Technical (price D/W/M, MAs, RSI, MACD, "
        "S/R, volume, candlesticks), Fundamental (statements, earnings, valuation/growth/profitability/debt), "
        "Options (chain, OI, P/C, IV, IV Rank, GEX, max pain, AI), and News (headlines, sentiment, "
        "insiders, risks, catalysts, AI summary). Complete adds hourly chart + deeper tables."
    )

    depth_key = "reports_depth_current_symbol"
    if depth_key not in st.session_state or st.session_state[depth_key] not in DEPTH_OPTIONS:
        st.session_state[depth_key] = DEPTH_MEDIUM

    st.caption(
        "Estimated build time: Light about "
        f"{format_search_duration(20)}, Medium about {format_search_duration(45)}, "
        f"Complete about {format_search_duration(75)}."
    )

    with st.form("current_symbol_report_form", clear_on_submit=False):
        depth = st.radio(
            "Report depth",
            options=list(DEPTH_OPTIONS),
            horizontal=True,
            key=depth_key,
            help=_depth_help(),
        )
        generate = st.form_submit_button(
            "Generate symbol PDF",
            type="primary",
        )

    if generate:
        st.session_state.pop(_SYMBOL_CACHE_KEY, None)
        st.session_state.pop(f"{_SYMBOL_CACHE_KEY}_stale", None)
        clock = SearchClock(label=f"{ticker} symbol PDF")
        started = time.perf_counter()
        estimated_steps = 4 if depth == DEPTH_LIGHT else 7
        _progress = progress_clock_callback(
            clock,
            estimated_steps=estimated_steps,
            phase=f"Building {depth} report",
        )

        try:
            report = build_symbol_pdf_report(
                ticker,
                depth,
                progress_callback=_progress,
            )
            st.session_state[_SYMBOL_CACHE_KEY] = report
            clock.finish(time.perf_counter() - started)
            st.success(
                f"Built **{report.get('depth')}** PDF for {ticker} "
                f"({len(report.get('chapter_titles') or [])} chapters)."
            )
        except Exception as exc:  # noqa: BLE001
            st.error(f"Could not build symbol report: {exc}")
            return

    report = st.session_state.get(_SYMBOL_CACHE_KEY)
    selected_depth = st.session_state.get("reports_depth_current_symbol", DEPTH_MEDIUM)
    if not report:
        st.info("Choose a depth and click Generate to build the PDF.")
        return

    cached_ticker = str(report.get("ticker", "")).upper()
    cached_depth = str(report.get("depth") or "")
    if cached_ticker != str(ticker).upper() or cached_depth != str(selected_depth):
        st.warning(
            f"Cached PDF is **{cached_depth}** for **{cached_ticker or '—'}**, "
            f"but you selected **{selected_depth}** for **{ticker}**. "
            f"Submit Generate again to rebuild."
        )
        return
    _render_report_preview(report)
    _render_pdf_actions(report, key_prefix=f"symbol_{ticker}")


def _depth_help() -> str:
    return (
        f"{DEPTH_LIGHT}: cover + executive summary + scorecards. "
        f"{DEPTH_MEDIUM}: all Technical / Fundamental / Options / News submenus. "
        f"{DEPTH_COMPLETE}: deeper tables, quarterly statements, hourly chart, and "
        f"(for market reports) all sector ETF chapters."
    )


def _render_report_preview(report: dict) -> None:
    st.markdown("#### Preview")
    direction = str(report.get("direction") or "Sideways")
    color = str(report.get("color") or "yellow")
    score = float(report.get("score") or 0.0)
    _render_direction_badge(direction, color, score)

    scorecards = report.get("scorecards") or []
    if scorecards:
        cols = st.columns(min(5, len(scorecards)))
        for index, card in enumerate(scorecards[:5]):
            with cols[index % len(cols)]:
                render_score_metric(
                    str(card.get("pillar") or "Pillar"),
                    str(card.get("label") or "Sideways"),
                    float(card.get("score") or 0.0),
                    tone_label=str(card.get("label") or "Sideways"),
                )

    st.markdown("#### Executive summary")
    for paragraph in report.get("executive_summary") or []:
        st.write(paragraph)

    st.markdown("#### Chapters")
    for chapter in report.get("chapters") or []:
        title = chapter.get("title") or "Chapter"
        st.markdown(f"- **{title}**")
        for section in chapter.get("sections") or []:
            heading = section.get("heading")
            if heading:
                st.caption(f"  • {heading}")
    st.caption(
        f"Depth: **{report.get('depth')}** · Generated: {report.get('generated_at')} · "
        f"Chapters: {len(report.get('chapter_titles') or [])}"
    )


def _render_pdf_actions(report: dict, *, key_prefix: str) -> None:
    pdf_bytes = report.get("pdf_bytes")
    if not pdf_bytes:
        st.error("PDF bytes missing from report payload.")
        return

    filename = str(report.get("suggested_filename") or "stockinsightpro_report.pdf")
    st.markdown("#### Save / download PDF")
    st.caption(f"This file is the **{report.get('depth')}** report generated at {report.get('generated_at')}.")
    st.download_button(
        f"Download {report.get('depth')} PDF",
        data=pdf_bytes,
        file_name=filename,
        mime="application/pdf",
        key=f"download_{key_prefix}_{report.get('depth')}_{report.get('generated_at')}",
        type="primary",
    )

    default_dir = str(default_exports_dir())
    folder = st.text_input(
        "Save folder on disk (absolute path or project-relative)",
        value=st.session_state.get(f"reports_save_dir_{key_prefix}", default_dir),
        key=f"reports_save_dir_input_{key_prefix}",
        help="Example: /Users/you/Documents/SIP_Reports or exports",
    )
    save_name = st.text_input(
        "Filename",
        value=filename,
        key=f"reports_save_name_{key_prefix}_{report.get('depth')}",
    )
    if st.button("Save PDF to folder", key=f"save_pdf_{key_prefix}_{report.get('depth')}"):
        try:
            target = save_pdf_to_directory(pdf_bytes, folder, save_name)
            st.session_state[f"reports_save_dir_{key_prefix}"] = str(Path(folder).expanduser())
            st.success(f"Saved PDF to `{target}`")
        except Exception as exc:  # noqa: BLE001
            st.error(f"Could not save PDF: {exc}")


def _render_direction_badge(direction: str, color: str, score: float) -> None:
    color_map = {
        "green": COLORS["positive"],
        "yellow": COLORS["accent"],
        "red": COLORS["negative"],
    }
    bg = color_map.get(color, COLORS["accent"])
    st.markdown(
        f"""
        <div style="border-left: 8px solid {bg}; padding: 1rem; background: #ffffff; border-radius: 0.5rem; border-top: 1px solid #d8dee6; border-right: 1px solid #d8dee6; border-bottom: 1px solid #d8dee6;">
            <div style="font-size: 0.85rem; color: {COLORS["text_muted"]}; text-transform: uppercase;">Overall opinion</div>
            <div style="font-size: 1.6rem; font-weight: 700; color: {bg};">{direction}</div>
            <div style="color: {COLORS["neutral"]};">Composite score: {score:+.1f}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
