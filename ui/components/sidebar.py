"""Sidebar navigation: main sections and contextual submenus."""

from __future__ import annotations

from typing import Optional, Tuple

import streamlit as st

from services.market_data_service import get_available_tickers, get_market_data_status, load_favorite_symbols
from services.settings_service import load_user_settings
from utils.branding import LOGO_SIDEBAR, logo_as_base64, logo_exists
from utils.constants import (
    APP_NAME,
    DEFAULT_TICKER,
    DETAIL_SUBMENUS,
    LANDING_SECTION,
    MAIN_SECTIONS,
    SUBMENUS,
)
from utils.helpers import normalize_ticker


def _render_sidebar_brand() -> None:
    """Sidebar brand block with larger icon and readable app name."""
    if logo_exists():
        logo_b64 = logo_as_base64(LOGO_SIDEBAR)
        st.markdown(
            f"""
            <div class="sip-sidebar-brand-row">
                <img src="data:image/png;base64,{logo_b64}"
                     alt="{APP_NAME}" class="sip-sidebar-logo" />
                <div class="sip-sidebar-brand">{APP_NAME}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        st.markdown(f'<div class="sip-sidebar-brand">{APP_NAME}</div>', unsafe_allow_html=True)


def init_session_state() -> None:
    """Initialize navigation and ticker session state."""
    _apply_education_nav_pending()

    defaults = {
        "main_section": LANDING_SECTION,
        "submenu": None,
        "detail_submenu": None,
        "selected_ticker": DEFAULT_TICKER,
        "custom_ticker": "",
        "watchlist": load_favorite_symbols(),
        "user_settings": load_user_settings(),
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value

    # Migrate renamed nav entries from earlier app versions.
    _migrate_navigation_state()

    # New browser session → always open on Market Snapshot
    # (unless Education deep-link or a legacy analysis-menu migration applies).
    if not st.session_state.get("_sip_session_bootstrapped"):
        skip_landing = (
            st.session_state.get("main_section") == "Education"
            or st.session_state.pop("_sip_skip_landing_once", False)
        )
        if not skip_landing:
            _set_landing_section()
        st.session_state._sip_session_bootstrapped = True

    if "main_nav_radio" not in st.session_state:
        st.session_state.main_nav_radio = st.session_state.main_section

    # Guard against legacy/invalid sections after menu renames.
    if st.session_state.get("main_nav_radio") not in MAIN_SECTIONS:
        _set_landing_section()
    if st.session_state.get("main_section") not in MAIN_SECTIONS:
        _set_landing_section()

    if "custom_ticker_input" not in st.session_state:
        st.session_state.custom_ticker_input = st.session_state.custom_ticker

    if "sidebar_ticker" not in st.session_state:
        st.session_state.sidebar_ticker = st.session_state.selected_ticker

    _sync_submenu_state(st.session_state.main_nav_radio)


def _set_landing_section() -> None:
    """Point the sidebar at the configured landing page."""
    st.session_state.main_section = LANDING_SECTION
    st.session_state.main_nav_radio = LANDING_SECTION
    st.session_state.submenu = None
    st.session_state.detail_submenu = None


def _migrate_navigation_state() -> None:
    """Map legacy Home Dashboard / top-level analysis menus onto the current menu."""
    home_submenu = st.session_state.get("submenu_Home Dashboard")
    if st.session_state.get("main_section") == "Home Dashboard":
        if home_submenu == "Symbol Dashboard" or st.session_state.get("submenu") == "Symbol Dashboard":
            st.session_state.main_section = "Symbol Dashboard"
        else:
            st.session_state.main_section = "Market Snapshot"
    if st.session_state.get("main_nav_radio") == "Home Dashboard":
        if home_submenu == "Symbol Dashboard" or st.session_state.get("submenu") == "Symbol Dashboard":
            st.session_state.main_nav_radio = "Symbol Dashboard"
        else:
            st.session_state.main_nav_radio = "Market Snapshot"

    if st.session_state.get("main_section") == "Market & Sector Analysis":
        st.session_state.main_section = "Sector Analysis"
    if st.session_state.get("main_nav_radio") == "Market & Sector Analysis":
        st.session_state.main_nav_radio = "Sector Analysis"
    if st.session_state.get("submenu") == "Market overview":
        st.session_state.submenu = "Sector performance"

    old_submenu_key = "submenu_Market & Sector Analysis"
    new_submenu_key = "submenu_Sector Analysis"
    sector_options = SUBMENUS.get("Sector Analysis", [])
    if old_submenu_key in st.session_state and new_submenu_key not in st.session_state:
        old_submenu = st.session_state.get(old_submenu_key)
        st.session_state[new_submenu_key] = (
            old_submenu if old_submenu in sector_options else sector_options[0]
        )
    if st.session_state.get(new_submenu_key) not in sector_options and sector_options:
        st.session_state[new_submenu_key] = sector_options[0]

    # Former top-level analysis menus → Symbol Dashboard + hub + detail.
    legacy_hub = st.session_state.get("main_nav_radio")
    if legacy_hub in DETAIL_SUBMENUS:
        legacy_detail = st.session_state.get(f"submenu_{legacy_hub}") or st.session_state.get("submenu")
        detail_options = DETAIL_SUBMENUS[legacy_hub]
        st.session_state.main_section = "Symbol Dashboard"
        st.session_state.main_nav_radio = "Symbol Dashboard"
        st.session_state["submenu_Symbol Dashboard"] = legacy_hub
        st.session_state.submenu = legacy_hub
        chosen_detail = legacy_detail if legacy_detail in detail_options else detail_options[0]
        st.session_state[_detail_widget_key(legacy_hub)] = chosen_detail
        st.session_state.detail_submenu = chosen_detail
        st.session_state._sip_skip_landing_once = True

    # News submenu rename: placeholder → live AI summary.
    news_detail_key = _detail_widget_key("News & Sentiment")
    if st.session_state.get(news_detail_key) == "AI summary placeholder":
        st.session_state[news_detail_key] = "AI summary"
    if st.session_state.get("detail_submenu") == "AI summary placeholder":
        st.session_state.detail_submenu = "AI summary"
    news_submenu_key = "submenu_News & Sentiment"
    if st.session_state.get(news_submenu_key) == "AI summary placeholder":
        st.session_state[news_submenu_key] = "AI summary"

    # Reports submenu rename: legacy AI summary/export → Current Symbol.
    reports_key = _submenu_widget_key("Reports")
    if st.session_state.get(reports_key) in {"AI summary report", "Export placeholder"}:
        st.session_state[reports_key] = "Current Symbol"
    if st.session_state.get("submenu") in {"AI summary report", "Export placeholder"}:
        st.session_state.submenu = "Current Symbol"

    if st.session_state.get("submenu") in {"Market Snapshot", "Symbol Dashboard"}:
        if st.session_state.get("main_section") not in SUBMENUS:
            st.session_state.submenu = None


def _submenu_widget_key(main_section: str) -> str:
    """Return the session-state key for a section's submenu radio."""
    return f"submenu_{main_section}"


def _detail_widget_key(hub: str) -> str:
    """Return the session-state key for a Symbol Dashboard analysis detail radio."""
    return f"detail_submenu_{hub}"


def _sync_submenu_state(main_section: str) -> None:
    """Align submenu / detail_submenu session values for the active main section."""
    if main_section not in SUBMENUS:
        st.session_state.submenu = None
        st.session_state.detail_submenu = None
        return

    submenu_key = _submenu_widget_key(main_section)
    options = SUBMENUS[main_section]
    if submenu_key not in st.session_state or st.session_state[submenu_key] not in options:
        current = st.session_state.get("submenu")
        st.session_state[submenu_key] = current if current in options else options[0]
    st.session_state.submenu = st.session_state[submenu_key]

    hub = st.session_state.submenu
    if main_section == "Symbol Dashboard" and hub in DETAIL_SUBMENUS:
        detail_key = _detail_widget_key(hub)
        detail_options = DETAIL_SUBMENUS[hub]
        if detail_key not in st.session_state or st.session_state[detail_key] not in detail_options:
            current_detail = st.session_state.get("detail_submenu")
            st.session_state[detail_key] = (
                current_detail if current_detail in detail_options else detail_options[0]
            )
        st.session_state.detail_submenu = st.session_state[detail_key]
    else:
        st.session_state.detail_submenu = None


def _on_main_section_change() -> None:
    """Keep section/submenu session state aligned when the main menu changes."""
    section = st.session_state.get("main_nav_radio")
    if not section:
        return
    st.session_state.main_section = section
    _sync_submenu_state(section)


def _on_submenu_change(main_section: str) -> None:
    """Persist the active submenu for the current main section."""
    if main_section not in SUBMENUS:
        return
    if st.session_state.get("main_nav_radio") != main_section:
        return
    key = _submenu_widget_key(main_section)
    if key not in st.session_state:
        st.session_state[key] = SUBMENUS[main_section][0]
    st.session_state.submenu = st.session_state[key]
    _sync_submenu_state(main_section)


def _on_detail_submenu_change(hub: str) -> None:
    """Persist the active detail view for a Symbol Dashboard analysis hub."""
    if hub not in DETAIL_SUBMENUS:
        return
    if st.session_state.get("submenu") != hub:
        return
    key = _detail_widget_key(hub)
    if key not in st.session_state:
        st.session_state[key] = DETAIL_SUBMENUS[hub][0]
    st.session_state.detail_submenu = st.session_state[key]


def render_sidebar() -> Tuple[str, Optional[str], Optional[str]]:
    """
    Render left sidebar with main menu, submenu, and optional detail submenu.

    Returns:
        Tuple of (main_section, submenu_key or None, detail_submenu or None)
    """
    init_session_state()
    available_tickers = get_available_tickers()

    with st.sidebar:
        _render_sidebar_brand()
        st.caption("Stock Market Analysis Platform")
        st.divider()

        symbol_container = st.container()
        st.divider()
        st.markdown("**Navigation**")

        st.radio(
            "Main menu",
            options=MAIN_SECTIONS,
            label_visibility="collapsed",
            key="main_nav_radio",
            on_change=_on_main_section_change,
        )
        main_section = st.session_state.main_nav_radio
        st.session_state.main_section = main_section

        submenu = None
        detail_submenu = None
        if main_section in SUBMENUS:
            st.divider()
            st.markdown("**Submenu**")
            submenu_options = SUBMENUS[main_section]
            submenu_key = _submenu_widget_key(main_section)
            if submenu_key not in st.session_state or st.session_state[submenu_key] not in submenu_options:
                st.session_state[submenu_key] = submenu_options[0]
            st.radio(
                "Submenu",
                options=submenu_options,
                label_visibility="collapsed",
                key=submenu_key,
                on_change=_on_submenu_change,
                args=(main_section,),
            )
            submenu = st.session_state[submenu_key]
            st.session_state.submenu = submenu

            if main_section == "Symbol Dashboard" and submenu in DETAIL_SUBMENUS:
                st.divider()
                st.markdown("**Detail**")
                detail_options = DETAIL_SUBMENUS[submenu]
                detail_key = _detail_widget_key(submenu)
                if detail_key not in st.session_state or st.session_state[detail_key] not in detail_options:
                    st.session_state[detail_key] = detail_options[0]
                st.radio(
                    "Detail",
                    options=detail_options,
                    label_visibility="collapsed",
                    key=detail_key,
                    on_change=_on_detail_submenu_change,
                    args=(submenu,),
                )
                detail_submenu = st.session_state[detail_key]
                st.session_state.detail_submenu = detail_submenu
            else:
                st.session_state.detail_submenu = None

        with symbol_container:
            _render_symbol_selector(available_tickers, main_section)

        st.divider()
        st.caption("v0.1 — UI Preview")
        st.caption("Developed by Sequence Consulting")
        st.caption(f"Market data: {get_market_data_status()}")

    return main_section, submenu, detail_submenu


def _render_symbol_selector(available_tickers: list[str], main_section: str) -> None:
    """Render custom ticker input and context-specific suggested symbols."""
    st.markdown("**Symbol**")
    st.text_input(
        "Custom symbol",
        placeholder="e.g. DCTH, PLTR, SMCI",
        key="custom_ticker_input",
        label_visibility="collapsed",
    )
    custom_symbol = normalize_ticker(st.session_state.custom_ticker_input)

    if custom_symbol:
        st.session_state.selected_ticker = custom_symbol
        st.session_state.custom_ticker = custom_symbol
    else:
        st.session_state.custom_ticker = ""
        if main_section == "Symbol Dashboard":
            if st.session_state.sidebar_ticker not in available_tickers:
                st.session_state.sidebar_ticker = (
                    st.session_state.selected_ticker
                    if st.session_state.selected_ticker in available_tickers
                    else available_tickers[0]
                )
            st.selectbox(
                "Suggested symbols",
                options=available_tickers,
                key="sidebar_ticker",
                label_visibility="collapsed",
            )
            st.session_state.selected_ticker = st.session_state.sidebar_ticker
            st.caption("Suggested symbols apply to all **Symbol Dashboard** analysis views.")
        elif main_section == "Market Snapshot":
            st.caption("**Market Snapshot** focuses on index ETFs (SPY / QQQ / DIA / VIX).")

        st.caption(f"Active: **{st.session_state.selected_ticker}**")
    if main_section not in {"Symbol Dashboard", "Market Snapshot"} and not custom_symbol:
        st.caption("Suggested symbols are available under **Symbol Dashboard**.")


def _apply_education_nav_pending() -> None:
    """Apply deferred Education submenu navigation before sidebar widgets mount."""
    nav_pending = st.session_state.pop("education_nav_pending", None)
    if not isinstance(nav_pending, dict):
        return

    st.session_state.main_section = "Education"
    st.session_state.main_nav_radio = "Education"
    submenu = nav_pending.get("submenu")
    if submenu and submenu in SUBMENUS.get("Education", []):
        submenu_key = _submenu_widget_key("Education")
        st.session_state[submenu_key] = submenu
        st.session_state.submenu = submenu
