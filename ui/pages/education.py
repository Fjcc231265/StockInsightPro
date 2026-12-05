"""Education page with trading concepts and interactive payoff simulators."""

from __future__ import annotations

import html
import json
import math
import re

import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components
import pandas as pd

from services.education_service import (
    filter_rules,
    get_checklists,
    get_lesson,
    get_lessons_for_module,
    get_roadmap_modules,
    get_strategy_playbook,
    get_module_title,
    load_education_rules,
)
from services.market_data_service import get_quote_summary, get_sector_performance
from services.options_data_service import get_options_chain
from utils.helpers import metric_score_delta
from services.trading_tutor_service import (
    build_trading_tutor_report,
    build_tutor_action_plan,
    get_tutor_checklists,
)
from ui.components.page_router import render_submenu_page
from ui.education_lesson_visuals import (
    LESSON_VISUALS,
    render_strategy_playbook_visuals,
    render_visual_keys,
)
from ui.regime_structure_guides import (
    LESSON_TITLES,
    REGIME_SECTION_STRUCTURES,
    REGIME_STRUCTURE_GUIDES,
)
from utils.constants import COLORS

_STRATEGY_PAYOFF_TEMPLATES = [
    "Custom",
    "Covered call",
    "Protective put",
    "Collar",
    "Bull call spread",
    "Bear put spread",
    "Long straddle",
    "Long call butterfly",
    "Iron butterfly",
]


def _apply_education_navigation_pending() -> None:
    """Apply one-shot navigation requests (simulator presets, lesson focus)."""
    pending_template = st.session_state.pop("education_pending_strategy_template", None)
    if pending_template in _STRATEGY_PAYOFF_TEMPLATES:
        st.session_state.strategy_payoff_preset = pending_template

    pending_defaults = st.session_state.pop("education_pending_option_defaults", None)
    if isinstance(pending_defaults, dict):
        current = dict(st.session_state.get("education_single_option_defaults", {}))
        current.update(pending_defaults)
        st.session_state.education_single_option_defaults = current
        st.session_state.education_option_defaults_banner = (
            "Simulator pre-filled from the education workflow — adjust strikes and premium to your symbol."
        )

    pending_stock_defaults = st.session_state.pop("education_pending_stock_defaults", None)
    if isinstance(pending_stock_defaults, dict):
        st.session_state.stock_pnl_entry = float(pending_stock_defaults.get("entry_price", 100.0))
        st.session_state.stock_pnl_direction = str(pending_stock_defaults.get("direction", "Long stock"))

    pending_strategy_price = st.session_state.pop("education_pending_strategy_stock_price", None)
    if pending_strategy_price is not None:
        st.session_state.strategy_stock_price = float(pending_strategy_price)

    if "strategy_payoff_preset" not in st.session_state:
        st.session_state.strategy_payoff_preset = "Custom"


def _education_anchor_slug(text: str) -> str:
    """Build a stable HTML id fragment from lesson or section text."""
    return "".join(ch if ch.isalnum() else "-" for ch in str(text).lower()).strip("-")


def _education_lesson_anchor_id(lesson_id: str, section_heading: str | None = None) -> str:
    """Return the scroll anchor id for a lesson or a specific section within it."""
    if section_heading:
        return f"edu-lesson-{lesson_id}-{_education_anchor_slug(section_heading)}"
    return f"edu-lesson-{lesson_id}"


def _education_sim_anchor_id(simulator_name: str) -> str:
    """Return the scroll anchor id for an Education simulator submenu."""
    mapping = {
        "Stock P&L simulator": "edu-sim-stock-pnl",
        "Options P&L simulator": "edu-sim-options-pnl",
        "Strategy payoff lab": "edu-sim-strategy-payoff",
        "Market scenario lab": "edu-sim-market-scenario",
    }
    return mapping.get(simulator_name, "edu-sim-top")


def _render_education_anchor(anchor_id: str) -> None:
    """Insert an invisible scroll target at the top of a lesson expander."""
    safe_id = html.escape(anchor_id)
    st.markdown(
        (
            f'<div id="{safe_id}" data-sip-education-anchor="{safe_id}" '
            f'class="sip-education-anchor" aria-hidden="true"></div>'
        ),
        unsafe_allow_html=True,
    )


def _render_education_section_heading(heading: str, anchor_id: str | None = None) -> None:
    """Render a section heading; attach the scroll anchor when this section is the target."""
    text = html.escape(str(heading))
    if anchor_id:
        safe_id = html.escape(anchor_id)
        st.markdown(
            (
                f'<h4 id="{safe_id}" data-sip-education-anchor="{safe_id}" '
                f'class="sip-education-section-title">{text}</h4>'
            ),
            unsafe_allow_html=True,
        )
    else:
        st.markdown(f"**{heading}**")


def _render_education_simulator_title(simulator_name: str, title: str) -> str:
    """Render the simulator page title with a scroll anchor on the heading itself."""
    anchor_id = _education_sim_anchor_id(simulator_name)
    safe_id = html.escape(anchor_id)
    safe_title = html.escape(title)
    st.markdown(
        (
            f'<h3 id="{safe_id}" data-sip-education-anchor="{safe_id}" '
            f'class="sip-education-page-title">{safe_title}</h3>'
        ),
        unsafe_allow_html=True,
    )
    return anchor_id


def _finish_education_scroll(anchor_id: str) -> None:
    """Scroll once the destination page has fully rendered."""
    if st.session_state.get("education_scroll_target") != anchor_id:
        return
    st.session_state.pop("education_scroll_target", None)
    _emit_education_scroll_script(anchor_id)


def _emit_education_scroll_script(anchor_id: str) -> None:
    """Scroll the main Streamlit pane to an Education anchor."""
    components.html(
        f"""
        <script>
        (function() {{
            const targetId = {json.dumps(str(anchor_id))};
            const win = window.parent;
            const doc = win.document;

            function hideFrame() {{
                const frame = window.frameElement;
                if (frame) {{
                    frame.style.cssText =
                        "position:absolute;width:0;height:0;opacity:0;pointer-events:none;border:0;";
                }}
            }}

            function findAnchor() {{
                return (
                    doc.querySelector('[data-sip-education-anchor="' + targetId + '"]') ||
                    doc.getElementById(targetId)
                );
            }}

            function headerOffset() {{
                const appHeader = doc.querySelector('[data-testid="stHeader"]');
                const pageHeader = doc.querySelector(".sip-header");
                let offset = 12;
                if (appHeader) offset += appHeader.getBoundingClientRect().height;
                if (pageHeader) offset += pageHeader.getBoundingClientRect().height;
                return offset;
            }}

            function scrollContainers() {{
                const seen = new Set();
                const nodes = [
                    doc.querySelector("section.main"),
                    doc.querySelector('[data-testid="stMain"]'),
                    doc.querySelector('[data-testid="stAppViewContainer"]'),
                    doc.scrollingElement,
                    doc.documentElement,
                    doc.body,
                ];
                return nodes.filter((node) => node && !seen.has(node) && seen.add(node));
            }}

            function applyScroll() {{
                const el = findAnchor();
                if (!el) return false;

                const details = el.closest("details");
                if (details && !details.open) details.open = true;

                const offset = headerOffset();
                const elTop = el.getBoundingClientRect().top;

                scrollContainers().forEach((container) => {{
                    if (container === doc.documentElement || container === doc.body) {{
                        return;
                    }}
                    const parentTop = container.getBoundingClientRect().top;
                    const next = container.scrollTop + (elTop - parentTop) - offset;
                    container.scrollTop = Math.max(0, next);
                }});

                win.scrollTo(0, Math.max(0, win.scrollY + elTop - offset));
                hideFrame();
                return true;
            }}

            let attempts = 0;
            function tick() {{
                if (applyScroll() || attempts >= 40) return;
                attempts += 1;
                win.requestAnimationFrame(tick);
            }}

            tick();
            [150, 350, 700, 1200, 2000].forEach((delay) => {{
                setTimeout(applyScroll, delay);
            }});
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


def _queue_education_navigation(
    *,
    submenu: str,
    module_focus: str | None = None,
    lesson_focus: str | None = None,
    lesson_section: str | None = None,
    strategy_template: str | None = None,
    option_defaults: dict | None = None,
    stock_defaults: dict | None = None,
    strategy_stock_price: float | None = None,
    scroll_target: str | None = None,
) -> None:
    """Jump to an Education submenu and optionally pre-fill simulators or lesson library."""
    st.session_state.education_nav_pending = {"submenu": submenu}
    if module_focus and lesson_focus:
        focus: dict[str, str] = {
            "module": module_focus,
            "lesson_id": lesson_focus,
        }
        if lesson_section:
            focus["section_heading"] = lesson_section
        st.session_state.education_lesson_library_focus = focus
    if strategy_template:
        st.session_state.education_pending_strategy_template = strategy_template
        st.session_state.education_strategy_template_banner = strategy_template
    if option_defaults:
        st.session_state.education_pending_option_defaults = option_defaults
    if stock_defaults:
        st.session_state.education_pending_stock_defaults = stock_defaults
    if strategy_stock_price is not None:
        st.session_state.education_pending_strategy_stock_price = float(strategy_stock_price)
    if scroll_target:
        st.session_state.education_scroll_target = scroll_target
    st.rerun()


def _regime_guide_widget_key(
    button_kind: str,
    lesson_id: str,
    section_heading: str,
    structure_id: str,
) -> str:
    """Build a unique Streamlit widget key for regime structure guide buttons."""
    section_slug = "".join(
        ch if ch.isalnum() else "_" for ch in str(section_heading).lower()
    ).strip("_")
    return f"regime_{button_kind}_{lesson_id}_{section_slug}_{structure_id}"


def _render_regime_structure_guides(lesson_id: str, section_heading: str) -> None:
    """Render linked structures with numeric examples and simulator shortcuts."""
    structure_ids = REGIME_SECTION_STRUCTURES.get((lesson_id, section_heading), [])
    if not structure_ids:
        return

    st.markdown("**Structures that often fit this regime**")
    for structure_id in structure_ids:
        guide = REGIME_STRUCTURE_GUIDES.get(structure_id)
        if not guide:
            continue
        with st.container(border=True):
            st.markdown(f"##### {guide['name']}")
            _render_regime_markdown(guide["regime_fit"], caption=True)
            st.markdown(
                f'<div class="sip-lesson-body"><strong>Numeric example:</strong> '
                f"{_markdown_with_regime_products(guide['numeric_example'])}</div>",
                unsafe_allow_html=True,
            )
            st.markdown(
                f'<div class="sip-lesson-body"><strong>Try in simulator:</strong> '
                f"{_markdown_with_regime_products(guide['simulator_note'])}</div>",
                unsafe_allow_html=True,
            )

            link_col1, link_col2, link_col3 = st.columns(3)
            lesson_ref = guide.get("lesson_id")
            if lesson_ref:
                lesson_title = LESSON_TITLES.get(lesson_ref, lesson_ref)
                with link_col1:
                    if st.button(
                        f"Lesson: {lesson_title}",
                        key=_regime_guide_widget_key(
                            "lesson", lesson_id, section_heading, structure_id
                        ),
                        use_container_width=True,
                    ):
                        lesson_module = _lesson_module_for_id(lesson_ref)
                        lesson_section = guide.get("lesson_section")
                        _queue_education_navigation(
                            submenu="Lesson library",
                            module_focus=lesson_module,
                            lesson_focus=lesson_ref,
                            lesson_section=str(lesson_section) if lesson_section else None,
                            scroll_target=_education_lesson_anchor_id(
                                lesson_ref,
                                str(lesson_section) if lesson_section else None,
                            ),
                        )
            with link_col2:
                if st.button(
                    f"Open {guide['simulator']}",
                    key=_regime_guide_widget_key(
                        "sim", lesson_id, section_heading, structure_id
                    ),
                    use_container_width=True,
                ):
                    _queue_education_navigation(
                        submenu=str(guide["simulator"]),
                        strategy_template=guide.get("template"),
                        option_defaults=guide.get("option_defaults"),
                        scroll_target=_education_sim_anchor_id(str(guide["simulator"])),
                    )
            playbook_id = guide.get("playbook_id")
            if playbook_id:
                with link_col3:
                    if st.button(
                        "Trading tutor",
                        key=_regime_guide_widget_key(
                            "tutor", lesson_id, section_heading, structure_id
                        ),
                        use_container_width=True,
                    ):
                        _queue_education_navigation(submenu="Trading tutor")


def _lesson_module_for_id(lesson_id: str) -> str:
    """Return curriculum module id for a lesson."""
    lesson = get_lesson(lesson_id)
    if lesson and lesson.get("module"):
        return str(lesson["module"])
    return "core-strategies"


def _escape_markdown_math(text: object) -> str:
    """Keep literal dollar amounts from being interpreted as inline LaTeX."""
    return str(text).replace("$", r"\$")


_REGIME_PRODUCT_PATTERN = re.compile(r"\*\*(.+?)\*\*")


def _markdown_with_regime_products(text: object) -> str:
    """Turn **bold** markers into dark-blue product highlights for regime lessons."""
    raw = _escape_markdown_math(text)
    chunks: list[str] = []
    last = 0
    for match in _REGIME_PRODUCT_PATTERN.finditer(raw):
        chunks.append(html.escape(raw[last : match.start()]))
        chunks.append(
            f'<span class="sip-regime-product">{html.escape(match.group(1))}</span>'
        )
        last = match.end()
    chunks.append(html.escape(raw[last:]))
    return "".join(chunks).replace("\n\n", "<br><br>").replace("\n", "<br>")


def _render_regime_markdown(text: object, *, caption: bool = False) -> None:
    """Render regime lesson text with highlighted product names."""
    css_class = "sip-regime-caption" if caption else "sip-lesson-body"
    st.markdown(
        f'<div class="{css_class}">{_markdown_with_regime_products(text)}</div>',
        unsafe_allow_html=True,
    )


_LESSON_SECTION_VISUALS: dict[tuple[str, str], list[str]] = {
    ("market-mindset", "Why long-term stock-market investing can work"): ["long_term_market_gdp"],
    ("market-mindset", "What moves the market"): ["market_drivers"],
    ("support-resistance", "Support and resistance"): ["support_resistance"],
    ("candlestick-patterns", "Useful patterns"): ["candle_anatomy"],
    ("candlestick-patterns", "Caution"): ["candlestick_context"],
    ("volume-and-gaps", "Volume"): ["volume_bars"],
    ("trend-and-timeframes", "Moving averages"): ["trend_moving_averages"],
    ("market-internals", "What market internals measure"): ["market_internals"],
    ("market-internals", "VIX: fear and expected volatility"): ["vix_explainer"],
    ("market-internals", "TICK: intraday buying and selling pressure"): ["tick_explainer"],
    ("market-internals", "TRIN: breadth adjusted by volume"): ["trin_explainer"],
    ("money-management-basics", "Position sizing"): ["position_sizing"],
    ("calls-and-puts", "What a call controls"): ["long_call_payoff"],
    ("calls-and-puts", "What a put controls"): ["long_put_payoff"],
    ("greeks-basics", "Why Greeks come right after calls and puts"): ["greeks_sensitivity"],
    ("greeks-basics", "Delta: directional exposure"): ["delta_by_strike"],
    ("greeks-basics", "Theta: time decay"): ["theta_decay"],
    ("option-quotes", "The spread is a cost"): ["bid_ask_spread"],
    ("option-quotes", "How to read an option chain"): ["option_chain_example"],
    ("open-interest-volume", "Reading volume with open interest"): ["volume_vs_oi"],
    ("order-types-options", "Four core actions"): ["order_action_examples"],
    ("order-types-options", "Limit orders and price control"): ["order_types", "bid_ask_spread"],
    ("american-european", "Model choice"): ["american_european"],
    ("intrinsic-time-value", "Intrinsic value"): ["intrinsic_time_value"],
    ("iv-and-premium", "IV and premium"): ["iv_premium_effect"],
    ("itm-atm-otm-selection", "Strike choice by goal"): ["strike_selection_matrix"],
    ("itm-atm-otm-selection", "How Delta helps you choose"): ["delta_by_strike"],
    ("rates-dividends", "When it matters most"): ["rates_dividend_effect"],
    ("volatility-regimes", "VIX as thermometer"): ["vix_regimes"],
    ("iv-classification", "Classification into action"): ["iv_scale"],
    ("stock-vs-call", "Long stock"): ["stock_vs_call"],
    ("protective-put", "Structure"): ["protective_put"],
    ("covered-call", "Structure"): ["covered_call"],
    ("cash-secured-put", "Structure"): ["cash_secured_put"],
    ("vertical-credit-spreads", "Bear call spread"): ["credit_spread"],
    ("iron-condor", "Structure"): ["iron_condor"],
    ("straddle-strangle", "Long straddle"): ["long_straddle"],
    ("collar", "Structure"): ["collar"],
    ("diagonal-calls", "Structure"): ["diagonal_concept"],
    ("stock-call-spread", "Structure"): ["bull_call_spread"],
    ("leaps-short-call", "Structure"): ["leaps_short_call"],
    ("rolling-covered-calls", "Roll up and out"): ["roll_covered_call"],
    ("diagonal-management", "Short leg rules"): ["diagonal_concept"],
    ("close-spread-winners", "Why not wait for max profit"): ["credit_spread_profit_zone"],
    ("margin-awareness", "Spreads and diagonals"): ["margin_comparison"],
    ("pre-trade-questions", "Checklist"): ["regime_decision_flow"],
}

_LESSON_MODULE_INTROS = {
    "stock-foundations": (
        "Build the evidence before making the decision",
        "Connect price, trend, participation, and risk into one repeatable process.",
        "map",
    ),
    "options-contracts": (
        "Know the contract before taking the risk",
        "Rights, obligations, liquidity, expiration, and order language all affect the outcome.",
        "flow",
    ),
    "pricing-greeks": (
        "Option price is a bundle of moving parts",
        "Direction is only one input; time, volatility, rates, and sensitivity also matter.",
        "event",
    ),
    "regime-framework": (
        "Match the vehicle to the market weather",
        "Start with environment, then choose direction, structure, size, and timing.",
        "compass",
    ),
    "core-strategies": (
        "Shape the payoff before entering",
        "Each structure exchanges cost, probability, protection, and upside differently.",
        "up",
    ),
    "advanced-structures": (
        "Give every leg a specific job",
        "Combined stock and option positions work only when each component supports the thesis.",
        "range",
    ),
    "trade-management": (
        "The plan continues after entry",
        "Profit-taking, rolling, margin, invalidation, and position size define real execution.",
        "shield",
    ),
}


def _set_lesson_player_page(
    page_key: str,
    completed_key: str,
    page_index: int,
    completed_page: int | None = None,
) -> None:
    """Move a paced lesson player and record the page just completed."""
    completed = set(st.session_state.get(completed_key, []))
    if completed_page == -1:
        completed_page = int(st.session_state.get(page_key, 0))
    if completed_page is not None:
        completed.add(int(completed_page))
    st.session_state[completed_key] = sorted(completed)
    st.session_state[page_key] = int(page_index)


def _lesson_story_panel(
    lesson: dict,
    heading: str,
    *,
    body: object = "",
    page_kind: str = "section",
) -> None:
    """Render a compact visual memory anchor without replacing technical content."""
    stories = {
        "Lesson map": (
            "Read the environment before choosing the trade",
            "Trend, volatility, breadth, and flow are your dashboard.",
            "map",
        ),
        "Why regime comes first": (
            "Check the weather before choosing the vehicle",
            "A good setup still has to survive the broader market.",
            "compass",
        ),
        "Risk-on regime": (
            "A tailwind rewards upside participation",
            "Strong breadth and falling volatility help bullish structures travel farther.",
            "up",
        ),
        "Neutral or range-bound regime": (
            "Price is bouncing inside a corridor",
            "When breakouts fail, structure and strike placement matter more than conviction.",
            "range",
        ),
        "Risk-off regime": (
            "Protection comes before speed",
            "When correlations rise, reduce exposure and define the downside.",
            "shield",
        ),
        "High-volatility event regime": (
            "The market has already priced a surprise",
            "Compare the premium paid or received with the move you actually expect.",
            "event",
        ),
        "Macro vs flow": (
            "The forecast is not the same as today's tape",
            "Macro describes the weather; flow shows what traders are doing now.",
            "flow",
        ),
    }
    if page_kind == "intro":
        title, takeaway, scene = _LESSON_MODULE_INTROS.get(
            str(lesson.get("module", "")),
            ("Learn one decision at a time", "Connect each concept to a practical choice.", "map"),
        )
    elif page_kind == "summary":
        title, takeaway, scene = (
            "Review, apply, and test the idea",
            "Use the technical chart, practice prompt, and simulator to turn reading into recall.",
            "map",
        )
    elif heading in stories:
        title, takeaway, scene = stories[heading]
    else:
        searchable = f"{heading} {body}".lower()
        if any(word in searchable for word in ("theta", "time decay", "expiration", "calendar", "dte", "leaps")):
            title, scene = "The clock is part of the position", "event"
        elif any(word in searchable for word in ("iv ", "volatility", "vega", "event", "earnings", "premium")):
            title, scene = "Premium carries the market's expectations", "event"
        elif any(word in searchable for word in ("protect", "risk", "loss", "margin", "size", "assignment", "stop")):
            title, scene = "Define survival before return", "shield"
        elif any(word in searchable for word in ("range", "neutral", "condor", "covered", "cash-secured", "sideways")):
            title, scene = "Work within the payoff boundaries", "range"
        elif any(word in searchable for word in ("trend", "bull", "call", "upside", "growth", "moving average", "breakout")):
            title, scene = "Direction needs evidence and room to work", "up"
        elif any(word in searchable for word in ("flow", "volume", "open interest", "bid", "ask", "order", "liquidity")):
            title, scene = "Follow how capital and contracts move", "flow"
        else:
            title, _, scene = _LESSON_MODULE_INTROS.get(
                str(lesson.get("module", "")),
                ("One concept at a time", "", "compass"),
            )

        plain_body = re.sub(r"\*\*(.+?)\*\*", r"\1", str(body)).strip()
        first_sentence = re.split(r"(?<=[.!?])\s+", plain_body, maxsplit=1)[0]
        takeaway = first_sentence[:190].rstrip()
        if len(first_sentence) > 190:
            takeaway += "…"
        if not takeaway:
            takeaway = f"Connect {heading.lower()} to a specific trading decision."

    scene_shapes = {
        "map": """
            <rect x="28" y="34" width="82" height="58" rx="10" class="sip-story-soft"/>
            <path d="M42 73 L58 57 L72 68 L94 45" class="sip-story-line"/>
            <circle cx="42" cy="73" r="5" class="sip-story-accent"/>
            <circle cx="94" cy="45" r="5" class="sip-story-positive"/>
            <path d="M132 38 L174 38 L174 80 L132 80 Z" class="sip-story-card"/>
            <path d="M142 50 H164 M142 60 H160 M142 70 H166" class="sip-story-thin"/>
        """,
        "compass": """
            <circle cx="76" cy="62" r="37" class="sip-story-card"/>
            <circle cx="76" cy="62" r="29" class="sip-story-soft"/>
            <path d="M76 36 L88 67 L76 62 L64 67 Z" class="sip-story-accent"/>
            <path d="M76 88 L64 57 L76 62 L88 57 Z" class="sip-story-primary"/>
            <circle cx="154" cy="70" r="17" class="sip-story-person"/>
            <path d="M154 87 V111 M154 94 L132 103 M154 94 L175 84" class="sip-story-person-line"/>
        """,
        "up": """
            <path d="M24 100 H190 M34 91 L68 76 L98 81 L139 48 L181 33" class="sip-story-line"/>
            <path d="M166 32 L181 33 L178 48" class="sip-story-line"/>
            <circle cx="64" cy="47" r="15" class="sip-story-person"/>
            <path d="M64 62 V91 M64 70 L47 80 M64 70 L82 59" class="sip-story-person-line"/>
            <path d="M83 58 L103 48 L103 65 Z" class="sip-story-positive"/>
        """,
        "range": """
            <rect x="25" y="34" width="164" height="68" rx="12" class="sip-story-soft"/>
            <path d="M35 47 H179 M35 89 H179" class="sip-story-boundary"/>
            <path d="M38 78 Q58 43 78 76 T118 76 T158 56 T181 72" class="sip-story-line"/>
            <circle cx="48" cy="102" r="15" class="sip-story-person"/>
            <path d="M48 117 V126 M48 113 L70 101" class="sip-story-person-line"/>
        """,
        "shield": """
            <path d="M74 28 L119 43 V70 C119 93 101 109 74 119 C47 109 29 93 29 70 V43 Z" class="sip-story-shield"/>
            <path d="M51 72 L67 87 L99 53" class="sip-story-check"/>
            <path d="M143 35 L181 35 M150 53 L181 53 M158 71 L181 71" class="sip-story-down"/>
            <circle cx="151" cy="100" r="15" class="sip-story-person"/>
            <path d="M151 115 V127 M151 108 L132 99" class="sip-story-person-line"/>
        """,
        "event": """
            <rect x="28" y="33" width="76" height="72" rx="9" class="sip-story-card"/>
            <path d="M28 51 H104 M48 25 V42 M84 25 V42" class="sip-story-thin"/>
            <path d="M60 61 L48 83 H64 L57 101 L87 73 H69 L79 61 Z" class="sip-story-accent"/>
            <circle cx="154" cy="67" r="31" class="sip-story-event"/>
            <path d="M154 38 V96 M125 67 H183" class="sip-story-event-line"/>
        """,
        "flow": """
            <path d="M27 62 C31 45 49 39 63 48 C72 31 101 34 105 54 C122 54 128 77 111 83 H39 C20 83 17 64 27 62 Z" class="sip-story-cloud"/>
            <path d="M42 95 L73 95 L67 88 M73 95 L67 102" class="sip-story-flow"/>
            <path d="M103 108 L144 108 L138 101 M144 108 L138 115" class="sip-story-flow"/>
            <circle cx="169" cy="71" r="15" class="sip-story-person"/>
            <path d="M169 86 V116 M169 93 L148 101 M169 93 L187 84" class="sip-story-person-line"/>
        """,
    }

    scene_svg = " ".join(scene_shapes[scene].split())
    story_html = (
        '<div class="sip-lesson-story">'
        '<div class="sip-lesson-story-art" aria-hidden="true">'
        f'<svg viewBox="0 0 215 140" role="img">{scene_svg}</svg>'
        "</div>"
        '<div class="sip-lesson-story-copy">'
        '<div class="sip-lesson-story-kicker">MEMORY ANCHOR</div>'
        f'<div class="sip-lesson-story-title">{html.escape(title)}</div>'
        f'<div class="sip-lesson-story-takeaway">{html.escape(takeaway)}</div>'
        "</div>"
        "</div>"
    )
    st.markdown(story_html, unsafe_allow_html=True)


def _render_lesson_player(
    lesson: dict,
    *,
    expanded: bool,
    focus_section: str,
) -> str:
    """Render any curriculum lesson as paced pages while preserving technical depth."""
    lesson_id = str(lesson.get("id", "lesson"))
    sections = [section for section in lesson.get("sections", []) if isinstance(section, dict)]
    pages = [
        {"kind": "intro", "heading": "Lesson map"},
        *[{"kind": "section", **section} for section in sections],
        {"kind": "summary", "heading": "Key takeaways and practice"},
    ]
    page_key = f"education_lesson_player_page_{lesson_id}"
    completed_key = f"education_lesson_player_completed_{lesson_id}"

    if focus_section:
        matching_page = next(
            (
                index
                for index, page in enumerate(pages)
                if page.get("kind") == "section" and str(page.get("heading")) == focus_section
            ),
            None,
        )
        if matching_page is not None:
            st.session_state[page_key] = matching_page

    current_page = max(0, min(int(st.session_state.get(page_key, 0)), len(pages) - 1))
    st.session_state[page_key] = current_page
    completed = set(st.session_state.get(completed_key, []))
    lesson_complete = len(pages) - 1 in completed
    page = pages[current_page]
    progress_pct = int(((current_page + 1) / len(pages)) * 100)

    lesson_anchor_id = _education_lesson_anchor_id(lesson_id)
    section_anchor_id = (
        _education_lesson_anchor_id(lesson_id, focus_section) if expanded and focus_section else None
    )
    active_anchor_id = section_anchor_id or lesson_anchor_id
    _render_education_anchor(active_anchor_id)

    st.markdown(
        f"""
<div class="sip-lesson-player-header">
  <div>
    <span class="sip-lesson-player-pill">Paced lesson</span>
    <div class="sip-lesson-player-count">Page {current_page + 1} of {len(pages)}</div>
  </div>
  <div class="sip-lesson-player-progress-label">{progress_pct}% through this lesson</div>
</div>
<div class="sip-lesson-player-progress" aria-label="{progress_pct}% complete">
  <div style="width:{progress_pct}%"></div>
</div>
""",
        unsafe_allow_html=True,
    )

    outline_col, content_col = st.columns([0.27, 0.73], gap="large")
    with outline_col:
        st.markdown("**Lesson pages**")
        for index, outline_page in enumerate(pages):
            is_active = index == current_page
            is_complete = index in completed
            marker = "✓" if is_complete else f"{index + 1}"
            label = f"{marker} · {outline_page.get('heading', 'Page')}"
            st.button(
                label,
                key=f"lesson_player_outline_{lesson_id}_{index}",
                type="primary" if is_active else "secondary",
                use_container_width=True,
                on_click=_set_lesson_player_page,
                args=(page_key, completed_key, index, -1),
            )

    with content_col:
        heading = str(page.get("heading", "Lesson"))
        page_kind = str(page.get("kind", "section"))
        _lesson_story_panel(
            lesson,
            heading,
            body=page.get("body", ""),
            page_kind=page_kind,
        )
        st.markdown(f"### {heading}")

        if page_kind == "intro":
            st.markdown(
                "This lesson is divided into focused pages so you can study one decision at a time "
                "without losing the formulas, charts, examples, or execution details."
            )
            objectives = lesson.get("objectives", [])
            if objectives:
                st.markdown("**By the end of this lesson, you will be able to:**")
                objective_notes = lesson.get("objective_notes", {})
                for objective in objectives:
                    st.markdown(f"- {_escape_markdown_math(objective)}")
                    note = objective_notes.get(str(objective))
                    if note:
                        note_html = html.escape(str(note)).replace("$", "&#36;")
                        note_html = note_html.replace("\n\n", "<br><br>").replace("\n", "<br>")
                        st.markdown(
                            f'<div class="sip-lesson-objective-note">{note_html}</div>',
                            unsafe_allow_html=True,
                        )
            st.info(
                "Use **Next** or the page outline. Technical visuals stay with the relevant concept, "
                "and the review page keeps the practice prompt and related simulator."
            )
        elif page_kind == "section":
            body = page.get("body", "")
            if body:
                if str(lesson.get("module")) == "regime-framework":
                    _render_regime_markdown(body)
                else:
                    st.markdown(_escape_markdown_math(body))

            section_visuals = _LESSON_SECTION_VISUALS.get((lesson_id, heading), [])
            if section_visuals:
                render_visual_keys(
                    section_visuals,
                    heading="**Technical visual**",
                    key_prefix=f"{lesson_id}_{_education_anchor_slug(heading)}",
                )
            if REGIME_SECTION_STRUCTURES.get((lesson_id, heading)):
                with st.expander(
                    "Explore matching products, numeric examples, and simulators",
                    expanded=False,
                ):
                    _render_regime_structure_guides(lesson_id, heading)
        else:
            st.success("You reached the review page. Revisit any page from the outline at left.")
            key_points = lesson.get("key_points", [])
            if key_points:
                st.markdown("**Key takeaways**")
                for point in key_points:
                    st.markdown(f"- {_escape_markdown_math(point)}")
            practice = lesson.get("practice")
            if practice:
                st.markdown("**Apply it now**")
                st.markdown(_escape_markdown_math(practice))

            contextual_visuals = {
                visual_key
                for (mapped_lesson_id, _), visual_keys in _LESSON_SECTION_VISUALS.items()
                if mapped_lesson_id == lesson_id
                for visual_key in visual_keys
            }
            review_visuals = [
                visual_key
                for visual_key in LESSON_VISUALS.get(lesson_id, [])
                if visual_key not in contextual_visuals
            ]
            if review_visuals:
                render_visual_keys(
                    review_visuals,
                    heading="**Technical review visual**",
                    key_prefix=f"{lesson_id}_review",
                )

            simulator = lesson.get("related_simulator")
            if simulator:
                simulator_name = str(simulator)
                st.markdown("**Continue in the interactive tool**")
                st.caption(
                    f"The related **{simulator_name}** remains part of this lesson. "
                    "Open it to test the assumptions numerically."
                )
                if st.button(
                    f"Open {simulator_name}",
                    key=f"lesson_player_simulator_{lesson_id}",
                    type="primary",
                    use_container_width=True,
                ):
                    _queue_education_navigation(
                        submenu=simulator_name,
                        scroll_target=_education_sim_anchor_id(simulator_name),
                    )

    previous_col, status_col, next_col = st.columns([1, 1.4, 1])
    with previous_col:
        st.button(
            "← Previous",
            key=f"lesson_player_previous_{lesson_id}",
            disabled=current_page == 0,
            use_container_width=True,
            on_click=_set_lesson_player_page,
            args=(page_key, completed_key, max(0, current_page - 1), None),
        )
    with status_col:
        if lesson_complete:
            status = "Lesson complete ✓"
        elif current_page == len(pages) - 1:
            status = "Review complete — mark the lesson finished"
        else:
            status = f"{len(pages) - current_page - 1} page(s) left"
        st.markdown(f'<div class="sip-lesson-player-status">{status}</div>', unsafe_allow_html=True)
    with next_col:
        if lesson_complete:
            next_label = "Completed ✓"
        elif current_page == len(pages) - 1:
            next_label = "Mark complete ✓"
        else:
            next_label = "Next →"
        st.button(
            next_label,
            key=f"lesson_player_next_{lesson_id}",
            disabled=lesson_complete,
            type="primary",
            use_container_width=True,
            on_click=_set_lesson_player_page,
            args=(
                page_key,
                completed_key,
                min(len(pages) - 1, current_page + 1),
                -1,
            ),
        )

    return active_anchor_id


def _render_tutor_suggestion(content: str) -> None:
    """Render the tutor's live market/regime read in a blue callout."""
    text = str(content or "").strip()
    if text:
        st.info(text)


def _format_market_snapshot_suggestion(report: dict) -> str:
    """Build a single tutor market-read block for Step 1."""
    snapshot = report.get("market_snapshot", {})
    symbol = report.get("symbol_context", {})
    internals = snapshot.get("internals", {})
    lines = ["**Tutor market read**"]

    for row in snapshot.get("indices", [])[:4]:
        name = row.get("name", "Index")
        value = row.get("value")
        change = float(row.get("change_pct", 0.0) or 0.0)
        if value is not None:
            lines.append(f"- **{name}:** {float(value):,.2f} ({change:+.2f}% today)")
        else:
            lines.append(f"- **{name}:** {change:+.2f}% today")

    tech_bits = []
    for label, payload in (
        ("SPY", snapshot.get("index_technicals", {})),
        ("QQQ", snapshot.get("qqq_technicals", {})),
    ):
        if payload.get("available"):
            tech_bits.append(
                f"{label} {payload.get('trend')} · RSI {payload.get('rsi14')} · 1W {float(payload.get('week_return_pct', 0)):+.2f}%"
            )
    if tech_bits:
        lines.append("- **Index trend:** " + " · ".join(tech_bits))

    vix_signal = internals.get("vix_signal")
    if vix_signal:
        lines.append(f"- **Volatility:** {vix_signal}")
    breadth_signal = internals.get("breadth_signal")
    if breadth_signal:
        lines.append(f"- **Breadth:** {breadth_signal}")

    rotation_summary = snapshot.get("sector_rotation", {}).get("summary")
    if rotation_summary:
        lines.append(f"- **Sector rotation:** {rotation_summary}")

    ticker = symbol.get("ticker", report.get("ticker", "—"))
    iv_context = symbol.get("iv_context")
    iv_rank = symbol.get("options_kpis", {}).get("IV Rank")
    if iv_context:
        iv_line = f"- **{ticker} IV:** {iv_context}"
        if iv_rank is not None:
            iv_line += f" · IV Rank **{iv_rank}**"
        lines.append(iv_line)

    return "\n".join(lines)


def _format_critical_path_suggestion(path: dict) -> str:
    """Build a single tutor suggestion block for a critical path."""
    parts = []
    if path.get("market_read"):
        parts.append(f"**Market read:** {path['market_read']}")
    if path.get("stocks"):
        parts.append(f"**Stocks:** {path['stocks']}")
    if path.get("options"):
        parts.append(f"**Options:** {path['options']}")
    favor = path.get("sectors_favor") or []
    if favor:
        parts.append(f"**Sectors to favor:** {', '.join(str(item) for item in favor)}")
    avoid_sectors = path.get("sectors_avoid") or []
    if avoid_sectors:
        parts.append(f"**Sectors to avoid / be careful:** {', '.join(str(item) for item in avoid_sectors)}")
    structures = path.get("structures") or []
    if structures:
        parts.append("**Structures to compare:** " + ", ".join(structures))
    return "\n\n".join(parts)


_SIMULATOR_TOOLKIT: dict[str, str] = {
    "implied_volatility": (
        "Market-implied expected volatility for this option, as an annualized percentage. "
        "Higher IV means higher option premiums."
    ),
    "days_to_expiration": "Calendar days until the option expires. Time decay accelerates near expiration.",
    "scenario_days_elapsed": (
        "How many days pass before the scenario is priced. Remaining time = days to expiration minus this value. "
        "Used with IV change for before-expiration payoff curves."
    ),
    "iv_change_vol_points": (
        "How much implied volatility (IV) shifts for the scenario, in percentage points—not a percent-of-percent change. "
        "Example: base IV 35% and +5 vol points → scenario IV 40%. "
        "Long options usually gain when IV rises; short options usually lose (vega)."
    ),
    "risk_free_rate": "Annual risk-free interest rate used in Black-Scholes pricing (affects rho and carry).",
    "dividend_yield": "Annual dividend yield on the underlying stock used in Black-Scholes pricing.",
    "option_order_commission": "Flat broker fee charged once per option order (entry and again on exit).",
    "option_contract_fee": "Per-contract fee charged by the broker on each option order (entry and exit).",
    "valuation_model": (
        "European uses Black-Scholes and assumes exercise only at expiration. "
        "American uses a binomial tree approximation that allows early exercise before expiration."
    ),
    "simulation_mode": (
        "At expiration: intrinsic value only. Before expiration / Greeks: selected valuation model with time left, IV shift, and rates."
    ),
    "price_move_scenario": (
        "Starts at 0%. Move right for positive price scenarios and left for negative price scenarios."
    ),
    "strategy_template": (
        "Starter layouts only. Covered call, protective put, collar, and Custom include stock plus options. "
        "Spreads, straddles, and butterflies are options-only templates. You can always edit the table below "
        "to add Stock, Call, or Put rows and build any combination."
    ),
}

_STRATEGY_TEMPLATE_HINTS: dict[str, str] = {
    "Covered call": "Stock + short call (income on shares you own).",
    "Protective put": "Stock + long put (downside insurance).",
    "Collar": "Stock + long put + short call (defined risk band).",
    "Bull call spread": "Options only: long call + short call.",
    "Bear put spread": "Options only: long put + short put.",
    "Long straddle": "Options only: long call + long put (same strike).",
    "Long call butterfly": "Options only: three call legs.",
    "Iron butterfly": "Options only: four option legs.",
    "Custom": "Start here for any mix — stock plus one or more calls/puts.",
}


def render(submenu: str) -> None:
    """Route education submenu."""
    _apply_education_navigation_pending()
    _render_simulator_input_highlight_style()
    handlers = {
        "Learning roadmap": _learning_roadmap,
        "Lesson library": _lesson_library,
        "Trading tutor": _trading_tutor,
        "Stock P&L simulator": _stock_pnl_simulator,
        "Options P&L simulator": _options_pnl_simulator,
        "Strategy payoff lab": _strategy_payoff_lab,
        "Market scenario lab": _market_scenario_lab,
    }
    render_submenu_page(
        "Education",
        submenu,
        handlers,
        default_handler=_learning_roadmap,
        subtitle="Learn market basics, options mechanics, and risk using interactive examples.",
    )


def _render_simulator_input_highlight_style() -> None:
    """Highlight editable simulator number fields on the Education page."""
    st.markdown(
        """
<style>
div[data-testid="stNumberInput"] input {
    background: #fff4bf !important;
    border: 1px solid #e4b100 !important;
    box-shadow: 0 0 0 1px rgba(228, 177, 0, 0.14) !important;
}

div[data-testid="stNumberInput"] label p::after {
    content: " editable";
    display: inline-block;
    margin-left: 0.35rem;
    padding: 0.05rem 0.35rem;
    border-radius: 999px;
    background: #fff4bf;
    color: #6b5200;
    font-size: 0.68rem;
    font-weight: 700;
    letter-spacing: 0.01em;
}

.sip-editable-note {
    margin: 0.35rem 0 1rem 0;
    padding: 0.65rem 0.85rem;
    border-left: 5px solid #e4b100;
    background: #fff9df;
    border-radius: 0.45rem;
    color: #3f3420;
    font-size: 0.92rem;
}

.sip-editable-table-note {
    margin: 0.6rem 0 0.35rem 0;
    padding: 0.7rem 0.85rem;
    border: 2px solid #e4b100;
    background: #fff4bf;
    border-radius: 0.55rem;
    color: #3f3420;
    font-weight: 700;
}

div[data-testid="stDataFrame"],
div[data-testid="stDataEditor"] {
    background: #fff4bf !important;
    border: 2px solid #e4b100 !important;
    border-radius: 0.65rem !important;
    padding: 0.45rem !important;
    box-shadow: 0 0 0 2px rgba(228, 177, 0, 0.12) !important;
}

div[data-testid="stDataFrame"] [role="grid"],
div[data-testid="stDataEditor"] [role="grid"],
div[data-testid="stDataFrame"] canvas,
div[data-testid="stDataEditor"] canvas {
    background-color: #fff9df !important;
}
</style>
""",
        unsafe_allow_html=True,
    )


def _render_editable_assumption_note() -> None:
    """Explain why simulator inputs are highlighted."""
    st.markdown(
        """
<div class="sip-editable-note">
Yellow fields are editable assumptions. Change these numbers to test different prices, strikes,
premiums, volatility, time, rates, contract counts, and commissions.
</div>
""",
        unsafe_allow_html=True,
    )


def _learning_roadmap() -> None:
    """Render a chapter-based roadmap with goals, outcomes, and guided practice."""
    st.markdown("### Learning roadmap")
    modules = get_roadmap_modules()
    if not modules:
        st.warning("Curriculum file not found. Add `data/education_lessons.json` to enable lessons.")
        return

    total_lessons = sum(len(module.get("lesson_ids", [])) for module in modules)
    total_tools = len(
        {
            str(tool)
            for module in modules
            for tool in module.get("recommended_simulators", [])
        }
    )
    st.markdown(
        f"""
<div class="sip-roadmap-hero">
  <div class="sip-roadmap-hero-copy">
    <div class="sip-roadmap-eyebrow">YOUR LEARNING JOURNEY</div>
    <div class="sip-roadmap-hero-title">From market foundations to disciplined execution</div>
    <div class="sip-roadmap-hero-text">
      Each chapter answers a practical question, defines what you should be able to do,
      and ends with a checkpoint that turns reading into applied skill.
    </div>
  </div>
  <div class="sip-roadmap-hero-stats">
    <div><strong>{len(modules)}</strong><span>chapters</span></div>
    <div><strong>{total_lessons}</strong><span>lessons</span></div>
    <div><strong>{total_tools}</strong><span>practice tools</span></div>
  </div>
</div>
""",
        unsafe_allow_html=True,
    )

    chapter_track = "".join(
        (
            '<div class="sip-roadmap-track-stop">'
            f'<span>{int(module.get("order", index)):02d}</span>'
            f'<small>{html.escape(str(module.get("title", "Chapter")))}</small>'
            "</div>"
        )
        for index, module in enumerate(modules, start=1)
    )
    st.markdown(
        f'<div class="sip-roadmap-track">{chapter_track}</div>',
        unsafe_allow_html=True,
    )

    for index, module in enumerate(modules, start=1):
        module_id = str(module.get("id", ""))
        title = str(module.get("title", "Chapter"))
        summary = str(module.get("summary", ""))
        chapter_goal = str(module.get("chapter_goal", summary))
        objectives = [str(item) for item in module.get("objectives", [])]
        focus_items = [str(item) for item in module.get("focus", [])]
        lesson_ids = [str(item) for item in module.get("lesson_ids", [])]
        simulators = [str(item) for item in module.get("recommended_simulators", [])]
        checkpoint = str(module.get("checkpoint", "Apply the chapter concepts to one current market example."))

        with st.expander(
            f"Chapter {index} · {title}",
            expanded=index == 1,
        ):
            st.markdown(
                f"""
<div class="sip-roadmap-chapter-head">
  <div class="sip-roadmap-chapter-number">{index:02d}</div>
  <div>
    <div class="sip-roadmap-chapter-label">CHAPTER {index} · {len(lesson_ids)} LESSONS</div>
    <div class="sip-roadmap-chapter-title">{html.escape(title)}</div>
    <div class="sip-roadmap-chapter-summary">{html.escape(summary)}</div>
  </div>
</div>
<div class="sip-roadmap-goal">
  <span>CHAPTER PURPOSE</span>
  <strong>{html.escape(chapter_goal)}</strong>
</div>
""",
                unsafe_allow_html=True,
            )

            if objectives:
                st.markdown("#### What you will be able to do")
                objective_cards = "".join(
                    (
                        '<div class="sip-roadmap-objective">'
                        f'<div class="sip-roadmap-objective-number">{objective_index:02d}</div>'
                        f"<p>{html.escape(objective)}</p>"
                        "</div>"
                    )
                    for objective_index, objective in enumerate(objectives, start=1)
                )
                st.markdown(
                    f'<div class="sip-roadmap-objective-grid">{objective_cards}</div>',
                    unsafe_allow_html=True,
                )

            lesson_rows = []
            for lesson_index, lesson_id in enumerate(lesson_ids, start=1):
                lesson = get_lesson(lesson_id)
                lesson_title = str(lesson.get("title", lesson_id)) if lesson else lesson_id
                lesson_rows.append(
                    '<div class="sip-roadmap-lesson-step">'
                    f'<div class="sip-roadmap-lesson-dot">{lesson_index}</div>'
                    f'<div><small>LESSON {lesson_index}</small>'
                    f"<strong>{html.escape(lesson_title)}</strong></div>"
                    "</div>"
                )
            if lesson_rows:
                st.markdown("#### Chapter journey")
                st.markdown(
                    f'<div class="sip-roadmap-lesson-grid">{"".join(lesson_rows)}</div>',
                    unsafe_allow_html=True,
                )

            if focus_items:
                connection_cards = "".join(
                    f'<div class="sip-roadmap-connection">{html.escape(item)}</div>'
                    for item in focus_items
                )
                st.markdown(
                    '<div class="sip-roadmap-connections">'
                    '<div class="sip-roadmap-mini-label">CONCEPTS THIS CHAPTER CONNECTS</div>'
                    f'<div class="sip-roadmap-connection-grid">{connection_cards}</div>'
                    "</div>",
                    unsafe_allow_html=True,
                )

            tool_badges = "".join(
                f'<span class="sip-roadmap-tool">{html.escape(tool)}</span>'
                for tool in simulators
            )
            st.markdown(
                '<div class="sip-roadmap-checkpoint">'
                '<div class="sip-roadmap-checkpoint-icon">✓</div>'
                '<div><span>CHAPTER CHECKPOINT</span>'
                f"<strong>{html.escape(checkpoint)}</strong>"
                f'<div class="sip-roadmap-tools">{tool_badges}</div>'
                "</div></div>",
                unsafe_allow_html=True,
            )

            if lesson_ids and st.button(
                f"Start Chapter {index} in Lesson library →",
                key=f"roadmap_start_chapter_{module_id}",
                type="primary",
                use_container_width=True,
            ):
                first_lesson_id = lesson_ids[0]
                _queue_education_navigation(
                    submenu="Lesson library",
                    module_focus=module_id,
                    lesson_focus=first_lesson_id,
                    scroll_target=_education_lesson_anchor_id(first_lesson_id),
                )

    st.info(
        "Roadmap rule: do not advance only because you finished reading. Advance when you can "
        "explain the chapter objective, complete its checkpoint, and reproduce the decision in a simulator."
    )


def _select_education_module(module_id: str) -> None:
    """Select one lesson module before the next Lesson Library rerun."""
    st.session_state.education_module_view = module_id


def _lesson_library() -> None:
    """Render selectable lessons from the curriculum."""
    st.markdown("### Lesson library")
    st.caption(
        "Concept-based lessons with interactive charts where available. "
        "Expand a lesson to read the text and explore the visuals."
    )
    modules = get_roadmap_modules()
    if not modules:
        st.warning("No curriculum modules loaded.")
        return

    focus = st.session_state.pop("education_lesson_library_focus", None)
    focus_module = str(focus.get("module", "")) if isinstance(focus, dict) else ""
    focus_lesson = str(focus.get("lesson_id", "")) if isinstance(focus, dict) else ""
    focus_section = str(focus.get("section_heading", "")) if isinstance(focus, dict) else ""

    module_options = {"all": "All modules in roadmap order"}
    module_options.update({str(m["id"]): f"{m.get('order', '')}. {m.get('title', m['id'])}" for m in modules})
    default_module_index = 0
    if focus_module and focus_module in module_options:
        default_module_index = list(module_options.keys()).index(focus_module)
        st.session_state.education_module_view = focus_module
    selected_id = st.selectbox(
        "Module view",
        options=list(module_options.keys()),
        format_func=lambda key: module_options[key],
        index=default_module_index,
        key="education_module_view",
    )
    if selected_id == "all":
        total_lessons = sum(len(get_lessons_for_module(str(module["id"]))) for module in modules)
        st.caption(
            f"{total_lessons} lessons in the curriculum. Open one module at a time for a faster, "
            "focused reading experience."
        )
        for module in modules:
            module_id = str(module["id"])
            module_lessons = get_lessons_for_module(module_id)
            if not module_lessons:
                continue
            with st.container(border=True):
                st.markdown(f"#### {module.get('order', '')}. {module.get('title', module_id)}")
                st.caption(module.get("summary", ""))
                st.markdown(
                    " · ".join(str(lesson.get("title", "Lesson")) for lesson in module_lessons)
                )
                st.button(
                    f"Open module {module.get('order', '')}",
                    key=f"education_open_module_{module_id}",
                    use_container_width=True,
                    on_click=_select_education_module,
                    args=(module_id,),
                )
    else:
        lessons = get_lessons_for_module(selected_id)
        st.caption(f"{len(lessons)} lesson(s) in **{get_module_title(selected_id)}**.")
        for lesson in lessons:
            expand = bool(focus_lesson) and str(lesson.get("id")) == focus_lesson
            _render_lesson_card(
                lesson,
                expanded=expand,
                focus_section=focus_section if expand else "",
            )


def _render_lesson_card(lesson: dict, expanded: bool = False, focus_section: str = "") -> None:
    """Render one curriculum lesson through the reusable paced player."""
    title = lesson.get("title", "Lesson")
    with st.expander(title, expanded=bool(expanded)):
        active_anchor_id = _render_lesson_player(
            lesson,
            expanded=expanded,
            focus_section=focus_section,
        )
        if expanded:
            _finish_education_scroll(active_anchor_id)


def _trading_tutor() -> None:
    """Render an action-oriented tutor for the active dashboard symbol."""
    ticker = st.session_state.get("selected_ticker", "AAPL")
    if st.session_state.get("tutor_session_ticker") != ticker:
        st.session_state.tutor_session_ticker = ticker
        for key in (
            "tutor_regime_response",
            "tutor_regime_override",
            "tutor_report_cache",
            "tutor_report_cache_key",
        ):
            st.session_state.pop(key, None)

    st.markdown("### Trading tutor")
    st.caption(
        f"A live coaching session for **{ticker}**: diagnose the environment, challenge the evidence, "
        "compare structures, and test the thesis in a simulator."
    )
    st.info(
        "The tutor ranks educational scenarios rather than issuing a personalized buy/sell order. "
        "A high fit score means the structure matches the stated assumptions—not that the trade will be profitable."
    )

    with st.expander("1 · Complete the evidence the tutor cannot observe", expanded=True):
        st.caption(
            "Market, sector, price, fundamental, and options data load automatically. "
            "Add only context that is not available from the current data feeds."
        )
        col1, col2, col3, col4 = st.columns(4)
        with col1:
            tick_value = st.number_input("NYSE TICK (optional)", value=0.0, step=50.0, key="tutor_tick")
        with col2:
            trin_value = st.number_input("TRIN (optional)", value=0.0, step=0.05, format="%.2f", key="tutor_trin")
        with col3:
            use_internals = st.checkbox("Use TICK / TRIN in score", value=False, key="tutor_use_internals")
        with col4:
            catalyst = st.selectbox(
                "Known catalyst",
                ["None known", "Earnings", "Macro release", "Company event", "Other"],
                key="tutor_catalyst",
            )

        profile_col1, profile_col2, profile_col3 = st.columns(3)
        with profile_col1:
            owns_shares = st.checkbox(f"I already own {ticker} shares", key="tutor_owns_shares")
            horizon = st.selectbox("Decision horizon", ["Days", "Weeks", "Months"], index=1, key="tutor_horizon")
        with profile_col2:
            symbol_bias = st.selectbox(
                "Your current view of the symbol",
                ["Tutor infer from chart", "Bullish", "Neutral", "Bearish", "Large move / direction uncertain"],
                key="tutor_symbol_bias",
            )
            catalyst_days = st.number_input(
                "Days until catalyst (0 if unknown)",
                min_value=0,
                value=0,
                step=1,
                key="tutor_catalyst_days",
                disabled=catalyst == "None known",
            )
        with profile_col3:
            risk_budget = st.number_input(
                "Maximum-loss learning budget ($)",
                min_value=0.0,
                value=500.0,
                step=100.0,
                key="tutor_risk_budget",
            )
            target_col, stop_col = st.columns(2)
            with target_col:
                target_pct = st.number_input("Target %", min_value=1.0, value=8.0, step=1.0, key="tutor_target_pct")
            with stop_col:
                stop_pct = st.number_input("Invalidation %", min_value=1.0, value=5.0, step=1.0, key="tutor_stop_pct")

    manual_internals: dict[str, float] = {}
    if use_internals:
        if tick_value != 0:
            manual_internals["tick"] = float(tick_value)
        if trin_value > 0:
            manual_internals["trin"] = float(trin_value)

    force_refresh = st.button("Rebuild tutor session", type="primary", key="tutor_refresh")
    if force_refresh:
        st.session_state.pop("tutor_report_cache", None)
        st.session_state.pop("tutor_report_cache_key", None)

    with st.spinner("Reading the market and building the active-symbol case..."):
        sector_frame = get_sector_performance(fetch_if_missing=True)
        cache_key = f"{ticker}|{manual_internals}"
        cached_report = st.session_state.get("tutor_report_cache")
        if force_refresh or cached_report is None or st.session_state.get("tutor_report_cache_key") != cache_key:
            st.session_state.tutor_report_cache = build_trading_tutor_report(
                ticker,
                sector_frame=sector_frame,
                manual_internals=manual_internals,
            )
            st.session_state.tutor_report_cache_key = cache_key
        report = st.session_state.tutor_report_cache

    effective_regime, regime_status = _render_tutor_regime_dialogue(report)
    user_profile = {
        "owns_shares": owns_shares,
        "horizon": horizon,
        "bias": symbol_bias,
        "risk_budget": risk_budget,
        "target_pct": target_pct,
        "stop_pct": stop_pct,
        "catalyst": catalyst,
        "catalyst_days": catalyst_days,
    }
    action_plan = build_tutor_action_plan(
        report,
        effective_regime=effective_regime,
        user_profile=user_profile,
    )
    _render_tutor_symbol_case(report, action_plan)
    _render_tutor_candidate_comparison(report, action_plan, provisional=regime_status == "reviewing")
    _render_tutor_learning_close(report, action_plan)


def _render_tutor_regime_dialogue(report: dict) -> tuple[str, str]:
    """Let the learner inspect, confirm, or correct the tutor's market-regime read."""
    regime = report["regime"]
    snapshot = report["market_snapshot"]
    model_regime = str(regime.get("primary", "Neutral / range-bound"))
    score = int(regime.get("score", 0))
    confidence = str(regime.get("confidence", "Low"))

    st.markdown("#### 2 · Tutor diagnosis: what environment are we in?")
    metric1, metric2, metric3, metric4 = st.columns(4)
    with metric1:
        st.metric("Tutor regime", model_regime)
    with metric2:
        st.metric("Confidence", confidence)
    with metric3:
        evidence_label = "Risk-on lean" if score > 0 else "Risk-off lean" if score < 0 else "Balanced"
        st.metric(
            "Evidence score",
            evidence_label,
            metric_score_delta(float(score), decimals=0),
            delta_color="normal",
        )
    with metric4:
        st.metric("Symbol", str(report.get("ticker", "—")))

    _render_tutor_suggestion(str(regime.get("summary", "")))
    evidence = regime.get("breakdown", [])
    if evidence:
        positive = [item for item in evidence if int(item.get("impact", 0)) > 0]
        negative = [item for item in evidence if int(item.get("impact", 0)) < 0]
        neutral = [item for item in evidence if int(item.get("impact", 0)) == 0]
        ecol1, ecol2, ecol3 = st.columns(3)
        with ecol1:
            st.markdown("**Supports risk-taking**")
            for item in positive:
                st.markdown(f"- {item.get('factor')}: {item.get('reading')}")
            if not positive:
                st.caption("No positive factor scored.")
        with ecol2:
            st.markdown("**Supports defense**")
            for item in negative:
                st.markdown(f"- {item.get('factor')}: {item.get('reading')}")
            if not negative:
                st.caption("No negative factor scored.")
        with ecol3:
            st.markdown("**Unresolved / neutral**")
            for item in neutral:
                st.markdown(f"- {item.get('factor')}: {item.get('reading')}")
            internals = snapshot.get("internals", {})
            if internals.get("manual_tick") is None:
                st.caption("TICK not supplied.")
            if internals.get("manual_trin") is None:
                st.caption("TRIN not supplied.")

    response = st.radio(
        "Your response to the diagnosis",
        ["Reviewing the tutor read", "I agree with the tutor", "I want to correct the regime"],
        horizontal=True,
        key="tutor_regime_response",
    )
    if response == "I want to correct the regime":
        corrected = st.selectbox(
            "Use this regime for the scenario comparison",
            ["Risk-on", "Mildly bullish", "Neutral / range-bound", "Risk-off", "High volatility", "Event-driven"],
            index=(
                ["Risk-on", "Mildly bullish", "Neutral / range-bound", "Risk-off", "High volatility", "Event-driven"].index(
                    model_regime
                )
                if model_regime
                in ["Risk-on", "Mildly bullish", "Neutral / range-bound", "Risk-off", "High volatility", "Event-driven"]
                else 2
            ),
            key="tutor_regime_override",
        )
        st.warning(
            f"The tutor will rank scenarios using **{corrected}**, while preserving the original "
            f"**{model_regime}** model read so the disagreement remains visible."
        )
        return corrected, "corrected"
    if response == "I agree with the tutor":
        st.success(f"Regime confirmed: **{model_regime}**.")
        return model_regime, "confirmed"
    st.caption("The comparison below is provisional until you confirm or correct the regime.")
    return model_regime, "reviewing"


def _render_tutor_symbol_case(report: dict, action_plan: dict) -> None:
    """Explain the active symbol through technical, fundamental, and options evidence."""
    symbol = report["symbol_context"]
    technical = symbol.get("technical", {})
    fundamental = symbol.get("fundamental", {})
    options = symbol.get("options_kpis", {})
    assessment = action_plan["symbol_assessment"]

    st.markdown(f"#### 3 · Build the case for {symbol.get('ticker', 'the active symbol')}")
    st.markdown(assessment.get("headline", ""))
    col1, col2, col3 = st.columns(3)
    with col1:
        st.markdown("**Technical condition**")
        st.metric("Trend", str(technical.get("trend", "Unavailable")))
        st.caption(
            f"RSI(14) {technical.get('rsi14', 'n/a')} · "
            f"1M {float(technical.get('month_return_pct', 0) or 0):+.2f}% · "
            f"Relative volume {technical.get('relative_volume', 'n/a')}"
        )
        if technical.get("support_20d") is not None:
            st.caption(
                f"20D support \\${float(technical['support_20d']):.2f} · "
                f"resistance \\${float(technical['resistance_20d']):.2f}"
            )
    with col2:
        st.markdown("**Fundamental context**")
        st.metric("Context", str(fundamental.get("label", "Unknown")))
        st.caption(
            f"P/E {fundamental.get('pe_ratio', 'n/a')} · PEG {fundamental.get('peg_ratio', 'n/a')} · "
            f"Beta {fundamental.get('beta', 'n/a')}"
        )
        for note in fundamental.get("evidence", [])[:2]:
            st.caption(f"✓ {note}")
    with col3:
        st.markdown("**Options condition**")
        st.metric("IV context", str(symbol.get("iv_context", "Unknown")))
        st.caption(
            f"IV Rank {options.get('IV Rank', 'n/a')} · 30D IV {options.get('30D IV', 'n/a')}% · "
            f"Put/Call OI {options.get('Put/Call Ratio', 'n/a')}"
        )
        if not symbol.get("options_available"):
            st.warning("Options data is unavailable; options rankings have lower evidence quality.")

    if assessment.get("risks"):
        st.warning("Evidence to challenge: " + " ".join(str(item) for item in assessment["risks"]))
    else:
        st.success(str(assessment.get("alignment", "Evidence broadly aligned")))

    with st.expander("Inspect all market and symbol evidence", expanded=False):
        _render_tutor_market_snapshot(report)


def _render_tutor_candidate_comparison(report: dict, action_plan: dict, *, provisional: bool) -> None:
    """Render ranked structures as explainable hypotheses with simulator handoffs."""
    ticker = str(report.get("ticker", "Symbol"))
    st.markdown("#### 4 · Compare products—do not jump straight to one answer")
    if provisional:
        st.warning("These rankings are provisional because the regime diagnosis has not been confirmed or corrected.")
    st.caption(
        "Fit combines the effective regime, your symbol view, chart trend, IV context, share ownership, and catalyst risk. "
        "Open each scenario and look for the assumption that would make it fail."
    )

    for rank, candidate in enumerate(action_plan.get("candidates", [])[:4], start=1):
        label = f"#{rank} · {candidate['name']} — {candidate['fit_label']} ({candidate['score']}/100)"
        with st.expander(label, expanded=rank == 1):
            c1, c2, c3 = st.columns(3)
            with c1:
                st.metric("Educational fit", f"{candidate['score']}/100")
            with c2:
                st.metric("Expression", str(candidate.get("direction", "")).replace("_", " ").title())
            with c3:
                st.metric("Test in", str(candidate.get("simulator", "—")))

            st.markdown(f"**What it is trying to accomplish:** {candidate.get('purpose', '')}")
            st.markdown(
                f"**Illustrative setup for {ticker}:** "
                f"{_escape_markdown_math(candidate['setup']['structure'])}"
            )
            st.caption(_escape_markdown_math(candidate["setup"]["risk_note"]))

            why_col, risk_col = st.columns(2)
            with why_col:
                st.markdown("**Why it moved up the ranking**")
                for reason in candidate.get("reasons", []):
                    st.markdown(_escape_markdown_math(f"- {reason}"))
            with risk_col:
                st.markdown("**What could invalidate it**")
                for caution in candidate.get("cautions", []):
                    st.markdown(_escape_markdown_math(f"- {caution}"))
                if not candidate.get("cautions"):
                    st.markdown("- No structural conflict found; price and execution risk still remain.")

            st.markdown("**Three cases to test**")
            scenario_cols = st.columns(3)
            for scenario_col, scenario in zip(scenario_cols, candidate.get("scenario", [])):
                with scenario_col:
                    st.markdown(_escape_markdown_math(f"**{scenario['case']} · {scenario['price']}**"))
                    st.caption(scenario["lesson"])

            if st.button(
                f"Test {candidate['name']} in {candidate['simulator']}",
                key=f"tutor_test_{ticker}_{candidate['id']}",
                type="primary" if rank == 1 else "secondary",
                use_container_width=True,
            ):
                simulator = str(candidate["simulator"])
                stock_defaults = None
                if simulator == "Stock P&L simulator":
                    stock_defaults = {
                        "entry_price": candidate["setup"]["spot"],
                        "direction": "Long stock" if candidate["direction"] != "bearish" else "Short stock",
                    }
                _queue_education_navigation(
                    submenu=simulator,
                    strategy_template=candidate.get("template"),
                    option_defaults=candidate.get("option_defaults"),
                    stock_defaults=stock_defaults,
                    strategy_stock_price=(
                        float(candidate["setup"]["spot"]) if simulator == "Strategy payoff lab" else None
                    ),
                    scroll_target=_education_sim_anchor_id(simulator),
                )


def _render_tutor_learning_close(report: dict, action_plan: dict) -> None:
    """Close the coaching loop with a no-trade comparison and explicit validation."""
    gate = action_plan.get("no_trade_gate", {})
    st.markdown("#### 5 · Compare every idea with waiting")
    gate_col, decision_col = st.columns([1, 2])
    with gate_col:
        st.metric("Wait / no-trade relevance", f"{gate.get('score', 0)}/100")
        st.caption(str(gate.get("label", "")))
    with decision_col:
        for reason in gate.get("reasons", []):
            st.markdown(f"- {reason}")
        st.caption(
            "Waiting is the benchmark. A candidate should beat it through clearer evidence—not through a higher desire to trade."
        )

    top_candidate = (action_plan.get("candidates") or [{}])[0]
    ticker = str(report.get("ticker", "symbol"))
    st.markdown(f"**Tutor debrief for {ticker}**")
    wait_score = int(gate.get("score", 0) or 0)
    candidate_score = int(top_candidate.get("score", 0) or 0)
    if wait_score >= candidate_score:
        st.markdown(
            f"The strongest current conclusion is **wait / no trade** (**{wait_score}/100**). "
            f"The first product to keep studying is **{top_candidate.get('name', 'none')}** "
            f"(**{candidate_score}/100**) if the missing or conflicting evidence improves. "
            "Before treating any scenario as actionable, verify all four statements:"
        )
    else:
        st.markdown(
            f"The first structure to **study**, not automatically trade, is **{top_candidate.get('name', 'none')}**. "
            f"Its fit is **{candidate_score}/100** under the current assumptions. "
            "Before treating it as actionable, verify all four statements:"
        )
    validations = [
        "I can state the market regime and the evidence that could change it.",
        f"I can state the {ticker} thesis, target, and invalidation level.",
        "I know the maximum modeled loss, including size and fees.",
        "I tested downside, flat, and upside cases in the simulator.",
    ]
    for index, validation in enumerate(validations):
        st.checkbox(validation, key=f"tutor_validation_{ticker}_{index}")

    with st.expander("Need theory or permanent rules?", expanded=False):
        st.caption(
            "The Lesson Library remains the reference. Return there only when a term, payoff, or risk rule in this live case is unclear."
        )
        if st.button("Open Lesson library", key=f"tutor_open_library_{ticker}", use_container_width=True):
            _queue_education_navigation(submenu="Lesson library")


def _render_tutor_market_snapshot(report: dict) -> None:
    """Render live index, technical, breadth, and sector context."""
    snapshot = report["market_snapshot"]
    symbol = report["symbol_context"]
    st.markdown("#### Step 1 — Market snapshot")
    st.caption(f"Generated {report.get('generated_at', '')} · Symbol focus: **{report.get('ticker')}**")
    _render_tutor_suggestion(_format_market_snapshot_suggestion(report))

    index_cols = st.columns(min(len(snapshot.get("indices", [])), 4) or 1)
    for col, row in zip(index_cols, snapshot.get("indices", [])):
        with col:
            st.metric(
                str(row.get("name", "Index")),
                f"{float(row.get('value', 0.0)):,.2f}" if row.get("value") is not None else "—",
                f"{float(row.get('change_pct', 0.0)):+.2f}%",
            )

    tech = snapshot.get("index_technicals", {})
    qqq = snapshot.get("qqq_technicals", {})
    if tech.get("available") or qqq.get("available"):
        st.markdown("**Index ETF technicals**")
        tech_rows = []
        for label, payload in (("SPY", tech), ("QQQ", qqq)):
            if not payload.get("available"):
                continue
            tech_rows.append(
                {
                    "ETF": label,
                    "Price": payload.get("price"),
                    "Trend": payload.get("trend"),
                    "RSI(14)": payload.get("rsi14"),
                    "1W %": payload.get("week_return_pct"),
                    "MA20": payload.get("ma20"),
                    "MA40": payload.get("ma40"),
                }
            )
        if tech_rows:
            st.dataframe(pd.DataFrame(tech_rows), use_container_width=True, hide_index=True)

    internals = snapshot.get("internals", {})
    st.markdown("**Market internals detail**")
    if internals.get("tick_signal"):
        st.caption(f"TICK read: {internals['tick_signal']}")
    if internals.get("trin_signal"):
        st.caption(f"TRIN read: {internals['trin_signal']}")
    breadth_rows = internals.get("breadth_rows", [])
    if breadth_rows:
        st.dataframe(pd.DataFrame(breadth_rows), use_container_width=True, hide_index=True)

    if snapshot.get("sectors_available"):
        st.markdown("**Sector leadership**")
        st.caption(snapshot.get("sector_rotation", {}).get("summary", ""))
        leader_col, laggard_col = st.columns(2)
        with leader_col:
            st.markdown("Leaders")
            st.dataframe(pd.DataFrame(snapshot.get("sector_leaders", [])), use_container_width=True, hide_index=True)
        with laggard_col:
            st.markdown("Laggards")
            st.dataframe(pd.DataFrame(snapshot.get("sector_laggards", [])), use_container_width=True, hide_index=True)

    st.markdown("**Selected symbol context**")
    options_kpis = symbol.get("options_kpis", {})
    scol1, scol2, scol3, scol4 = st.columns(4)
    with scol1:
        st.metric(symbol.get("ticker", "—"), f"${float(symbol.get('price', 0)):,.2f}" if symbol.get("price") else "—")
    with scol2:
        st.metric("Sector", str(symbol.get("sector", "—")))
    with scol3:
        st.metric("IV context", str(symbol.get("iv_context", "—")))
    with scol4:
        st.metric("IV Rank", f"{options_kpis.get('IV Rank', 'n/a')}")


def _regime_score_takeaway(score: int, confidence: str, primary: str) -> str:
    """Return a one-paragraph interpretation of the current regime score."""
    if score == 0:
        return (
            f"**Score {score:+d}** — bullish and bearish signals offset each other, so the regime is "
            f"**{primary}**. **Confidence {confidence}** means there is no clear net tilt: "
            "the market is mixed; use the evidence breakdown below rather than forcing a strong directional playbook."
        )
    if score > 0:
        return (
            f"**Score {score:+d}** — the live snapshot tilts bullish → **{primary}**. "
            f"**Confidence {confidence}** reflects how many factors agreed (higher |score| = more alignment)."
        )
    return (
        f"**Score {score:+d}** — the live snapshot tilts defensive → **{primary}**. "
        f"**Confidence {confidence}** reflects how many factors agreed (higher |score| = more alignment)."
    )


def _render_regime_score_legend(score: int, confidence: str, primary: str) -> None:
    """Explain how the tutor regime score and confidence are interpreted."""
    st.markdown("**How to read regime score and confidence**")
    st.markdown(
        """
The tutor **adds up** bullish (+) and bearish (−) signals from the live snapshot (SPY, VIX, breadth, sectors).
The total maps to a regime label. **Confidence** measures the **strength of the tilt**, not whether the forecast is “correct”.
"""
    )
    col1, col2 = st.columns(2)
    with col1:
        st.markdown(
            """
| Score | Typical label |
|------:|---------------|
| **≥ +3** | Risk-on |
| **+2** | Mildly bullish |
| **+1 or 0** | Neutral / range-bound |
| **≤ −2** | Risk-off |
"""
        )
    with col2:
        st.markdown(
            """
| Confidence | When it appears |
|------------|-----------------|
| **High** | Score ≥ +3 or ≤ −3 |
| **Moderate** | Score +1, −1, or −2 |
| **Low** | Score **0** (signals offset) |
"""
        )

    st.markdown(
        f"""
**Your read now:** score **{score:+d}** · confidence **{confidence}** · regime **{primary}**

**How points are earned** (detail in *Evidence breakdown*):

- SPY uptrend: **+2** · downtrend: **−2** · mixed MAs: **0**
- VIX proxy down ≥2%: **+1** · up ≥3%: **−2** · slightly up: **−1**
- Breadth improving: **+1** · weakening: **−1**
- Growth sectors leading: **+1** · defensives leading: **−1**

**Low confidence** does not mean ignore the market. It means do not assume strong risk-on or risk-off when
indexes, VIX, breadth, and sectors send offsetting messages. Favor defined-risk structures, smaller size, or wait
for a cleaner read.
"""
    )


def _render_tutor_regime_conclusion(report: dict) -> None:
    """Render regime classification and evidence."""
    regime = report["regime"]
    score = int(regime.get("score", 0))
    confidence = str(regime.get("confidence", ""))
    primary = str(regime.get("primary", "—"))

    st.markdown("#### Step 2 — Regime conclusion")
    st.caption(
        "The **regime score** summarizes whether the snapshot is bullish, defensive, or mixed. "
        "**Confidence** shows how strong that tilt is. **Blue boxes** are the tutor suggestion; tables below are reference."
    )
    rcol1, rcol2, rcol3 = st.columns(3)
    with rcol1:
        st.metric("Primary regime", primary)
    with rcol2:
        st.metric("Confidence", confidence)
    with rcol3:
        regime_label = "Risk-on lean" if score > 0 else "Risk-off lean" if score < 0 else "Balanced"
        st.metric(
            "Regime score",
            regime_label,
            metric_score_delta(float(score), decimals=0),
            delta_color="normal",
        )

    _render_tutor_suggestion(_regime_score_takeaway(score, confidence, primary))

    tags = regime.get("tags", [])
    if tags:
        st.caption("Tags: " + ", ".join(f"**{tag}**" for tag in tags))
    summary = str(regime.get("summary", "")).strip()
    if summary:
        _render_tutor_suggestion(summary)

    _render_regime_score_legend(score, confidence, primary)

    breakdown = pd.DataFrame(regime.get("breakdown", []))
    if not breakdown.empty:
        st.markdown("**Evidence breakdown**")
        st.dataframe(breakdown, use_container_width=True, hide_index=True)

    render_visual_keys(
        ["regime_decision_flow", "vix_regimes"],
        heading="**Decision flow — your live read plus definitions**",
        show_dividers=False,
        key_prefix="trading_tutor_regime",
        tutor_report=report,
    )


def _render_tutor_critical_paths(report: dict) -> None:
    """Render recommended decision paths for stocks, sectors, and options."""
    st.markdown("#### Step 3 — Critical paths")
    st.caption("These paths connect the current market read to practical stock, sector, and options actions.")

    for index, path in enumerate(report.get("critical_paths", []), start=1):
        with st.expander(f"Path {index}: {path.get('title', 'Recommendation')}", expanded=index == 1):
            _render_tutor_suggestion(_format_critical_path_suggestion(path))
            avoid_list = path.get("avoid") or []
            if avoid_list:
                st.warning("Avoid: " + "; ".join(avoid_list))


def _render_tutor_strategy_recommendations(report: dict) -> None:
    """Render strategy playbook entries filtered for the current regime."""
    st.markdown("#### Step 4 — Strategy recommendations")
    st.caption("Filtered from the strategy playbook for the current regime and IV context.")

    strategies = report.get("recommended_strategies", [])
    if not strategies:
        st.info("No strategy templates matched the current regime. Review the reference library below.")
        return

    strategy_names = [str(entry.get("name", "")) for entry in strategies if entry.get("name")]
    if strategy_names:
        _render_tutor_suggestion(
            "**Tutor strategy matches for this regime:** " + ", ".join(strategy_names)
        )

    for entry in strategies:
        _render_strategy_playbook_entry(entry)


def _render_tutor_checklist(report: dict) -> None:
    """Render interactive checklists with live auto-reads."""
    st.markdown("#### Step 5 — Pre-trade checklist")
    st.caption("Confirm the trade after the regime and strategy path. Live hints pre-fill context; you still confirm each box.")

    hints_by_question = {
        str(item.get("question", "")): item.get("auto_read", "")
        for item in report.get("checklist_hints", [])
    }

    for checklist in get_tutor_checklists():
        with st.expander(checklist.get("title", "Checklist"), expanded=checklist.get("id") == "pre-trade-options"):
            summary = checklist.get("summary")
            if summary:
                st.markdown(_escape_markdown_math(summary))
            when_to_use = checklist.get("when_to_use")
            if when_to_use:
                st.markdown("**When to use**")
                st.markdown(_escape_markdown_math(when_to_use))
            st.divider()
            for index, item in enumerate(checklist.get("items", [])):
                question = str(item.get("question", item)) if isinstance(item, dict) else str(item)
                auto_read = hints_by_question.get(question)
                if auto_read:
                    _render_tutor_suggestion(f"**Live read:** {auto_read}")
                _render_checklist_item(checklist.get("id", "checklist"), index, item)


def _render_tutor_rules(report: dict) -> None:
    """Render discipline rules filtered for the active regime."""
    st.markdown("#### Step 6 — Rules playbook")
    st.caption("Permanent discipline rules for the current regime. These do not pick the trade; they prevent expensive mistakes.")

    rules = report.get("applicable_rules", [])
    if not rules:
        st.info("No regime-specific rules matched. Review the full rules library below.")
        return

    for rule in rules:
        with st.expander(rule.get("title", "Rule"), expanded=False):
            st.write(rule.get("lesson", ""))
            if rule.get("example"):
                st.caption(rule.get("example"))
            if rule.get("action"):
                st.success(rule.get("action"))
            if rule.get("avoid"):
                st.warning(rule.get("avoid"))
            st.warning(rule.get("risk_note", "Risk management is required."))


def _render_tutor_reference_library() -> None:
    """Keep deep-dive reference material available inside the tutor."""
    with st.expander("Reference library (regime lessons, full playbook, all rules)", expanded=False):
        st.markdown("##### Regime framework lessons")
        for lesson in get_lessons_for_module("regime-framework"):
            _render_lesson_card(lesson, expanded=False)

        st.divider()
        st.markdown("##### Full strategy playbook")
        for entry in get_strategy_playbook():
            _render_strategy_playbook_entry(entry)

        st.divider()
        st.markdown("##### All discipline rules")
        regime_filter = st.selectbox(
            "Filter rules by regime",
            ["All", "Bullish", "Bearish", "Sideways", "High volatility"],
            key="tutor_rules_filter",
        )
        instrument_filter = st.selectbox(
            "Filter rules by instrument",
            ["All", "Stocks", "Options", "Stocks and Options"],
            key="tutor_rules_instrument",
        )
        rules = filter_rules(
            None if regime_filter == "All" else regime_filter,
            None if instrument_filter == "All" else instrument_filter,
        )
        for rule in rules:
            with st.expander(rule.get("title", "Rule"), expanded=False):
                st.write(rule.get("lesson", ""))
                st.caption(rule.get("example", ""))
                st.warning(rule.get("risk_note", "Risk management is required."))


def _strategy_playbook_page() -> None:
    """Render strategy playbook with simulator template hints."""
    st.markdown("### Strategy playbook")
    st.caption("Step 2 of 4: choose a structure after diagnosing the market regime.")
    st.info(
        "Use this after **Market regime guide**. The guide answers 'what market am I in?'; "
        "this playbook answers 'given that market, which structure should I consider and what should I avoid?' "
        "Then validate with **Pre-trade checklist** and **Rules playbook**."
    )
    st.markdown(
        """
**Decision flow examples**

- If the market is risk-on, VIX is falling, and a stock is breaking out, compare **long call** versus **bull call spread**.
- If the stock is range-bound and IV is high, compare **covered call**, **cash-secured put**, or **iron condor** depending on whether you own shares or want assignment.
- If the market is risk-off and support is breaking, compare **long put**, **bear put spread**, or **protective put** if you already own the shares.
"""
    )
    strategies = get_strategy_playbook()
    if not strategies:
        st.warning("No strategies defined in curriculum.")
        return

    bias_groups = _strategy_market_bias_groups()
    setup_filter = st.selectbox(
        "Market setup",
        ["All market setups", *[group["label"] for group in bias_groups]],
    )
    strategies_by_bias: dict[str, list[dict]] = {}
    for entry in strategies:
        strategies_by_bias.setdefault(str(entry.get("market_bias", "Other")), []).append(entry)

    for group in bias_groups:
        if setup_filter != "All market setups" and setup_filter != group["label"]:
            continue
        group_entries = [
            entry
            for bias in group["biases"]
            for entry in strategies_by_bias.get(bias, [])
        ]
        if not group_entries:
            continue
        st.markdown(f"#### {group['label']}")
        st.caption(group["summary"])
        st.markdown(f"**Typical evidence:** {group['evidence']}")
        st.markdown(f"**First question:** {group['question']}")
        for entry in group_entries:
            _render_strategy_playbook_entry(entry)


def _strategy_market_bias_groups() -> list[dict]:
    """Return user-facing market-bias groups for the strategy playbook."""
    return [
        {
            "label": "Bullish / risk-on",
            "biases": ["Bullish / risk-on"],
            "summary": "Use when price trend, breadth, leadership, and volatility support upside participation.",
            "evidence": "Indexes above key moving averages, VIX stable/falling, sector leadership strong, dips bought.",
            "question": "Do I want uncapped upside, or is a defined target enough?",
        },
        {
            "label": "Mildly bullish / income",
            "biases": ["Mildly bullish / income"],
            "summary": "Use when you are constructive but expect slower movement, range behavior, or want income while waiting.",
            "evidence": "Stock above support, IV medium/high, upside target moderate, willingness to own or sell shares at planned prices.",
            "question": "Am I truly willing to accept assignment or cap upside at the selected strike?",
        },
        {
            "label": "Bearish / risk-off",
            "biases": ["Bearish / risk-off"],
            "summary": "Use when trend and internals favor downside or when you need defined-risk bearish exposure.",
            "evidence": "Support breaking, VIX rising, breadth weakening, rallies sold, defensive leadership.",
            "question": "Is IV still reasonable for buying downside, or should I use a spread to reduce cost?",
        },
        {
            "label": "Neutral / range-bound",
            "biases": ["Neutral / range-bound"],
            "summary": "Use when price is expected to stay inside a range and IV is rich enough to justify premium selling.",
            "evidence": "Clear support/resistance, failed breakouts, elevated IV, no strong directional catalyst.",
            "question": "Is the credit worth the max loss if price breaks the range?",
        },
        {
            "label": "High-movement event",
            "biases": ["High-movement event"],
            "summary": "Use when direction is unclear but a large move may occur.",
            "evidence": "Known catalyst, compression before event, IV not already overpricing the expected move.",
            "question": "Can the expected move beat the total premium and possible IV crush?",
        },
        {
            "label": "Defensive / hedge",
            "biases": ["Defensive / hedge"],
            "summary": "Use when you want to keep stock exposure but define downside risk.",
            "evidence": "Existing stock gains, uncertain event ahead, rising volatility, risk-off transition, tax or portfolio reasons to hold shares.",
            "question": "Do I want to pay for full upside protection, or finance protection by capping upside?",
        },
    ]


def _render_strategy_playbook_entry(entry: dict) -> None:
    """Render one playbook entry with detailed market-context guidance."""
    with st.expander(entry.get("name", "Strategy"), expanded=False):
        col1, col2, col3 = st.columns(3)
        with col1:
            st.markdown(f"**Market bias:** {entry.get('market_bias', '—')}")
        with col2:
            st.markdown(f"**IV context:** {entry.get('iv_bias', '—')}")
        with col3:
            st.markdown(f"**Structure:** {entry.get('structure', '—')}")

        st.markdown("**Market setup**")
        st.markdown(_escape_markdown_math(entry.get("market_setup", "")))
        st.markdown("**When to use**")
        st.markdown(_escape_markdown_math(entry.get("when_to_use", "")))
        example = entry.get("example")
        if example:
            st.markdown("**Example**")
            st.markdown(_escape_markdown_math(example))
        avoid_when = entry.get("avoid_when")
        if avoid_when:
            st.markdown("**When to avoid**")
            st.markdown(_escape_markdown_math(avoid_when))
        management = entry.get("management")
        if management:
            st.markdown("**Management**")
            st.markdown(_escape_markdown_math(management))
        st.warning(_escape_markdown_math(entry.get("risks", "Define risk before entry.")))
        strategy_id = str(entry.get("id", ""))
        render_strategy_playbook_visuals(strategy_id)
        template = entry.get("template")
        if template:
            st.caption(f"Try template **{template}** in Strategy payoff lab.")


def _market_regime_guide() -> None:
    """Render regime framework lessons and link to scenario lab."""
    st.markdown("### Market regime guide")
    st.caption("Step 1 of 4: diagnose the environment before choosing a structure.")
    st.info(
        "This page answers: **what market am I in?** "
        "After this, use **Strategy playbook** to pick a structure, "
        "**Pre-trade checklist** to validate the trade, and "
        "**Rules playbook** to confirm you are not breaking permanent discipline rules."
    )
    st.markdown(
        _escape_markdown_math(
            """
**Full decision flow**

1. **Market regime guide** — classify risk-on, neutral, risk-off, high volatility, or event-driven.
2. **Strategy playbook** — choose structures that fit that regime and IV context.
3. **Pre-trade checklist** — confirm thesis, max loss, invalidation, liquidity, and expiration.
4. **Rules playbook** — enforce sizing, liquidity, earnings, margin, and behavior rules.

**Examples**

- **Risk-on:** indexes trend higher, VIX falls from 20 to 16, breadth is positive, and a stock breaks above resistance. Next step: compare stock, long call, or bull call spread in Strategy playbook.
- **Neutral:** stock respects $92 support and $108 resistance, IV is elevated, and there is no strong catalyst. Next step: compare covered call, cash-secured put, bull put spread, bear call spread, or iron condor.
- **Risk-off:** VIX rises, support breaks, and rallies fail. Next step: reduce size, use protective puts or collars on existing shares, or defined-risk bearish structures.
- **Event-driven:** earnings in one week and IV is rising. Next step: compare implied move vs your thesis before buying or selling premium.
"""
        )
    )
    for lesson in get_lessons_for_module("regime-framework"):
        _render_lesson_card(lesson, expanded=True)
    st.divider()
    st.markdown("**Quick regime map**")
    st.markdown(
        """
| Environment | What you usually see | Often works | Often avoid | Next page |
|-------------|----------------------|-------------|-------------|-----------|
| Risk-on | VIX falling, breakouts hold, growth leads | Stock, long calls, bull call spreads | Tight covered calls that cap strong trends | Strategy playbook → Bullish / risk-on |
| Neutral + elevated IV | Range, failed breakouts, rich premium | Covered calls, CSPs, bull put spreads, bear call spreads, iron condors | Buying expensive ATM options without catalyst | Strategy playbook → Mildly bullish / income or Neutral |
| Risk-off | VIX rising, breadth weak, support breaks | Cash, puts, collars, smaller size | Oversized directional bets | Strategy playbook → Bearish / Defensive |
| High volatility / event | IV spikes, earnings, macro releases | Hedging, defined-risk spreads, careful premium selling | Undefined-risk short options, illiquid strikes | Rules playbook + Pre-trade checklist |
"""
    )
    st.caption(
        "Next: open **Strategy playbook** for structure selection, then **Pre-trade checklist** before sending any order."
    )


def _pre_trade_checklist() -> None:
    """Render interactive pre-trade checklists."""
    st.markdown("### Pre-trade checklist")
    st.caption("Step 3 of 4: validate the trade before sending the order.")
    st.info(
        "Use this after **Market regime guide** and **Strategy playbook**. "
        "If any answer is vague, revise the trade or skip it. "
        "Then confirm the trade does not violate **Rules playbook**."
    )
    cached_report = st.session_state.get("tutor_report_cache")
    render_visual_keys(
        ["regime_decision_flow"],
        heading="**Decision flow and definitions (read before you check boxes)**",
        show_dividers=False,
        key_prefix="pre_trade_checklist",
        tutor_report=cached_report if isinstance(cached_report, dict) else None,
    )
    checklists = get_checklists()
    if not checklists:
        st.warning("No checklists defined.")
        return
    for checklist in checklists:
        with st.expander(checklist.get("title", "Checklist"), expanded=checklist.get("id") == "pre-trade-options"):
            summary = checklist.get("summary")
            if summary:
                st.markdown(_escape_markdown_math(summary))
            when_to_use = checklist.get("when_to_use")
            if when_to_use:
                st.markdown("**When to use**")
                st.markdown(_escape_markdown_math(when_to_use))
            st.divider()
            for index, item in enumerate(checklist.get("items", [])):
                _render_checklist_item(checklist.get("id", "checklist"), index, item)


def _render_checklist_item(checklist_id: str, index: int, item: object) -> None:
    """Render one checklist item with optional explanation and example."""
    if isinstance(item, dict):
        question = str(item.get("question", "Checklist item"))
        st.checkbox(question, key=f"edu_check_{checklist_id}_{index}")
        why_it_matters = item.get("why_it_matters")
        if why_it_matters:
            st.markdown(f"- **Why it matters:** {_escape_markdown_math(why_it_matters)}")
        example = item.get("example")
        if example:
            st.markdown(f"- **Example:** {_escape_markdown_math(example)}")
        red_flag = item.get("red_flag")
        if red_flag:
            st.markdown(f"- **Red flag:** {_escape_markdown_math(red_flag)}")
    else:
        st.checkbox(str(item), key=f"edu_check_{checklist_id}_{index}")
    st.markdown("")


def _rules_playbook() -> None:
    """Render local-file educational rules."""
    st.markdown("### Rules playbook")
    st.caption("Step 4 of 4: permanent discipline rules that apply across regimes and structures.")
    st.info(
        "Rules playbook does not choose the trade. It protects you from repeating expensive mistakes: "
        "oversizing, illiquid contracts, revenge trading, undefined risk, poor earnings handling, and weak margin discipline."
    )
    st.markdown(
        """
**How this complements the other pages**

- **Market regime guide** tells you the environment.
- **Strategy playbook** suggests structures for that environment.
- **Pre-trade checklist** validates one specific trade.
- **Rules playbook** enforces behavior that should never be broken, regardless of how good the setup looks.
"""
    )
    rules = load_education_rules()
    if not rules:
        st.warning("No education rules were found in `data/education_rules.json`.")
        return

    regimes = ["All", *sorted({rule.get("market_regime", "Unknown") for rule in rules})]
    instruments = ["All", "Stocks", "Options", "Stocks and Options"]
    col1, col2 = st.columns(2)
    with col1:
        regime = st.selectbox("Market regime", regimes)
    with col2:
        instrument = st.selectbox("Instrument", instruments)

    matching_rules = filter_rules(regime, instrument)
    st.caption(f"Showing {len(matching_rules)} rule(s) from `data/education_rules.json`.")
    for rule in matching_rules:
        with st.expander(rule.get("title", "Untitled rule"), expanded=False):
            col1, col2 = st.columns(2)
            with col1:
                st.markdown(f"**Regime:** {rule.get('market_regime', 'Unknown')}")
            with col2:
                st.markdown(f"**Instrument:** {rule.get('instrument', 'Unknown')}")
            st.markdown("**Rule**")
            st.markdown(_escape_markdown_math(rule.get("lesson", "")))
            example = rule.get("example")
            if example:
                st.markdown("**Example**")
                st.markdown(_escape_markdown_math(example))
            action = rule.get("action")
            if action:
                st.markdown("**What to do**")
                st.markdown(_escape_markdown_math(action))
            avoid = rule.get("avoid")
            if avoid:
                st.markdown("**What to avoid**")
                st.markdown(_escape_markdown_math(avoid))
            st.warning(_escape_markdown_math(rule.get("risk_note", "Risk management is required.")))


def _stock_pnl_simulator() -> None:
    """Render long/short stock P&L simulator."""
    anchor_id = _render_education_simulator_title("Stock P&L simulator", "Stock P&L simulator")
    _render_editable_assumption_note()
    st.session_state.setdefault("stock_pnl_entry", 100.0)
    st.session_state.setdefault("stock_pnl_direction", "Long stock")
    col1, col2, col3 = st.columns(3)
    with col1:
        entry_price = st.number_input(
            "Entry price",
            min_value=0.01,
            step=1.0,
            key="stock_pnl_entry",
        )
    with col2:
        shares = st.number_input("Shares", min_value=1, value=100, step=10)
    with col3:
        direction = st.radio(
            "Position",
            ["Long stock", "Short stock"],
            horizontal=True,
            key="stock_pnl_direction",
        )

    fee_col1, fee_col2 = st.columns(2)
    with fee_col1:
        stock_order_commission = st.number_input(
            "Stock commission per order ($)",
            min_value=0.0,
            value=0.0,
            step=0.50,
            help="Applied once on entry and once on exit.",
        )
    with fee_col2:
        stock_per_share_fee = st.number_input(
            "Per-share fee ($)",
            min_value=0.0,
            value=0.0,
            step=0.005,
            format="%.4f",
            help="Applied to every share on entry and exit.",
        )

    prices = _price_range(entry_price)
    sign = 1 if direction == "Long stock" else -1
    round_trip_commission = _stock_round_trip_commission(int(shares), stock_order_commission, stock_per_share_fee)
    pnl = [(price - entry_price) * shares * sign - round_trip_commission for price in prices]
    return_basis = entry_price * int(shares) + round_trip_commission
    frame = _payoff_frame(prices, pnl, entry_price, return_basis)
    frame["Scenario value"] = [price * int(shares) for price in prices]
    frame["Entry cost"] = entry_price * int(shares)
    frame["Entry cash flow"] = -entry_price * int(shares) * sign
    frame["Scenario cash flow"] = [price * int(shares) * sign for price in prices]
    frame["Commissions"] = round_trip_commission
    frame["Gross P&L before commissions"] = [(price - entry_price) * int(shares) * sign for price in prices]
    frame["Breakdown Type"] = "stock"
    frame["Position Action"] = direction
    _render_interactive_payoff_chart(
        _line_chart(frame, "Underlying Price", "P&L", f"{direction} payoff"),
        frame,
        key="stock_pnl_selected_scenario",
    )
    st.caption(f"Round-trip commission estimate included in P&L: **\\${round_trip_commission:,.2f}**.")
    _finish_education_scroll(anchor_id)


def _options_pnl_simulator() -> None:
    """Render Greek-aware single-leg options P&L simulator."""
    anchor_id = _render_education_simulator_title("Options P&L simulator", "Options P&L simulator")
    _render_editable_assumption_note()
    st.caption(
        "Simulate a single option using editable market inputs, model-based Greeks, implied volatility, "
        "time decay, rates, and broker commissions."
    )

    ticker = st.session_state.selected_ticker
    banner = st.session_state.pop("education_option_defaults_banner", None)
    if banner:
        st.info(banner)
    _render_chain_defaults_loader(ticker, "single_option")
    defaults = st.session_state.get("education_single_option_defaults", {})
    reference_chain = st.session_state.get("education_single_option_chain_full")

    col1, col2, col3 = st.columns(3)
    with col1:
        option_type = st.radio(
            "Option type",
            ["Call", "Put"],
            horizontal=True,
            index=0 if defaults.get("option_type", "Call") == "Call" else 1,
        )
        action = st.radio(
            "Action",
            ["Buy", "Sell"],
            horizontal=True,
            index=0 if str(defaults.get("action", "Buy")).strip().lower() != "sell" else 1,
        )
    reference_defaults = _render_single_option_reference_strike_selector(
        reference_chain,
        option_type,
        float(defaults.get("strike", 105.0)),
    )
    input_defaults = {**defaults, **reference_defaults}
    with col2:
        stock_price = st.number_input(
            "Current stock price",
            min_value=0.01,
            value=float(input_defaults.get("stock_price", 100.0)),
            step=1.0,
        )
        default_strike = _default_option_strike(option_type, stock_price)
        strike = st.number_input(
            "Strike",
            min_value=0.01,
            value=float(input_defaults.get("strike", default_strike)),
            step=1.0,
            key=f"single_option_strike_{option_type}_{input_defaults.get('strike', default_strike)}",
        )
    with col3:
        premium = st.number_input(
            "Entry premium per share",
            min_value=0.01,
            value=float(input_defaults.get("premium", 3.0)),
            step=0.25,
            key=f"single_option_premium_{option_type}_{input_defaults.get('strike', 105.0)}",
        )
        contracts = st.number_input("Contracts", min_value=1, value=1, step=1)

    greek_col1, greek_col2, greek_col3 = st.columns(3)
    with greek_col1:
        implied_volatility = st.number_input(
            "Implied volatility (%)",
            min_value=0.01,
            value=float(input_defaults.get("implied_volatility", 35.0)),
            step=1.0,
            help=_SIMULATOR_TOOLKIT["implied_volatility"],
            key=f"single_option_iv_{option_type}_{input_defaults.get('strike', 105.0)}",
        )
        days_to_expiration = st.number_input(
            "Days to expiration",
            min_value=0,
            value=30,
            step=1,
            help=_SIMULATOR_TOOLKIT["days_to_expiration"],
        )
    with greek_col2:
        scenario_days_elapsed = st.number_input(
            "Simulate after days elapsed",
            min_value=0,
            max_value=int(days_to_expiration),
            value=min(7, int(days_to_expiration)),
            step=1,
            help=_SIMULATOR_TOOLKIT["scenario_days_elapsed"],
        )
        volatility_change = st.number_input(
            "IV change for scenario (vol points)",
            value=0.0,
            step=1.0,
            help=_SIMULATOR_TOOLKIT["iv_change_vol_points"],
        )
    with greek_col3:
        valuation_model = st.selectbox(
            "Valuation model",
            ["European (Black-Scholes)", "American (binomial tree)"],
            help=_SIMULATOR_TOOLKIT["valuation_model"],
        )
        risk_free_rate = st.number_input(
            "Risk-free rate (%)",
            min_value=0.0,
            value=4.5,
            step=0.25,
            help=_SIMULATOR_TOOLKIT["risk_free_rate"],
        )
        dividend_yield = st.number_input(
            "Dividend yield (%)",
            min_value=0.0,
            value=0.0,
            step=0.25,
            help=_SIMULATOR_TOOLKIT["dividend_yield"],
        )

    scenario_iv_pct = implied_volatility + volatility_change
    st.caption(
        f"Scenario pricing uses **{_valuation_model_label(valuation_model)}**, **{scenario_iv_pct:.1f}% IV** "
        f"({implied_volatility:.1f}% base {'+' if volatility_change >= 0 else ''}{volatility_change:.1f} vol points) "
        f"with **{max(int(days_to_expiration) - int(scenario_days_elapsed), 0)}** days remaining."
    )

    fee_col1, fee_col2 = st.columns(2)
    with fee_col1:
        option_order_commission = st.number_input(
            "Option commission per order ($)",
            min_value=0.0,
            value=0.0,
            step=0.50,
            help=_SIMULATOR_TOOLKIT["option_order_commission"],
        )
    with fee_col2:
        option_contract_fee = st.number_input(
            "Per-contract fee ($)",
            min_value=0.0,
            value=0.65,
            step=0.05,
            help=_SIMULATOR_TOOLKIT["option_contract_fee"],
        )

    prices = _price_range(stock_price)
    remaining_days = max(int(days_to_expiration) - int(scenario_days_elapsed), 0)
    scenario_iv = max((implied_volatility + volatility_change) / 100, 0.0001)
    entry_iv = max(implied_volatility / 100, 0.0001)
    direction_sign = 1 if action == "Buy" else -1
    round_trip_commission = _option_round_trip_commission(int(contracts), option_order_commission, option_contract_fee)
    entry_model_value = _option_model_value(
        option_type,
        stock_price,
        strike,
        int(days_to_expiration),
        entry_iv,
        risk_free_rate / 100,
        dividend_yield / 100,
        valuation_model,
    )
    scenario_marks = [
        _option_scenario_mark(
            option_type,
            price,
            strike,
            remaining_days,
            scenario_iv,
            risk_free_rate / 100,
            dividend_yield / 100,
            valuation_model,
        )
        for price in prices
    ]
    pnl = [
        (mark - premium) * 100 * contracts * direction_sign - round_trip_commission for mark in scenario_marks
    ]
    return_basis = premium * 100 * int(contracts) + round_trip_commission
    frame = _payoff_frame(prices, pnl, stock_price, return_basis)
    multiplier = 100 * int(contracts)
    frame["Scenario value"] = [mark * multiplier for mark in scenario_marks]
    frame["Scenario mark per share"] = scenario_marks
    frame["Entry model value per share"] = entry_model_value
    frame["Entry cost"] = premium * multiplier
    frame["Commissions"] = round_trip_commission
    frame["Gross P&L before commissions"] = [
        (mark - premium) * multiplier * direction_sign for mark in scenario_marks
    ]
    frame["Breakdown Type"] = "option"
    frame["Position Action"] = action
    frame["Option type"] = option_type
    _render_interactive_payoff_chart(
        _line_chart(frame, "Underlying Price", "P&L", f"{action} {option_type} scenario payoff"),
        frame,
        key="option_pnl_selected_scenario",
    )

    break_even = strike + premium if option_type == "Call" else strike - premium
    max_loss = premium * 100 * contracts + round_trip_commission if action == "Buy" else "Undefined / strategy dependent"
    greeks = _option_model_greeks(
        option_type,
        stock_price,
        strike,
        days_to_expiration,
        implied_volatility / 100,
        risk_free_rate / 100,
        dividend_yield / 100,
        valuation_model,
    )
    _render_option_greeks(greeks, int(contracts), direction_sign)
    st.info(
        f"Expiration break-even before commissions: **\\${break_even:.2f}**. "
        f"Modeled max loss for bought options: **{_format_money_or_text(max_loss)}**. "
        f"Round-trip commission included: **\\${round_trip_commission:,.2f}**."
    )
    entry_model_gap = entry_model_value - premium
    if _premium_model_gap_is_material(premium, entry_model_value):
        immediate_mark = _option_scenario_mark(
            option_type,
            stock_price,
            strike,
            remaining_days,
            scenario_iv,
            risk_free_rate / 100,
            dividend_yield / 100,
            valuation_model,
        )
        immediate_pnl = (immediate_mark - premium) * 100 * contracts * direction_sign
        st.warning(
            "The entry premium is far from the model value implied by the current inputs. "
            f"Entry premium: **\\${premium:.2f}** vs. model value: **\\${entry_model_value:.2f}** "
            f"(gap **\\${entry_model_gap:+.2f}** per share). "
            "Scenario P&L uses the modeled mark minus the premium you entered, so an unrealistic premium "
            f"can show an immediate gross P&L of about **{_format_signed_money(immediate_pnl)}** even before the stock moves."
        )
    _render_option_variable_explanations()
    _finish_education_scroll(anchor_id)


def _strategy_payoff_lab() -> None:
    """Render combined stock and options payoff simulator for multi-leg strategies."""
    anchor_id = _render_education_simulator_title("Strategy payoff lab", "Strategy payoff lab")
    _render_editable_assumption_note()
    st.caption(
        "Preview net P&L for stocks, options, and combined positions. "
        "You are not limited to one option type: each row in the strategy table is one leg "
        "(Stock, Call, or Put). Green is profitable, yellow is near break-even, and red is loss."
    )

    ticker = st.session_state.selected_ticker
    _render_chain_defaults_loader(ticker, "strategy")
    st.session_state.setdefault("strategy_stock_price", 100.0)

    pending_template = st.session_state.pop("education_strategy_template_banner", None)
    if pending_template:
        st.info(
            f"Strategy template set to **{pending_template}** from **Market regime framework**. "
            "Adjust strikes and size below."
        )

    preset = st.selectbox(
        "Strategy template",
        _STRATEGY_PAYOFF_TEMPLATES,
        key="strategy_payoff_preset",
        help=_SIMULATOR_TOOLKIT["strategy_template"],
    )
    st.caption(_STRATEGY_TEMPLATE_HINTS.get(preset, ""))
    if preset in {"Bull call spread", "Bear put spread", "Long straddle", "Long call butterfly", "Iron butterfly"}:
        st.info(
            "This template is **options-only**. To add stock, choose **Custom**, **Covered call**, "
            "**Protective put**, or **Collar** — or add a **Stock** row in the table below (+ button)."
        )

    col1, col2, col3 = st.columns(3)
    with col1:
        stock_price = st.number_input(
            "Current / stock entry price",
            min_value=0.01,
            step=1.0,
            key="strategy_stock_price",
        )
    with col2:
        share_lot = st.number_input("Stock shares for stock-based templates", min_value=1, value=100, step=10)
    with col3:
        contract_lot = st.number_input("Option contracts for option templates", min_value=1, value=1, step=1)

    sim_col1, sim_col2, sim_col3 = st.columns(3)
    with sim_col1:
        simulation_mode = st.radio("Simulation mode", ["At expiration", "Before expiration / Greeks"], horizontal=True)
        days_to_expiration = st.number_input(
            "Days to expiration",
            min_value=0,
            value=30,
            step=1,
            key="strategy_dte",
            help=_SIMULATOR_TOOLKIT["days_to_expiration"],
        )
        st.caption(_SIMULATOR_TOOLKIT["simulation_mode"])
    with sim_col2:
        scenario_days_elapsed = st.number_input(
            "Simulate after days elapsed",
            min_value=0,
            max_value=int(days_to_expiration),
            value=min(7, int(days_to_expiration)),
            step=1,
            key="strategy_elapsed",
            help=_SIMULATOR_TOOLKIT["scenario_days_elapsed"],
        )
        volatility_change = st.number_input(
            "IV change for scenario (vol points)",
            value=0.0,
            step=1.0,
            key="strategy_iv_shift",
            help=_SIMULATOR_TOOLKIT["iv_change_vol_points"],
        )
    with sim_col3:
        risk_free_rate = st.number_input(
            "Risk-free rate (%)",
            min_value=0.0,
            value=4.5,
            step=0.25,
            key="strategy_rate",
            help=_SIMULATOR_TOOLKIT["risk_free_rate"],
        )
        dividend_yield = st.number_input(
            "Dividend yield (%)",
            min_value=0.0,
            value=0.0,
            step=0.25,
            key="strategy_dividend",
            help=_SIMULATOR_TOOLKIT["dividend_yield"],
        )
    if simulation_mode == "Before expiration / Greeks":
        remaining_preview = max(int(days_to_expiration) - int(scenario_days_elapsed), 0)
        valuation_model = st.selectbox(
            "Valuation model",
            ["European (Black-Scholes)", "American (binomial tree)"],
            key="strategy_valuation_model",
            help=_SIMULATOR_TOOLKIT["valuation_model"],
        )
        iv_note = (
            f"Each option leg uses **{_valuation_model_label(valuation_model)}**, its **IV %** plus "
            f"**{volatility_change:+.0f}** vol points at scenario time "
            f"with **{remaining_preview}** days remaining."
        )
        st.caption(iv_note)
    else:
        valuation_model = "Expiration intrinsic value"

    fee_col1, fee_col2, fee_col3, fee_col4 = st.columns(4)
    with fee_col1:
        stock_order_commission = st.number_input("Stock commission/order ($)", min_value=0.0, value=0.0, step=0.50)
    with fee_col2:
        stock_per_share_fee = st.number_input("Stock per-share fee ($)", min_value=0.0, value=0.0, step=0.005, format="%.4f")
    with fee_col3:
        option_order_commission = st.number_input(
            "Option commission/order ($)",
            min_value=0.0,
            value=0.0,
            step=0.50,
            help=_SIMULATOR_TOOLKIT["option_order_commission"],
        )
    with fee_col4:
        option_contract_fee = st.number_input(
            "Option per-contract fee ($)",
            min_value=0.0,
            value=0.65,
            step=0.05,
            help=_SIMULATOR_TOOLKIT["option_contract_fee"],
        )

    st.markdown("**Strategy legs**")
    st.caption(
        "One row = one position. For option contracts, set **Instrument** to Call or Put, "
        "set **Action** to Buy or Sell, and set **Qty** to the number of contracts. "
        "Use **+** to add more legs. Stock rows use **Qty** as share count."
    )
    custom_share_count = int(share_lot)
    custom_call_contracts = int(contract_lot)
    custom_put_contracts = int(contract_lot)
    if preset == "Custom":
        custom_col1, custom_col2, custom_col3 = st.columns(3)
        with custom_col1:
            custom_share_count = st.number_input(
                "Custom stock shares",
                min_value=0,
                value=int(share_lot),
                step=10,
                help="Number of shares in the Stock row. Set to 0 if you do not want stock.",
            )
        with custom_col2:
            custom_call_contracts = st.number_input(
                "Custom call contracts",
                min_value=0,
                value=int(contract_lot),
                step=1,
                help="Number of call option contracts in the Custom call row.",
            )
        with custom_col3:
            custom_put_contracts = st.number_input(
                "Custom put contracts",
                min_value=0,
                value=int(contract_lot),
                step=1,
                help="Number of put option contracts in the Custom put row.",
            )
        st.caption("These yellow Custom controls seed the Qty column below. In the table, Qty means contracts for Call/Put rows.")
    default_legs = _strategy_template_legs(preset, stock_price, int(share_lot), int(contract_lot))
    if preset == "Custom":
        default_legs = [
            leg
            for leg in _strategy_template_legs(
                preset,
                stock_price,
                int(custom_share_count),
                int(max(custom_call_contracts, custom_put_contracts, 1)),
            )
            if not (
                (leg["Instrument"] == "Stock" and int(custom_share_count) == 0)
                or (leg["Instrument"] == "Call" and int(custom_call_contracts) == 0)
                or (leg["Instrument"] == "Put" and int(custom_put_contracts) == 0)
            )
        ]
        for leg in default_legs:
            if leg["Instrument"] == "Call":
                leg["Quantity"] = int(custom_call_contracts)
            elif leg["Instrument"] == "Put":
                leg["Quantity"] = int(custom_put_contracts)
    st.markdown(
        """
<div class="sip-editable-table-note">
Editable yellow strategy table: change Instrument (Stock/Call/Put), Buy / Sell, Qty,
Strike, Premium, and IV %. Use the + row control to add more stock or option legs.
</div>
""",
        unsafe_allow_html=True,
    )
    edited_legs = st.data_editor(
        pd.DataFrame(default_legs),
        use_container_width=True,
        hide_index=True,
        num_rows="dynamic",
        column_config={
            "Instrument": st.column_config.SelectboxColumn(
                "Instrument",
                options=["Stock", "Call", "Put"],
                required=True,
                help="Choose Stock for shares, Call for call contracts, or Put for put contracts.",
            ),
            "Action": st.column_config.SelectboxColumn(
                "Buy / Sell",
                options=["Buy", "Sell"],
                required=True,
                help="Buy means long the shares/contracts. Sell means short the shares/contracts.",
            ),
            "Quantity": st.column_config.NumberColumn(
                "Qty (shares/contracts)",
                min_value=0,
                step=1,
                required=True,
                help="For Stock rows, quantity is shares. For Call or Put rows, quantity is contracts.",
            ),
            "Strike": st.column_config.NumberColumn(
                "Strike (options)",
                min_value=0.0,
                step=1.0,
                help="Option strike price. Stock rows can leave this at 0.",
            ),
            "Premium": st.column_config.NumberColumn(
                "Premium/contract share",
                min_value=0.0,
                step=0.25,
                help="Option premium per share. A 3.00 premium equals $300 per standard contract.",
            ),
            "IV %": st.column_config.NumberColumn(
                "IV % (options)",
                min_value=0.01,
                step=1.0,
                help="Implied volatility for this option leg.",
            ),
        },
        key=f"strategy_legs_{preset}_{stock_price}_{share_lot}_{contract_lot}_{simulation_mode}",
    )
    st.caption(
        "Example: to buy 2 call contracts, use Instrument = Call, Buy / Sell = Buy, "
        "Qty = 2, then enter Strike, Premium, and IV %. Net payoff sums every row in the table."
    )

    valid_legs = _normalize_strategy_legs(edited_legs)
    if not valid_legs:
        st.warning("Add at least one stock or option leg to run the strategy simulation.")
        return

    prices = _price_range(stock_price)
    model_inputs = {
        "simulation_mode": simulation_mode,
        "days_to_expiration": int(days_to_expiration),
        "remaining_days": max(int(days_to_expiration) - int(scenario_days_elapsed), 0),
        "volatility_change": float(volatility_change),
        "valuation_model": valuation_model,
        "risk_free_rate": risk_free_rate / 100,
        "dividend_yield": dividend_yield / 100,
        "stock_order_commission": float(stock_order_commission),
        "stock_per_share_fee": float(stock_per_share_fee),
        "option_order_commission": float(option_order_commission),
        "option_contract_fee": float(option_contract_fee),
    }
    model_inputs["return_basis"] = _strategy_return_basis(valid_legs, stock_price, model_inputs)
    frame = _strategy_payoff_frame(prices, valid_legs, stock_price, model_inputs)
    _render_interactive_payoff_chart(
        _strategy_payoff_chart(frame, preset),
        frame,
        key=f"strategy_pnl_selected_scenario_{preset}_{simulation_mode}",
    )
    _render_strategy_table(valid_legs, stock_price, model_inputs)
    _render_strategy_option_pricing_notes(valid_legs, stock_price, model_inputs)
    _render_strategy_greeks(valid_legs, stock_price, model_inputs)

    with st.expander("How to read this strategy", expanded=True):
        st.markdown(_strategy_teaching_note(preset))
        _render_option_variable_explanations()
    _finish_education_scroll(anchor_id)


def _market_scenario_lab() -> None:
    """Render rule-driven scenario explanations."""
    anchor_id = _render_education_simulator_title("Market scenario lab", "Market scenario lab")
    regime = st.selectbox("Market regime", ["Bullish", "Bearish", "Sideways", "High volatility"])
    instrument = st.selectbox("Instrument focus", ["Stocks", "Options", "Stocks and Options"])
    matching_rules = filter_rules(regime, instrument)
    st.caption("Scenario guidance is loaded from the local education rules file.")

    if not matching_rules:
        st.info("No matching local rule yet. Add one to `data/education_rules.json` to enrich this scenario.")
        _finish_education_scroll(anchor_id)
        return

    for rule in matching_rules:
        st.markdown(f"**{rule.get('title', 'Rule')}**")
        st.write(rule.get("lesson", ""))
        st.caption(rule.get("example", ""))
        st.warning(rule.get("risk_note", "Risk management is required."))
    _finish_education_scroll(anchor_id)


def _price_range(anchor_price: float) -> list[float]:
    """Return a +/- 30% price range around an anchor."""
    start = anchor_price * 0.7
    stop = anchor_price * 1.3
    step = (stop - start) / 60
    return [round(start + step * index, 2) for index in range(61)]


def _payoff_frame(prices: list[float], pnl: list[float], anchor_price: float, return_basis: float) -> pd.DataFrame:
    """Return a payoff frame with price and percentage move scenarios."""
    return pd.DataFrame(
        {
            "Underlying Price": prices,
            "Underlying Change %": [round(((price / anchor_price) - 1) * 100, 2) for price in prices],
            "P&L": pnl,
            "P&L %": [_pnl_percent(value, return_basis) for value in pnl],
        }
    )


def _render_chain_defaults_loader(ticker: str, context: str) -> None:
    """Render on-demand Alpha Vantage option-chain reference controls."""
    with st.expander("Use Alpha Vantage historical options as editable reference", expanded=False):
        st.caption(
            "Loads the nearest available chain snapshot. The values seed or inform the simulator, "
            "but you can still edit strikes, premiums, implied volatility, and commissions."
        )
        contract_type = st.radio(
            "Reference contract type",
            ["Call", "Put"],
            horizontal=True,
            key=f"{context}_reference_contract_type",
        )
        if st.button("Load option-chain reference", key=f"{context}_load_chain"):
            chain = get_options_chain(ticker)
            if chain.empty:
                st.warning(chain.attrs.get("error", f"No option-chain reference was available for {ticker}."))
            else:
                quote = get_quote_summary(ticker)
                defaults, reference = _option_defaults_from_chain(chain, contract_type, float(quote["price"]))
                defaults["stock_price"] = float(quote["price"])
                if context == "single_option":
                    st.session_state["education_single_option_defaults"] = defaults
                    st.session_state["education_single_option_chain_full"] = chain
                else:
                    st.session_state[f"education_{context}_chain_full"] = chain
                st.session_state[f"education_{context}_chain_reference"] = reference
                st.success(f"Loaded {contract_type.lower()} reference from {chain.attrs.get('source', 'options chain')}.")
                st.rerun()

        reference = st.session_state.get(f"education_{context}_chain_reference")
        if reference is not None and not reference.empty:
            st.caption("Nearest reference contracts from the latest loaded chain:")
            st.dataframe(reference, use_container_width=True, hide_index=True)


def _render_single_option_reference_strike_selector(
    chain: pd.DataFrame | None,
    option_type: str,
    default_strike: float,
) -> dict:
    """Render real-chain strike selector and return the matching market defaults."""
    if chain is None or chain.empty:
        return {}

    bid_col = f"{option_type} Bid"
    ask_col = f"{option_type} Ask"
    if bid_col not in chain.columns or ask_col not in chain.columns:
        return {}

    usable_chain = chain.copy()
    usable_chain = usable_chain[pd.to_numeric(usable_chain["Strike"], errors="coerce").notna()]
    usable_chain = usable_chain[
        (pd.to_numeric(usable_chain[bid_col], errors="coerce").fillna(0) > 0)
        | (pd.to_numeric(usable_chain[ask_col], errors="coerce").fillna(0) > 0)
    ]
    if usable_chain.empty:
        return {}

    strikes = sorted(float(strike) for strike in usable_chain["Strike"].dropna().unique())
    default_index = min(range(len(strikes)), key=lambda index: abs(strikes[index] - default_strike))
    selected_strike = st.selectbox(
        "Reference strike from loaded chain",
        strikes,
        index=default_index,
        format_func=lambda value: f"{value:.2f}",
        key=f"single_option_reference_strike_{option_type}",
        help="When real data is loaded, changing this strike updates premium to the bid/ask midpoint and IV to the matching contract.",
    )
    selected_defaults = _option_defaults_for_strike(usable_chain, option_type, float(selected_strike))
    if selected_defaults:
        st.caption(
            f"Using real-chain midpoint for {option_type.lower()} strike {selected_defaults['strike']:.2f}: "
            f"premium {selected_defaults['premium']:.2f}, IV {selected_defaults['implied_volatility']:.2f}%."
        )
    return selected_defaults


def _option_defaults_from_chain(chain: pd.DataFrame, option_type: str, stock_price: float) -> tuple[dict, pd.DataFrame]:
    """Return editable simulator defaults from the nearest option-chain contract."""
    frame = chain.copy()
    frame["Distance"] = (frame["Strike"] - stock_price).abs()
    reference_cols = ["Strike", "Call Bid", "Call Ask", "Put Bid", "Put Ask", "IV", "Delta"]
    reference = frame.sort_values("Distance").head(7)[[col for col in reference_cols if col in frame.columns]].copy()
    row = frame.sort_values("Distance").iloc[0]
    defaults = _option_defaults_from_chain_row(row, option_type)
    return (defaults, reference)


def _option_defaults_for_strike(chain: pd.DataFrame, option_type: str, strike: float) -> dict:
    """Return option defaults for the closest available strike in a loaded chain."""
    frame = chain.copy()
    frame["Distance"] = (frame["Strike"] - strike).abs()
    row = frame.sort_values("Distance").iloc[0]
    return _option_defaults_from_chain_row(row, option_type)


def _option_defaults_from_chain_row(row: pd.Series, option_type: str) -> dict:
    """Return premium and IV defaults from one option-chain row."""
    bid_col = f"{option_type} Bid"
    ask_col = f"{option_type} Ask"
    bid = _safe_float(row.get(bid_col), 0.0)
    ask = _safe_float(row.get(ask_col), 0.0)
    premium = (bid + ask) / 2 if bid > 0 and ask > 0 else max(bid, ask, 0.01)
    iv = _safe_float(row.get("IV"), 0.35)
    iv_percent = iv * 100 if iv <= 3 else iv
    return {
        "option_type": option_type,
        "strike": float(row["Strike"]),
        "premium": round(premium, 2),
        "implied_volatility": round(iv_percent, 2),
    }


def _stock_round_trip_commission(shares: int, order_commission: float, per_share_fee: float) -> float:
    """Return estimated stock entry plus exit commission."""
    return 2 * (float(order_commission) + shares * float(per_share_fee))


def _option_round_trip_commission(contracts: int, order_commission: float, per_contract_fee: float) -> float:
    """Return estimated option entry plus exit commission."""
    return 2 * (float(order_commission) + contracts * float(per_contract_fee))


def _pnl_percent(pnl: float, return_basis: float) -> float:
    """Return P&L as a percentage of the estimated capital basis."""
    if return_basis <= 0:
        return 0.0
    return round((float(pnl) / return_basis) * 100, 2)


def _valuation_model_label(valuation_model: str) -> str:
    """Return a short, user-facing option valuation model label."""
    return "American binomial" if valuation_model.startswith("American") else "European Black-Scholes"


def _option_model_value(
    option_type: str,
    stock_price: float,
    strike: float,
    days_to_expiration: int,
    volatility: float,
    risk_free_rate: float,
    dividend_yield: float,
    valuation_model: str = "European (Black-Scholes)",
) -> float:
    """Return model-based option value, falling back to intrinsic value at expiration."""
    if days_to_expiration <= 0 or volatility <= 0:
        return max(stock_price - strike, 0) if option_type == "Call" else max(strike - stock_price, 0)
    if valuation_model.startswith("American"):
        return _american_binomial_option_value(
            option_type,
            stock_price,
            strike,
            days_to_expiration,
            volatility,
            risk_free_rate,
            dividend_yield,
        )

    t = days_to_expiration / 365
    d1, d2 = _black_scholes_d1_d2(stock_price, strike, t, volatility, risk_free_rate, dividend_yield)
    discounted_stock = stock_price * math.exp(-dividend_yield * t)
    discounted_strike = strike * math.exp(-risk_free_rate * t)
    if option_type == "Call":
        return discounted_stock * _norm_cdf(d1) - discounted_strike * _norm_cdf(d2)
    return discounted_strike * _norm_cdf(-d2) - discounted_stock * _norm_cdf(-d1)


def _american_binomial_option_value(
    option_type: str,
    stock_price: float,
    strike: float,
    days_to_expiration: int,
    volatility: float,
    risk_free_rate: float,
    dividend_yield: float,
) -> float:
    """Return American option value using a Cox-Ross-Rubinstein binomial tree."""
    if days_to_expiration <= 0 or volatility <= 0:
        return max(stock_price - strike, 0) if option_type == "Call" else max(strike - stock_price, 0)

    steps = max(25, min(200, int(days_to_expiration) * 2))
    total_time = days_to_expiration / 365
    dt = total_time / steps
    up = math.exp(volatility * math.sqrt(dt))
    down = 1 / up
    discount = math.exp(-risk_free_rate * dt)
    growth = math.exp((risk_free_rate - dividend_yield) * dt)
    probability = (growth - down) / (up - down)
    probability = min(max(probability, 0.0), 1.0)

    values = []
    for node in range(steps + 1):
        node_price = stock_price * (up**node) * (down ** (steps - node))
        values.append(_option_intrinsic_value(option_type, node_price, strike))

    for step in range(steps - 1, -1, -1):
        for node in range(step + 1):
            node_price = stock_price * (up**node) * (down ** (step - node))
            continuation_value = discount * (probability * values[node + 1] + (1 - probability) * values[node])
            exercise_value = _option_intrinsic_value(option_type, node_price, strike)
            values[node] = max(continuation_value, exercise_value)

    return values[0]


def _option_intrinsic_value(option_type: str, stock_price: float, strike: float) -> float:
    """Return intrinsic value for one option share."""
    return max(stock_price - strike, 0) if option_type == "Call" else max(strike - stock_price, 0)


def _option_scenario_mark(
    option_type: str,
    stock_price: float,
    strike: float,
    remaining_days: int,
    scenario_iv: float,
    risk_free_rate: float,
    dividend_yield: float,
    valuation_model: str,
) -> float:
    """Return the modeled option mark used for scenario P&L."""
    if remaining_days <= 0:
        return max(_option_intrinsic_value(option_type, stock_price, strike), 0.0)
    return max(
        _option_model_value(
            option_type,
            stock_price,
            strike,
            remaining_days,
            scenario_iv,
            risk_free_rate,
            dividend_yield,
            valuation_model,
        ),
        0.0,
    )


def _default_option_strike(option_type: str, stock_price: float) -> float:
    """Return a sensible default strike for call vs put examples."""
    multiplier = 1.05 if option_type == "Call" else 0.95
    return round(stock_price * multiplier, 2)


def _option_model_greeks(
    option_type: str,
    stock_price: float,
    strike: float,
    days_to_expiration: int,
    volatility: float,
    risk_free_rate: float,
    dividend_yield: float,
    valuation_model: str = "European (Black-Scholes)",
) -> dict:
    """Return option Greeks for the selected valuation model."""
    if not valuation_model.startswith("American"):
        return _black_scholes_greeks(
            option_type,
            stock_price,
            strike,
            days_to_expiration,
            volatility,
            risk_free_rate,
            dividend_yield,
        )
    return _finite_difference_greeks(
        option_type,
        stock_price,
        strike,
        days_to_expiration,
        volatility,
        risk_free_rate,
        dividend_yield,
        valuation_model,
    )


def _finite_difference_greeks(
    option_type: str,
    stock_price: float,
    strike: float,
    days_to_expiration: int,
    volatility: float,
    risk_free_rate: float,
    dividend_yield: float,
    valuation_model: str,
) -> dict:
    """Estimate Greeks numerically for models without closed-form Greeks."""
    base_value = _option_model_value(
        option_type,
        stock_price,
        strike,
        days_to_expiration,
        volatility,
        risk_free_rate,
        dividend_yield,
        valuation_model,
    )
    price_step = max(stock_price * 0.01, 0.01)
    up_value = _option_model_value(
        option_type,
        stock_price + price_step,
        strike,
        days_to_expiration,
        volatility,
        risk_free_rate,
        dividend_yield,
        valuation_model,
    )
    down_value = _option_model_value(
        option_type,
        max(stock_price - price_step, 0.01),
        strike,
        days_to_expiration,
        volatility,
        risk_free_rate,
        dividend_yield,
        valuation_model,
    )
    delta = (up_value - down_value) / (2 * price_step)
    gamma = (up_value - 2 * base_value + down_value) / (price_step**2)

    vol_step = 0.01
    vega = (
        _option_model_value(
            option_type,
            stock_price,
            strike,
            days_to_expiration,
            volatility + vol_step,
            risk_free_rate,
            dividend_yield,
            valuation_model,
        )
        - _option_model_value(
            option_type,
            stock_price,
            strike,
            days_to_expiration,
            max(volatility - vol_step, 0.0001),
            risk_free_rate,
            dividend_yield,
            valuation_model,
        )
    ) / 2

    rate_step = 0.01
    rho = (
        _option_model_value(
            option_type,
            stock_price,
            strike,
            days_to_expiration,
            volatility,
            risk_free_rate + rate_step,
            dividend_yield,
            valuation_model,
        )
        - _option_model_value(
            option_type,
            stock_price,
            strike,
            days_to_expiration,
            volatility,
            risk_free_rate - rate_step,
            dividend_yield,
            valuation_model,
        )
    ) / 2

    theta = _option_model_value(
        option_type,
        stock_price,
        strike,
        max(days_to_expiration - 1, 0),
        volatility,
        risk_free_rate,
        dividend_yield,
        valuation_model,
    ) - base_value
    return {"Delta": delta, "Gamma": gamma, "Theta": theta, "Vega": vega, "Rho": rho}


def _black_scholes_greeks(
    option_type: str,
    stock_price: float,
    strike: float,
    days_to_expiration: int,
    volatility: float,
    risk_free_rate: float,
    dividend_yield: float,
) -> dict:
    """Return Black-Scholes Greeks per one option contract share."""
    if days_to_expiration <= 0 or volatility <= 0:
        intrinsic_delta = 1.0 if option_type == "Call" and stock_price > strike else -1.0 if option_type == "Put" and stock_price < strike else 0.0
        return {"Delta": intrinsic_delta, "Gamma": 0.0, "Theta": 0.0, "Vega": 0.0, "Rho": 0.0}

    t = days_to_expiration / 365
    d1, d2 = _black_scholes_d1_d2(stock_price, strike, t, volatility, risk_free_rate, dividend_yield)
    pdf_d1 = _norm_pdf(d1)
    discount_dividend = math.exp(-dividend_yield * t)
    discount_rate = math.exp(-risk_free_rate * t)
    if option_type == "Call":
        delta = discount_dividend * _norm_cdf(d1)
        theta = (
            -(stock_price * discount_dividend * pdf_d1 * volatility) / (2 * math.sqrt(t))
            - risk_free_rate * strike * discount_rate * _norm_cdf(d2)
            + dividend_yield * stock_price * discount_dividend * _norm_cdf(d1)
        ) / 365
        rho = strike * t * discount_rate * _norm_cdf(d2) / 100
    else:
        delta = discount_dividend * (_norm_cdf(d1) - 1)
        theta = (
            -(stock_price * discount_dividend * pdf_d1 * volatility) / (2 * math.sqrt(t))
            + risk_free_rate * strike * discount_rate * _norm_cdf(-d2)
            - dividend_yield * stock_price * discount_dividend * _norm_cdf(-d1)
        ) / 365
        rho = -strike * t * discount_rate * _norm_cdf(-d2) / 100
    gamma = discount_dividend * pdf_d1 / (stock_price * volatility * math.sqrt(t))
    vega = stock_price * discount_dividend * pdf_d1 * math.sqrt(t) / 100
    return {"Delta": delta, "Gamma": gamma, "Theta": theta, "Vega": vega, "Rho": rho}


def _black_scholes_d1_d2(
    stock_price: float,
    strike: float,
    t: float,
    volatility: float,
    risk_free_rate: float,
    dividend_yield: float,
) -> tuple[float, float]:
    """Return Black-Scholes d1 and d2 terms."""
    d1 = (
        math.log(stock_price / strike)
        + (risk_free_rate - dividend_yield + 0.5 * volatility**2) * t
    ) / (volatility * math.sqrt(t))
    d2 = d1 - volatility * math.sqrt(t)
    return d1, d2


def _norm_cdf(value: float) -> float:
    """Return standard normal cumulative probability."""
    return 0.5 * (1 + math.erf(value / math.sqrt(2)))


def _norm_pdf(value: float) -> float:
    """Return standard normal probability density."""
    return math.exp(-0.5 * value**2) / math.sqrt(2 * math.pi)


def _render_option_greeks(greeks: dict, contracts: int, direction_sign: int) -> None:
    """Render contract-adjusted Greeks for the single-leg option simulator."""
    multiplier = contracts * 100 * direction_sign
    cols = st.columns(5)
    greek_specs = [
        ("Delta", greeks["Delta"] * multiplier, "Approx. $ change for a $1 stock move."),
        ("Gamma", greeks["Gamma"] * multiplier, "Approx. delta change for a $1 stock move."),
        ("Theta/day", greeks["Theta"] * multiplier, "Approx. daily time decay, all else equal."),
        ("Vega/vol pt", greeks["Vega"] * multiplier, "Approx. $ change for a 1-point IV move."),
        ("Rho/rate pt", greeks["Rho"] * multiplier, "Approx. $ change for a 1-point rate move."),
    ]
    for col, (label, value, help_text) in zip(cols, greek_specs):
        with col:
            st.metric(label, f"{value:+.2f}", help=help_text)


def _premium_model_gap_is_material(premium: float, model_value: float) -> bool:
    """Return True when entered premium is far from the model-implied value."""
    return abs(model_value - premium) > max(0.25, premium * 0.25)


def _option_leg_entry_model_value(leg: dict, stock_entry_price: float, model_inputs: dict) -> float:
    """Return the model value for one option leg at entry conditions."""
    return _option_model_value(
        leg["Instrument"],
        stock_entry_price,
        float(leg["Strike"]),
        int(model_inputs.get("days_to_expiration", 0)),
        max(float(leg.get("IV %", 35.0)) / 100, 0.0001),
        float(model_inputs.get("risk_free_rate", 0.0)),
        float(model_inputs.get("dividend_yield", 0.0)),
        str(model_inputs.get("valuation_model", "European (Black-Scholes)")),
    )


def _option_leg_pricing_diagnostics(leg: dict, stock_entry_price: float, model_inputs: dict) -> dict:
    """Return pricing diagnostics for one option leg at the current entry assumptions."""
    premium = float(leg["Premium"])
    entry_model = _option_leg_entry_model_value(leg, stock_entry_price, model_inputs)
    gap = premium - entry_model
    quantity = int(leg["Quantity"])
    direction_sign = 1 if leg["Action"] == "Buy" else -1
    simulation_mode = str(model_inputs.get("simulation_mode", "At expiration"))
    remaining_days = int(model_inputs.get("remaining_days", 0))

    if simulation_mode == "Before expiration / Greeks":
        scenario_mark = _option_scenario_mark(
            leg["Instrument"],
            stock_entry_price,
            float(leg["Strike"]),
            remaining_days,
            max(
                (float(leg.get("IV %", 35.0)) + float(model_inputs.get("volatility_change", 0.0))) / 100,
                0.0001,
            ),
            float(model_inputs.get("risk_free_rate", 0.0)),
            float(model_inputs.get("dividend_yield", 0.0)),
            str(model_inputs.get("valuation_model", "European (Black-Scholes)")),
        )
        immediate_gross_pnl = (scenario_mark - premium) * 100 * quantity * direction_sign
    else:
        scenario_mark = _option_intrinsic_value(leg["Instrument"], stock_entry_price, float(leg["Strike"]))
        immediate_gross_pnl = (scenario_mark - premium) * 100 * quantity * direction_sign

    return {
        "leg": f"{leg['Action']} {quantity} {leg['Instrument']} {float(leg['Strike']):g}",
        "instrument": leg["Instrument"],
        "action": leg["Action"],
        "quantity": quantity,
        "strike": float(leg["Strike"]),
        "premium_per_share": premium,
        "entry_model_per_share": entry_model,
        "pricing_gap_per_share": gap,
        "pricing_gap_pct": round((gap / premium) * 100, 1) if premium > 0 else 0.0,
        "scenario_mark_per_share": scenario_mark,
        "immediate_gross_pnl": immediate_gross_pnl,
        "material_gap": _premium_model_gap_is_material(premium, entry_model),
    }


def _render_strategy_option_pricing_notes(legs: list[dict], stock_entry_price: float, model_inputs: dict) -> None:
    """Explain how option premiums compare to model values for each strategy leg."""
    option_legs = [leg for leg in legs if leg["Instrument"] in {"Call", "Put"}]
    if not option_legs:
        return

    diagnostics = [_option_leg_pricing_diagnostics(leg, stock_entry_price, model_inputs) for leg in option_legs]
    material_gaps = [item for item in diagnostics if item["material_gap"]]
    simulation_mode = str(model_inputs.get("simulation_mode", "At expiration"))
    remaining_days = int(model_inputs.get("remaining_days", 0))
    valuation_label = _valuation_model_label(str(model_inputs.get("valuation_model", "European (Black-Scholes)")))

    with st.expander("Option pricing vs model (per leg)", expanded=bool(material_gaps)):
        if simulation_mode == "Before expiration / Greeks":
            st.markdown(
                f"""
**How this strategy is priced**

- **Valuation model:** {valuation_label}
- **Scenario timing:** {int(model_inputs.get('days_to_expiration', 0))} days to expiration, simulating after
  **{int(model_inputs.get('days_to_expiration', 0)) - remaining_days}** day(s) elapsed → **{remaining_days}** days remaining
- **Scenario option mark:** modeled option value at each underlying price using IV, rates, dividend yield, and time remaining
- **Leg P&L formula:** `(scenario mark - premium entered) × 100 × contracts × direction`, then subtract leg commissions
- **Important:** premiums are **not** auto-adjusted to the model. If a leg premium is far from the model, that leg can show an immediate gain or loss even before the stock moves.
"""
            )
        else:
            st.markdown(
                """
**How this strategy is priced**

- **Simulation mode:** At expiration
- **Scenario option mark:** intrinsic value only (`max(stock - strike, 0)` for calls, `max(strike - stock, 0)` for puts)
- **Leg P&L formula:** `(intrinsic value at scenario price - premium entered) × 100 × contracts × direction`, then subtract leg commissions
- **Important:** before expiration, time value and IV still matter in the real market. Use **Before expiration / Greeks** to test those effects.
"""
            )

        pricing_rows = []
        for item in diagnostics:
            action_note = "paid" if item["action"] == "Buy" else "received"
            gap_note = "aligned" if abs(item["pricing_gap_per_share"]) <= max(0.05, item["premium_per_share"] * 0.05) else (
                "above model" if item["pricing_gap_per_share"] > 0 else "below model"
            )
            pricing_rows.append(
                {
                    "Leg": item["leg"],
                    "Premium/share": f"${item['premium_per_share']:.2f}",
                    "Model at entry/share": f"${item['entry_model_per_share']:.2f}",
                    "Gap (premium - model)": f"${item['pricing_gap_per_share']:+.2f}",
                    "Gap %": f"{item['pricing_gap_pct']:+.1f}%",
                    "Mark at entry price/share": f"${item['scenario_mark_per_share']:.2f}",
                    f"Immediate gross P&L ({action_note})": _format_signed_money(item["immediate_gross_pnl"]),
                    "Premium vs model": gap_note,
                }
            )
        st.dataframe(pd.DataFrame(pricing_rows), use_container_width=True, hide_index=True)

        total_immediate_gross = sum(item["immediate_gross_pnl"] for item in diagnostics)
        st.caption(
            "Immediate gross P&L sums every option leg at the current stock entry price, **before** commissions and "
            "before any underlying move in the chart. "
            f"Current total: **{_format_signed_money(total_immediate_gross)}**."
        )

        if material_gaps:
            st.warning(
                "One or more option legs have premiums far from the model-implied value. "
                "Review the table above before trusting the payoff chart."
            )
            for item in material_gaps:
                if item["action"] == "Buy":
                    if item["pricing_gap_per_share"] > 0:
                        detail = (
                            f"You entered **${item['premium_per_share']:.2f}**, but the model says about "
                            f"**${item['entry_model_per_share']:.2f}**. As a buyer you are modeled as overpaying by "
                            f"**${item['pricing_gap_per_share']:.2f}** per share."
                        )
                    else:
                        detail = (
                            f"You entered **${item['premium_per_share']:.2f}**, but the model says about "
                            f"**${item['entry_model_per_share']:.2f}**. As a buyer you are modeled as getting a "
                            f"better-than-model entry by **${abs(item['pricing_gap_per_share']):.2f}** per share."
                        )
                elif item["pricing_gap_per_share"] > 0:
                    detail = (
                        f"You entered **${item['premium_per_share']:.2f}** received, but the model says about "
                        f"**${item['entry_model_per_share']:.2f}**. As a seller you are modeled as collecting more "
                        f"premium than the model by **${item['pricing_gap_per_share']:.2f}** per share."
                    )
                else:
                    detail = (
                        f"You entered **${item['premium_per_share']:.2f}** received, but the model says about "
                        f"**${item['entry_model_per_share']:.2f}**. As a seller you are modeled as collecting less "
                        f"premium than the model by **${abs(item['pricing_gap_per_share']):.2f}** per share."
                    )
                st.markdown(_escape_markdown_math(f"- **{item['leg']}:** {detail}"))
        else:
            st.success("All option-leg premiums are reasonably close to the model values implied by strike, IV, DTE, and rates.")

        st.caption(
            "Tip: load an Alpha Vantage option-chain reference above, then edit strikes, premiums, and IV % in the "
            "strategy table to align each leg with a realistic market snapshot."
        )


def _render_strategy_greeks(legs: list[dict], stock_price: float, model_inputs: dict) -> None:
    """Render aggregate Greeks for option legs in a strategy."""
    totals = {"Delta": 0.0, "Gamma": 0.0, "Theta": 0.0, "Vega": 0.0, "Rho": 0.0}
    has_options = False
    for leg in legs:
        if leg["Instrument"] == "Stock":
            totals["Delta"] += (1 if leg["Action"] == "Buy" else -1) * int(leg["Quantity"])
            continue
        has_options = True
        direction_sign = 1 if leg["Action"] == "Buy" else -1
        greeks = _option_model_greeks(
            leg["Instrument"],
            stock_price,
            float(leg["Strike"]),
            int(model_inputs.get("days_to_expiration", 30)),
            max(float(leg.get("IV %", 35.0)) / 100, 0.0001),
            float(model_inputs.get("risk_free_rate", 0.0)),
            float(model_inputs.get("dividend_yield", 0.0)),
            str(model_inputs.get("valuation_model", "European (Black-Scholes)")),
        )
        for greek, value in greeks.items():
            totals[greek] += value * int(leg["Quantity"]) * 100 * direction_sign

    if not has_options and totals["Delta"] == 0:
        return
    st.markdown("**Approximate aggregate Greeks at current price**")
    cols = st.columns(5)
    for col, label in zip(cols, ["Delta", "Gamma", "Theta", "Vega", "Rho"]):
        suffix = "/day" if label == "Theta" else "/vol pt" if label == "Vega" else "/rate pt" if label == "Rho" else ""
        with col:
            st.metric(f"{label}{suffix}", f"{totals[label]:+.2f}")


def _render_option_variable_explanations() -> None:
    """Explain option variables and their P&L implications."""
    st.markdown(
        """
**Variable definitions and implications**

**Delta:** Shows how much the option price is expected to change for a 1 dollar move in the stock, before contract size. A call with delta `+0.50` should gain about 0.50 per share if the stock rises 1 dollar. Since one contract usually controls 100 shares, that is about 50 dollars per contract. Put deltas are usually negative, so they generally gain when the stock falls. Delta is not fixed; it changes as price, time, and IV change.

**Gamma:** Shows how quickly delta changes when the stock moves. High gamma means the option's directional exposure can change fast. This can help option buyers when the stock moves strongly in their favor, because delta accelerates. It can hurt short-option sellers because losses can speed up as the stock moves against them. Gamma is usually highest for at-the-money options near expiration.

**Theta:** Estimates daily time decay, all else equal. Long options usually have negative theta because time passing removes extrinsic value. Short options usually have positive theta because the seller benefits as time value decays. Theta is not a guaranteed daily amount; it changes with price, IV, and time remaining, and it often accelerates close to expiration.

**Vega:** Shows how much the option value changes for a 1 volatility-point move in implied volatility. Example: if vega is `0.08`, a move from 35% IV to 36% IV adds roughly 0.08 per share, or about 8 dollars per contract. Long options usually benefit when IV rises and lose when IV falls. Short options usually benefit when IV falls but can lose when IV spikes.

**Rho:** Shows sensitivity to a 1 percentage-point move in interest rates. It is usually less important than delta, gamma, theta, or vega for short-dated stock options. It can matter more for long-dated options, high-rate environments, or strategies with many contracts.

**Implied volatility (IV):** The market's embedded expectation of future movement. Higher IV usually makes both calls and puts more expensive because the market is pricing a wider range of possible outcomes. A trader can be right on direction and still lose if IV drops enough after entry, especially after earnings or other scheduled events.

**Valuation model:** European Black-Scholes assumes the option can only be exercised at expiration. American binomial allows early exercise before expiration. U.S. listed equity options are usually American-style, so the American model can be useful for dividend stocks, deep in-the-money puts, short calls near ex-dividend dates, and contracts with very little extrinsic value. The model is still an estimate, not a broker quote.

**IV change (vol points):** Adds or subtracts percentage points from the base IV for the scenario. This is not a relative percentage change. Example: 35% IV plus 5 vol points becomes 40% IV. Use positive values such as +5 or +10 to test a volatility spike. Use negative values such as -5 or -10 to test IV crush after earnings or another event. Set it to 0 if you want the scenario to keep IV unchanged.

**Days to expiration:** The total time left until the contract expires. More time usually means more extrinsic value because the stock has more opportunity to move. Less time usually means less extrinsic value and more sensitivity to whether the option is in, at, or out of the money.

**Simulate after days elapsed:** Moves the scenario forward in time before calculating the payoff. Example: if days to expiration is 30 and days elapsed is 7, the scenario is priced with 23 days left. This lets you test the combined effect of stock movement, time decay, and IV change before expiration.

**Entry premium:** The price paid or received per option share when entering the trade. Since one standard contract controls 100 shares, a 3.00 premium equals 300 dollars per contract before commissions. Buyers pay the premium; sellers receive it but take on obligation risk.

**Strike:** The price where the option begins to have intrinsic value at expiration. A call has intrinsic value when the stock is above the strike. A put has intrinsic value when the stock is below the strike. The distance between stock price and strike affects delta, premium, and probability of finishing in the money.

**Break-even:** The approximate stock price at expiration where the option trade starts to make money before commissions. For a bought call, break-even is strike plus premium. For a bought put, break-even is strike minus premium. Before expiration, break-even is less exact because IV and time value still affect the option price.

**Commissions:** Broker commissions and per-contract fees reduce every strategy's net P&L. They matter more for multi-leg spreads, butterflies, and small premium trades.
"""
    )


def _format_money_or_text(value: object) -> str:
    """Format numeric money values while preserving text descriptions."""
    return f"\\${float(value):,.2f}" if isinstance(value, (int, float)) else str(value)


def _strategy_template_legs(preset: str, stock_price: float, shares: int, contracts: int) -> list[dict]:
    """Return editable strategy legs for common stock/options structures."""
    low = round(stock_price * 0.9, 2)
    lower_mid = round(stock_price * 0.95, 2)
    at_the_money = round(stock_price, 2)
    upper_mid = round(stock_price * 1.05, 2)
    high = round(stock_price * 1.1, 2)

    templates = {
        "Covered call": [
            _stock_leg("Buy", shares),
            _option_leg("Call", "Sell", contracts, upper_mid, stock_price * 0.025),
        ],
        "Protective put": [
            _stock_leg("Buy", shares),
            _option_leg("Put", "Buy", contracts, lower_mid, stock_price * 0.03),
        ],
        "Collar": [
            _stock_leg("Buy", shares),
            _option_leg("Put", "Buy", contracts, lower_mid, stock_price * 0.025),
            _option_leg("Call", "Sell", contracts, upper_mid, stock_price * 0.025),
        ],
        "Bull call spread": [
            _option_leg("Call", "Buy", contracts, at_the_money, stock_price * 0.045),
            _option_leg("Call", "Sell", contracts, high, stock_price * 0.018),
        ],
        "Bear put spread": [
            _option_leg("Put", "Buy", contracts, at_the_money, stock_price * 0.045),
            _option_leg("Put", "Sell", contracts, low, stock_price * 0.018),
        ],
        "Long straddle": [
            _option_leg("Call", "Buy", contracts, at_the_money, stock_price * 0.04),
            _option_leg("Put", "Buy", contracts, at_the_money, stock_price * 0.04),
        ],
        "Long call butterfly": [
            _option_leg("Call", "Buy", contracts, low, stock_price * 0.11),
            _option_leg("Call", "Sell", contracts * 2, at_the_money, stock_price * 0.05),
            _option_leg("Call", "Buy", contracts, high, stock_price * 0.015),
        ],
        "Iron butterfly": [
            _option_leg("Put", "Buy", contracts, low, stock_price * 0.015),
            _option_leg("Put", "Sell", contracts, at_the_money, stock_price * 0.045),
            _option_leg("Call", "Sell", contracts, at_the_money, stock_price * 0.045),
            _option_leg("Call", "Buy", contracts, high, stock_price * 0.015),
        ],
        "Custom": [
            _stock_leg("Buy", shares),
            _option_leg("Call", "Buy", contracts, at_the_money, stock_price * 0.04),
            _option_leg("Put", "Buy", contracts, at_the_money, stock_price * 0.04),
        ],
    }
    return templates[preset]


def _stock_leg(action: str, quantity: int) -> dict:
    """Return a stock leg row for the strategy editor."""
    return {"Instrument": "Stock", "Action": action, "Quantity": quantity, "Strike": 0.0, "Premium": 0.0}


def _option_leg(instrument: str, action: str, quantity: int, strike: float, premium: float) -> dict:
    """Return an option leg row for the strategy editor."""
    return {
        "Instrument": instrument,
        "Action": action,
        "Quantity": quantity,
        "Strike": round(strike, 2),
        "Premium": round(premium, 2),
        "IV %": 35.0,
    }


def _normalize_strategy_legs(legs: pd.DataFrame) -> list[dict]:
    """Convert edited strategy rows into validated leg dictionaries."""
    normalized = []
    for _, row in legs.iterrows():
        instrument = str(row.get("Instrument", "")).strip().title()
        action = str(row.get("Action", "")).strip().title()
        quantity = int(_safe_float(row.get("Quantity"), 0))
        strike = _safe_float(row.get("Strike"), 0.0)
        premium = _safe_float(row.get("Premium"), 0.0)
        implied_volatility = _safe_float(row.get("IV %"), 35.0)
        if instrument not in {"Stock", "Call", "Put"} or action not in {"Buy", "Sell"} or quantity <= 0:
            continue
        if instrument in {"Call", "Put"} and strike <= 0:
            continue
        normalized.append(
            {
                "Instrument": instrument,
                "Action": action,
                "Quantity": quantity,
                "Strike": strike,
                "Premium": premium,
                "IV %": implied_volatility,
            }
        )
    return normalized


def _safe_float(value: object, default: float) -> float:
    """Return a float while treating blank editor cells as defaults."""
    try:
        if value is None or pd.isna(value):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _strategy_payoff_frame(
    prices: list[float],
    legs: list[dict],
    stock_entry_price: float,
    model_inputs: dict | None = None,
) -> pd.DataFrame:
    """Calculate total expiration payoff across all strategy legs."""
    model_inputs = model_inputs or {}
    rows = []
    for price in prices:
        leg_breakdowns = [_leg_pnl_breakdown(price, leg, stock_entry_price, model_inputs) for leg in legs]
        total_pnl = sum(float(item["net_pnl"]) for item in leg_breakdowns)
        entry_cash_flow = sum(float(item["entry_cash_flow"]) for item in leg_breakdowns)
        scenario_cash_flow = sum(float(item["scenario_cash_flow"]) for item in leg_breakdowns)
        gross_pnl = sum(float(item["gross_pnl_before_commissions"]) for item in leg_breakdowns)
        commissions = sum(float(item["commissions"]) for item in leg_breakdowns)
        rows.append(
            {
                "Underlying Price": price,
                "Underlying Change %": round(((price / stock_entry_price) - 1) * 100, 2),
                "P&L": round(total_pnl, 2),
                "P&L %": _pnl_percent(total_pnl, float(model_inputs.get("return_basis", 0.0))),
                "Entry cash flow": entry_cash_flow,
                "Scenario cash flow": scenario_cash_flow,
                "Gross P&L before commissions": gross_pnl,
                "Commissions": commissions,
                "Leg breakdown": leg_breakdowns,
                "Breakdown Type": "strategy",
            }
        )
    return pd.DataFrame(rows)


def _leg_pnl(price: float, leg: dict, stock_entry_price: float, model_inputs: dict | None = None) -> float:
    """Calculate expiration P&L for one stock or option leg."""
    return float(_leg_pnl_breakdown(price, leg, stock_entry_price, model_inputs)["net_pnl"])


def _leg_pnl_breakdown(price: float, leg: dict, stock_entry_price: float, model_inputs: dict | None = None) -> dict:
    """Calculate P&L components for one stock or option leg."""
    model_inputs = model_inputs or {}
    sign = 1 if leg["Action"] == "Buy" else -1
    quantity = int(leg["Quantity"])
    if leg["Instrument"] == "Stock":
        commission = _stock_round_trip_commission(
            quantity,
            float(model_inputs.get("stock_order_commission", 0.0)),
            float(model_inputs.get("stock_per_share_fee", 0.0)),
        )
        entry_cash_flow = -stock_entry_price * quantity * sign
        scenario_cash_flow = price * quantity * sign
        gross_pnl = entry_cash_flow + scenario_cash_flow
        return {
            "leg": f"{leg['Action']} {quantity} shares",
            "entry_cash_flow": entry_cash_flow,
            "scenario_cash_flow": scenario_cash_flow,
            "gross_pnl_before_commissions": gross_pnl,
            "commissions": commission,
            "net_pnl": gross_pnl - commission,
        }

    strike = float(leg["Strike"])
    premium = float(leg["Premium"])
    entry_model_value = None
    if leg["Instrument"] in {"Call", "Put"}:
        entry_model_value = _option_leg_entry_model_value(leg, stock_entry_price, model_inputs)
    if model_inputs.get("simulation_mode") == "Before expiration / Greeks":
        scenario_volatility = max(
            (float(leg.get("IV %", 35.0)) + float(model_inputs.get("volatility_change", 0.0))) / 100,
            0.0001,
        )
        value = _option_scenario_mark(
            leg["Instrument"],
            price,
            strike,
            int(model_inputs.get("remaining_days", 0)),
            scenario_volatility,
            float(model_inputs.get("risk_free_rate", 0.0)),
            float(model_inputs.get("dividend_yield", 0.0)),
            str(model_inputs.get("valuation_model", "European (Black-Scholes)")),
        )
    else:
        value = _option_intrinsic_value(leg["Instrument"], price, strike)
    commission = _option_round_trip_commission(
        quantity,
        float(model_inputs.get("option_order_commission", 0.0)),
        float(model_inputs.get("option_contract_fee", 0.0)),
    )
    multiplier = 100 * quantity
    entry_cash_flow = -premium * multiplier * sign
    scenario_cash_flow = value * multiplier * sign
    gross_pnl = entry_cash_flow + scenario_cash_flow
    return {
        "leg": f"{leg['Action']} {quantity} {leg['Instrument']} {strike:g}",
        "entry_cash_flow": entry_cash_flow,
        "scenario_cash_flow": scenario_cash_flow,
        "gross_pnl_before_commissions": gross_pnl,
        "commissions": commission,
        "net_pnl": gross_pnl - commission,
        "premium_per_share": premium if leg["Instrument"] in {"Call", "Put"} else None,
        "entry_model_per_share": entry_model_value,
        "scenario_mark_per_share": value if leg["Instrument"] in {"Call", "Put"} else None,
        "pricing_gap_per_share": (premium - entry_model_value) if entry_model_value is not None else None,
    }


def _strategy_payoff_chart(frame: pd.DataFrame, title: str) -> go.Figure:
    """Build payoff chart with red, yellow, and green P&L areas."""
    max_abs_pnl = max(float(frame["P&L"].abs().max()), 1.0)
    yellow_band = max_abs_pnl * 0.08
    colors = [
        COLORS["positive"] if value > yellow_band else COLORS["negative"] if value < -yellow_band else COLORS["accent"]
        for value in frame["P&L"]
    ]
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=frame["Underlying Price"],
            y=frame["P&L"],
            customdata=frame[["Underlying Change %"]],
            marker_color=colors,
            name="Loss / break-even / profit zones",
            opacity=0.28,
            selected=dict(marker=dict(opacity=0.28)),
            unselected=dict(marker=dict(opacity=0.28)),
            hovertemplate="Price: $%{x:,.2f}<br>Move: %{customdata[0]:+.2f}%<br>P&L: $%{y:,.2f}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=frame["Underlying Price"],
            y=frame["P&L"],
            customdata=frame[["Underlying Change %"]],
            mode="lines",
            name="Total strategy P&L",
            line=dict(color=COLORS["secondary"], width=4),
            hovertemplate="Price: $%{x:,.2f}<br>Move: %{customdata[0]:+.2f}%<br>P&L: $%{y:,.2f}<extra></extra>",
        )
    )
    _add_clickable_scenario_markers(fig, frame)
    fig.add_hrect(y0=-yellow_band, y1=yellow_band, fillcolor=COLORS["accent"], opacity=0.12, line_width=0)
    fig.add_hline(y=0, line_dash="dash", line_color=COLORS["neutral"], annotation_text="Break-even")
    fig.update_layout(
        title=f"{title} expiration payoff",
        height=460,
        margin=dict(l=40, r=30, t=55, b=45),
        paper_bgcolor="white",
        plot_bgcolor="#fafbfc",
        xaxis_title="Underlying Price and % Move",
        yaxis_title="Profit / Loss ($)",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02),
    )
    _apply_price_percent_ticks(fig, frame, "Underlying Price")
    return fig


def _render_strategy_table(legs: list[dict], stock_entry_price: float, model_inputs: dict | None = None) -> None:
    """Render a cleaned strategy leg table with total net opening cash flow."""
    model_inputs = model_inputs or {}
    frame = pd.DataFrame(legs)
    net_opening_cash_flow = 0.0
    round_trip_commission = 0.0
    for leg in legs:
        sign = -1 if leg["Action"] == "Buy" else 1
        if leg["Instrument"] == "Stock":
            net_opening_cash_flow += stock_entry_price * leg["Quantity"] * sign
            round_trip_commission += _stock_round_trip_commission(
                int(leg["Quantity"]),
                float(model_inputs.get("stock_order_commission", 0.0)),
                float(model_inputs.get("stock_per_share_fee", 0.0)),
            )
        else:
            net_opening_cash_flow += leg["Premium"] * 100 * leg["Quantity"] * sign
            round_trip_commission += _option_round_trip_commission(
                int(leg["Quantity"]),
                float(model_inputs.get("option_order_commission", 0.0)),
                float(model_inputs.get("option_contract_fee", 0.0)),
            )
    st.caption(f"Estimated net opening cash flow: **\\${net_opening_cash_flow:,.2f}**")
    st.caption(f"Estimated round-trip commissions included in payoff: **\\${round_trip_commission:,.2f}**")
    st.dataframe(frame, use_container_width=True, hide_index=True)


def _strategy_return_basis(legs: list[dict], stock_entry_price: float, model_inputs: dict) -> float:
    """Estimate a practical percentage-return basis for a multi-leg strategy."""
    gross_basis = 0.0
    commissions = 0.0
    for leg in legs:
        quantity = int(leg["Quantity"])
        if leg["Instrument"] == "Stock":
            gross_basis += stock_entry_price * quantity
            commissions += _stock_round_trip_commission(
                quantity,
                float(model_inputs.get("stock_order_commission", 0.0)),
                float(model_inputs.get("stock_per_share_fee", 0.0)),
            )
        else:
            gross_basis += float(leg["Premium"]) * 100 * quantity
            commissions += _option_round_trip_commission(
                quantity,
                float(model_inputs.get("option_order_commission", 0.0)),
                float(model_inputs.get("option_contract_fee", 0.0)),
            )
    return max(gross_basis + commissions, 1.0)


def _strategy_teaching_note(preset: str) -> str:
    """Return educational guidance for the selected strategy."""
    notes = {
        "Covered call": """
**When it is used:** A covered call is often used when you already own the stock and expect it to move sideways or rise moderately, but not explode higher.

**Pros:** You receive option premium upfront, which can reduce your effective cost basis and create income from a stock position. It can be useful when you are willing to sell the shares at the call strike.

**Cons:** Your upside is capped above the short call strike. If the stock rallies strongly, the covered call underperforms simply holding the stock.

**Risk and reward:** Reward is limited to stock appreciation up to the strike plus the premium collected. Downside risk is still mostly stock risk: if the stock falls sharply, the premium helps only a little.
""",
        "Protective put": """
**When it is used:** A protective put is used when you own stock but want insurance against a large downside move, such as before earnings, a major event, or a volatile market period.

**Pros:** It defines a floor below the put strike, giving you a clearer maximum downside at expiration. You keep upside participation if the stock rises.

**Cons:** The put premium is an insurance cost. If the stock stays flat or rises only slightly, the premium can reduce or eliminate your net profit.

**Risk and reward:** Downside is limited after the put protection starts, while upside remains open. The trade-off is that your break-even moves higher because you paid for protection.
""",
        "Collar": """
**When it is used:** A collar is used when you own stock and want downside protection, but you are willing to cap upside to reduce or offset the cost of that protection.

**Pros:** It creates a defined risk zone: the long put protects the downside and the short call helps finance the put. It can be practical for preserving gains after a strong stock move.

**Cons:** The short call limits upside. If the stock rallies above the call strike, you may miss additional gains or have the shares called away.

**Risk and reward:** Loss is limited below the put strike, reward is capped above the call strike, and the net cost depends on the premiums paid and received.
""",
        "Bull call spread": """
**When it is used:** A bull call spread is used when you are moderately bullish and expect the stock to rise toward a target, but you do not want to pay for an uncovered long call.

**Pros:** It costs less than buying a call alone because the short call helps finance the long call. Maximum loss and maximum reward are both defined.

**Cons:** Upside is capped at the short call strike. If the stock rallies far beyond that level, the spread stops gaining after the maximum profit zone.

**Risk and reward:** Maximum loss is usually the net debit paid. Maximum reward is the width between strikes minus the net debit. Best results happen when the stock finishes at or above the short call strike.
""",
        "Bear put spread": """
**When it is used:** A bear put spread is used when you are moderately bearish and expect a controlled move lower, not necessarily a crash.

**Pros:** It gives bearish exposure with defined risk and usually costs less than buying a put outright because the short put offsets part of the premium.

**Cons:** Profit is capped below the short put strike. If the stock collapses far below that strike, the spread will not keep gaining beyond its maximum value.

**Risk and reward:** Maximum loss is usually the net debit paid. Maximum reward is the strike width minus the net debit. Best results happen when the stock finishes at or below the short put strike.
""",
        "Long straddle": """
**When it is used:** A long straddle is used when you expect a large move but are uncertain about direction. It is common around earnings, regulatory decisions, macro events, or volatility breakouts.

**Pros:** It can profit from a large move up or down. Direction matters less than the size of the move.

**Cons:** It is expensive because you buy both a call and a put. If the stock stays near the strike, both options can lose value and the strategy can suffer a large percentage loss.

**Risk and reward:** Maximum loss is the total premium paid. Upside profit is theoretically unlimited through the call, and downside profit grows through the put until the stock approaches zero. The stock must move far enough to recover both premiums.
""",
        "Long call butterfly": """
**When it is used:** A long call butterfly is used when you expect the stock to finish near a specific target price, usually the middle strike, by expiration.

**Pros:** It is a defined-risk structure with a relatively low net cost. It can offer attractive reward if the stock pins near the center strike.

**Cons:** It has a narrow profit zone. If the stock moves too little or too much, the payoff can deteriorate quickly.

**Risk and reward:** Maximum loss is usually the net debit paid. Maximum reward occurs near the middle strike and is limited by the wing width minus net cost. This is a precision strategy, not a broad bullish bet.
""",
        "Iron butterfly": """
**When it is used:** An iron butterfly is used when you expect the stock to stay near a central price and implied volatility or option premiums are attractive enough to sell.

**Pros:** It collects premium upfront and has defined risk because the long wings limit extreme losses. It can perform well when price stays near the short strike.

**Cons:** It is vulnerable to large moves in either direction. The profit zone can be narrow, and assignment risk can exist when short options are in the money.

**Risk and reward:** Maximum reward is the net credit collected, usually achieved near the short strike. Maximum loss is limited by the wing width minus the credit received. The strategy benefits from stability, not movement.
""",
        "Custom": """
**When it is used:** Custom mode is for learning and experimentation. Use it to combine stock, calls, and puts into your own structure and see how each leg changes the payoff curve.

**Pros:** It helps you understand how strategies are built from basic components. You can test covered calls, spreads, collars, ratios, or mixed stock/options structures.

**Cons:** Custom combinations can create unexpected exposures, especially when selling options or mixing different quantities. A payoff that looks attractive in one price range may hide major risk elsewhere.

**Risk and reward:** The risk and reward depend entirely on the legs you build. Always inspect the worst simulated P&L, best simulated P&L, break-even area, and where the payoff curve changes slope.
""",
    }
    return notes[preset].strip()


def _line_chart(frame: pd.DataFrame, x_col: str, y_col: str, title: str) -> go.Figure:
    """Build a P&L line chart."""
    colors = [COLORS["positive"] if value >= 0 else COLORS["negative"] for value in frame[y_col]]
    fig = go.Figure()
    customdata = frame[["Underlying Change %"]] if "Underlying Change %" in frame.columns else None
    hovertemplate = (
        "Price: $%{x:,.2f}<br>Move: %{customdata[0]:+.2f}%<br>P&L: $%{y:,.2f}<extra></extra>"
        if customdata is not None
        else None
    )
    fig.add_trace(
        go.Scatter(
            x=frame[x_col],
            y=frame[y_col],
            customdata=customdata,
            mode="lines",
            name="P&L",
            line=dict(color=COLORS["secondary"], width=3),
            hovertemplate=hovertemplate,
        )
    )
    fig.add_trace(
        go.Bar(
            x=frame[x_col],
            y=frame[y_col],
            customdata=customdata,
            marker_color=colors,
            name="P&L zones",
            opacity=0.2,
            selected=dict(marker=dict(opacity=0.2)),
            unselected=dict(marker=dict(opacity=0.2)),
            hovertemplate=hovertemplate,
        )
    )
    _add_clickable_scenario_markers(fig, frame)
    fig.add_hline(y=0, line_dash="dash", line_color=COLORS["neutral"])
    fig.update_layout(
        title=title,
        height=420,
        margin=dict(l=40, r=30, t=55, b=45),
        paper_bgcolor="white",
        plot_bgcolor="#fafbfc",
        xaxis_title=f"{x_col} and % Move" if "Underlying Change %" in frame.columns else x_col,
        yaxis_title="Profit / Loss ($)",
        hovermode="x unified",
    )
    if "Underlying Change %" in frame.columns:
        _apply_price_percent_ticks(fig, frame, x_col)
    return fig


def _render_interactive_payoff_chart(fig: go.Figure, frame: pd.DataFrame, key: str) -> None:
    """Render a payoff chart and show a selected scenario result."""
    state_key = f"{key}_selected_row"
    st.caption("Move the mouse over the chart for details, then choose a scenario below to calculate exact P&L.")
    st.plotly_chart(
        fig,
        use_container_width=True,
        key=f"{key}_chart",
        config={"displayModeBar": True},
    )
    selected_row = _scenario_selector_row(frame, key, state_key)
    _render_selected_pnl_result(selected_row)


def _scenario_selector_row(frame: pd.DataFrame, key: str, state_key: str) -> pd.Series:
    """Return the row selected through a percent-move scenario slider."""
    slider_key = f"{key}_scenario_pct_slider"
    min_change = int(frame["Underlying Change %"].min())
    max_change = int(frame["Underlying Change %"].max())
    if slider_key not in st.session_state:
        st.session_state[slider_key] = 0
    else:
        st.session_state[slider_key] = min(max(int(st.session_state[slider_key]), min_change), max_change)

    st.slider(
        "Selected scenario (% price move)",
        min_value=min_change,
        max_value=max_change,
        step=1,
        format="%d%%",
        key=slider_key,
        help=_SIMULATOR_TOOLKIT["price_move_scenario"],
        on_change=_sync_selected_scenario,
        args=(frame, slider_key, state_key),
    )
    _sync_selected_scenario(frame, slider_key, state_key)
    return pd.Series(st.session_state[state_key])


def _sync_selected_scenario(frame: pd.DataFrame, slider_key: str, state_key: str) -> None:
    """Sync the selected scenario row from the slider into session state."""
    selected_change = float(st.session_state.get(slider_key, 0))
    distances = (frame["Underlying Change %"] - selected_change).abs()
    st.session_state[state_key] = frame.loc[distances.idxmin()].to_dict()


def _add_clickable_scenario_markers(fig: go.Figure, frame: pd.DataFrame) -> None:
    """Add point markers that make Plotly scenario selection explicit."""
    fig.add_trace(
        go.Scatter(
            x=frame["Underlying Price"],
            y=frame["P&L"],
            customdata=frame[["Underlying Change %"]],
            mode="markers",
            name="Click scenario",
            marker=dict(size=8, color=COLORS["secondary"], opacity=0.55, line=dict(color="white", width=1)),
            selected=dict(marker=dict(opacity=1.0, size=11, color=COLORS["accent"])),
            unselected=dict(marker=dict(opacity=0.55)),
            hovertemplate="Price: $%{x:,.2f}<br>Move: %{customdata[0]:+.2f}%<br>P&L: $%{y:,.2f}<extra></extra>",
        )
    )


def _render_selected_pnl_result(row: pd.Series | None) -> None:
    """Render the third P&L result for the clicked chart scenario."""
    if row is None:
        st.info("Use the selected scenario control to show P&L and percentage gain/loss.")
        return
    col1, col2 = st.columns(2)
    with col1:
        st.metric(
            "Selected scenario P&L",
            f"${float(row['P&L']):,.2f}",
            _price_and_pct_label(row),
        )
    with col2:
        st.metric("Selected scenario gain/loss", f"{float(row.get('P&L %', 0.0)):+.2f}%")
    _render_selected_pnl_breakdown(row)


def _render_selected_pnl_breakdown(row: pd.Series) -> None:
    """Render detailed P&L components when the selected scenario includes them."""
    breakdown_type = _selected_pnl_breakdown_type(row)
    if not breakdown_type:
        return

    st.markdown("#### Selected scenario P&L breakdown")
    if breakdown_type == "stock":
        _render_stock_pnl_breakdown(row)
    elif breakdown_type == "option":
        _render_option_pnl_breakdown(row)
    elif breakdown_type == "strategy":
        _render_strategy_pnl_breakdown(row)


def _selected_pnl_breakdown_type(row: pd.Series) -> str:
    """Infer the selected scenario breakdown type from explicit type or available columns."""
    explicit_type = str(row.get("Breakdown Type", "") or "").lower()
    if explicit_type in {"stock", "option", "strategy"}:
        return explicit_type
    if "Leg breakdown" in row and isinstance(row.get("Leg breakdown"), list):
        return "strategy"
    if "Scenario value" in row and "Entry cost" in row:
        return "option" if str(row.get("Position Action", "")) in {"Buy", "Sell"} else "stock"
    if "Entry cash flow" in row and "Scenario cash flow" in row:
        return "stock"
    return ""


def _render_stock_pnl_breakdown(row: pd.Series) -> None:
    """Render stock simulator P&L components."""
    if str(row.get("Position Action", "")) == "Short stock":
        components = [
            ("Short-sale proceeds at entry", float(row.get("Entry cash flow", 0.0))),
            ("Scenario buyback cost", float(row.get("Scenario cash flow", 0.0))),
            ("Gross P&L before commissions", float(row.get("Gross P&L before commissions", 0.0))),
            ("Broker commissions and fees", -float(row.get("Commissions", 0.0))),
            ("Net P&L", float(row.get("P&L", 0.0))),
        ]
    else:
        components = [
            ("Purchase cost at entry", float(row.get("Entry cash flow", 0.0))),
            ("Scenario sale value", float(row.get("Scenario cash flow", 0.0))),
            ("Gross P&L before commissions", float(row.get("Gross P&L before commissions", 0.0))),
            ("Broker commissions and fees", -float(row.get("Commissions", 0.0))),
            ("Net P&L", float(row.get("P&L", 0.0))),
        ]
    _render_pnl_component_table(components)


def _render_option_pnl_breakdown(row: pd.Series) -> None:
    """Render single-option simulator P&L components."""
    action = str(row.get("Position Action", "Buy"))
    scenario_mark = float(row.get("Scenario mark per share", 0.0))
    entry_model = row.get("Entry model value per share")
    if action == "Sell":
        components = [
            ("Premium received at entry", float(row.get("Entry cost", 0.0))),
            ("Scenario buyback value", -float(row.get("Scenario value", 0.0))),
            ("Gross P&L before commissions", float(row.get("Gross P&L before commissions", 0.0))),
            ("Broker commissions and fees", -float(row.get("Commissions", 0.0))),
            ("Net P&L", float(row.get("P&L", 0.0))),
        ]
    else:
        components = [
            ("Scenario option value", float(row.get("Scenario value", 0.0))),
            ("Premium paid at entry", -float(row.get("Entry cost", 0.0))),
            ("Gross P&L before commissions", float(row.get("Gross P&L before commissions", 0.0))),
            ("Broker commissions and fees", -float(row.get("Commissions", 0.0))),
            ("Net P&L", float(row.get("P&L", 0.0))),
        ]
    _render_pnl_component_table(components)
    if entry_model is not None and not pd.isna(entry_model):
        option_type = str(row.get("Option type", "Option"))
        st.caption(
            f"Modeled {option_type.lower()} mark at scenario: **${scenario_mark:.2f}** per share. "
            f"Model value at entry was **${float(entry_model):.2f}** per share."
        )


def _render_strategy_pnl_breakdown(row: pd.Series) -> None:
    """Render aggregate and per-leg strategy P&L components."""
    components = [
        ("Net entry cash flow", float(row.get("Entry cash flow", 0.0))),
        ("Net scenario cash flow", float(row.get("Scenario cash flow", 0.0))),
        ("Gross P&L before commissions", float(row.get("Gross P&L before commissions", 0.0))),
        ("Broker commissions and fees", -float(row.get("Commissions", 0.0))),
        ("Net P&L", float(row.get("P&L", 0.0))),
    ]
    _render_pnl_component_table(components)

    leg_breakdown = row.get("Leg breakdown", [])
    if isinstance(leg_breakdown, list) and leg_breakdown:
        leg_rows = []
        for item in leg_breakdown:
            row_data = {
                "Leg": item.get("leg", ""),
                "Premium/share": (
                    f"${float(item['premium_per_share']):.2f}"
                    if item.get("premium_per_share") is not None
                    else "—"
                ),
                "Model at entry/share": (
                    f"${float(item['entry_model_per_share']):.2f}"
                    if item.get("entry_model_per_share") is not None
                    else "—"
                ),
                "Scenario mark/share": (
                    f"${float(item['scenario_mark_per_share']):.2f}"
                    if item.get("scenario_mark_per_share") is not None
                    else "—"
                ),
                "Entry cash flow": _format_signed_money(float(item.get("entry_cash_flow", 0.0))),
                "Scenario cash flow": _format_signed_money(float(item.get("scenario_cash_flow", 0.0))),
                "Gross P&L": _format_signed_money(float(item.get("gross_pnl_before_commissions", 0.0))),
                "Commissions": _format_signed_money(-float(item.get("commissions", 0.0))),
                "Net P&L": _format_signed_money(float(item.get("net_pnl", 0.0))),
            }
            gap = item.get("pricing_gap_per_share")
            if gap is not None:
                row_data["Gap (premium - model)"] = f"${float(gap):+.2f}"
            leg_rows.append(row_data)
        st.markdown("#### Per-leg breakdown")
        st.dataframe(pd.DataFrame(leg_rows), use_container_width=True, hide_index=True)
        st.caption(
            "For each option leg: **scenario mark/share** is the modeled value at the selected underlying price; "
            "**premium/share** is what you entered at entry. Leg gross P&L = "
            "`(scenario mark - premium) × 100 × contracts × direction`."
        )


def _render_pnl_component_table(components: list[tuple[str, float]]) -> None:
    """Render a compact P&L component table."""
    cols = st.columns(min(len(components), 5))
    for col, (label, value) in zip(cols, components):
        with col:
            st.metric(label, _format_signed_money(value))
    st.markdown(_pnl_formula_text(components))


def _pnl_formula_text(components: list[tuple[str, float]]) -> str:
    """Return a compact formula-style P&L explanation."""
    if not components:
        return ""
    lines = ["**Calculation:**"]
    for label, value in components:
        lines.append(f"- {label}: `{_format_signed_money(value)}`")
    return "\n".join(lines)


def _format_signed_money(value: float) -> str:
    """Format positive and negative money values with explicit signs."""
    sign = "+" if value >= 0 else "-"
    return f"{sign}${abs(value):,.2f}"


def _apply_price_percent_ticks(fig: go.Figure, frame: pd.DataFrame, x_col: str) -> None:
    """Show both price and percent variation on payoff chart x-axis ticks."""
    tick_indices = list(range(0, len(frame), 10))
    if len(frame) - 1 not in tick_indices:
        tick_indices.append(len(frame) - 1)
    tick_rows = frame.iloc[tick_indices]
    fig.update_xaxes(
        tickmode="array",
        tickvals=tick_rows[x_col],
        ticktext=[
            f"${float(row[x_col]):,.2f}<br>{float(row['Underlying Change %']):+.0f}%"
            for _, row in tick_rows.iterrows()
        ],
    )


def _price_and_pct_label(row: pd.Series) -> str:
    """Return a compact price plus percentage scenario label."""
    if "Underlying Change %" not in row:
        return f"at ${float(row['Underlying Price']):.2f}"
    return f"at ${float(row['Underlying Price']):.2f} ({float(row['Underlying Change %']):+.2f}%)"
