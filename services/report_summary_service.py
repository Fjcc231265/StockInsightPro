"""Combined technical / fundamental / options directional summary for Reports and Scan Trades."""

from __future__ import annotations

import time
from typing import Any

import pandas as pd

from data.providers.alpha_vantage_provider import SECTOR_ETF_PROXIES
from services.direction_criteria import (
    GOING_DOWN,
    GOING_UP,
    NEWS_COMPOSITE_DOWN,
    NEWS_COMPOSITE_UP,
    OPTIONS_MAX_PAIN_GAP_PCT,
    OPTIONS_PUT_CALL_BEARISH,
    OPTIONS_PUT_CALL_BULLISH,
    SIDEWAYS,
    direction_from_signed_score,
    options_direction_from_signals,
    overall_etf_direction,
    overall_symbol_direction,
)
from services.fundamental_data_service import get_fundamental_health_label, get_written_fundamental_analysis
from services.market_data_service import (
    get_cost_of_money_read,
    get_credit_stress_read,
    get_quote_summary,
    get_vix_market_read,
)
from services.news_data_service import get_news_sentiment_summary
from services.options_data_service import get_options_kpis
from services.technical_data_service import get_technical_trend_label, get_written_technical_analysis

# Re-export shared vocabulary for existing callers (scan trades, UI, etc.).
__all__ = ["GOING_UP", "GOING_DOWN", "SIDEWAYS"]

MARKET_LEAN_STRONG = "Strong Risk-on"
MARKET_LEAN_MODERATE = "Moderate Risk-on"
MARKET_LEAN_NEUTRAL = "Neutral"
MARKET_LEAN_DEFENSIVE = "Defensive / Risk-off"
MARKET_LEAN_EXTREME = "Extreme Risk-off"

DEFAULT_MARKET_ETFS = ("SPY", "QQQ", "DIA")
DEFAULT_SECTOR_ETFS = tuple(item["symbol"] for item in SECTOR_ETF_PROXIES)

# Style buckets for sector-rotation lean (ETF proxies).
_SECTOR_STYLE = {
    "XLK": "Growth",
    "XLC": "Growth",
    "XLY": "Cyclical",
    "XLF": "Cyclical",
    "XLV": "Defensive",
    "XLI": "Cyclical",
    "XLE": "Cyclical",
    "XLP": "Defensive",
    "XLU": "Defensive",
    "XLRE": "Defensive",
    "XLB": "Cyclical",
}


def build_summary_report(ticker: str) -> dict[str, Any]:
    """Build a directional wrap-up from technical, fundamental, options, and news sentiment."""
    quote = get_quote_summary(ticker)
    price = quote.get("price")

    technical_analysis = _safe_text(get_written_technical_analysis, ticker)
    technical_label = get_technical_trend_label(technical_analysis)
    technical = _score_technical(technical_label, technical_analysis)

    fundamental_analysis = _safe_text(get_written_fundamental_analysis, ticker)
    fundamental_label = get_fundamental_health_label(fundamental_analysis)
    fundamental = _score_fundamental(fundamental_label, fundamental_analysis)

    options_kpis = get_options_kpis(ticker)
    options = _score_options(options_kpis, price)

    sentiment_summary = get_news_sentiment_summary(ticker, limit=20)
    sentiment = _score_sentiment(sentiment_summary)

    score = (
        float(technical["score"])
        + float(fundamental["score"])
        + float(options["score"])
        + float(sentiment["score"])
    )
    direction, color, opinion = overall_symbol_direction(score)
    stance = _investment_stance(direction, score)
    rationales = [
        technical["rationale"],
        fundamental["rationale"],
        options["rationale"],
        sentiment["rationale"],
    ]

    narrative = f"""AI SUMMARY REPORT — {ticker}

Current price: {_format_price(price)}
Overall directional opinion: {direction}
Signal color: {color.upper()}
Composite score (Technical + Fundamental + Options + Sentiment): {score:+.1f}
Stance: {stance}

Bottom line:
{opinion}

Technical takeaway:
{technical["takeaway"]}

Fundamental takeaway:
{fundamental["takeaway"]}

Options intelligence takeaway:
{options["takeaway"]}

News & sentiment takeaway:
{sentiment["takeaway"]}

Rationale:
- {technical["rationale"]}
- {fundamental["rationale"]}
- {options["rationale"]}
- {sentiment["rationale"]}

What would change the view:
- More bullish: price confirms above resistance with supportive volume, fundamentals remain healthy, options positioning supports higher strikes, and news tone improves.
- More sideways: technical trend stays mixed, fundamentals are adequate but not accelerating, options positioning remains balanced, and news tone is neutral.
- More bearish: price loses support, fundamental health weakens, options data shows defensive put demand, or news sentiment turns clearly negative.

DISCLAIMER: This is an analytical synthesis, not investment advice."""

    return {
        "ticker": ticker.upper(),
        "price": price,
        "direction": direction,
        "color": color,
        "score": score,
        "stance": stance,
        "opinion": opinion,
        "technical": technical,
        "fundamental": fundamental,
        "options": options,
        "sentiment": sentiment,
        "rationales": rationales,
        "narrative": narrative,
    }


def build_symbol_net_takeaway(ticker: str) -> dict[str, Any]:
    """Symbol Dashboard net takeaway: same four-pillar report with a clear headline."""
    report = build_summary_report(ticker)
    direction = str(report.get("direction", SIDEWAYS))
    # Keep the same Going up / Going down / Sideways vocabulary used in the score chips.
    report["headline"] = f"{ticker.upper()}: {direction}"
    report["recommendation"] = str(report.get("opinion", ""))
    return report


def build_etf_directional_summary(ticker: str) -> dict[str, Any]:
    """Technical + options only synthesis for index ETF market reads (no fundamentals)."""
    quote = get_quote_summary(ticker)
    price = quote.get("price")

    technical_analysis = _safe_text(get_written_technical_analysis, ticker)
    technical_label = get_technical_trend_label(technical_analysis)
    technical = _score_technical(technical_label, technical_analysis)

    options_kpis = get_options_kpis(ticker)
    options = _score_options(options_kpis, price)

    score = float(technical["score"]) + float(options["score"])
    direction, color, opinion = overall_etf_direction(score)
    stance = _investment_stance(direction, score)

    narrative = f"""ETF MARKET SNAPSHOT — {ticker}

Current price: {_format_price(price)}
Overall direction: {direction}
Signal color: {color.upper()}
Composite score (Technical + Options): {score:+.1f}
Technical score: {float(technical['score']):+.1f} ({technical['label']})
Options score: {float(options['score']):+.1f} ({options['label']})
Stance: {stance}

Bottom line:
{opinion}

Technical takeaway:
{technical["takeaway"]}

Options takeaway:
{options["takeaway"]}

DISCLAIMER: Analytical synthesis only — not investment advice."""

    return {
        "ticker": ticker.upper(),
        "price": price,
        "direction": direction,
        "color": color,
        "score": score,
        "stance": stance,
        "opinion": opinion,
        "technical": technical,
        "options": options,
        "narrative": narrative,
    }


def overall_direction_etf(score: float) -> tuple[str, str, str]:
    """Direction thresholds for ETF tech+options composites (typical range about -2 to +2)."""
    return overall_etf_direction(score)


def _investment_stance(direction: str, score: float) -> str:
    """Plain-language invest / wait / avoid lean from the composite."""
    if direction == GOING_UP:
        return f"Lean: consider long exposure (composite {score:+.1f})"
    if direction == GOING_DOWN:
        return f"Lean: avoid new longs / favor defense (composite {score:+.1f})"
    return f"Lean: wait — no clear edge yet (composite {score:+.1f})"


def build_market_net_takeaway(
    etfs: tuple[str, ...] = DEFAULT_MARKET_ETFS,
    *,
    progress_callback=None,
) -> dict[str, Any]:
    """
    Cross-market net takeaway for Market Snapshot (before opening any ETF).
    Full technical (daily/weekly/monthly) + options leans for SPY/QQQ/DIA, plus VIX.
    """
    etf_reports: list[dict[str, Any]] = []

    def _emit(message: str) -> None:
        if progress_callback:
            progress_callback(message)

    _emit("Reading VIX fear/volatility regime...")
    vix = get_vix_market_read(periods=90)
    vix_score, vix_note = _vix_to_market_score(vix)

    _emit("Reading cost of money + labor (Treasury, CPI, Brent, NFP, unemployment)...")
    try:
        cost_of_money = get_cost_of_money_read()
    except Exception as exc:  # noqa: BLE001
        cost_of_money = {
            "available": False,
            "score": 0.0,
            "regime": "Unavailable",
            "headline": "Cost of money: unavailable",
            "interpretation": str(exc),
            "regime_color": "yellow",
            "labor": {
                "available": False,
                "score": 0.0,
                "regime": "Unavailable",
                "headline": "Labor market: unavailable",
            },
        }
    rates_score = float(cost_of_money.get("score") or 0.0)
    labor = cost_of_money.get("labor") or {}
    labor_score = float(labor.get("score") or 0.0)

    _emit("Reading High Yield OAS credit-stress backdrop (FRED)...")
    try:
        credit_stress = get_credit_stress_read()
    except Exception as exc:  # noqa: BLE001
        credit_stress = {
            "available": False,
            "score": 0.0,
            "regime": "Unavailable",
            "headline": "Credit stress: unavailable",
            "interpretation": str(exc),
            "regime_color": "yellow",
        }
    credit_score = float(credit_stress.get("score") or 0.0)

    for index, symbol in enumerate(etfs, start=1):
        _emit(f"Full technical + options for {symbol} ({index}/{len(etfs)})...")
        try:
            etf_reports.append(build_etf_directional_summary(symbol))
        except Exception as exc:  # noqa: BLE001
            etf_reports.append(
                {
                    "ticker": symbol.upper(),
                    "direction": "Unavailable",
                    "color": "yellow",
                    "score": 0.0,
                    "stance": f"Unavailable: {exc}",
                    "technical": {"label": "Unavailable", "score": 0.0},
                    "options": {"label": "Unavailable", "score": 0.0},
                    "error": str(exc),
                }
            )

    usable = [r for r in etf_reports if r.get("direction") != "Unavailable"]
    etf_avg = (
        sum(float(r.get("score", 0.0)) for r in usable) / len(usable) if usable else 0.0
    )

    # ETFs dominate; VIX/rates get a bit more than credit; labor is lower-frequency so lighter.
    composite = round(
        0.50 * etf_avg
        + 0.15 * vix_score
        + 0.15 * rates_score
        + 0.08 * labor_score
        + 0.12 * credit_score,
        2,
    )
    lean = classify_market_lean_regime(
        composite,
        etf_reports,
        vix,
        cost_of_money=cost_of_money,
        credit_stress=credit_stress,
    )
    _emit("Market takeaway ready.")

    return {
        "headline": lean["headline"],
        "lean_regime": lean["regime"],
        "lean_reason": lean["reason"],
        "recommendation": lean["recommendation"],
        "color": lean["color"],
        "composite": composite,
        "etf_avg": round(etf_avg, 2),
        "vix_score": vix_score,
        "vix_note": vix_note,
        "vix": vix,
        "rates_score": rates_score,
        "labor_score": labor_score,
        "credit_score": credit_score,
        "cost_of_money": cost_of_money,
        "credit_stress": credit_stress,
        "etfs": etf_reports,
    }


def _vix_to_market_score(vix: dict[str, Any]) -> tuple[float, str]:
    """Map VIX regime into a signed contribution for the market net takeaway."""
    regime = str(vix.get("regime", "")).lower()
    change = float(vix.get("change_pct") or 0.0)
    level = vix.get("level")
    level_bit = f" @ {float(level):.1f}" if level is not None else ""

    if "extreme" in regime:
        score = -1.0
    elif "high" in regime:
        score = -0.75
    elif "elevated" in regime:
        score = -0.4
    elif "calm" in regime:
        score = 0.6
    else:  # normal / unknown
        score = 0.1

    # Rising fear trims the score; falling fear supports risk-on.
    if change >= 3:
        score -= 0.25
    elif change <= -3:
        score += 0.2

    score = max(-1.0, min(1.0, score))
    percentile = vix.get("percentile")
    pct_bit = f", {float(percentile):.0f}th pct" if percentile is not None and not vix.get("is_spot_vix") else ""
    hint = vix.get("spot_band_hint")
    hint_bit = f"; if spot-scale → {hint}" if hint and not vix.get("is_spot_vix") else ""
    note = (
        f"{vix.get('regime', 'Unknown')}{level_bit}{pct_bit} "
        f"(day {change:+.1f}%{hint_bit}) → VIX contrib {score:+.2f}"
    )
    return score, note


def classify_market_lean_regime(
    composite: float,
    etf_reports: list[dict[str, Any]],
    vix: dict[str, Any],
    *,
    cost_of_money: dict[str, Any] | None = None,
    credit_stress: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Single market-lean criterion shared by Market Snapshot and the playbook."""
    bullish = sum(1 for r in etf_reports if r.get("direction") == GOING_UP)
    bearish = sum(1 for r in etf_reports if r.get("direction") == GOING_DOWN)
    vix_regime = str(vix.get("regime", "Unknown"))
    vix_regime_l = vix_regime.lower()
    rates = cost_of_money or {}
    credit = credit_stress or {}
    rates_regime = str(rates.get("regime") or "Unavailable")
    labor = rates.get("labor") or {}
    labor_regime = str(labor.get("regime") or "Unavailable")
    labor_scenario = str(labor.get("scenario") or "")
    credit_regime = str(credit.get("regime") or "Unavailable")
    credit_score = float(credit.get("score") or 0.0)
    hy = credit.get("high_yield_oas") or {}
    ten_year = (rates.get("treasury_10y") or {}).get("value")
    rates_bit = (
        f" Cost of money: {rates_regime}"
        + (f" (10Y {float(ten_year):.2f}%)" if ten_year is not None else "")
        + "."
    )
    labor_bit = (
        f" Labor: {labor_regime}"
        + (f" ({labor_scenario})" if labor_scenario and labor_scenario != "Unavailable" else "")
        + "."
    )
    credit_bit = (
        f" Credit: {credit_regime}"
        + (f" (HY OAS {float(hy['value_bp']):.0f} bp)" if hy.get("value_bp") is not None else "")
        + "."
    )
    elevated_rates = bool(rates.get("elevated_10y")) or "elevated" in rates_regime.lower()
    labor_stress = any(
        token in labor_regime.lower()
        for token in ("hawkish", "soft labor", "uncomfortable", "demand risk", "rate-pressure")
    ) and float(labor.get("score") or 0.0) <= -0.35
    credit_stress_flag = credit_score <= -0.4 or any(
        token in credit_regime.lower() for token in ("severe", "elevated systemic", "rising systemic")
    )
    labels = ", ".join(
        f"{r.get('ticker')}: {r.get('direction')}" for r in etf_reports if r.get("ticker")
    )
    detail = f"VIX regime: {vix_regime}.{rates_bit}{labor_bit}{credit_bit} Detail: {labels}."

    # Extreme is reserved for crisis-level stress: deeply negative composite,
    # spot VIX at extreme levels, or severe credit stress. A relative VIXY
    # "Extreme (proxy)" percentile is high fear, not crisis cash posture.
    spot_extreme = bool(vix.get("is_spot_vix")) and vix_regime_l.strip() == "extreme"
    severe_credit = "severe" in credit_regime.lower() or credit_score <= -0.7
    extreme = composite <= -0.85 or spot_extreme or severe_credit

    if extreme:
        regime = MARKET_LEAN_EXTREME
        color = "red"
        recommendation = (
            "Crisis-level stress is present — preserve capital and wait for stabilization "
            f"before adding index risk. Composite {composite:+.2f}. {detail}"
        )
        reason = (
            f"Composite {composite:+.2f}, spot extreme VIX, or severe credit stress "
            "point to capital preservation first."
        )
    elif (
        composite <= -0.7
        or "extreme" in vix_regime_l
        or "high fear" in vix_regime_l
        or elevated_rates
        or labor_stress
        or credit_stress_flag
    ):
        regime = MARKET_LEAN_DEFENSIVE
        color = "red"
        recommendation = (
            "Evidence points to elevated stress across tape, rates, labor, and/or credit markets — "
            f"avoid initiating new long index positions for now. {detail}"
        )
        reason = (
            f"Composite {composite:+.2f} with stress in tape, volatility, rates, labor, or credit "
            "favors defense over new index risk."
        )
    elif (
        composite >= 0.7
        and "elevated" not in vix_regime_l
        and "high" not in vix_regime_l
        and "extreme" not in vix_regime_l
        and not elevated_rates
        and not labor_stress
        and not credit_stress_flag
    ):
        regime = MARKET_LEAN_STRONG
        color = "green"
        recommendation = (
            "Index ETFs, VIX, rates, labor, and credit jointly support selective long exposure "
            f"({bullish} bullish / {bearish} bearish among SPY·QQQ·DIA). {detail}"
        )
        reason = (
            f"Constructive backdrop (composite {composite:+.2f}) — look for active opportunities with risk controls."
        )
    elif composite >= 0.25:
        regime = MARKET_LEAN_MODERATE
        color = "green"
        recommendation = (
            "Bias mildly favors longs, but confirmation still matters — size carefully and respect rates, labor, and credit. "
            f"{detail}"
        )
        reason = (
            f"Mildly constructive lean (composite {composite:+.2f}) — add exposure selectively, not all-in."
        )
    else:
        regime = MARKET_LEAN_NEUTRAL
        color = "yellow"
        recommendation = (
            "SPY, QQQ, DIA, VIX, rates, labor, and credit signals do not agree on a clean direction — "
            f"wait for clearer confirmation before adding risk. {detail}"
        )
        reason = (
            f"No clean directional edge (composite {composite:+.2f}) — keep dry powder and trade selectively."
        )

    return {
        "regime": regime,
        "headline": f"Market lean: {regime}",
        "color": color,
        "recommendation": recommendation,
        "reason": reason,
    }


def classify_market_lean_from_takeaway(takeaway: dict[str, Any]) -> dict[str, str]:
    """Recompute the shared lean from a stored market takeaway."""
    return classify_market_lean_regime(
        float(takeaway.get("composite") or 0.0),
        list(takeaway.get("etfs") or []),
        dict(takeaway.get("vix") or {}),
        cost_of_money=takeaway.get("cost_of_money") or {},
        credit_stress=takeaway.get("credit_stress") or {},
    )


def _market_net_recommendation(
    composite: float,
    etf_reports: list[dict[str, Any]],
    vix: dict[str, Any],
    *,
    cost_of_money: dict[str, Any] | None = None,
    credit_stress: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    """One-line market state + actionable lean for the snapshot header."""
    lean = classify_market_lean_regime(
        composite,
        etf_reports,
        vix,
        cost_of_money=cost_of_money,
        credit_stress=credit_stress,
    )
    return lean["headline"], lean["color"], lean["recommendation"]


def build_sector_net_takeaway(
    sector_df: pd.DataFrame,
    etfs: tuple[str, ...] | None = None,
    *,
    progress_callback=None,
    deep: bool = True,
) -> dict[str, Any]:
    """
    Cross-sector net takeaway for Sector Analysis.

    Always includes Alpha Vantage sector-ETF performance leadership.
    When deep=True, also runs technical + options synthesis per sector ETF
    (same engine as Market Snapshot ETF cards: written multi-timeframe technical
    + near-term options KPIs).
    """
    symbols = etfs or DEFAULT_SECTOR_ETFS
    started = time.time()

    def _emit(message: str, *, step: int | None = None, total: int | None = None) -> None:
        if progress_callback:
            progress_callback(message, step=step, total=total)

    _emit("Scoring sector ETF performance leadership...", step=0, total=len(symbols) + 1)
    performance = _sector_performance_lean(sector_df)

    etf_reports: list[dict[str, Any]] = []
    if deep:
        for index, symbol in enumerate(symbols, start=1):
            _emit(
                f"Full technical + options for {symbol} ({index}/{len(symbols)})...",
                step=index,
                total=len(symbols) + 1,
            )
            try:
                report = build_etf_directional_summary(symbol)
                sector_name = _sector_name_for_symbol(sector_df, symbol)
                report["sector"] = sector_name
                options = report.get("options") or {}
                report["options_live"] = "unavailable" not in str(options.get("label", "")).lower()
                etf_reports.append(report)
            except Exception as exc:  # noqa: BLE001
                etf_reports.append(
                    {
                        "ticker": symbol.upper(),
                        "sector": _sector_name_for_symbol(sector_df, symbol),
                        "direction": "Unavailable",
                        "color": "yellow",
                        "score": 0.0,
                        "stance": f"Unavailable: {exc}",
                        "technical": {"label": "Unavailable", "score": 0.0},
                        "options": {"label": "Unavailable", "score": 0.0},
                        "options_live": False,
                        "error": str(exc),
                    }
                )

    usable = [r for r in etf_reports if r.get("direction") != "Unavailable"]
    etf_avg = (
        sum(float(r.get("score", 0.0)) for r in usable) / len(usable) if usable else 0.0
    )
    perf_score = float(performance.get("score", 0.0))
    options_live = sum(1 for r in etf_reports if r.get("options_live"))
    elapsed = round(time.time() - started, 1)

    # Weight performance leadership with optional deep tech+options tape.
    if usable:
        composite = round(0.45 * perf_score + 0.55 * etf_avg, 2)
    else:
        composite = round(perf_score, 2)

    headline, color, recommendation = _sector_net_recommendation(
        composite, performance, etf_reports
    )
    _emit(
        f"Sector takeaway ready · deep {len(usable)}/{len(symbols)} · {elapsed:.0f}s",
        step=len(symbols) + 1,
        total=len(symbols) + 1,
    )

    return {
        "headline": headline,
        "recommendation": recommendation,
        "color": color,
        "composite": composite,
        "etf_avg": round(etf_avg, 2),
        "performance_score": round(perf_score, 2),
        "performance": performance,
        "etfs": etf_reports,
        "deep": bool(usable),
        "deep_ok": len(usable),
        "deep_total": len(symbols),
        "options_live": options_live,
        "elapsed_seconds": elapsed,
        "coverage_note": (
            f"Deep tape: technical + options for {len(usable)}/{len(symbols)} sector ETFs "
            f"in {elapsed:.0f}s · options live on {options_live}/{len(symbols)}. "
            "Often faster than Market Snapshot because sector daily/monthly histories "
            "were already warmed by Sector performance."
        ),
    }


def _sector_name_for_symbol(sector_df: pd.DataFrame, symbol: str) -> str:
    """Resolve sector label for an ETF proxy symbol."""
    if sector_df is None or sector_df.empty or "ETF" not in sector_df.columns:
        return symbol
    matches = sector_df[sector_df["ETF"].astype(str).str.upper() == symbol.upper()]
    if matches.empty or "Sector" not in matches.columns:
        return symbol
    return str(matches.iloc[0]["Sector"])


def _sector_performance_lean(sector_df: pd.DataFrame) -> dict[str, Any]:
    """Leadership lean from sector ETF returns / momentum labels (Alpha Vantage proxies)."""
    if sector_df is None or sector_df.empty:
        return {
            "score": 0.0,
            "bullish": 0,
            "bearish": 0,
            "neutral": 0,
            "leaders": [],
            "laggards": [],
            "growth_avg_1m": None,
            "defensive_avg_1m": None,
            "rotation": "Unknown",
            "summary": "Sector performance data unavailable.",
        }

    frame = sector_df.copy()
    if "1M %" not in frame.columns:
        frame["1M %"] = 0.0
    frame["1M %"] = pd.to_numeric(frame["1M %"], errors="coerce").fillna(0.0)
    if "Momentum" not in frame.columns:
        frame["Momentum"] = frame["1M %"].map(
            lambda value: GOING_UP if value > 1 else GOING_DOWN if value < -1 else SIDEWAYS
        )
    if "ETF" in frame.columns:
        frame["ETF"] = frame["ETF"].astype(str).str.upper()
    else:
        frame["ETF"] = ""

    bullish = int((frame["Momentum"].astype(str).str.contains("Going up", case=False, na=False)).sum())
    bearish = int((frame["Momentum"].astype(str).str.contains("Going down", case=False, na=False)).sum())
    neutral = max(0, len(frame) - bullish - bearish)

    # Map momentum breadth into roughly the same -2..+2 band as ETF composites.
    breadth = (bullish - bearish) / max(len(frame), 1)
    avg_1m = float(frame["1M %"].mean())
    score = max(-2.0, min(2.0, (breadth * 1.5) + (avg_1m / 4.0)))

    ranked = frame.sort_values("1M %", ascending=False)
    leaders = [
        {
            "sector": str(row.get("Sector", "")),
            "etf": str(row.get("ETF", "")),
            "one_month": float(row.get("1M %", 0.0)),
            "momentum": str(row.get("Momentum", "")),
        }
        for _, row in ranked.head(3).iterrows()
    ]
    laggards = [
        {
            "sector": str(row.get("Sector", "")),
            "etf": str(row.get("ETF", "")),
            "one_month": float(row.get("1M %", 0.0)),
            "momentum": str(row.get("Momentum", "")),
        }
        for _, row in ranked.tail(3).iloc[::-1].iterrows()
    ]

    growth_mask = frame["ETF"].isin([k for k, v in _SECTOR_STYLE.items() if v == "Growth"])
    defensive_mask = frame["ETF"].isin([k for k, v in _SECTOR_STYLE.items() if v == "Defensive"])
    growth_avg = float(frame.loc[growth_mask, "1M %"].mean()) if growth_mask.any() else None
    defensive_avg = float(frame.loc[defensive_mask, "1M %"].mean()) if defensive_mask.any() else None

    if growth_avg is not None and defensive_avg is not None:
        if growth_avg - defensive_avg >= 1.0:
            rotation = "Growth leading defensives"
        elif defensive_avg - growth_avg >= 1.0:
            rotation = "Defensives leading growth"
        else:
            rotation = "Balanced / mixed rotation"
    else:
        rotation = "Rotation unclear"

    leader_txt = ", ".join(f"{item['etf']} ({item['one_month']:+.1f}%)" for item in leaders) or "—"
    laggard_txt = ", ".join(f"{item['etf']} ({item['one_month']:+.1f}%)" for item in laggards) or "—"
    summary = (
        f"{bullish} bullish / {bearish} bearish / {neutral} neutral on 1M momentum. "
        f"Leaders: {leader_txt}. Laggards: {laggard_txt}. Rotation: {rotation}."
    )

    return {
        "score": round(score, 2),
        "bullish": bullish,
        "bearish": bearish,
        "neutral": neutral,
        "avg_1m": round(avg_1m, 2),
        "leaders": leaders,
        "laggards": laggards,
        "growth_avg_1m": None if growth_avg is None else round(growth_avg, 2),
        "defensive_avg_1m": None if defensive_avg is None else round(defensive_avg, 2),
        "rotation": rotation,
        "summary": summary,
    }


def _sector_net_recommendation(
    composite: float,
    performance: dict[str, Any],
    etf_reports: list[dict[str, Any]],
) -> tuple[str, str, str]:
    """One-line sector state + actionable lean."""
    rotation = str(performance.get("rotation", "Unknown"))
    leaders = performance.get("leaders") or []
    laggards = performance.get("laggards") or []
    favor = ", ".join(f"{item.get('etf')}" for item in leaders[:3]) or "—"
    avoid = ", ".join(f"{item.get('etf')}" for item in laggards[:3]) or "—"
    deep_labels = ", ".join(
        f"{r.get('ticker')}: {r.get('direction')}" for r in etf_reports if r.get("ticker")
    )
    deep_bit = f" Deep tape: {deep_labels}." if deep_labels else ""

    if composite >= 0.7:
        return (
            "Sector lean: constructive / risk-on leadership",
            "green",
            f"Sector breadth favors selective long exposure. Prefer leaders ({favor}); "
            f"be careful with laggards ({avoid}). {rotation}.{deep_bit}",
        )
    if composite <= -0.7:
        return (
            "Sector lean: defensive / risk-off leadership",
            "red",
            f"Weak or defensive sector tape — avoid chasing broad sector longs. "
            f"If active, favor relative strength ({favor}) over weak names ({avoid}). {rotation}.{deep_bit}",
        )
    if composite <= -0.25:
        return (
            "Sector lean: cautious / mixed-to-soft",
            "yellow",
            f"Sector leadership is soft or mixed. Prefer waiting or relative-strength only "
            f"({favor}) vs weak groups ({avoid}). {rotation}.{deep_bit}",
        )
    if composite >= 0.25:
        return (
            "Sector lean: mildly constructive",
            "green",
            f"Mildly favors leaning into leaders ({favor}); keep size modest versus soft groups ({avoid}). "
            f"{rotation}.{deep_bit}",
        )
    return (
        "Sector lean: sideways / no clear edge",
        "yellow",
        f"No clean sector edge yet — wait for clearer leadership or open individual sector ETFs for confirmation. "
        f"Watch {favor} vs {avoid}. {rotation}.{deep_bit}",
    )


def verify_going_up_symbols(symbols: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Run summary reports for symbols and return (rows, going_up_tickers)."""
    rows: list[dict[str, Any]] = []
    going_up: list[str] = []
    for symbol in symbols:
        ticker = str(symbol).strip().upper()
        if not ticker:
            continue
        try:
            report = build_summary_report(ticker)
        except Exception as exc:  # noqa: BLE001
            rows.append(
                {
                    "Ticker": ticker,
                    "Direction": "Unavailable",
                    "Score": None,
                    "Technical": "Unavailable",
                    "Fundamental": "Unavailable",
                    "Options": "Unavailable",
                    "Sentiment": "Unavailable",
                    "Notes": str(exc),
                }
            )
            continue

        direction = str(report["direction"])
        rows.append(
            {
                "Ticker": ticker,
                "Direction": direction,
                "Score": round(float(report["score"]), 1),
                "Technical": str(report["technical"]["label"]).title(),
                "Fundamental": str(report["fundamental"]["label"]),
                "Options": str(report["options"]["label"]),
                "Sentiment": str((report.get("sentiment") or {}).get("label", "Unknown")),
                "Notes": "",
            }
        )
        if direction == GOING_UP:
            going_up.append(ticker)
    return rows, going_up


def verify_going_down_symbols(symbols: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Run summary reports for symbols and return (rows, going_down_tickers)."""
    rows, _going_up = verify_going_up_symbols(symbols)
    going_down = [
        str(row.get("Ticker"))
        for row in rows
        if str(row.get("Direction")) == GOING_DOWN and row.get("Ticker")
    ]
    return rows, going_down


def overall_direction(score: float) -> tuple[str, str, str]:
    """Four-pillar composite thresholds (shared with Symbol Dashboard / Reports)."""
    return overall_symbol_direction(score)


def _safe_text(callback, ticker: str) -> str:
    try:
        return callback(ticker)
    except Exception as exc:  # noqa: BLE001
        return f"Analysis unavailable for {ticker}: {exc}"


def _score_technical(label: str, analysis: str) -> dict:
    normalized = label.lower()
    if "bullish" in normalized:
        score = 1.0
        takeaway = "The chart structure supports upside because price action and moving averages are constructive."
        rationale = "Technical read is Going up, adding green directional evidence."
    elif "bearish" in normalized:
        score = -1.0
        takeaway = "The chart structure warns of downside risk because price action is below key trend measures."
        rationale = "Technical read is Going down, adding red directional evidence."
    else:
        score = 0.0
        takeaway = "The chart structure is mixed, so technicals support a Sideways or wait-for-confirmation stance."
        rationale = "Technical read is Sideways, adding neutral evidence."
    direction = direction_from_signed_score(score)
    return {
        "label": direction,
        "raw_label": label or "Unknown",
        "score": score,
        "takeaway": takeaway,
        "rationale": rationale,
        "analysis": analysis,
    }


def _score_fundamental(label: str, analysis: str) -> dict:
    normalized = label.lower()
    if "strong" in normalized:
        score = 1.0
        takeaway = "Fundamentals support a more constructive view because financial health screens as strong."
        rationale = "Fundamental health is Going up, supporting green medium-term evidence."
    elif "weak" in normalized:
        score = -1.0
        takeaway = "Fundamentals add caution because financial health requires close monitoring."
        rationale = "Fundamental health is Going down, adding red medium-term evidence."
    elif "adequate" in normalized:
        score = 0.0
        takeaway = "Fundamentals look acceptable but not decisive enough to drive the stock call by themselves."
        rationale = "Fundamental health is Sideways / watchlist, adding yellow evidence."
    else:
        score = 0.0
        takeaway = "Fundamental evidence is incomplete, so it is treated as Sideways in the final opinion."
        rationale = "Fundamental health is unavailable or unclear, adding neutral evidence."
    direction = direction_from_signed_score(score)
    return {
        "label": direction,
        "raw_label": label or "Unknown",
        "score": score,
        "takeaway": takeaway,
        "rationale": rationale,
        "analysis": analysis,
    }


def _score_sentiment(summary: dict[str, Any]) -> dict:
    """Map news sentiment composite (0–100) into a signed takeaway contribution."""
    composite = summary.get("composite")
    positive = int(summary.get("positive", 0) or 0)
    neutral = int(summary.get("neutral", 0) or 0)
    negative = int(summary.get("negative", 0) or 0)
    source = str(summary.get("source", "Unknown"))
    total = positive + neutral + negative

    if total <= 0 or composite is None:
        return {
            "label": SIDEWAYS,
            "score": 0.0,
            "takeaway": "News sentiment is unavailable, so it is treated as Sideways in the composite.",
            "rationale": "News sentiment is unavailable, adding neutral evidence.",
            "composite": None,
            "source": source,
            "positive": positive,
            "neutral": neutral,
            "negative": negative,
        }

    value = float(composite)
    if value >= NEWS_COMPOSITE_UP:
        score = 1.0
        label = GOING_UP
        takeaway = (
            f"Recent news tone is constructive (composite {value:.0f}/100; "
            f"{positive} positive / {neutral} neutral / {negative} negative)."
        )
        rationale = "News sentiment is Going up, adding green directional evidence."
    elif value <= NEWS_COMPOSITE_DOWN:
        score = -1.0
        label = GOING_DOWN
        takeaway = (
            f"Recent news tone is cautious-to-negative (composite {value:.0f}/100; "
            f"{positive} positive / {neutral} neutral / {negative} negative)."
        )
        rationale = "News sentiment is Going down, adding red directional evidence."
    else:
        score = 0.0
        label = SIDEWAYS
        takeaway = (
            f"Recent news tone is Sideways (composite {value:.0f}/100; "
            f"{positive} positive / {neutral} neutral / {negative} negative)."
        )
        rationale = "News sentiment is Sideways, adding neutral evidence."

    return {
        "label": label,
        "score": score,
        "takeaway": takeaway,
        "rationale": rationale,
        "composite": value,
        "source": source,
        "positive": positive,
        "neutral": neutral,
        "negative": negative,
    }


def _score_options(kpis: dict, price: float | None) -> dict:
    if kpis.get("Source") == "Unavailable":
        reason = kpis.get("Error", "Options data is unavailable.")
        return {
            "label": "Unavailable",
            "score": 0.0,
            "takeaway": f"Options intelligence is unavailable, so it is not pushing the final call up or down. {reason}",
            "rationale": "Options data is unavailable, adding neutral evidence.",
        }

    score = 0.0
    sentences: list[str] = []
    put_call = kpis.get("Put/Call Ratio")
    iv_rank = kpis.get("IV Rank")
    max_pain = kpis.get("Max Pain")
    primary_exp = kpis.get("Primary Expiration")
    days_to_primary = kpis.get("Days To Primary Expiration")

    if primary_exp and days_to_primary is not None:
        expiry_clause = f"for the {primary_exp} expiry ({int(days_to_primary)}d)"
    elif primary_exp:
        expiry_clause = f"for the {primary_exp} expiry"
    else:
        expiry_clause = "for the nearest listed expiry"

    if put_call is not None:
        if put_call < OPTIONS_PUT_CALL_BULLISH:
            score += 0.5
            sentences.append(
                f"Near-term put/call {expiry_clause} is call-leaning at {put_call:.2f}."
            )
        elif put_call > OPTIONS_PUT_CALL_BEARISH:
            score -= 0.5
            sentences.append(
                f"Near-term put/call {expiry_clause} is defensive (put-leaning) at {put_call:.2f}."
            )
        else:
            sentences.append(
                f"Near-term put/call {expiry_clause} is balanced at {put_call:.2f}; "
                "far-dated LEAPS ratios are ignored for this lean."
            )

    if price and max_pain:
        distance_pct = ((max_pain - price) / price) * 100.0
        if distance_pct > OPTIONS_MAX_PAIN_GAP_PCT:
            score += 0.5
            sentences.append(
                f"Max pain sits above spot ({max_pain:.2f} vs {_format_price(price)})."
            )
        elif distance_pct < -OPTIONS_MAX_PAIN_GAP_PCT:
            score -= 0.5
            sentences.append(
                f"Max pain sits below spot ({max_pain:.2f} vs {_format_price(price)})."
            )
        else:
            sentences.append(
                f"Max pain is close to spot ({max_pain:.2f} vs {_format_price(price)})."
            )

    if iv_rank is not None:
        if iv_rank >= 70:
            sentences.append(
                f"IV rank is elevated at {iv_rank:.0f}, so options are pricing wider movement."
            )
        elif iv_rank <= 30:
            sentences.append(
                f"IV rank is low at {iv_rank:.0f}, so options imply calmer movement."
            )
        else:
            sentences.append(f"IV rank is moderate at {iv_rank:.0f}.")

    # For the options pillar chip, conflicting P/C vs max pain becomes Sideways
    # even if the signed contribution is non-zero (same rule as Options AI Conclusions).
    max_pain_gap_pct = None
    if price and max_pain:
        max_pain_gap_pct = ((max_pain - price) / price) * 100.0

    direction, _, _ = options_direction_from_signals(put_call, max_pain_gap_pct)
    # Keep numeric score for composite math, but display the unified direction label.
    if direction == SIDEWAYS and (
        (put_call is not None and max_pain_gap_pct is not None)
        and (
            (put_call < OPTIONS_PUT_CALL_BULLISH and max_pain_gap_pct < -OPTIONS_MAX_PAIN_GAP_PCT)
            or (put_call > OPTIONS_PUT_CALL_BEARISH and max_pain_gap_pct > OPTIONS_MAX_PAIN_GAP_PCT)
        )
    ):
        # Conflict: neutralize options contribution so Symbol Dashboard matches Options AI.
        score = 0.0

    takeaway = (
        " ".join(sentences)
        if sentences
        else "Options data is available but not decisive for direction."
    )
    rationale = f"Options read is {direction}, adding {score:+.1f} to the composite score."
    return {"label": direction, "score": score, "takeaway": takeaway, "rationale": rationale}


def _component_label(score: float) -> str:
    return direction_from_signed_score(score)


def _format_price(price: float | None) -> str:
    return "Unavailable" if price is None else f"${price:,.2f}"
