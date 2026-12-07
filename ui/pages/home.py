"""Market Snapshot and Symbol Dashboard pages."""

from __future__ import annotations

import math

import pandas as pd
import streamlit as st

from services.market_data_service import (
    get_cost_of_money_read,
    get_credit_stress_read,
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


def render_market_snapshot(submenu: str | None = None) -> None:
    """Top-level Market Snapshot page with Live Snapshot / playbook submenus."""
    selected = submenu or st.session_state.get("submenu") or "Live Snapshot"
    if selected == "Market Lean playbook":
        _render_market_lean_playbook()
    else:
        _render_market_snapshot()


def render_symbol_dashboard() -> None:
    """Top-level Symbol Dashboard page."""
    _render_symbol_dashboard()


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


def render(submenu: str | None = None) -> None:
    """Backward-compatible router for older callers."""
    selected = submenu or st.session_state.get("main_section") or "Market Snapshot"
    if selected == "Symbol Dashboard":
        render_symbol_dashboard()
    elif selected in {"Live Snapshot", "Market Lean playbook"}:
        render_market_snapshot(selected)
    else:
        render_market_snapshot("Live Snapshot")


def _render_market_snapshot() -> None:
    """Market-only page: index ETFs, movers, and focused ETF analysis — no stock symbol panel."""
    st.markdown("#### Market Snapshot")
    st.caption(f"Broad market view — source: {get_market_data_status()}")

    # Warm ETF daily histories for YTD cards first so the takeaway can reuse disk/memory cache.
    overview = get_market_overview()
    _render_market_net_takeaway()
    _render_index_cards(overview)
    _render_macro_risk_cards()

    if "Source" in overview.columns:
        sources = ", ".join(sorted(overview["Source"].unique()))
        st.caption(f"Index source: {sources}")
    elif overview.attrs.get("source"):
        st.caption(f"Index source: {overview.attrs['source']}")

    selected_panel = st.session_state.get("home_selected_market_panel")
    selected_index_symbol = st.session_state.get("home_selected_index_symbol")
    if not selected_panel and not selected_index_symbol:
        st.info(
            "Open SPY / QQQ / DIA for technical + options synthesis, Open VIX for the fear thermometer, "
            "Open Rates / Labor / Credit for discount-rate, soft-landing, and systemic credit-stress reads."
        )
    else:
        st.divider()
        if selected_panel == "cost_of_money":
            _render_cost_of_money_detail()
        elif selected_panel == "labor_market":
            _render_labor_market_detail()
        elif selected_panel == "credit_stress":
            _render_credit_stress_detail()
        elif _is_vix_selection(selected_index_symbol):
            _render_vix_detail()
        else:
            _render_selected_index_detail(selected_index_symbol)

    # Keep movers at the very bottom so Open Rates / Labor / Credit / VIX / ETF detail stays above.
    with st.expander("Top Market Movers", expanded=False):
        _render_movers_panel()


_MARKET_LEAN_REGIMES = [
    {
        "Market Lean": "Strong Risk-on",
        "Indicative cash": "10–20%",
        "Strategy": "Actively look for opportunities",
        "color": "green",
    },
    {
        "Market Lean": "Moderate Risk-on",
        "Indicative cash": "20–35%",
        "Strategy": "Increase exposure selectively",
        "color": "green",
    },
    {
        "Market Lean": "Neutral",
        "Indicative cash": "35–50%",
        "Strategy": "Trade selectively",
        "color": "yellow",
    },
    {
        "Market Lean": "Defensive / Risk-off",
        "Indicative cash": "50–75%",
        "Strategy": "Prioritize capital preservation",
        "color": "red",
    },
    {
        "Market Lean": "Extreme Risk-off",
        "Indicative cash": "75–100%",
        "Strategy": "Wait for stabilization signals",
        "color": "red",
    },
]


def _map_takeaway_to_lean_regime(takeaway: dict | None) -> dict:
    """Map the live Net market takeaway into one of the five playbook regimes."""
    if not takeaway:
        return {
            "regime": None,
            "reason": "Build the Live Snapshot takeaway first to map today’s lean into a cash / strategy regime.",
        }

    headline = str(takeaway.get("headline") or "").lower()
    composite = float(takeaway.get("composite") or 0.0)
    vix = takeaway.get("vix") or {}
    vix_regime = str(vix.get("regime") or "").lower()
    credit = takeaway.get("credit_stress") or {}
    credit_score = float(credit.get("score") or 0.0)
    credit_regime = str(credit.get("regime") or "").lower()

    extreme = (
        composite <= -0.85
        or "extreme" in vix_regime
        or "severe" in credit_regime
        or credit_score <= -0.7
    )
    if extreme or "extreme risk-off" in headline:
        regime = "Extreme Risk-off"
        reason = (
            f"Composite {composite:+.2f} and/or extreme fear / severe credit stress point to capital preservation first."
        )
    elif (
        "defensive" in headline
        or "risk-off" in headline
        or composite <= -0.25
        or "high fear" in vix_regime
    ):
        regime = "Defensive / Risk-off"
        reason = (
            f"Headline “{takeaway.get('headline')}” with composite {composite:+.2f} favors defense over new index risk."
        )
    elif "sideways" in headline or "no clear edge" in headline or abs(composite) < 0.25:
        regime = "Neutral"
        reason = (
            f"No clean directional edge (composite {composite:+.2f}) — keep dry powder and trade selectively."
        )
    elif "mildly constructive" in headline or 0.25 <= composite < 0.7:
        regime = "Moderate Risk-on"
        reason = (
            f"Mildly constructive lean (composite {composite:+.2f}) — add exposure selectively, not all-in."
        )
    else:
        regime = "Strong Risk-on"
        reason = (
            f"Constructive / risk-on backdrop (composite {composite:+.2f}) — look for active opportunities with risk controls."
        )

    row = next((item for item in _MARKET_LEAN_REGIMES if item["Market Lean"] == regime), None)
    return {
        "regime": regime,
        "reason": reason,
        "cash": None if row is None else row["Indicative cash"],
        "strategy": None if row is None else row["Strategy"],
        "color": "yellow" if row is None else row["color"],
        "headline": takeaway.get("headline"),
        "composite": composite,
    }


def _render_market_lean_playbook() -> None:
    """Educational submenu: how to translate Market Lean into tactical cash / risk posture."""
    st.markdown("#### Market Lean playbook")
    st.caption(
        "How to use the Net market takeaway inside a tactical trading decision framework. "
        "Illustrative only — not backtested, and not financial advice."
    )

    takeaway = st.session_state.get("home_market_net_takeaway")
    mapped = _map_takeaway_to_lean_regime(takeaway if isinstance(takeaway, dict) else None)
    color = _DIRECTION_COLORS.get(str(mapped.get("color") or "yellow"), "#c9a227")

    st.markdown("##### 1. Today’s lean → suggested posture")
    if mapped.get("regime"):
        st.markdown(
            f"""
            <div style="border:1px solid #d8dee6;border-left:6px solid {color};border-radius:8px;
                        padding:14px 16px;margin:8px 0 12px 0;background:#ffffff;">
                <div style="font-size:18px;font-weight:700;color:{color};">{mapped.get("regime")}</div>
                <div style="margin-top:8px;font-size:14px;color:#2d3a4a;line-height:1.45;">
                    Live headline: <strong>{mapped.get("headline") or "—"}</strong>
                    · Composite <strong>{float(mapped.get("composite") or 0):+.2f}</strong><br/>
                    Indicative cash: <strong>{mapped.get("cash") or "—"}</strong><br/>
                    Strategy: <strong>{mapped.get("strategy") or "—"}</strong>
                </div>
                <div style="margin-top:8px;font-size:13px;color:#5a6a7a;">{mapped.get("reason") or ""}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        st.info(str(mapped.get("reason") or "Build the Live Snapshot takeaway first."))

    st.markdown("##### 2. How would I use Market Lean in a trading strategy?")
    st.markdown(
        """
I would fold **five market regimes** into the decision system.
The **Net market takeaway** (ETFs + VIX + Rates + Labor + Credit) places you in one of these regimes;
then use the cash band and risk posture as a **tactical framework**, not as an automatic trade order.
"""
    )

    regime_df = pd.DataFrame(
        [
            {
                "Market Lean": row["Market Lean"],
                "Indicative cash": row["Indicative cash"],
                "Strategy": row["Strategy"],
            }
            for row in _MARKET_LEAN_REGIMES
        ]
    )
    active = mapped.get("regime")
    tones = []
    for row in _MARKET_LEAN_REGIMES:
        if active and row["Market Lean"] == active:
            if row["color"] == "green":
                tones.append("Supportive")
            elif row["color"] == "red":
                tones.append("Defensive")
            else:
                tones.append("Mixed")
        else:
            tones.append(
                "Mixed" if row["color"] == "yellow" else ("Supportive" if row["color"] == "green" else "Defensive")
            )

    # Soft-highlight the active regime row via Signal-like styling on Market Lean.
    display = regime_df.copy()
    display.insert(0, "Now", ["← now" if row["Market Lean"] == active else "" for row in _MARKET_LEAN_REGIMES])

    def _style_now(series: pd.Series) -> list[str]:
        styles = []
        for idx, value in enumerate(series):
            if value:
                tone = tones[idx]
                if tone == "Supportive":
                    styles.append("background-color: #e7f6ee; color: #1a7f4e; font-weight: 700")
                elif tone == "Defensive":
                    styles.append("background-color: #fdecea; color: #c0392b; font-weight: 700")
                else:
                    styles.append("background-color: #fff7e0; color: #a67c00; font-weight: 700")
            else:
                styles.append("")
        return styles

    def _style_lean(series: pd.Series) -> list[str]:
        styles = []
        for idx, _name in enumerate(series):
            tone = tones[idx]
            active_row = bool(display.iloc[idx]["Now"])
            if not active_row:
                styles.append("")
                continue
            if tone == "Supportive":
                styles.append("background-color: #e7f6ee; color: #1a7f4e; font-weight: 700")
            elif tone == "Defensive":
                styles.append("background-color: #fdecea; color: #c0392b; font-weight: 700")
            else:
                styles.append("background-color: #fff7e0; color: #a67c00; font-weight: 700")
        return styles

    styled = display.style.apply(_style_now, subset=["Now"], axis=0).apply(
        _style_lean, subset=["Market Lean"], axis=0
    )
    st.dataframe(styled, use_container_width=True, hide_index=True)

    st.markdown("##### 3. How to apply it in practice")
    st.markdown(
        """
1. Build the **Live Snapshot → Net market takeaway**.
2. Read the lean (constructive / mildly constructive / sideways / cautious / defensive).
3. Locate that regime in this table and anchor an **indicative cash band** — not a single exact number.
4. Inside that band, let **symbol work** (technical, options, fundamental) decide *what* to trade.
5. If Credit or VIX move into severe stress, prefer the more defensive regime even if the tape still “looks” tradeable.
"""
    )

    st.caption(
        "These percentages are an illustrative proposal for a tactical trading mandate, "
        "not a strategy validated by backtesting. StockInsightPro is not a financial advisor."
    )


def _signal_from_score(score: float) -> tuple[str, str, str]:
    """Return (tone label, traffic-light emoji, hex color) for a signed score."""
    if score >= 0.25:
        return "Supportive", "🟢", "#1a7f4e"
    if score <= -0.25:
        return "Defensive", "🔴", "#c0392b"
    return "Mixed", "🟡", "#c9a227"


def _market_takeaway_indicator_rows(takeaway: dict) -> list[dict]:
    """Compact table of what each composite input is saying right now."""
    etfs = takeaway.get("etfs") or []
    etf_bits = []
    for report in etfs:
        ticker = str(report.get("ticker") or "").upper()
        direction = str(report.get("direction") or "—")
        if ticker:
            etf_bits.append(f"{ticker}: {direction}")
    etf_read = ", ".join(etf_bits) if etf_bits else "Unavailable"

    vix = takeaway.get("vix") or {}
    vix_level = vix.get("level")
    vix_read = str(vix.get("regime") or "Unavailable")
    if vix_level is not None:
        proxy = "" if vix.get("is_spot_vix") else " (proxy)"
        vix_read = f"{vix_read}{proxy} @ {float(vix_level):.1f}"

    cost = takeaway.get("cost_of_money") or {}
    t10 = (cost.get("treasury_10y") or {}).get("value")
    rates_read = str(cost.get("regime") or "Unavailable")
    if t10 is not None:
        rates_read = f"{rates_read} (10Y {float(t10):.2f}%)"

    labor = cost.get("labor") or {}
    labor_read = str(labor.get("regime") or "Unavailable")
    scenario = labor.get("scenario")
    if scenario and scenario != "Unavailable":
        labor_read = f"{labor_read} · {scenario}"
    nfp = (labor.get("nonfarm_payroll") or {}).get("change_k")
    if nfp is not None:
        labor_read = f"{labor_read} · NFP {float(nfp):+,.0f}k"

    credit = takeaway.get("credit_stress") or {}
    credit_read = str(credit.get("regime") or "Unavailable")
    hy_bp = (credit.get("high_yield_oas") or {}).get("value_bp")
    if hy_bp is not None:
        credit_read = f"{credit_read} (HY OAS {float(hy_bp):.0f} bp)"
    band = credit.get("band")
    if band and band != "Unavailable":
        credit_read = f"{credit_read} · {band}"

    lean = str(takeaway.get("headline") or "Market lean unavailable")

    def _row(indicator: str, weight: str, score: float, what: str) -> dict:
        tone, light, color = _signal_from_score(float(score or 0.0))
        return {
            "Indicator": indicator,
            "Weight": weight,
            "Score": f"{float(score or 0.0):+.2f}",
            "Signal": f"{light} {tone}",
            "What it says": what,
            "_tone": tone,
            "_color": color,
            "_score": float(score or 0.0),
        }

    return [
        _row("Index ETFs (SPY·QQQ·DIA)", "50%", float(takeaway.get("etf_avg", 0) or 0.0), etf_read),
        _row("VIX / fear", "15%", float(takeaway.get("vix_score", 0) or 0.0), vix_read),
        _row("Cost of money / Rates", "15%", float(takeaway.get("rates_score", 0) or 0.0), rates_read),
        _row("Labor market", "8%", float(takeaway.get("labor_score", 0) or 0.0), labor_read),
        _row("Credit stress (HY OAS)", "12%", float(takeaway.get("credit_score", 0) or 0.0), credit_read),
        _row("Net market lean", "100%", float(takeaway.get("composite", 0) or 0.0), lean),
    ]


def _render_indicator_summary_table(rows: list[dict]) -> None:
    """Traffic-light summary via pandas Styler (Streamlit-safe; avoids raw HTML escape)."""
    if not rows:
        return

    display = pd.DataFrame(
        [
            {
                "Indicator": row.get("Indicator"),
                "Weight": row.get("Weight"),
                "Score": row.get("Score"),
                "Signal": row.get("Signal"),
                "What it says": row.get("What it says"),
            }
            for row in rows
        ]
    )
    tones = [str(row.get("_tone") or "Mixed") for row in rows]
    tone_styles = {
        "Supportive": "background-color: #e7f6ee; color: #1a7f4e; font-weight: 700",
        "Defensive": "background-color: #fdecea; color: #c0392b; font-weight: 700",
        "Mixed": "background-color: #fff7e0; color: #a67c00; font-weight: 700",
    }

    def _style_signal(_series: pd.Series) -> list[str]:
        return [tone_styles.get(tone, tone_styles["Mixed"]) for tone in tones]

    def _style_score(_series: pd.Series) -> list[str]:
        styles = []
        for tone in tones:
            if tone == "Supportive":
                styles.append("color: #1a7f4e; font-weight: 600")
            elif tone == "Defensive":
                styles.append("color: #c0392b; font-weight: 600")
            else:
                styles.append("color: #a67c00; font-weight: 600")
        return styles

    styled = display.style.apply(_style_signal, subset=["Signal"], axis=0).apply(
        _style_score, subset=["Score"], axis=0
    )
    st.dataframe(styled, use_container_width=True, hide_index=True)
    st.caption("Traffic light: 🟢 Supportive · 🟡 Mixed · 🔴 Defensive (from each indicator’s signed score).")


def _render_market_net_takeaway() -> None:
    """One-screen market lean from SPY/QQQ/DIA tech+options plus VIX, before opening any card."""
    cache_key = "home_market_net_takeaway"
    st.markdown("##### Net market takeaway")
    st.caption(
        "Synthesizes SPY·QQQ·DIA technical + options leans with VIX, cost of money, labor, and High Yield OAS credit — "
        "so you can see the market message before opening any card."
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

                status.caption(
                    "Building full market takeaway (technical + options + VIX + rates + labor + credit)..."
                )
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
                    · ETF 50% {float(takeaway.get("etf_avg", 0)):+.2f}
                    · VIX 15% {float(takeaway.get("vix_score", 0)):+.2f}
                    · Rates 15% {float(takeaway.get("rates_score", 0)):+.2f}
                    · Labor 8% {float(takeaway.get("labor_score", 0)):+.2f}
                    · Credit 12% {float(takeaway.get("credit_score", 0)):+.2f}
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        summary_rows = _market_takeaway_indicator_rows(takeaway)
        if summary_rows:
            st.markdown("###### Indicator summary")
            _render_indicator_summary_table(summary_rows)
            st.caption(
                "Weights sum to 100%. Open Rates / Labor / Credit below for the full macro panels; "
                "open SPY·QQQ·DIA / VIX cards for tape detail."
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
        st.info(
            "Click **Build market takeaway** for the SPY·QQQ·DIA·VIX·rates·labor·credit net read before opening any card."
        )


def _ensure_cost_of_money_cache() -> dict:
    """Shared live rates+labor snapshot for the Rates and Labor cards."""
    cache_key = "home_cost_of_money_read"
    if cache_key not in st.session_state:
        try:
            with st.spinner("Loading rates & labor snapshot..."):
                st.session_state[cache_key] = get_cost_of_money_read()
        except Exception as exc:  # noqa: BLE001
            st.session_state[cache_key] = {
                "available": False,
                "headline": "Cost of money: unavailable",
                "regime": "Unavailable",
                "regime_color": "yellow",
                "score": 0.0,
                "treasury_10y": {},
                "labor": {
                    "available": False,
                    "headline": "Labor market: unavailable",
                    "regime": "Unavailable",
                    "regime_color": "yellow",
                    "score": 0.0,
                    "scenario": "Unavailable",
                    "nonfarm_payroll": {},
                    "unemployment": {},
                    "interpretation": str(exc),
                    "note": str(exc),
                },
                "interpretation": str(exc),
                "source": "Unavailable",
                "note": str(exc),
            }
    return st.session_state.get(cache_key) or {}


def _ensure_credit_stress_cache() -> dict:
    """Live High Yield OAS snapshot for the Credit card."""
    cache_key = "home_credit_stress_read"
    if cache_key not in st.session_state:
        try:
            with st.spinner("Loading High Yield OAS credit snapshot..."):
                st.session_state[cache_key] = get_credit_stress_read()
        except Exception as exc:  # noqa: BLE001
            st.session_state[cache_key] = {
                "available": False,
                "headline": "Credit stress: unavailable",
                "regime": "Unavailable",
                "regime_color": "yellow",
                "score": 0.0,
                "band": "Unavailable",
                "high_yield_oas": {},
                "interpretation": str(exc),
                "source": "Unavailable",
                "note": str(exc),
                "band_table": [],
            }
    return st.session_state.get(cache_key) or {}


def _render_macro_risk_cards() -> None:
    """Rates, Labor, and Credit cards under ETF / VIX — each with its own Open button."""
    st.caption(
        "Rates = discount-rate backdrop. Labor = soft-landing paradox. "
        "Credit = High Yield OAS systemic credit-stress check."
    )
    cost = _ensure_cost_of_money_cache()
    credit = _ensure_credit_stress_cache()
    rates_col, labor_col, credit_col = st.columns(3)
    with rates_col:
        _render_cost_of_money_card(cost)
    with labor_col:
        _render_labor_market_card(cost)
    with credit_col:
        _render_credit_stress_card(credit)


def _render_cost_of_money_card(cost: dict) -> None:
    """Rates card with Open / Refresh."""
    cache_key = "home_cost_of_money_read"
    t10 = cost.get("treasury_10y") or {}
    selected = st.session_state.get("home_selected_market_panel") == "cost_of_money"

    left, right = st.columns([3, 1])
    with left:
        value_txt = "—" if t10.get("value") is None else f"{float(t10['value']):.3f}%"
        bp = t10.get("change_bp")
        delta_txt = None if bp is None else f"{float(bp):+.2f} bp"
        # Rising yields = tighter financial conditions → inverse coloring.
        delta_value = None if bp is None else -float(bp)
        render_metric_card(
            "Cost of money · Rates",
            value_txt,
            delta=None if delta_txt is None else f"10Y {delta_txt}",
            delta_value=delta_value,
            secondary_delta=str(cost.get("regime") or "—"),
            secondary_delta_value=float(cost.get("score") or 0.0),
            clickable=True,
        )
        st.caption(
            f"{cost.get('headline', 'Cost of money')} · score {float(cost.get('score', 0)):+.2f}. "
            "Open Rates for Treasuries, CPI, Brent, and transmission channels."
        )
    with right:
        if st.button(
            "Open Rates",
            key="home_open_cost_of_money",
            use_container_width=True,
            type="primary" if selected else "secondary",
        ):
            st.session_state.home_selected_market_panel = "cost_of_money"
            st.session_state.pop("home_selected_index_symbol", None)
            st.rerun()
        if st.button(
            "Refresh Rates",
            key="home_refresh_cost_of_money",
            use_container_width=True,
        ):
            st.session_state.pop(cache_key, None)
            st.rerun()


def _render_labor_market_card(cost: dict) -> None:
    """Labor card with Open / Refresh."""
    cache_key = "home_cost_of_money_read"
    labor = cost.get("labor") or {}
    payroll = labor.get("nonfarm_payroll") or {}
    selected = st.session_state.get("home_selected_market_panel") == "labor_market"

    left, right = st.columns([3, 1])
    with left:
        change_k = payroll.get("change_k")
        value_txt = "—" if change_k is None else f"{float(change_k):+,.0f}k"
        u_rate = (labor.get("unemployment") or {}).get("value")
        secondary = str(labor.get("regime") or "—")
        # Soft-landing score already signed: higher is better for the paradox lane.
        render_metric_card(
            "Labor market · Soft landing",
            value_txt,
            delta=None if u_rate is None else f"U-rate {float(u_rate):.2f}%",
            delta_value=None if labor.get("score") is None else float(labor.get("score") or 0.0),
            secondary_delta=secondary,
            secondary_delta_value=float(labor.get("score") or 0.0),
            clickable=True,
        )
        st.caption(
            f"{labor.get('headline', 'Labor market')} · score {float(labor.get('score', 0)):+.2f} · "
            f"{labor.get('scenario', '—')}. Open Labor for the too-hot / too-cold paradox."
        )
    with right:
        if st.button(
            "Open Labor",
            key="home_open_labor_market",
            use_container_width=True,
            type="primary" if selected else "secondary",
        ):
            st.session_state.home_selected_market_panel = "labor_market"
            st.session_state.pop("home_selected_index_symbol", None)
            st.rerun()
        if st.button(
            "Refresh Labor",
            key="home_refresh_labor_market",
            use_container_width=True,
        ):
            st.session_state.pop(cache_key, None)
            st.rerun()


def _render_credit_stress_card(credit: dict) -> None:
    """Credit / High Yield OAS card with Open / Refresh."""
    cache_key = "home_credit_stress_read"
    hy = credit.get("high_yield_oas") or {}
    selected = st.session_state.get("home_selected_market_panel") == "credit_stress"

    left, right = st.columns([3, 1])
    with left:
        value_bp = hy.get("value_bp")
        value_txt = "—" if value_bp is None else f"{float(value_bp):.0f} bp"
        change_5d = hy.get("change_bp_5d")
        # Wider spreads = worse for systemic risk → inverse coloring on the move.
        delta_value = None if change_5d is None else -float(change_5d)
        render_metric_card(
            "Credit stress · HY OAS",
            value_txt,
            delta=None if change_5d is None else f"~5d {float(change_5d):+.0f} bp",
            delta_value=delta_value,
            secondary_delta=str(credit.get("regime") or "—"),
            secondary_delta_value=float(credit.get("score") or 0.0),
            clickable=True,
        )
        st.caption(
            f"{credit.get('headline', 'Credit stress')} · score {float(credit.get('score', 0)):+.2f} · "
            f"{credit.get('band', '—')}. Open Credit for systemic crisis context."
        )
    with right:
        if st.button(
            "Open Credit",
            key="home_open_credit_stress",
            use_container_width=True,
            type="primary" if selected else "secondary",
        ):
            st.session_state.home_selected_market_panel = "credit_stress"
            st.session_state.pop("home_selected_index_symbol", None)
            st.rerun()
        if st.button(
            "Refresh Credit",
            key="home_refresh_credit_stress",
            use_container_width=True,
        ):
            st.session_state.pop(cache_key, None)
            st.rerun()


def _render_cost_of_money_detail() -> None:
    """Expanded cost-of-money panel (same interaction pattern as Open VIX)."""
    cost = _ensure_cost_of_money_cache()

    color = _DIRECTION_COLORS.get(str(cost.get("regime_color", "yellow")), "#c9a227")
    t10 = cost.get("treasury_10y") or {}
    t2 = cost.get("treasury_2y") or {}
    cpi = cost.get("cpi_yoy") or {}
    brent = cost.get("brent") or {}
    curve = cost.get("curve_10y_2y") or {}
    fed = cost.get("fed_funds") or {}
    wacc = cost.get("illustrative_wacc") or {}

    st.markdown("##### Cost of money — systemic discount-rate risk")
    st.caption(
        f"Sources: {cost.get('source', 'Unavailable')}. {cost.get('note', '')}"
    )

    # Cost-of-money deltas use inverse colors: higher rates / inflation / oil → red ↑ (tighter).
    # Do not put labels like "Prior …" or "10Y + ERP" in delta — Streamlit parses them as signed moves.
    cpi_delta = None
    cpi_help = "YoY inflation proxy"
    if cpi.get("value") is not None and cpi.get("prior") is not None:
        cpi_delta = f"{float(cpi['value']) - float(cpi['prior']):+.2f} pp"
        cpi_help = f"Prior YoY {float(cpi['prior']):.2f}%"
    wacc_help = "Illustrative market discount rate (not a company WACC)"
    if wacc.get("risk_free") is not None:
        wacc_help = (
            f"10Y {float(wacc['risk_free']):.2f}% + ERP "
            f"{float(wacc.get('erp_pct', 5)):.1f}% — illustrative, not a company WACC"
        )

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    with c1:
        st.metric(
            "Treasury 10Y",
            "—" if t10.get("value") is None else f"{float(t10['value']):.3f}%",
            None if t10.get("change_bp") is None else f"{float(t10['change_bp']):+.2f} bp",
            delta_color="inverse",
            help="Rising yields tighten discount rates (shown red).",
        )
    with c2:
        st.metric(
            "Treasury 2Y",
            "—" if t2.get("value") is None else f"{float(t2['value']):.3f}%",
            None if t2.get("change_bp") is None else f"{float(t2['change_bp']):+.2f} bp",
            delta_color="inverse",
            help="Front-end policy / rate path proxy.",
        )
    with c3:
        st.metric(
            str(cpi.get("label") or "CPI YoY (inflation proxy)"),
            "—" if cpi.get("value") is None else f"{float(cpi['value']):.2f}%",
            cpi_delta,
            delta_color="inverse",
            help=cpi_help,
        )
    with c4:
        st.metric(
            "Brent",
            "—" if brent.get("value") is None else f"USD {float(brent['value']):.2f}",
            None if brent.get("change_pct") is None else f"{float(brent['change_pct']):+.2f}%",
            delta_color="inverse",
            help="Oil up = inflation pressure (shown red in this rates panel).",
        )
    with c5:
        st.metric(
            "Illustrative WACC",
            "—" if wacc.get("value") is None else f"{float(wacc['value']):.2f}%",
            None,
            help=wacc_help,
        )
        if wacc.get("risk_free") is not None:
            st.caption(
                f"10Y {float(wacc['risk_free']):.2f}% + ERP "
                f"{float(wacc.get('erp_pct', 5)):.1f}%"
            )
    with c6:
        if st.button("Close Rates detail", key="home_close_cost_of_money"):
            st.session_state.pop("home_selected_market_panel", None)
            st.rerun()

    st.markdown(
        f"""
        <div style="border:1px solid #d8dee6;border-left:6px solid {color};border-radius:8px;
                    padding:12px 14px;margin:8px 0 12px 0;background:#ffffff;">
            <div style="font-size:18px;font-weight:700;color:{color};">{cost.get("headline", "Cost of money")}</div>
            <div style="margin-top:6px;font-size:12px;color:#6b7c93;">
                Score {float(cost.get("score", 0)):+.2f}
                · Curve {curve.get("shape", "—")}
                {"" if curve.get("spread") is None else f"({float(curve['spread']):+.2f} pp 10Y−2Y)"}
                · Fed funds {fed.get("value", "—")}{"%" if fed.get("value") is not None else ""}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown(str(cost.get("interpretation") or "Cost-of-money interpretation unavailable."))

    st.markdown("###### Rate transmission channels")
    transmission = cost.get("transmission_table") or []
    if transmission:
        st.dataframe(transmission, use_container_width=True, hide_index=True)
        st.caption(
            "These channels explain how a higher risk-free rate can compress equity valuations "
            "even when company fundamentals look fine."
        )


def _render_labor_market_detail() -> None:
    """Expanded labor soft-landing panel (own Open Labor button)."""
    cost = _ensure_cost_of_money_cache()
    labor = cost.get("labor") or {}
    payroll = labor.get("nonfarm_payroll") or {}
    jobless = labor.get("unemployment") or {}
    labor_color = _DIRECTION_COLORS.get(str(labor.get("regime_color", "yellow")), "#c9a227")

    st.markdown("##### Labor market paradox — soft landing vs too hot / too cold")
    st.caption(str(labor.get("note") or cost.get("note") or ""))

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        change_k = payroll.get("change_k")
        st.metric(
            "Nonfarm payrolls MoM",
            "—" if change_k is None else f"{float(change_k):+,.0f}k",
            help="Official BLS total nonfarm payroll change (Friday jobs print).",
        )
        if payroll.get("prior_change_k") is not None:
            st.caption(f"Prior MoM {float(payroll['prior_change_k']):+,.0f}k")
    with c2:
        u_val = jobless.get("value")
        u_delta = None
        if jobless.get("change_pp") is not None:
            u_delta = f"{float(jobless['change_pp']):+.2f} pp"
        st.metric(
            "Unemployment rate",
            "—" if u_val is None else f"{float(u_val):.2f}%",
            u_delta,
            delta_color="inverse",
            help="Rising unemployment can signal demand risk; falling too fast with hot jobs can keep policy tight.",
        )
    with c3:
        st.metric(
            "Labor lane",
            str(labor.get("scenario") or "—"),
            None if labor.get("score") is None else f"Score {float(labor.get('score', 0)):+.2f}",
            delta_color="off",
        )
    with c4:
        if st.button("Close Labor detail", key="home_close_labor_market"):
            st.session_state.pop("home_selected_market_panel", None)
            st.rerun()

    st.markdown(
        f"""
        <div style="border:1px solid #d8dee6;border-left:6px solid {labor_color};border-radius:8px;
                    padding:12px 14px;margin:8px 0 12px 0;background:#ffffff;">
            <div style="font-size:18px;font-weight:700;color:{labor_color};">
                {labor.get("headline", "Labor market")}
            </div>
            <div style="margin-top:6px;font-size:12px;color:#6b7c93;">
                Score {float(labor.get("score", 0)):+.2f}
                · Scenario {labor.get("scenario", "—")}
                · Composite weight 8%
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(str(labor.get("interpretation") or "Labor interpretation unavailable."))

    st.markdown("###### Soft-landing paradox")
    paradox = cost.get("labor_paradox_table") or labor.get("paradox_table") or []
    if paradox:
        st.dataframe(paradox, use_container_width=True, hide_index=True)
    st.caption(
        "We do not want employment that is extremely strong or extremely weak — "
        "an orderly cooling that eases inflation without destroying demand is the preferred path."
    )


def _render_credit_stress_detail() -> None:
    """Expanded High Yield OAS / systemic credit-stress panel."""
    credit = _ensure_credit_stress_cache()
    hy = credit.get("high_yield_oas") or {}
    color = _DIRECTION_COLORS.get(str(credit.get("regime_color", "yellow")), "#c9a227")

    st.markdown("##### Systemic credit stress — High Yield OAS")
    st.caption(
        f"Active source: {credit.get('source', 'Unavailable')} · series {credit.get('series_id', 'BAMLH0A0HYM2')}. "
        "Failover order: GovSpending → GraphiQuestor → FRED API (optional key) → FRED CSV → stale cache. "
        f"{credit.get('note', '')}"
    )

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        value_bp = hy.get("value_bp")
        day_chg = hy.get("change_bp")
        st.metric(
            "High Yield OAS",
            "—" if value_bp is None else f"{float(value_bp):.0f} bp",
            None if day_chg is None else f"{float(day_chg):+.0f} bp",
            delta_color="inverse",
            help="ICE BofA US High Yield option-adjusted spread vs Treasuries. Wider = more credit stress.",
        )
    with c2:
        chg5 = hy.get("change_bp_5d")
        st.metric(
            "~5-session change",
            "—" if chg5 is None else f"{float(chg5):+.0f} bp",
            delta_color="inverse",
            help="Recent tightening supports risk appetite; sharp widening raises systemic concern.",
        )
        bits = []
        if hy.get("lookback_date"):
            bits.append(f"Since {hy.get('lookback_date')}")
        if chg5 is not None and chg5 <= -10:
            bits.append("tightening = constructive")
        elif chg5 is not None and chg5 >= 20:
            bits.append("widening = stress rising")
        if bits:
            st.caption(" · ".join(bits))
    with c3:
        st.metric(
            "Guide band",
            str(credit.get("band") or "—"),
            None if credit.get("score") is None else f"Score {float(credit.get('score', 0)):+.2f}",
            delta_color="off",
        )
    with c4:
        if st.button("Close Credit detail", key="home_close_credit_stress"):
            st.session_state.pop("home_selected_market_panel", None)
            st.rerun()

    st.markdown(
        f"""
        <div style="border:1px solid #d8dee6;border-left:6px solid {color};border-radius:8px;
                    padding:12px 14px;margin:8px 0 12px 0;background:#ffffff;">
            <div style="font-size:18px;font-weight:700;color:{color};">
                {credit.get("headline", "Credit stress")}
            </div>
            <div style="margin-top:6px;font-size:12px;color:#6b7c93;">
                Score {float(credit.get("score", 0)):+.2f}
                · Composite weight 12%
                · As of {hy.get("date") or "—"}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(str(credit.get("interpretation") or "Credit interpretation unavailable."))

    st.markdown("###### Orientation bands (not universal thresholds)")
    bands = credit.get("band_table") or []
    if bands:
        st.dataframe(bands, use_container_width=True, hide_index=True)
    st.caption(
        "A reading near 350 bp with recent tightening is not, by itself, consistent with a severe credit crisis — "
        "one reason not to liquidate equity exposure indiscriminately when stocks wobble but credit stays orderly."
    )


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
                st.session_state.pop("home_selected_market_panel", None)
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
