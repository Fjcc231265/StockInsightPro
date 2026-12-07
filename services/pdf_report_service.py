"""Assemble StockInsightPro PDF report models (Market/Sector + Current Symbol)."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import pandas as pd

from ai.market_interpreter import summarize_news_and_sentiment
from services.direction_criteria import SIDEWAYS, options_direction_from_signals
from services.fundamental_data_service import (
    get_earnings_calendar,
    get_financial_statement,
    get_income_statement_margins,
    get_latest_earnings_release,
    get_statement_variation,
)
from services.market_data_service import get_price_history, get_quote_summary, get_sector_performance
from services.news_data_service import (
    get_insider_transactions,
    get_news_items,
    get_news_sentiment_summary,
)
from services.news_signal_service import filter_ticker_news, get_key_risks, get_market_catalysts
from services.options_data_service import (
    get_gamma_exposure,
    get_iv_rank_history,
    get_iv_term_structure,
    get_open_interest_by_strike,
    get_options_chain,
    get_options_kpis,
    get_put_call_ratio_history,
)
from services.pdf_render_service import figure_to_png_bytes, render_report_pdf
from services.report_summary_service import (
    DEFAULT_MARKET_ETFS,
    DEFAULT_SECTOR_ETFS,
    build_etf_directional_summary,
    build_market_net_takeaway,
    build_sector_net_takeaway,
    build_symbol_net_takeaway,
)
from services.technical_data_service import (
    get_candlestick_patterns,
    get_macd_series,
    get_moving_averages_df,
    get_rsi_series_bundle,
    get_support_resistance,
    get_volume_analysis,
)
from ui.components.charts import (
    gamma_exposure_chart,
    max_pain_chart,
    macd_chart,
    open_interest_chart,
    options_line_chart,
    price_line_chart,
    rsi_chart,
    sentiment_gauge,
)
from utils.config import PROJECT_ROOT

_TF_PERIODS = {
    "Daily": 100,
    "Weekly": 104,
    "Monthly": 60,
    "Hourly": 100,
}

DEPTH_LIGHT = "Light"
DEPTH_MEDIUM = "Medium"
DEPTH_COMPLETE = "Complete"
DEPTH_OPTIONS = (DEPTH_LIGHT, DEPTH_MEDIUM, DEPTH_COMPLETE)

ProgressCallback = Optional[Callable[..., None]]


def default_exports_dir() -> Path:
    path = PROJECT_ROOT / "exports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def build_symbol_pdf_report(
    ticker: str,
    depth: str = DEPTH_MEDIUM,
    *,
    progress_callback: ProgressCallback = None,
) -> dict[str, Any]:
    """Build Current Symbol report model + PDF bytes."""
    depth = _normalize_depth(depth)
    progress = _adapt_progress(progress_callback)
    _emit(progress, f"Building {depth} symbol report for {ticker}...")
    takeaway = build_symbol_net_takeaway(ticker)
    quote = get_quote_summary(ticker)

    executive = _symbol_executive_summary(ticker, takeaway, quote)
    scorecards = _pillar_scorecards(takeaway)
    chapters: list[dict[str, Any]] = [
        _symbol_overview_chapter(ticker, quote, takeaway, depth),
    ]

    if depth in {DEPTH_MEDIUM, DEPTH_COMPLETE}:
        _emit(progress, "Technical chapter (all Technical Analysis submenus)...")
        chapters.append(_symbol_technical_chapter(ticker, takeaway, depth))
        _emit(progress, "Fundamental chapter (all Fundamental Analysis submenus)...")
        chapters.append(_symbol_fundamental_chapter(ticker, takeaway, depth))
        _emit(progress, "Options chapter (all Options Intelligence submenus)...")
        chapters.append(_symbol_options_chapter(ticker, takeaway, depth))
        _emit(progress, "News chapter (all News & Sentiment submenus)...")
        chapters.append(_symbol_news_chapter(ticker, takeaway, depth))

    report = {
        "kind": "symbol",
        "ticker": ticker.upper(),
        "title": f"StockInsightPro — Current Symbol Report ({ticker.upper()})",
        "subtitle": f"{quote.get('name', ticker)} · {quote.get('sector', 'Unknown sector')}",
        "depth": depth,
        "direction": takeaway.get("direction", SIDEWAYS),
        "color": takeaway.get("color", "yellow"),
        "score": float(takeaway.get("score", 0.0)),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "executive_summary": executive,
        "scorecards": scorecards,
        "chapters": chapters,
        "chapter_titles": [str(ch.get("title") or "") for ch in chapters],
        "takeaway": takeaway,
    }
    _emit(progress, "Rendering PDF...")
    report["pdf_bytes"] = render_report_pdf(report)
    report["suggested_filename"] = (
        f"{ticker.upper()}_symbol_report_{depth.lower()}_{datetime.now().strftime('%Y%m%d_%H%M')}.pdf"
    )
    return report


def build_market_sector_pdf_report(
    depth: str = DEPTH_MEDIUM,
    *,
    progress_callback: ProgressCallback = None,
) -> dict[str, Any]:
    """Build Market & Sector Analysis report model + PDF bytes."""
    depth = _normalize_depth(depth)
    progress = _adapt_progress(progress_callback)
    _emit(progress, f"Building {depth} market & sector report...")
    market = build_market_net_takeaway(progress_callback=progress)
    sector_df = get_sector_performance(fetch_if_missing=True)
    deep = depth == DEPTH_COMPLETE
    sector = build_sector_net_takeaway(
        sector_df,
        progress_callback=progress,
        deep=deep,
    )

    executive = _market_executive_summary(market, sector)
    scorecards = [
        {
            "pillar": "Market composite",
            "label": str(market.get("headline") or SIDEWAYS),
            "score": float(market.get("composite") or 0.0),
        },
        {
            "pillar": "Index ETFs (50%)",
            "label": _etf_avg_label(market),
            "score": float(market.get("etf_avg") or 0.0),
        },
        {
            "pillar": "VIX / fear (15%)",
            "label": str((market.get("vix") or {}).get("regime") or market.get("vix_note") or SIDEWAYS),
            "score": float(market.get("vix_score") or 0.0),
        },
        {
            "pillar": "Cost of money (15%)",
            "label": str((market.get("cost_of_money") or {}).get("regime") or SIDEWAYS),
            "score": float(market.get("rates_score") or 0.0),
        },
        {
            "pillar": "Labor market (8%)",
            "label": str(((market.get("cost_of_money") or {}).get("labor") or {}).get("regime") or SIDEWAYS),
            "score": float(market.get("labor_score") or 0.0),
        },
        {
            "pillar": "Credit stress (12%)",
            "label": str((market.get("credit_stress") or {}).get("regime") or SIDEWAYS),
            "score": float(market.get("credit_score") or 0.0),
        },
        {
            "pillar": "Sector composite",
            "label": str(sector.get("headline") or sector.get("direction") or SIDEWAYS),
            "score": float(sector.get("composite") or sector.get("score") or 0.0),
        },
    ]
    for etf in market.get("etfs") or []:
        scorecards.append(
            {
                "pillar": str(etf.get("ticker") or "ETF"),
                "label": str(etf.get("direction") or SIDEWAYS),
                "score": float(etf.get("score") or 0.0),
            }
        )

    chapters: list[dict[str, Any]] = [
        _market_overview_chapter(market, sector, sector_df, depth),
        _macro_regime_chapter(market, depth),
    ]

    if depth in {DEPTH_MEDIUM, DEPTH_COMPLETE}:
        for symbol in DEFAULT_MARKET_ETFS:
            _emit(progress, f"Index ETF chapter: {symbol}...")
            chapters.append(_etf_chapter(symbol, depth, include_news=(depth == DEPTH_COMPLETE)))
        chapters.append(_sector_performance_chapter(sector_df, sector, depth))

    if depth == DEPTH_COMPLETE:
        for symbol in DEFAULT_SECTOR_ETFS:
            _emit(progress, f"Sector ETF chapter: {symbol}...")
            chapters.append(_etf_chapter(symbol, depth, include_news=True))

    report = {
        "kind": "market_sector",
        "title": "StockInsightPro — Market & Sector Analysis Report",
        "subtitle": "SPY · QQQ · DIA + VIX · Rates · Labor · Credit + sector ETF universe",
        "depth": depth,
        "direction": str(market.get("headline") or SIDEWAYS),
        "color": market.get("color", "yellow"),
        "score": float(market.get("composite") or 0.0),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "executive_summary": executive,
        "scorecards": scorecards,
        "chapters": chapters,
        "chapter_titles": [str(ch.get("title") or "") for ch in chapters],
        "market": market,
        "sector": sector,
    }
    _emit(progress, "Rendering PDF...")
    report["pdf_bytes"] = render_report_pdf(report)
    report["suggested_filename"] = (
        f"market_sector_report_{depth.lower()}_{datetime.now().strftime('%Y%m%d_%H%M')}.pdf"
    )
    return report


def save_pdf_to_directory(pdf_bytes: bytes, directory: str | Path, filename: str) -> Path:
    """Write PDF bytes to a user-chosen directory. Raises ValueError on bad paths."""
    folder = Path(directory).expanduser()
    if not folder.is_absolute():
        folder = (PROJECT_ROOT / folder).resolve()
    else:
        folder = folder.resolve()
    if folder.exists() and not folder.is_dir():
        raise ValueError(f"Save path is not a directory: {folder}")
    folder.mkdir(parents=True, exist_ok=True)
    safe_name = Path(filename).name
    if not safe_name.lower().endswith(".pdf"):
        safe_name = f"{safe_name}.pdf"
    target = folder / safe_name
    target.write_bytes(pdf_bytes)
    return target


def _normalize_depth(depth: str) -> str:
    text = str(depth or DEPTH_MEDIUM).strip().title()
    if text not in DEPTH_OPTIONS:
        return DEPTH_MEDIUM
    return text


def _emit(callback: ProgressCallback, message: str, **kwargs) -> None:
    if not callback:
        return
    try:
        callback(message, **kwargs)
    except TypeError:
        callback(message)


def _adapt_progress(callback: ProgressCallback) -> ProgressCallback:
    """Adapt progress callbacks that may not accept step/total kwargs."""
    if callback is None:
        return None

    def _wrapped(message: str, **kwargs) -> None:
        _emit(callback, message, **kwargs)

    return _wrapped


def _pillar_scorecards(takeaway: dict[str, Any]) -> list[dict[str, Any]]:
    cards = [
        {
            "pillar": "Composite",
            "label": str(takeaway.get("direction") or SIDEWAYS),
            "score": float(takeaway.get("score") or 0.0),
        }
    ]
    for key, title in (
        ("technical", "Technical"),
        ("fundamental", "Fundamental"),
        ("options", "Options"),
        ("sentiment", "News & Sentiment"),
    ):
        block = takeaway.get(key) or {}
        cards.append(
            {
                "pillar": title,
                "label": str(block.get("label") or SIDEWAYS),
                "score": float(block.get("score") or 0.0),
            }
        )
    return cards


def _symbol_executive_summary(ticker: str, takeaway: dict[str, Any], quote: dict[str, Any]) -> list[str]:
    direction = str(takeaway.get("direction") or SIDEWAYS)
    score = float(takeaway.get("score") or 0.0)
    price = quote.get("price")
    price_txt = f"${float(price):.2f}" if price is not None else "unavailable"
    tech = takeaway.get("technical") or {}
    fund = takeaway.get("fundamental") or {}
    opts = takeaway.get("options") or {}
    sent = takeaway.get("sentiment") or {}
    paragraph_1 = (
        f"**{ticker.upper()}** ({quote.get('name', ticker)}) screens as **{direction}** on the "
        f"four-pillar composite (**{score:+.1f}**). Spot **{price_txt}** · "
        f"{quote.get('sector', 'Unknown sector')} / {quote.get('industry', 'Unknown industry')}. "
        f"{takeaway.get('opinion') or takeaway.get('recommendation') or takeaway.get('stance') or ''}".strip()
    )
    paragraph_2 = (
        f"**Technical ({tech.get('label', SIDEWAYS)}, {float(tech.get('score') or 0.0):+.1f}):** "
        f"{tech.get('rationale') or tech.get('takeaway') or 'Evidence unavailable.'}"
    )
    paragraph_3 = (
        f"**Fundamental ({fund.get('label', SIDEWAYS)}, {float(fund.get('score') or 0.0):+.1f}):** "
        f"{fund.get('rationale') or fund.get('takeaway') or 'Evidence unavailable.'}"
    )
    paragraph_4 = (
        f"**Options ({opts.get('label', SIDEWAYS)}, {float(opts.get('score') or 0.0):+.1f}):** "
        f"{opts.get('rationale') or opts.get('takeaway') or 'Evidence unavailable.'} "
        f"**News ({sent.get('label', SIDEWAYS)}, {float(sent.get('score') or 0.0):+.1f}):** "
        f"{sent.get('rationale') or sent.get('takeaway') or 'Evidence unavailable.'}"
    )
    paragraph_5 = (
        "Chapters below unpack multi-timeframe charts (daily/weekly/monthly), momentum indicators "
        "(RSI, MACD, moving averages), support/resistance, volume, fundamentals, options structure, "
        "and live news catalysts. Analytical commentary only — not investment advice."
    )
    return [paragraph_1, paragraph_2, paragraph_3, paragraph_4, paragraph_5]


def _market_executive_summary(market: dict[str, Any], sector: dict[str, Any]) -> list[str]:
    cost = market.get("cost_of_money") or {}
    labor = cost.get("labor") or {}
    credit = market.get("credit_stress") or {}
    vix = market.get("vix") or {}
    ten = (cost.get("treasury_10y") or {}).get("value")
    hy_bp = (credit.get("high_yield_oas") or {}).get("value_bp")
    nfp = (labor.get("nonfarm_payroll") or {}).get("change_k")
    urate = (labor.get("unemployment") or {}).get("value")

    paragraph_1 = (
        f"{market.get('headline') or 'Market lean unavailable'}. "
        f"Net composite is {float(market.get('composite') or 0.0):+.2f} using live weights "
        f"Index ETFs 50% ({float(market.get('etf_avg') or 0.0):+.2f}), "
        f"VIX 15% ({float(market.get('vix_score') or 0.0):+.2f}), "
        f"Cost of money / Rates 15% ({float(market.get('rates_score') or 0.0):+.2f}), "
        f"Labor 8% ({float(market.get('labor_score') or 0.0):+.2f}), "
        f"Credit stress 12% ({float(market.get('credit_score') or 0.0):+.2f}). "
        f"{market.get('recommendation') or ''}"
    ).strip()

    paragraph_2 = (
        f"**VIX / fear:** {vix.get('regime') or market.get('vix_note') or 'unavailable'}. "
        f"{market.get('vix_note') or ''} "
        f"**Cost of money / Rates:** {cost.get('regime', 'Unavailable')}"
        + (f" (10Y {float(ten):.2f}%)" if ten is not None else "")
        + f" · contrib {float(market.get('rates_score') or 0.0):+.2f}. "
        f"**Labor market:** {labor.get('regime', 'Unavailable')}"
        + (f" · {labor.get('scenario')}" if labor.get("scenario") else "")
        + (f" · NFP {float(nfp):+,.0f}k" if nfp is not None else "")
        + (f" · unemployment {float(urate):.1f}%" if urate is not None else "")
        + f" · contrib {float(market.get('labor_score') or 0.0):+.2f}. "
        f"**Credit stress (HY OAS):** {credit.get('regime', 'Unavailable')}"
        + (f" ({float(hy_bp):.0f} bp)" if hy_bp is not None else "")
        + (f" · {credit.get('band')}" if credit.get("band") else "")
        + f" · contrib {float(market.get('credit_score') or 0.0):+.2f}."
    ).strip()

    sector_headline = sector.get("headline") or sector.get("direction") or "Sector lean unavailable"
    paragraph_3 = (
        f"Sector rotation read: {sector_headline}. "
        f"{sector.get('recommendation') or sector.get('opinion') or ''} "
        "The Macro Regime chapter expands VIX, Rates, Labor, and Credit; "
        "index/sector ETF chapters follow by report depth. "
        "ETF chapters exclude fundamentals by design."
    ).strip()
    return [paragraph_1, paragraph_2, paragraph_3]


def _symbol_overview_chapter(
    ticker: str,
    quote: dict[str, Any],
    takeaway: dict[str, Any],
    depth: str,
) -> dict[str, Any]:
    bullets = [
        f"Direction: **{takeaway.get('direction', SIDEWAYS)}** (composite {float(takeaway.get('score') or 0.0):+.1f})",
        f"Price source: {quote.get('price_source', 'Unknown')}",
        f"Sector / industry: {quote.get('sector', 'Unknown')} / {quote.get('industry', 'Unknown')}",
        f"Market cap (B): {quote.get('market_cap', '—')} · Beta: {quote.get('beta', '—')} · P/E: {quote.get('pe_ratio', '—')}",
    ]
    for rationale in takeaway.get("rationales") or []:
        bullets.append(str(rationale))
    paragraphs = [
        (
            f"Research dossier for **{ticker.upper()}** ({quote.get('name', ticker)}). "
            f"Net stance: {takeaway.get('stance') or takeaway.get('recommendation') or 'n/a'}."
        )
    ]
    if depth == DEPTH_LIGHT:
        paragraphs.append(
            "Light depth includes the executive summary and pillar rationale only. "
            "Choose **Medium** for multi-timeframe charts and core indicator tables, or **Complete** "
            "for the full research pack (monthly charts, RSI/MACD detail, options structure, earnings, insiders)."
        )
    else:
        paragraphs.append(
            "Chapters 2–5 mirror every Technical, Fundamental, Options Intelligence, and News & Sentiment "
            "submenu from the Symbol Dashboard, so the PDF can stand in for a full walkthrough of those hubs."
        )
    return {
        "title": "1. Symbol Overview",
        "subtitle": f"{ticker.upper()} research snapshot",
        "paragraphs": paragraphs,
        "bullets": bullets,
        "tables": [],
        "images": [],
        "sections": [],
    }


def _symbol_technical_chapter(ticker: str, takeaway: dict[str, Any], depth: str) -> dict[str, Any]:
    """Technical Analysis chapter — mirrors every Technical Analysis submenu."""
    tech = takeaway.get("technical") or {}
    analysis = str(tech.get("analysis") or "Technical analysis unavailable.")
    if depth == DEPTH_MEDIUM:
        analysis = _truncate(analysis, 4200)

    sections: list[dict[str, Any]] = [
        {
            "heading": "Technical synthesis",
            "paragraphs": [
                str(tech.get("takeaway") or ""),
                analysis,
                (
                    "Sections below mirror the Technical Analysis menu: Price chart, Moving averages, "
                    "RSI, MACD, Support and resistance, Volume analysis, and Candlestick patterns."
                ),
            ],
            "bullets": [],
            "tables": [],
            "images": [],
        }
    ]

    # --- Price chart (Daily / Weekly / Monthly; Hourly on Complete) ---
    timeframes = ["Daily", "Weekly", "Monthly"]
    if depth == DEPTH_COMPLETE:
        timeframes.append("Hourly")
    chart_section: dict[str, Any] = {
        "heading": "Price chart",
        "paragraphs": [
            "UI submenu: **Price chart**. Each pane embeds candles, MA20/MA40, volume, and RSI(9) "
            "across Daily / Weekly / Monthly"
            + (" / Hourly" if depth == DEPTH_COMPLETE else "")
            + "."
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    for timeframe in timeframes:
        periods = _TF_PERIODS[timeframe]
        history = get_price_history(ticker, days=periods, timeframe=timeframe)
        chart_section["images"].append(
            _price_chart_image(
                ticker,
                history,
                caption=f"{ticker.upper()} · {timeframe} ({periods} bars) — price, MA20/MA40, volume, RSI(9)",
                height_in=5.15,
                fig_height=760,
            )
        )
    sections.append(chart_section)

    # --- Moving averages ---
    ma_section: dict[str, Any] = {
        "heading": "Moving averages",
        "paragraphs": [
            "UI submenu: **Moving averages**. Price vs 20- and 40-period averages."
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    try:
        ma_df = get_moving_averages_df(ticker)
        table = _dataframe_table(ma_df, title="Moving-average signals", max_rows=8)
        if table:
            ma_section["tables"].append(table)
            for _, row in ma_df.iterrows():
                ma_section["bullets"].append(
                    f"{row.get('Period')}: {row.get('Value')} → **{row.get('Signal')}**"
                )
    except Exception as exc:  # noqa: BLE001
        ma_section["paragraphs"].append(f"Moving averages unavailable: {exc}")
    sections.append(ma_section)

    # --- RSI ---
    rsi_section: dict[str, Any] = {
        "heading": "RSI",
        "paragraphs": [
            "UI submenu: **RSI**. RSI(9) is faster; RSI(14) is the standard swing read. "
            "Above 70 / below 30 = stretched, not an automatic reversal."
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    try:
        bundle = get_rsi_series_bundle(ticker, periods=(9, 14), days=90)
        for period, rsi_df in bundle.items():
            if _is_mock_frame(rsi_df) or rsi_df.empty:
                rsi_section["paragraphs"].append(f"RSI({period}) unavailable from live data.")
                continue
            latest = float(rsi_df["RSI"].dropna().iloc[-1])
            rsi_section["bullets"].append(
                f"RSI({period}) latest: **{latest:.1f}** — {_rsi_zone_label(latest)}"
            )
            rsi_section["images"].append(
                {
                    "caption": f"{ticker.upper()} RSI({period})",
                    "png": figure_to_png_bytes(rsi_chart(rsi_df, ticker, time_period=period), width=960, height=420),
                    "width_in": 6.9,
                    "height_in": 3.05,
                }
            )
    except Exception as exc:  # noqa: BLE001
        rsi_section["paragraphs"].append(f"RSI series unavailable: {exc}")
    sections.append(rsi_section)

    # --- MACD ---
    macd_section: dict[str, Any] = {
        "heading": "MACD",
        "paragraphs": ["UI submenu: **MACD**."],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    try:
        macd_df = get_macd_series(ticker, days=80)
        if _is_mock_frame(macd_df) or macd_df.empty:
            macd_section["paragraphs"].append("Live MACD unavailable for this symbol.")
        else:
            macd_section["paragraphs"].append(_macd_takeaway(macd_df))
            macd_section["images"].append(
                {
                    "caption": f"{ticker.upper()} MACD (line, signal, histogram)",
                    "png": figure_to_png_bytes(macd_chart(macd_df, ticker), width=960, height=440),
                    "width_in": 6.9,
                    "height_in": 3.2,
                }
            )
    except Exception as exc:  # noqa: BLE001
        macd_section["paragraphs"].append(f"MACD unavailable: {exc}")
    sections.append(macd_section)

    # --- Support and resistance ---
    sr_section: dict[str, Any] = {
        "heading": "Support and resistance",
        "paragraphs": [
            "UI submenu: **Support and resistance**. Levels from recent highs/lows and prior-session pivot."
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    try:
        levels = get_support_resistance(ticker)
        table = _dataframe_table(levels, title="Key levels", max_rows=10)
        if table:
            sr_section["tables"].append(table)
        else:
            sr_section["paragraphs"].append("No usable support/resistance levels returned.")
    except Exception as exc:  # noqa: BLE001
        sr_section["paragraphs"].append(f"Support/resistance unavailable: {exc}")
    sections.append(sr_section)

    # --- Volume analysis ---
    vol_section: dict[str, Any] = {
        "heading": "Volume analysis",
        "paragraphs": [
            "UI submenu: **Volume analysis**. Relative volume and short-term volume trend."
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    try:
        volume = get_volume_analysis(ticker)
        table = _dataframe_table(volume, title="Volume metrics", max_rows=12)
        if table:
            vol_section["tables"].append(table)
        else:
            vol_section["paragraphs"].append("Volume metrics unavailable.")
    except Exception as exc:  # noqa: BLE001
        vol_section["paragraphs"].append(f"Volume analysis unavailable: {exc}")
    sections.append(vol_section)

    # --- Candlestick patterns ---
    candle_section: dict[str, Any] = {
        "heading": "Candlestick patterns",
        "paragraphs": [
            "UI submenu: **Candlestick patterns**. Pattern flags need confirmation from trend and volume."
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    try:
        candles = get_candlestick_patterns(ticker)
        table = _dataframe_table(candles, title="Detected patterns", max_rows=12)
        if table:
            candle_section["tables"].append(table)
        else:
            candle_section["paragraphs"].append("No recent candlestick patterns flagged.")
    except Exception as exc:  # noqa: BLE001
        candle_section["paragraphs"].append(f"Candlestick scan unavailable: {exc}")
    sections.append(candle_section)

    return {
        "title": "2. Technical Analysis",
        "subtitle": (
            f"Lean: {tech.get('label', SIDEWAYS)} ({float(tech.get('score') or 0.0):+.1f}) · "
            f"All Technical Analysis submenus"
        ),
        "paragraphs": [],
        "bullets": [],
        "tables": [],
        "images": [],
        "sections": sections,
    }


def _symbol_fundamental_chapter(ticker: str, takeaway: dict[str, Any], depth: str) -> dict[str, Any]:
    """Fundamental Analysis chapter — mirrors every Fundamental Analysis submenu."""
    fund = takeaway.get("fundamental") or {}
    analysis = str(fund.get("analysis") or "Fundamental analysis unavailable.")
    if depth == DEPTH_MEDIUM:
        analysis = _truncate(analysis, 3600)
    quote = get_quote_summary(ticker)
    stmt_rows = 12 if depth == DEPTH_MEDIUM else 18
    periods = ["Annual", "Quarterly"] if depth == DEPTH_COMPLETE else ["Annual"]

    sections: list[dict[str, Any]] = [
        {
            "heading": "Fundamental synthesis",
            "paragraphs": [
                str(fund.get("takeaway") or ""),
                analysis,
                (
                    "Sections below mirror the Fundamental Analysis menu: Income statement, Balance sheet, "
                    "Cash flow statement, Latest earnings release, Earnings calendar, Valuation ratios, "
                    "Growth metrics, Profitability metrics, and Debt and liquidity."
                ),
            ],
            "bullets": [],
            "tables": [],
            "images": [],
        }
    ]

    for stmt_type, heading in (
        ("income", "Income statement"),
        ("balance", "Balance sheet"),
        ("cashflow", "Cash flow statement"),
    ):
        block: dict[str, Any] = {
            "heading": heading,
            "paragraphs": [f"UI submenu: **{heading}**."],
            "bullets": [],
            "tables": [],
            "images": [],
        }
        for period in periods:
            frame = get_financial_statement(stmt_type, ticker, period)
            if _is_mock_frame(frame) or frame.empty:
                block["paragraphs"].append(
                    frame.attrs.get("error")
                    or f"Live {period.lower()} {heading.lower()} unavailable for this symbol."
                )
                continue
            block["paragraphs"].append(
                f"{period} source: {frame.attrs.get('source', 'Alpha Vantage')} · "
                f"Currency: {frame.attrs.get('currency', 'USD')} (values in millions)."
            )
            table = _dataframe_table(
                frame.head(stmt_rows),
                title=f"{heading} — {period}",
                max_rows=stmt_rows,
            )
            if table:
                block["tables"].append(table)
            try:
                variation = get_statement_variation(frame)
                var_table = _dataframe_table(
                    variation,
                    title=f"{heading} — {period} period variation",
                    max_rows=stmt_rows,
                )
                if var_table:
                    block["tables"].append(var_table)
            except Exception as exc:  # noqa: BLE001
                block["paragraphs"].append(f"{period} variation unavailable: {exc}")
            if stmt_type == "income":
                try:
                    margins = get_income_statement_margins(frame)
                    margin_table = _dataframe_table(
                        margins,
                        title=f"P&L margins — {period}",
                        max_rows=10,
                    )
                    if margin_table:
                        block["tables"].append(margin_table)
                except Exception as exc:  # noqa: BLE001
                    block["paragraphs"].append(f"{period} margins unavailable: {exc}")
        sections.append(block)

    # Latest earnings release
    earnings = get_latest_earnings_release(ticker)
    earn_section: dict[str, Any] = {
        "heading": "Latest earnings release",
        "paragraphs": ["UI submenu: **Latest earnings release**."],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    if not earnings or _is_mock_source_text(str(earnings.get("source", ""))):
        earn_section["paragraphs"].append(
            "Latest live earnings release unavailable for this symbol."
        )
    else:
        earn_section["paragraphs"].append(f"Source: {earnings.get('source')}.")
        rows = []
        for key, label in (
            ("reported_date", "Reported Date"),
            ("fiscal_date_ending", "Fiscal Date Ending"),
            ("reported_eps", "Reported EPS"),
            ("estimated_eps", "Estimated EPS"),
            ("surprise", "Surprise"),
            ("surprise_percentage", "Surprise %"),
            ("report_time", "Report Time"),
        ):
            if earnings.get(key) not in (None, ""):
                rows.append([label, earnings.get(key)])
                earn_section["bullets"].append(f"{label}: **{earnings.get(key)}**")
        if rows:
            earn_section["tables"].append(
                {"title": "Latest earnings release", "columns": ["Field", "Value"], "rows": rows}
            )
    sections.append(earn_section)

    # Earnings calendar
    horizon = "6month" if depth == DEPTH_COMPLETE else "3month"
    calendar = get_earnings_calendar(ticker, horizon)
    cal_section: dict[str, Any] = {
        "heading": "Earnings calendar",
        "paragraphs": [
            f"UI submenu: **Earnings calendar** (horizon {horizon})."
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    if calendar is not None and not calendar.empty and not _is_mock_frame(calendar):
        cal_section["paragraphs"].append(
            f"Source: {calendar.attrs.get('source', 'Alpha Vantage')}."
        )
        table = _dataframe_table(calendar, title="Upcoming earnings", max_rows=10)
        if table:
            cal_section["tables"].append(table)
    else:
        reason = ""
        if calendar is not None:
            reason = str(calendar.attrs.get("empty_reason") or calendar.attrs.get("error") or "")
        cal_section["paragraphs"].append(reason or "Earnings calendar unavailable for this symbol.")
    sections.append(cal_section)

    # Valuation ratios (UI submenu still mock-backed → live overview fields only)
    val_section: dict[str, Any] = {
        "heading": "Valuation ratios",
        "paragraphs": [
            "UI submenu: **Valuation ratios**.",
            "Valuation in this report uses live overview / quote fields only.",
        ],
        "bullets": [],
        "tables": [_live_valuation_table(quote)],
        "images": [],
    }
    sections.append(val_section)

    # Growth metrics
    growth_section: dict[str, Any] = {
        "heading": "Growth metrics",
        "paragraphs": [
            "UI submenu: **Growth metrics**.",
            "Growth metrics are derived from live income-statement period variation when available.",
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    derived = _growth_from_income(ticker)
    if derived:
        growth_section["tables"].append(derived)
    else:
        growth_section["paragraphs"].append("Live growth metrics unavailable for this symbol.")
    sections.append(growth_section)

    # Profitability metrics
    profit_section: dict[str, Any] = {
        "heading": "Profitability metrics",
        "paragraphs": [
            "UI submenu: **Profitability metrics**.",
            "Profitability uses live overview metrics and income margins when available.",
        ],
        "bullets": [],
        "tables": [
            {
                "title": "Profitability from live overview",
                "columns": ["Metric", "Value"],
                "rows": [
                    ["Profit Margin", quote.get("profit_margin", "—")],
                    ["P/E", quote.get("pe_ratio", "—")],
                    ["PEG", quote.get("peg_ratio", "—")],
                ],
            }
        ],
        "images": [],
    }
    try:
        income = get_financial_statement("income", ticker, "Annual")
        if not _is_mock_frame(income) and not income.empty:
            margins = get_income_statement_margins(income)
            table = _dataframe_table(margins, title="Income margins (live annual)", max_rows=10)
            if table:
                profit_section["tables"].append(table)
    except Exception as exc:  # noqa: BLE001
        profit_section["paragraphs"].append(f"Income margins unavailable: {exc}")
    sections.append(profit_section)

    # Debt and liquidity
    debt_section: dict[str, Any] = {
        "heading": "Debt and liquidity",
        "paragraphs": [
            "UI submenu: **Debt and liquidity**.",
            "Debt and liquidity use a live balance-sheet excerpt when available.",
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    balance = get_financial_statement("balance", ticker, "Annual")
    if not _is_mock_frame(balance) and not balance.empty:
        table = _dataframe_table(
            balance.head(stmt_rows),
            title="Balance sheet excerpt (liquidity/debt context)",
            max_rows=stmt_rows,
        )
        if table:
            debt_section["tables"].append(table)
    else:
        debt_section["paragraphs"].append(
            balance.attrs.get("error")
            if hasattr(balance, "attrs")
            else "Live debt and liquidity context unavailable."
        )
    sections.append(debt_section)

    return {
        "title": "3. Fundamental Analysis",
        "subtitle": (
            f"Lean: {fund.get('label', SIDEWAYS)} ({float(fund.get('score') or 0.0):+.1f}) · "
            f"All Fundamental Analysis submenus"
        ),
        "paragraphs": [],
        "bullets": [],
        "tables": [],
        "images": [],
        "sections": sections,
    }


def _symbol_options_chapter(ticker: str, takeaway: dict[str, Any], depth: str) -> dict[str, Any]:
    """Options Intelligence chapter — mirrors every Options Intelligence submenu."""
    opts = takeaway.get("options") or {}
    kpis = get_options_kpis(ticker)
    chain_rows = 14 if depth == DEPTH_MEDIUM else 22
    sections: list[dict[str, Any]] = [
        {
            "heading": "Options synthesis",
            "paragraphs": [
                str(opts.get("takeaway") or ""),
                (
                    "Sections below mirror the Options Intelligence menu: Options Chain Viewer, "
                    "Open Interest Analysis, Put/Call Ratio, Implied Volatility, IV Rank, "
                    "Gamma Exposure, Max Pain, and AI Conclusions."
                ),
            ],
            "bullets": [],
            "tables": [],
            "images": [],
        }
    ]

    # Shared KPI strip used across options submenus in the UI
    kpi_bullets = []
    if kpis.get("Source") == "Unavailable" or kpis.get("Error"):
        kpi_note = kpis.get("Error") or "Options intelligence unavailable."
    else:
        kpi_note = f"Options source: {kpis.get('Source')}" + (
            f" · Snapshot: {kpis.get('Snapshot Date')}" if kpis.get("Snapshot Date") else ""
        )
        kpi_bullets = [
            f"Put/Call: **{kpis.get('Put/Call Ratio')}**",
            f"IV Rank: **{kpis.get('IV Rank')}**",
            f"30D IV: **{kpis.get('30D IV')}**",
            f"Max Pain: **{kpis.get('Max Pain')}**",
            f"Primary expiry: **{kpis.get('Primary Expiration')}** "
            f"({kpis.get('Days To Primary Expiration')}d)",
        ]

    # Options Chain Viewer
    chain_section: dict[str, Any] = {
        "heading": "Options Chain Viewer",
        "paragraphs": ["UI submenu: **Options Chain Viewer**.", kpi_note],
        "bullets": list(kpi_bullets),
        "tables": [],
        "images": [],
    }
    try:
        chain = get_options_chain(ticker)
        if chain.empty or chain.attrs.get("source") == "Unavailable":
            chain_section["paragraphs"].append(
                chain.attrs.get("error") or "Live options chain unavailable for this symbol."
            )
        else:
            chain_section["paragraphs"].append(
                f"Chain source: {chain.attrs.get('source')} · near-term expiration snapshot."
            )
            table = _dataframe_table(chain, title="Options chain (near-term)", max_rows=chain_rows)
            if table:
                chain_section["tables"].append(table)
    except Exception as exc:  # noqa: BLE001
        chain_section["paragraphs"].append(f"Options chain unavailable: {exc}")
    sections.append(chain_section)

    # Open Interest Analysis
    oi = get_open_interest_by_strike(ticker)
    oi_section: dict[str, Any] = {
        "heading": "Open Interest Analysis",
        "paragraphs": [
            "UI submenu: **Open Interest Analysis**. Concentration of call/put open interest by strike."
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    if not oi.empty and oi.attrs.get("source") != "Unavailable":
        oi_section["images"].append(
            {
                "caption": f"{ticker.upper()} open interest by strike",
                "png": figure_to_png_bytes(open_interest_chart(oi, ticker), width=960, height=460),
                "width_in": 6.9,
                "height_in": 3.35,
            }
        )
        table = _dataframe_table(oi, title="Open interest by strike", max_rows=chain_rows)
        if table:
            oi_section["tables"].append(table)
    else:
        oi_section["paragraphs"].append("Open interest unavailable from live options data.")
    sections.append(oi_section)

    # Put/Call Ratio
    pc_section: dict[str, Any] = {
        "heading": "Put/Call Ratio",
        "paragraphs": ["UI submenu: **Put/Call Ratio**."],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    if kpis.get("Put/Call Ratio") is not None:
        pc_section["bullets"].append(
            f"Near-term put/call: **{kpis.get('Put/Call Ratio')}** on "
            f"**{kpis.get('Primary Expiration') or 'nearest expiry'}**."
        )
    pc = get_put_call_ratio_history(ticker)
    if not pc.empty and pc.attrs.get("source") != "Unavailable":
        x_col = "Expiration" if "Expiration" in pc.columns else pc.columns[0]
        y_col = "Put/Call Ratio" if "Put/Call Ratio" in pc.columns else pc.columns[-1]
        pc_section["images"].append(
            {
                "caption": f"{ticker.upper()} put/call by expiration",
                "png": figure_to_png_bytes(
                    options_line_chart(pc, x_col, y_col, f"{ticker} Put/Call by Expiration"),
                    width=960,
                    height=420,
                ),
                "width_in": 6.9,
                "height_in": 3.05,
            }
        )
        table = _dataframe_table(pc, title="Put/call by expiration", max_rows=14)
        if table:
            pc_section["tables"].append(table)
    else:
        pc_section["paragraphs"].append("Put/call-by-expiration series unavailable.")
    sections.append(pc_section)

    # Implied Volatility
    iv_section: dict[str, Any] = {
        "heading": "Implied Volatility",
        "paragraphs": [
            "UI submenu: **Implied Volatility**. Term structure across listed expirations."
        ],
        "bullets": [
            f"30D IV: **{kpis.get('30D IV')}**" if kpis.get("30D IV") is not None else "30D IV unavailable."
        ],
        "tables": [],
        "images": [],
    }
    try:
        iv = get_iv_term_structure(ticker)
        if not iv.empty and iv.attrs.get("source") != "Unavailable":
            x_col = "Expiration" if "Expiration" in iv.columns else iv.columns[0]
            y_col = next(
                (c for c in ("Implied Volatility", "IV", "Median IV") if c in iv.columns),
                iv.columns[-1],
            )
            iv_section["images"].append(
                {
                    "caption": f"{ticker.upper()} IV term structure",
                    "png": figure_to_png_bytes(
                        options_line_chart(iv, x_col, y_col, f"{ticker} IV Term Structure"),
                        width=960,
                        height=420,
                    ),
                    "width_in": 6.9,
                    "height_in": 3.05,
                }
            )
            table = _dataframe_table(iv, title="IV term structure", max_rows=14)
            if table:
                iv_section["tables"].append(table)
        else:
            iv_section["paragraphs"].append("IV term structure unavailable.")
    except Exception as exc:  # noqa: BLE001
        iv_section["paragraphs"].append(f"IV term structure unavailable: {exc}")
    sections.append(iv_section)

    # IV Rank
    rank_section: dict[str, Any] = {
        "heading": "IV Rank",
        "paragraphs": ["UI submenu: **IV Rank**."],
        "bullets": [
            f"Headline IV Rank: **{kpis.get('IV Rank')}**"
            if kpis.get("IV Rank") is not None
            else "Headline IV Rank unavailable."
        ],
        "tables": [],
        "images": [],
    }
    try:
        rank = get_iv_rank_history(ticker)
        if not rank.empty and rank.attrs.get("source") != "Unavailable":
            x_col = "Date" if "Date" in rank.columns else rank.columns[0]
            y_col = "IV Rank" if "IV Rank" in rank.columns else rank.columns[-1]
            rank_section["images"].append(
                {
                    "caption": f"{ticker.upper()} IV rank by expiration",
                    "png": figure_to_png_bytes(
                        options_line_chart(rank, x_col, y_col, f"{ticker} IV Rank"),
                        width=960,
                        height=420,
                    ),
                    "width_in": 6.9,
                    "height_in": 3.05,
                }
            )
            table = _dataframe_table(rank, title="IV rank by expiration", max_rows=14)
            if table:
                rank_section["tables"].append(table)
        else:
            rank_section["paragraphs"].append("IV rank series unavailable.")
    except Exception as exc:  # noqa: BLE001
        rank_section["paragraphs"].append(f"IV rank unavailable: {exc}")
    sections.append(rank_section)

    # Gamma Exposure
    gex_section: dict[str, Any] = {
        "heading": "Gamma Exposure",
        "paragraphs": [
            "UI submenu: **Gamma Exposure**. Positive net gamma can dampen moves; negative can amplify."
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    try:
        gex = get_gamma_exposure(ticker)
        if not gex.empty and gex.attrs.get("source") != "Unavailable":
            if "Gamma Exposure ($MM)" in gex.columns:
                net_gamma = float(gex["Gamma Exposure ($MM)"].sum())
                gex_section["bullets"].append(f"Net gamma exposure: **{net_gamma:+.4f} USD MM**")
            gex_section["images"].append(
                {
                    "caption": f"{ticker.upper()} gamma exposure by strike",
                    "png": figure_to_png_bytes(gamma_exposure_chart(gex, ticker), width=960, height=460),
                    "width_in": 6.9,
                    "height_in": 3.35,
                }
            )
            table = _dataframe_table(gex, title="Gamma exposure by strike", max_rows=chain_rows)
            if table:
                gex_section["tables"].append(table)
        else:
            gex_section["paragraphs"].append("Gamma exposure unavailable.")
    except Exception as exc:  # noqa: BLE001
        gex_section["paragraphs"].append(f"Gamma exposure unavailable: {exc}")
    sections.append(gex_section)

    # Max Pain
    mp_section: dict[str, Any] = {
        "heading": "Max Pain",
        "paragraphs": [
            "UI submenu: **Max Pain**. Strike that would minimize option-holder payout at near expiry."
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    if (
        not oi.empty
        and oi.attrs.get("source") != "Unavailable"
        and kpis.get("Max Pain") is not None
    ):
        mp_section["bullets"].append(
            f"Max pain: **{kpis.get('Max Pain')}** on **{kpis.get('Primary Expiration') or 'near expiry'}**."
        )
        mp_section["images"].append(
            {
                "caption": f"{ticker.upper()} max pain map",
                "png": figure_to_png_bytes(
                    max_pain_chart(oi, float(kpis["Max Pain"]), ticker),
                    width=960,
                    height=460,
                ),
                "width_in": 6.9,
                "height_in": 3.35,
            }
        )
    else:
        mp_section["paragraphs"].append("Max pain map unavailable from live options data.")
    sections.append(mp_section)

    # AI Conclusions
    ai_section: dict[str, Any] = {
        "heading": "AI Conclusions",
        "paragraphs": ["UI submenu: **AI Conclusions**."],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    ai_section["paragraphs"].extend(_options_ai_conclusion_paragraphs(ticker, kpis, opts))
    sections.append(ai_section)

    return {
        "title": "4. Options Intelligence",
        "subtitle": (
            f"Lean: {opts.get('label', SIDEWAYS)} ({float(opts.get('score') or 0.0):+.1f}) · "
            f"All Options Intelligence submenus"
        ),
        "paragraphs": [],
        "bullets": [],
        "tables": [],
        "images": [],
        "sections": sections,
    }


def _symbol_news_chapter(ticker: str, takeaway: dict[str, Any], depth: str) -> dict[str, Any]:
    """News & Sentiment chapter — mirrors every News & Sentiment submenu."""
    sent = takeaway.get("sentiment") or {}
    headline_limit = 8 if depth == DEPTH_MEDIUM else 14
    insider_limit = 15 if depth == DEPTH_MEDIUM else 25
    sections: list[dict[str, Any]] = [
        {
            "heading": "News synthesis",
            "paragraphs": [
                str(sent.get("takeaway") or ""),
                (
                    "Sections below mirror the News & Sentiment menu: Latest news, Sentiment score, "
                    "Insider transactions, Key risks, Market catalysts, and AI summary."
                ),
            ],
            "bullets": [],
            "tables": [],
            "images": [],
        }
    ]

    # Latest news
    news = get_news_items(ticker, limit=max(headline_limit, 12))
    latest_section: dict[str, Any] = {
        "heading": "Latest news",
        "paragraphs": ["UI submenu: **Latest news**."],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    if str(news.attrs.get("source", "")).startswith("Mock") or news.empty:
        latest_section["paragraphs"].append(
            "Live news unavailable for this symbol."
        )
    else:
        focused = filter_ticker_news(news, ticker)
        rows = focused if focused is not None and not focused.empty else news
        latest_section["paragraphs"].append(f"Source: {news.attrs.get('source', 'News feed')}.")
        clean = _select_report_headlines(rows, limit=headline_limit)
        table_rows = []
        if not clean:
            latest_section["paragraphs"].append(
                "No usable live headlines remained after quality filtering "
                "(placeholder / duplicate / low-signal items removed)."
            )
        for item in clean:
            latest_section["bullets"].append(
                f"{item['published']} · **{item['sentiment']}**: {item['headline']}"
            )
            table_rows.append(
                [
                    item["published"],
                    item["sentiment"],
                    item["headline"][:140],
                ]
            )
        if table_rows:
            latest_section["tables"].append(
                {
                    "title": "Recent headlines",
                    "columns": ["Published", "Sentiment", "Headline"],
                    "rows": table_rows,
                }
            )
    sections.append(latest_section)

    # Sentiment score
    summary = get_news_sentiment_summary(ticker, limit=20)
    sent_section: dict[str, Any] = {
        "heading": "Sentiment score",
        "paragraphs": ["UI submenu: **Sentiment score**."],
        "bullets": [
            f"Composite: **{summary.get('composite', '—')}**",
            f"Positive headlines: **{summary.get('positive', 0)}**",
            f"Neutral headlines: **{summary.get('neutral', 0)}**",
            f"Negative headlines: **{summary.get('negative', 0)}**",
            f"Source: {summary.get('source', 'Unknown')}",
        ],
        "tables": [
            {
                "title": "Sentiment breakdown",
                "columns": ["Source", "Score", "Trend"],
                "rows": [
                    ["Recent News Composite", summary.get("composite", "—"), _sentiment_trend_label(summary.get("composite"))],
                    ["Positive Headlines", summary.get("positive", 0), "count"],
                    ["Neutral Headlines", summary.get("neutral", 0), "count"],
                    ["Negative Headlines", summary.get("negative", 0), "count"],
                ],
            }
        ],
        "images": [],
    }
    composite = summary.get("composite")
    if composite is not None:
        sent_section["images"].append(
            {
                "caption": f"{ticker.upper()} news sentiment gauge",
                "png": figure_to_png_bytes(sentiment_gauge(float(composite)), width=720, height=360),
                "width_in": 5.2,
                "height_in": 2.6,
            }
        )
    sections.append(sent_section)

    # Insider transactions
    insider_section: dict[str, Any] = {
        "heading": "Insider transactions",
        "paragraphs": [
            "UI submenu: **Insider transactions**. Live Alpha Vantage / SEC Form 4 only."
        ],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    insider = get_insider_transactions(ticker, limit=insider_limit)
    if insider.empty:
        insider_section["paragraphs"].append(
            insider.attrs.get("message")
            or "Insider transactions unavailable from live sources."
        )
    else:
        insider_section["paragraphs"].append(f"Source: {insider.attrs.get('source', 'Unknown')}.")
        if "Type" in insider.columns:
            counts = insider["Type"].value_counts()
            insider_section["bullets"].extend(
                [
                    f"Total transactions: **{len(insider)}**",
                    f"Acquisitions: **{int(counts.get('Acquisition', 0))}**",
                    f"Disposals: **{int(counts.get('Disposal', 0))}**",
                ]
            )
        table = _dataframe_table(insider, title="Recent insider transactions", max_rows=insider_limit)
        if table:
            insider_section["tables"].append(table)
    sections.append(insider_section)

    # Key risks
    risks = get_key_risks(ticker, news_limit=30, max_items=6 if depth == DEPTH_COMPLETE else 4)
    risk_section: dict[str, Any] = {
        "heading": "Key risks",
        "paragraphs": ["UI submenu: **Key risks**."],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    if risks.get("items"):
        risk_section["paragraphs"].append(f"Source: {risks.get('source', 'Live news')}.")
        risk_section["bullets"].extend([str(item) for item in risks["items"]])
    else:
        risk_section["paragraphs"].append(risks.get("message") or "No clear live risk signals.")
    sections.append(risk_section)

    # Market catalysts
    catalysts = get_market_catalysts(ticker, news_limit=30, max_items=6 if depth == DEPTH_COMPLETE else 4)
    cat_section: dict[str, Any] = {
        "heading": "Market catalysts",
        "paragraphs": ["UI submenu: **Market catalysts**."],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    if catalysts.get("items"):
        cat_section["paragraphs"].append(f"Source: {catalysts.get('source', 'Live news/earnings')}.")
        cat_section["bullets"].extend([str(item) for item in catalysts["items"]])
    else:
        cat_section["paragraphs"].append(catalysts.get("message") or "No clear live catalyst signals.")
    sections.append(cat_section)

    # AI summary
    ai = summarize_news_and_sentiment(ticker)
    ai_section: dict[str, Any] = {
        "heading": "AI summary",
        "paragraphs": ["UI submenu: **AI summary**."],
        "bullets": [],
        "tables": [],
        "images": [],
    }
    if ai.get("available") and ai.get("markdown"):
        ai_section["bullets"].append(
            f"News lean: **{ai.get('recommendation', SIDEWAYS)}** "
            f"(score {float(ai.get('score') or 0.0):+.1f})"
        )
        ai_section["paragraphs"].append(str(ai["markdown"]))
    else:
        ai_section["paragraphs"].append(
            ai.get("message") or "Live AI summary unavailable for this symbol."
        )
    sections.append(ai_section)

    return {
        "title": "5. News & Sentiment",
        "subtitle": (
            f"Lean: {sent.get('label', SIDEWAYS)} ({float(sent.get('score') or 0.0):+.1f}) · "
            f"All News & Sentiment submenus"
        ),
        "paragraphs": [],
        "bullets": [],
        "tables": [],
        "images": [],
        "sections": sections,
    }


def _market_overview_chapter(
    market: dict[str, Any],
    sector: dict[str, Any],
    sector_df: pd.DataFrame,
    depth: str,
) -> dict[str, Any]:
    cost = market.get("cost_of_money") or {}
    labor = cost.get("labor") or {}
    credit = market.get("credit_stress") or {}
    bullets = [
        f"Market: {market.get('headline')}",
        f"Market composite: {float(market.get('composite') or 0.0):+.2f}",
        f"Index ETFs 50%: {_etf_avg_label(market)} ({float(market.get('etf_avg') or 0.0):+.2f})",
        f"VIX 15%: {market.get('vix_note')}",
        f"Cost of money / Rates 15%: {cost.get('regime', 'Unavailable')} "
        f"({float(market.get('rates_score') or 0.0):+.2f})",
        f"Labor market 8%: {labor.get('regime', 'Unavailable')} "
        f"({float(market.get('labor_score') or 0.0):+.2f})",
        f"Credit stress 12%: {credit.get('regime', 'Unavailable')} "
        f"({float(market.get('credit_score') or 0.0):+.2f})",
        f"Sector: {sector.get('headline') or sector.get('direction')}",
    ]
    for etf in market.get("etfs") or []:
        bullets.append(
            f"{etf.get('ticker')}: {etf.get('direction')} ({float(etf.get('score') or 0.0):+.1f})"
        )
    tables: list[dict[str, Any]] = [_macro_weight_table(market)]
    if sector_df is not None and not sector_df.empty:
        cols = [c for c in ["Sector", "ETF", "1D %", "1M %", "YTD %", "Momentum"] if c in sector_df.columns]
        if cols:
            tables.append(
                {
                    "title": "Sector snapshot",
                    "columns": cols,
                    "rows": _format_sector_performance_rows(sector_df[cols].head(15), cols),
                }
            )
    paragraphs = [
        str(market.get("recommendation") or ""),
        str(sector.get("recommendation") or sector.get("opinion") or ""),
        "Composite weights match the Live Snapshot: Index ETFs 50%, VIX 15%, "
        "Cost of money / Rates 15%, Labor 8%, Credit stress (HY OAS) 12%.",
    ]
    if depth == DEPTH_LIGHT:
        paragraphs.append(
            "Light depth keeps the overview + Macro Regime chapter. "
            "Medium adds SPY/QQQ/DIA chapters; Complete also adds all sector ETF chapters."
        )
    return {
        "title": "1. Market & Sector Overview",
        "subtitle": "Cross-asset lean · ETFs + VIX + Rates + Labor + Credit",
        "paragraphs": paragraphs,
        "bullets": bullets,
        "tables": tables,
        "images": [],
    }


def _macro_regime_chapter(market: dict[str, Any], depth: str) -> dict[str, Any]:
    """Dedicated VIX / Rates / Labor / Credit chapter for Market & Sector PDFs."""
    vix = market.get("vix") or {}
    cost = market.get("cost_of_money") or {}
    labor = cost.get("labor") or {}
    credit = market.get("credit_stress") or {}
    char_limit = {
        DEPTH_LIGHT: 1100,
        DEPTH_MEDIUM: 2200,
        DEPTH_COMPLETE: 4500,
    }.get(depth, 2200)

    intro = (
        "This chapter mirrors the Live Snapshot Open VIX / Rates / Labor / Credit panels. "
        "Together with Index ETFs they form the net market composite "
        f"({float(market.get('composite') or 0.0):+.2f})."
    )

    sections: list[dict[str, Any]] = [
        {
            "heading": "Composite weights",
            "paragraphs": [
                "Signed contributions are scaled into the net lean — positive supports risk-on, "
                "negative favors defense / patience."
            ],
            "bullets": [],
            "tables": [_macro_weight_table(market)],
            "images": [],
        },
        {
            "heading": "VIX / fear thermometer (15%)",
            "paragraphs": [
                _clip_multiline(
                    str(vix.get("interpretation") or market.get("vix_note") or "VIX read unavailable."),
                    char_limit,
                )
            ],
            "bullets": [
                f"Regime: **{vix.get('regime', 'Unavailable')}**",
                f"Contribution: **{float(market.get('vix_score') or 0.0):+.2f}**",
                f"Proxy / source: {vix.get('label') or vix.get('source') or '—'}",
                (
                    f"Level: {float(vix['level']):.1f}"
                    if vix.get("level") is not None
                    else "Level: unavailable"
                ),
                (
                    f"Day change: {float(vix['change_pct']):+.1f}%"
                    if vix.get("change_pct") is not None
                    else "Day change: unavailable"
                ),
                (
                    f"Recent percentile: {float(vix['percentile']):.0f}th"
                    if vix.get("percentile") is not None
                    else "Recent percentile: unavailable"
                ),
                f"Market lean cue: {vix.get('market_lean') or '—'}",
            ],
            "tables": [],
            "images": [],
        },
        {
            "heading": "Cost of money / Rates (15%)",
            "paragraphs": [
                _clip_multiline(
                    str(cost.get("interpretation") or "Cost of money read unavailable."),
                    char_limit,
                )
            ],
            "bullets": _rates_report_bullets(cost, float(market.get("rates_score") or 0.0)),
            "tables": [],
            "images": [],
        },
        {
            "heading": "Labor market · soft-landing paradox (8%)",
            "paragraphs": [
                _clip_multiline(
                    str(labor.get("interpretation") or "Labor market read unavailable."),
                    char_limit,
                )
            ],
            "bullets": _labor_report_bullets(labor, float(market.get("labor_score") or 0.0)),
            "tables": [],
            "images": [],
        },
        {
            "heading": "Credit stress · High Yield OAS (12%)",
            "paragraphs": [
                _clip_multiline(
                    str(credit.get("interpretation") or "Credit stress read unavailable."),
                    char_limit,
                )
            ],
            "bullets": _credit_report_bullets(credit, float(market.get("credit_score") or 0.0)),
            "tables": [],
            "images": [],
        },
    ]

    return {
        "title": "2. Macro Regime — VIX · Rates · Labor · Credit",
        "subtitle": (
            f"Net composite {float(market.get('composite') or 0.0):+.2f} · "
            "weights 50/15/15/8/12"
        ),
        "paragraphs": [intro],
        "bullets": [],
        "tables": [],
        "images": [],
        "sections": sections,
    }


def _etf_avg_label(market: dict[str, Any]) -> str:
    labels = [
        f"{etf.get('ticker')}:{etf.get('direction')}"
        for etf in (market.get("etfs") or [])
        if etf.get("ticker")
    ]
    return " · ".join(labels) if labels else SIDEWAYS


def _macro_weight_table(market: dict[str, Any]) -> dict[str, Any]:
    cost = market.get("cost_of_money") or {}
    labor = cost.get("labor") or {}
    credit = market.get("credit_stress") or {}
    vix = market.get("vix") or {}
    ten = (cost.get("treasury_10y") or {}).get("value")
    hy_bp = (credit.get("high_yield_oas") or {}).get("value_bp")
    nfp = (labor.get("nonfarm_payroll") or {}).get("change_k")

    rates_read = str(cost.get("regime") or "Unavailable")
    if ten is not None:
        rates_read = f"{rates_read} (10Y {float(ten):.2f}%)"

    labor_read = str(labor.get("regime") or "Unavailable")
    if labor.get("scenario"):
        labor_read = f"{labor_read} · {labor.get('scenario')}"
    if nfp is not None:
        labor_read = f"{labor_read} · NFP {float(nfp):+,.0f}k"

    credit_read = str(credit.get("regime") or "Unavailable")
    if hy_bp is not None:
        credit_read = f"{credit_read} ({float(hy_bp):.0f} bp)"
    if credit.get("band"):
        credit_read = f"{credit_read} · {credit.get('band')}"

    vix_read = str(vix.get("regime") or market.get("vix_note") or "Unavailable")
    if vix.get("level") is not None:
        proxy = "" if vix.get("is_spot_vix") else " proxy"
        vix_read = f"{vix_read}{proxy} @ {float(vix['level']):.1f}"

    scored_rows = [
        ("Index ETFs (SPY·QQQ·DIA)", "50%", float(market.get("etf_avg") or 0.0), _etf_avg_label(market)),
        ("VIX / fear", "15%", float(market.get("vix_score") or 0.0), vix_read),
        ("Cost of money / Rates", "15%", float(market.get("rates_score") or 0.0), rates_read),
        ("Labor market", "8%", float(market.get("labor_score") or 0.0), labor_read),
        ("Credit stress (HY OAS)", "12%", float(market.get("credit_score") or 0.0), credit_read),
        ("Net market lean", "100%", float(market.get("composite") or 0.0), str(market.get("headline") or SIDEWAYS)),
    ]
    rows = [
        [_signal_label(score), indicator, weight, f"{score:+.2f}", meaning]
        for indicator, weight, score, meaning in scored_rows
    ]
    tones = [_tone_from_score(score) for _, _, score, _ in scored_rows]
    return {
        "title": "Market composite weights (live)",
        "columns": ["Signal", "Indicator", "Weight", "Score", "What it says"],
        "rows": rows,
        "row_tones": tones,
    }


def _tone_from_score(score: float) -> str:
    if score >= 0.25:
        return "Supportive"
    if score <= -0.25:
        return "Defensive"
    return "Mixed"


def _signal_label(score: float) -> str:
    tone = _tone_from_score(score)
    marker = {"Supportive": "GREEN", "Defensive": "RED", "Mixed": "AMBER"}.get(tone, "AMBER")
    return f"{marker} · {tone}"


def _tone_from_sentiment(sentiment: str) -> str:
    lowered = str(sentiment or "").strip().lower()
    if lowered.startswith("pos"):
        return "Supportive"
    if lowered.startswith("neg"):
        return "Defensive"
    return "Mixed"


def _lean_implication(kind: str, label: str, score: float) -> str:
    tone = _tone_from_score(score)
    direction = str(label or SIDEWAYS)
    if kind == "technical":
        if tone == "Supportive":
            return f"Price/trend structure favors upside ({direction})."
        if tone == "Defensive":
            return f"Price/trend structure warns of downside ({direction})."
        return f"Price/trend structure is mixed — wait for cleaner confirmation ({direction})."
    if kind == "options":
        if tone == "Supportive":
            return f"Near-term options structure leans constructive ({direction})."
        if tone == "Defensive":
            return f"Near-term options structure leans cautious ({direction})."
        return f"Options structure is balanced/mixed ({direction})."
    if tone == "Supportive":
        return f"Composite lean supports risk-on bias ({direction})."
    if tone == "Defensive":
        return f"Composite lean favors defense / patience ({direction})."
    return f"Composite lean is mixed/sideways ({direction})."


def _rates_report_bullets(cost: dict[str, Any], score: float) -> list[str]:
    t10 = cost.get("treasury_10y") or {}
    t2 = cost.get("treasury_2y") or {}
    fed = cost.get("fed_funds") or {}
    curve = cost.get("curve_10y_2y") or {}
    cpi = cost.get("cpi_yoy") or {}
    brent = cost.get("brent") or {}
    bullets = [
        f"Regime: **{cost.get('regime', 'Unavailable')}**",
        f"Contribution: **{score:+.2f}**",
    ]
    if t10.get("value") is not None:
        bp = t10.get("change_bp")
        bp_txt = f" ({float(bp):+.1f} bp)" if bp is not None else ""
        bullets.append(f"10Y Treasury: **{float(t10['value']):.2f}%**{bp_txt}")
    if t2.get("value") is not None:
        bullets.append(f"2Y Treasury: **{float(t2['value']):.2f}%**")
    if curve.get("spread") is not None:
        bullets.append(
            f"Curve 10Y−2Y: **{float(curve['spread']):+.2f} pp** · {curve.get('shape', '—')}"
        )
    if fed.get("value") is not None:
        bullets.append(f"Fed funds: **{float(fed['value']):.2f}%**")
    if cpi.get("value") is not None:
        bullets.append(f"CPI YoY: **{float(cpi['value']):.2f}%**")
    if brent.get("value") is not None:
        chg = brent.get("change_pct")
        chg_txt = f" ({float(chg):+.1f}%)" if chg is not None else ""
        bullets.append(f"Brent: **USD {float(brent['value']):.2f}**{chg_txt}")
    if cost.get("source"):
        bullets.append(f"Source: {cost.get('source')}")
    return bullets


def _labor_report_bullets(labor: dict[str, Any], score: float) -> list[str]:
    nfp = labor.get("nonfarm_payroll") or {}
    une = labor.get("unemployment") or {}
    bullets = [
        f"Regime: **{labor.get('regime', 'Unavailable')}**",
        f"Contribution: **{score:+.2f}**",
    ]
    if labor.get("scenario"):
        bullets.append(f"Scenario lane: **{labor.get('scenario')}**")
    if nfp.get("change_k") is not None:
        bullets.append(
            f"Nonfarm payrolls MoM: **{float(nfp['change_k']):+,.0f}k**"
            + (f" · as of {nfp.get('date')}" if nfp.get("date") else "")
        )
    if une.get("value") is not None:
        chg = une.get("change_pp")
        chg_txt = f" ({float(chg):+.2f} pp)" if chg is not None else ""
        bullets.append(f"Unemployment rate: **{float(une['value']):.2f}%**{chg_txt}")
    if labor.get("note"):
        bullets.append(str(labor.get("note")))
    return bullets


def _credit_report_bullets(credit: dict[str, Any], score: float) -> list[str]:
    hy = credit.get("high_yield_oas") or {}
    bullets = [
        f"Regime: **{credit.get('regime', 'Unavailable')}**",
        f"Contribution: **{score:+.2f}**",
    ]
    if hy.get("value_bp") is not None:
        bullets.append(
            f"HY OAS: **{float(hy['value_bp']):.0f} bp**"
            + (f" · as of {hy.get('date')}" if hy.get("date") else "")
        )
    if hy.get("change_bp") is not None:
        bullets.append(f"Day change: **{float(hy['change_bp']):+.0f} bp**")
    if hy.get("change_bp_5d") is not None:
        bullets.append(f"~5-session change: **{float(hy['change_bp_5d']):+.0f} bp**")
    if credit.get("band"):
        bullets.append(f"Guide band: **{credit.get('band')}**")
    if credit.get("source"):
        bullets.append(f"Source: {credit.get('source')}")
    if credit.get("note"):
        bullets.append(str(credit.get("note")))
    return bullets


def _clip_multiline(text: str, max_chars: int) -> str:
    cleaned = str(text or "").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[: max(max_chars - 1, 1)]
    if "\n" in cut:
        cut = cut.rsplit("\n", 1)[0]
    return cut.rstrip() + "\n\n…"


def _etf_chapter(symbol: str, depth: str, *, include_news: bool) -> dict[str, Any]:
    try:
        summary = build_etf_directional_summary(symbol)
    except Exception as exc:  # noqa: BLE001
        return {
            "title": f"ETF Chapter — {symbol}",
            "subtitle": "Unavailable",
            "paragraphs": [f"Could not build ETF synthesis for {symbol}: {exc}"],
            "bullets": [],
            "tables": [],
            "images": [],
        }

    tech = summary.get("technical") or {}
    opts = summary.get("options") or {}
    paragraphs = [
        f"{symbol} lean: {summary.get('direction', SIDEWAYS)} "
        f"(composite {float(summary.get('score') or 0.0):+.1f}).",
        str(summary.get("opinion") or ""),
        f"Technical: {tech.get('takeaway') or tech.get('analysis') or 'unavailable'}",
        f"Options: {opts.get('takeaway') or 'unavailable'}",
    ]
    if depth == DEPTH_MEDIUM:
        paragraphs[2] = _truncate(str(paragraphs[2]), 900)
        paragraphs[3] = _truncate(str(paragraphs[3]), 700)

    images = [
        _price_chart_image(
            symbol,
            get_price_history(symbol, days=_TF_PERIODS["Daily"], timeframe="Daily"),
            caption=f"{symbol} daily chart — price, MA20/MA40, volume, RSI(9)",
            height_in=5.0,
            fig_height=740,
        )
    ]
    if depth == DEPTH_COMPLETE:
        images.append(
            _price_chart_image(
                symbol,
                get_price_history(symbol, days=_TF_PERIODS["Weekly"], timeframe="Weekly"),
                caption=f"{symbol} weekly chart — price, MA20/MA40, volume, RSI(9)",
                height_in=5.0,
                fig_height=740,
            )
        )

    tech_score = float(tech.get("score") or 0.0)
    opts_score = float(opts.get("score") or 0.0)
    composite_score = float(summary.get("score") or 0.0)
    lean_rows = [
        [
            _signal_label(tech_score),
            "Technical",
            f"{tech.get('label', SIDEWAYS)} ({tech_score:+.1f})",
            _lean_implication("technical", tech.get("label", SIDEWAYS), tech_score),
        ],
        [
            _signal_label(opts_score),
            "Options",
            f"{opts.get('label', SIDEWAYS)} ({opts_score:+.1f})",
            _lean_implication("options", opts.get("label", SIDEWAYS), opts_score),
        ],
        [
            _signal_label(composite_score),
            "ETF composite",
            f"{summary.get('direction', SIDEWAYS)} ({composite_score:+.1f})",
            str(summary.get("opinion") or _lean_implication("composite", summary.get("direction", SIDEWAYS), composite_score)),
        ],
    ]
    lean_tones = [_tone_from_score(tech_score), _tone_from_score(opts_score), _tone_from_score(composite_score)]
    tables: list[dict[str, Any]] = [
        {
            "title": "Indicator sense & implication",
            "columns": ["Signal", "Indicator", "Lean", "Implication"],
            "rows": lean_rows,
            "row_tones": lean_tones,
        }
    ]

    bullets: list[Any] = []
    if include_news:
        news = get_news_items(symbol, limit=12)
        if news.empty or str(news.attrs.get("source", "")).startswith("Mock"):
            paragraphs.append("News & sentiment unavailable for this ETF in live mode.")
        else:
            focused = filter_ticker_news(news, symbol)
            rows = focused if focused is not None and not focused.empty else news
            clean = _select_report_headlines(rows, limit=4)
            if not clean:
                paragraphs.append("No usable live headlines for this ETF after quality filtering.")
            for item in clean:
                sentiment = str(item.get("sentiment") or "Neutral")
                bullets.append(
                    {
                        "text": f"News — {sentiment}: {item['headline']}",
                        "tone": _tone_from_sentiment(sentiment),
                    }
                )

    return {
        "title": f"ETF Chapter — {symbol}",
        "subtitle": f"{summary.get('direction', SIDEWAYS)} · Tech + Options"
        + (" + News" if include_news else ""),
        "paragraphs": paragraphs,
        "bullets": bullets,
        "tables": tables,
        "images": images,
    }


def _sector_performance_chapter(
    sector_df: pd.DataFrame,
    sector: dict[str, Any],
    depth: str,
) -> dict[str, Any]:
    paragraphs = [
        str(sector.get("recommendation") or sector.get("opinion") or "Sector rotation summary."),
        "This chapter ranks sector ETFs on live performance. Sector ETF deep-dives use technical + options only "
        "(no fundamentals), matching the Sector Analysis UI.",
    ]
    tables = []
    if sector_df is not None and not sector_df.empty:
        preferred = ["Sector", "ETF", "Price", "1D %", "1W %", "1M %", "YTD %", "1Y %", "Momentum"]
        cols = [c for c in preferred if c in sector_df.columns]
        if not cols:
            cols = list(sector_df.columns)[:8]
        tables.append(
            {
                "title": "Live sector ETF performance",
                "columns": cols,
                "rows": _format_sector_performance_rows(sector_df[cols], cols),
            }
        )
    else:
        paragraphs.append("Live sector performance table unavailable for this report run.")
    images = []
    if sector_df is not None and not sector_df.empty and "1M %" in sector_df.columns:
        try:
            from ui.components.charts import comparison_bar_chart

            chart_df = sector_df.rename(columns={"ETF": "Ticker"}) if "ETF" in sector_df.columns else sector_df.copy()
            if "Ticker" not in chart_df.columns and "Sector" in chart_df.columns:
                chart_df = chart_df.rename(columns={"Sector": "Ticker"})
            if "Ticker" in chart_df.columns:
                png = figure_to_png_bytes(comparison_bar_chart(chart_df, "1M %"))
                if png:
                    images.append(
                        {
                            "caption": "Sector 1M % performance",
                            "png": png,
                            "width_in": 6.9,
                            "height_in": 3.6,
                        }
                    )
                else:
                    images.append({"caption": "Sector 1M % chart unavailable (live export failed).", "png": None})
        except Exception:  # noqa: BLE001
            images.append({"caption": "Sector 1M % chart unavailable.", "png": None})
    return {
        "title": "Sector Performance & Rotation",
        "subtitle": str(sector.get("headline") or sector.get("direction") or SIDEWAYS),
        "paragraphs": paragraphs,
        "bullets": [],
        "tables": tables,
        "images": images,
    }


def _truncate(text: str, max_chars: int) -> str:
    cleaned = " ".join(str(text).split())
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 1].rsplit(" ", 1)[0] + "…"


def _format_sector_performance_rows(frame: pd.DataFrame, cols: list[str]) -> list[list[str]]:
    """Format sector table cells with one decimal for % columns (avoid float artifacts)."""
    percent_cols = {"1D %", "1W %", "1M %", "YTD %", "1Y %"}
    rows: list[list[str]] = []
    for _, row in frame.iterrows():
        cells: list[str] = []
        for col in cols:
            value = row.get(col)
            if value is None or (isinstance(value, float) and pd.isna(value)):
                cells.append("—")
            elif col in percent_cols:
                try:
                    cells.append(f"{float(value):+.1f}")
                except (TypeError, ValueError):
                    cells.append(str(value))
            elif col == "Price":
                try:
                    cells.append(f"{float(value):.2f}")
                except (TypeError, ValueError):
                    cells.append(str(value))
            else:
                cells.append(str(value).replace("\n", " ").strip() or "—")
        rows.append(cells)
    return rows


def _normalize_headline_key(headline: str) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", str(headline).lower())
    return " ".join(text.split())


def _latin_letter_ratio(text: str) -> float:
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return 0.0
    latin = sum(1 for ch in letters if ("A" <= ch <= "Z") or ("a" <= ch <= "z"))
    return latin / len(letters)


def _is_usable_report_headline(headline: str, *, ticker: str | None = None) -> bool:
    """Drop placeholder / non-Latin / low-signal headlines before they enter PDFs."""
    text = " ".join(str(headline or "").split()).strip()
    if len(text) < 18:
        return False
    # Reports are English-only and use Helvetica — non-Latin scripts render as ■ boxes.
    if _latin_letter_ratio(text) < 0.85:
        return False
    latin_count = sum(1 for ch in text if ("A" <= ch <= "Z") or ("a" <= ch <= "z"))
    if latin_count < 16:
        return False
    # Block replacement glyphs / black squares / heavy box drawing.
    if re.search(r"[\u25a0-\u25ff\u2580-\u259f\ufffd■□▪▫◼◾⬛]", text):
        return False
    if text.count("■") >= 1 or text.count("□") >= 1:
        return False
    # Too many non-word symbols relative to length.
    weird = sum(
        1
        for ch in text
        if not (ch.isalnum() or ch.isspace() or ch in ".,:;!?'\"%-/()&$+—–’“”")
    )
    if weird / max(len(text), 1) > 0.18:
        return False
    lowered = text.lower()
    spam_markers = (
        "etf profile",
        "profile: dividends, returns",
        "select sector spdr trust",
        "stock price",
        "placeholder",
        "lorem ipsum",
    )
    if any(marker in lowered for marker in spam_markers):
        return False
    # Bare fund-name titles with almost no news content.
    if re.fullmatch(
        r"(the\s+)?[a-z0-9 .,&'-]+select sector spdr fund(\s*:\s*[a-z]{2,5})?",
        lowered,
    ):
        return False
    # Repeated ticker spam like "XLRE ETF XLRE ETF".
    if ticker:
        token = str(ticker).upper()
        if token and text.upper().count(token) >= 3:
            return False
    return True


def _select_report_headlines(frame: pd.DataFrame, *, limit: int = 6) -> list[dict[str, str]]:
    """Deduplicate and quality-filter headlines for report bullets/tables."""
    if frame is None or getattr(frame, "empty", True):
        return []
    selected: list[dict[str, str]] = []
    seen: set[str] = set()
    seen_compact: set[str] = set()
    for _, row in frame.iterrows():
        headline = " ".join(str(row.get("Headline", "")).split()).strip()
        ticker = str(row.get("Ticker") or row.get("symbol") or "").upper() or None
        if not _is_usable_report_headline(headline, ticker=ticker):
            continue
        key = _normalize_headline_key(headline)
        if not key or key in seen:
            continue
        # Near-duplicate guard: same digits + ticker tokens (catches EN/non-EN pairs
        # that slip past language filters in other paths).
        compact = re.sub(r"[^a-z0-9]+", "", key)
        digit_sig = "".join(re.findall(r"\d+", key))
        if compact in seen_compact:
            continue
        if digit_sig and len(digit_sig) >= 3:
            collision = any(
                digit_sig == "".join(re.findall(r"\d+", prev)) and len(prev) >= 8
                for prev in seen
            )
            if collision:
                continue
        seen.add(key)
        seen_compact.add(compact)
        selected.append(
            {
                "headline": headline,
                "sentiment": str(row.get("Sentiment", "") or "Neutral"),
                "published": str(row.get("Published", "") or ""),
            }
        )
        if len(selected) >= max(int(limit), 1):
            break
    return selected


def _live_valuation_table(quote: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": "Valuation from live overview / quote",
        "columns": ["Metric", "Value"],
        "rows": [
            ["P/E", quote.get("pe_ratio", "—")],
            ["PEG", quote.get("peg_ratio", "—")],
            ["Market Cap (B)", quote.get("market_cap", "—")],
            ["Dividend Yield", quote.get("dividend_yield", "—")],
            ["Beta", quote.get("beta", "—")],
            ["52W High", quote.get("52_week_high", "—")],
            ["52W Low", quote.get("52_week_low", "—")],
        ],
    }


def _growth_from_income(ticker: str) -> dict[str, Any] | None:
    income = get_financial_statement("income", ticker, "Annual")
    if _is_mock_frame(income) or income.empty:
        return None
    try:
        variation = get_statement_variation(income)
    except Exception:  # noqa: BLE001
        return None
    return _dataframe_table(variation, title="Income statement growth / variation (live)", max_rows=12)


def _sentiment_trend_label(composite: Any) -> str:
    try:
        value = float(composite)
    except (TypeError, ValueError):
        return "n/a"
    if value >= 60:
        return "constructive"
    if value <= 40:
        return "defensive"
    return "mixed"


def _options_ai_conclusion_paragraphs(
    ticker: str,
    kpis: dict[str, Any],
    opts: dict[str, Any],
) -> list[str]:
    """Mirror Options Intelligence → AI Conclusions using live KPIs (no mock prose)."""
    paragraphs = [str(opts.get("analysis") or opts.get("takeaway") or "").strip()]
    if kpis.get("Error") or kpis.get("Source") == "Unavailable":
        paragraphs.append(kpis.get("Error") or "Options AI conclusions unavailable without live options data.")
        return [p for p in paragraphs if p]

    quote = get_quote_summary(ticker)
    if str(quote.get("price_source", "")).startswith("Mock"):
        paragraphs.append(
            "Live spot quote unavailable; directional options conclusion hidden until a live price is available."
        )
        return [p for p in paragraphs if p]

    price = quote.get("price")
    put_call = kpis.get("Put/Call Ratio")
    max_pain = kpis.get("Max Pain")
    iv_30d = kpis.get("30D IV")
    if price is None or put_call is None or max_pain is None or iv_30d is None:
        paragraphs.append(
            "Options recommendation unavailable because put/call, max pain, IV, or spot is missing."
        )
        return [p for p in paragraphs if p]

    expected_move = float(price) * (float(iv_30d) / 100) / (12 ** 0.5)
    max_pain_gap = ((float(max_pain) - float(price)) / float(price)) * 100
    recommendation, score, detail = options_direction_from_signals(float(put_call), float(max_pain_gap))
    primary_exp = kpis.get("Primary Expiration") or "nearest expiration"
    days_to_primary = kpis.get("Days To Primary Expiration")
    days_bit = f", ~{days_to_primary}d" if days_to_primary is not None else ""
    paragraphs.append(
        f"**Options market read (next ~30 days):** {detail} Final lean: **{recommendation}** "
        f"(score {float(score):+.1f})."
    )
    paragraphs.append(
        f"Spot ${float(price):.2f} · Near expiry {primary_exp}{days_bit} · "
        f"Max pain ${float(max_pain):.2f} ({max_pain_gap:+.2f}% vs spot) · "
        f"Put/call {float(put_call):.2f} · Approx. 30D expected move ${expected_move:.2f} "
        f"({float(iv_30d):.2f}% IV). Far-dated LEAPS put/call spikes do not override this near-term lean. "
        f"Source: {kpis.get('Source', 'Unknown')}."
    )
    return [p for p in paragraphs if p]


def _is_mock_source_text(source: str) -> bool:
    text = str(source or "")
    return text.startswith("Mock") or "Mock fallback" in text or text.startswith("Unavailable")


def _is_mock_frame(frame: Any) -> bool:
    if frame is None:
        return True
    source = ""
    if hasattr(frame, "attrs"):
        source = str(frame.attrs.get("source", ""))
    return _is_mock_source_text(source)


def _dataframe_table(
    frame: pd.DataFrame,
    *,
    title: str | None = None,
    max_rows: int = 12,
) -> dict[str, Any] | None:
    if frame is None or getattr(frame, "empty", True):
        return None
    preview = frame.head(max_rows).fillna("—")
    columns = [str(col) for col in preview.columns]
    rows = preview.astype(str).values.tolist()
    if not columns or not rows:
        return None
    payload: dict[str, Any] = {"columns": columns, "rows": rows}
    if title:
        payload["title"] = title
    return payload


def _price_chart_image(
    ticker: str,
    history: pd.DataFrame,
    *,
    caption: str,
    height_in: float = 5.0,
    fig_height: int = 740,
) -> dict[str, Any]:
    if history is None or history.empty:
        return {"caption": f"{caption} — no price history returned.", "png": None}
    if _is_mock_frame(history):
        return {
            "caption": f"{caption} — live chart unavailable.",
            "png": None,
        }
    png = figure_to_png_bytes(price_line_chart(history, ticker), width=960, height=fig_height)
    return {
        "caption": caption,
        "png": png,
        "width_in": 6.9,
        "height_in": height_in,
    }


def _rsi_zone_label(value: float) -> str:
    if value >= 70:
        return "overbought / stretched upside"
    if value <= 30:
        return "oversold / stretched downside"
    if value >= 55:
        return "constructive momentum zone"
    if value <= 45:
        return "soft / defensive momentum zone"
    return "neutral mid-range"


def _macd_takeaway(macd_df: pd.DataFrame) -> str:
    """Concise MACD interpretation aligned with the Technical Analysis UI."""
    if macd_df is None or macd_df.empty:
        return "MACD takeaway: no usable MACD values were returned."

    signal_column = "MACD Signal" if "MACD Signal" in macd_df.columns else "Signal"
    histogram_column = "MACD Hist" if "MACD Hist" in macd_df.columns else "Histogram"
    if "MACD" not in macd_df.columns or signal_column not in macd_df.columns:
        return "MACD takeaway: required MACD columns are missing."

    latest = macd_df.iloc[-1]
    previous = macd_df.iloc[-2] if len(macd_df) >= 2 else latest
    macd_value = float(latest["MACD"])
    signal_value = float(latest[signal_column])
    histogram_value = float(latest[histogram_column]) if histogram_column in macd_df.columns else 0.0
    previous_macd = float(previous["MACD"])
    previous_signal = float(previous[signal_column])
    previous_histogram = (
        float(previous[histogram_column]) if histogram_column in macd_df.columns else histogram_value
    )

    if previous_macd <= previous_signal and macd_value > signal_value:
        crossover = "a fresh bullish crossover"
    elif previous_macd >= previous_signal and macd_value < signal_value:
        crossover = "a fresh bearish crossover"
    elif macd_value > signal_value:
        crossover = "bullish momentum remains in place"
    else:
        crossover = "bearish momentum remains in place"

    zero_context = "above the zero line" if macd_value >= 0 else "below the zero line"
    histogram_context = "expanding" if histogram_value > previous_histogram else "contracting"
    direction = "constructive" if macd_value > signal_value and histogram_value >= 0 else "cautious"
    return (
        f"MACD takeaway: **{direction.title()}** setup. The MACD line is {zero_context} and shows "
        f"{crossover}; the histogram is {histogram_context} at {histogram_value:.4f}."
    )
