"""Assemble StockInsightPro PDF report models (Market/Sector + Current Symbol)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import pandas as pd

from services.direction_criteria import SIDEWAYS
from services.fundamental_data_service import get_earnings_calendar
from services.market_data_service import get_price_history, get_quote_summary, get_sector_performance
from services.news_data_service import get_insider_transactions, get_news_items
from services.news_signal_service import filter_ticker_news, get_key_risks, get_market_catalysts
from services.options_data_service import get_open_interest_by_strike, get_options_kpis, get_put_call_ratio_history
from services.pdf_render_service import figure_to_png_bytes, render_report_pdf
from services.report_summary_service import (
    DEFAULT_MARKET_ETFS,
    DEFAULT_SECTOR_ETFS,
    build_etf_directional_summary,
    build_market_net_takeaway,
    build_sector_net_takeaway,
    build_symbol_net_takeaway,
)
from ui.components.charts import (
    max_pain_chart,
    options_line_chart,
    price_line_chart,
    sentiment_gauge,
)
from utils.config import PROJECT_ROOT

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
        _emit(progress, "Technical chapter...")
        chapters.append(_symbol_technical_chapter(ticker, takeaway, depth))
        _emit(progress, "Fundamental chapter...")
        chapters.append(_symbol_fundamental_chapter(ticker, takeaway, depth))
        _emit(progress, "Options chapter...")
        chapters.append(_symbol_options_chapter(ticker, takeaway, depth))
        _emit(progress, "News & sentiment chapter...")
        chapters.append(_symbol_news_chapter(ticker, takeaway, depth))

    if depth == DEPTH_COMPLETE:
        _emit(progress, "Complete extras: earnings + insider...")
        chapters.append(_symbol_earnings_chapter(ticker))
        chapters.append(_symbol_insider_chapter(ticker))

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
        "subtitle": "SPY · QQQ · DIA + sector ETF universe",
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
        f"{ticker.upper()} currently screens as {direction} on the four-pillar composite "
        f"(score {score:+.1f}). Spot is {price_txt} with "
        f"Technical {tech.get('label', SIDEWAYS)}, Fundamental {fund.get('label', SIDEWAYS)}, "
        f"Options {opts.get('label', SIDEWAYS)}, and News & Sentiment {sent.get('label', SIDEWAYS)}. "
        f"{takeaway.get('opinion') or takeaway.get('recommendation') or ''}".strip()
    )
    paragraph_2 = (
        f"Technical: {tech.get('rationale') or tech.get('takeaway') or 'Technical evidence unavailable.'} "
        f"Fundamental: {fund.get('rationale') or fund.get('takeaway') or 'Fundamental evidence unavailable.'} "
        f"Options: {opts.get('rationale') or opts.get('takeaway') or 'Options evidence unavailable.'} "
        f"News: {sent.get('rationale') or sent.get('takeaway') or 'News evidence unavailable.'} "
        "This executive read is analytical commentary only and should be confirmed against the chapter detail below."
    )
    return [paragraph_1, paragraph_2]


def _market_executive_summary(market: dict[str, Any], sector: dict[str, Any]) -> list[str]:
    paragraph_1 = (
        f"{market.get('headline') or 'Market lean unavailable'}. "
        f"Composite market score is {float(market.get('composite') or 0.0):+.2f} "
        f"(ETF average {float(market.get('etf_avg') or 0.0):+.2f}; VIX contribution "
        f"{float(market.get('vix_score') or 0.0):+.2f}). "
        f"{market.get('recommendation') or ''} "
        f"VIX note: {market.get('vix_note') or 'unavailable'}."
    ).strip()
    sector_headline = sector.get("headline") or sector.get("direction") or "Sector lean unavailable"
    paragraph_2 = (
        f"Sector rotation read: {sector_headline}. "
        f"{sector.get('recommendation') or sector.get('opinion') or ''} "
        "Index ETF chapters and sector performance detail appear below according to the selected report depth. "
        "ETF chapters exclude fundamentals by design."
    ).strip()
    return [paragraph_1, paragraph_2]


def _symbol_overview_chapter(
    ticker: str,
    quote: dict[str, Any],
    takeaway: dict[str, Any],
    depth: str,
) -> dict[str, Any]:
    bullets = [
        f"Direction: {takeaway.get('direction', SIDEWAYS)} (composite {float(takeaway.get('score') or 0.0):+.1f})",
        f"Price source: {quote.get('price_source', 'Unknown')}",
        f"Sector / industry: {quote.get('sector', 'Unknown')} / {quote.get('industry', 'Unknown')}",
    ]
    for rationale in takeaway.get("rationales") or []:
        bullets.append(str(rationale))
    paragraphs = [
        (
            f"Overview for {ticker.upper()} ({quote.get('name', ticker)}). "
            f"Net takeaway stance: {takeaway.get('stance') or 'n/a'}."
        )
    ]
    if depth == DEPTH_LIGHT:
        paragraphs.append(
            "Light depth includes the executive summary and pillar rationale only. "
            "Choose Medium or Complete to attach technical, fundamental, options, and news chapters with charts."
        )
    return {
        "title": "1. Symbol Overview",
        "subtitle": f"{ticker.upper()} snapshot",
        "paragraphs": paragraphs,
        "bullets": bullets,
        "tables": [],
        "images": [],
    }


def _symbol_technical_chapter(ticker: str, takeaway: dict[str, Any], depth: str) -> dict[str, Any]:
    tech = takeaway.get("technical") or {}
    analysis = str(tech.get("analysis") or "Technical analysis unavailable.")
    if depth == DEPTH_MEDIUM:
        analysis = _truncate(analysis, 1800)
    history = get_price_history(ticker, days=120, timeframe="Daily")
    images = []
    if not history.empty and not str(history.attrs.get("source", "")).startswith("Mock"):
        images.append(
            {
                "caption": f"{ticker.upper()} daily price chart",
                "png": figure_to_png_bytes(price_line_chart(history, ticker)),
            }
        )
    elif not history.empty:
        images.append({"caption": "Live price chart unavailable (mock history suppressed in reports).", "png": None})
    return {
        "title": "2. Technical Analysis",
        "subtitle": f"Lean: {tech.get('label', SIDEWAYS)} ({float(tech.get('score') or 0.0):+.1f})",
        "paragraphs": [str(tech.get("takeaway") or ""), analysis],
        "bullets": [],
        "tables": [],
        "images": images,
    }


def _symbol_fundamental_chapter(ticker: str, takeaway: dict[str, Any], depth: str) -> dict[str, Any]:
    fund = takeaway.get("fundamental") or {}
    analysis = str(fund.get("analysis") or "Fundamental analysis unavailable.")
    if depth == DEPTH_MEDIUM:
        analysis = _truncate(analysis, 1600)
    tables = []
    quote = get_quote_summary(ticker)
    tables.append(
        {
            "columns": ["Metric", "Value"],
            "rows": [
                ["P/E", quote.get("pe_ratio", "—")],
                ["Beta", quote.get("beta", "—")],
                ["Market Cap (B)", quote.get("market_cap", "—")],
                ["Dividend Yield", quote.get("dividend_yield", "—")],
                ["Profit Margin", quote.get("profit_margin", "—")],
            ],
        }
    )
    paragraphs = [str(fund.get("takeaway") or ""), analysis]
    return {
        "title": "3. Fundamental Analysis",
        "subtitle": f"Lean: {fund.get('label', SIDEWAYS)} ({float(fund.get('score') or 0.0):+.1f})",
        "paragraphs": paragraphs,
        "bullets": [],
        "tables": tables,
        "images": [],
    }


def _symbol_earnings_chapter(ticker: str) -> dict[str, Any]:
    calendar = get_earnings_calendar(ticker, "3month")
    paragraphs = []
    tables = []
    if calendar is not None and not calendar.empty and not str(calendar.attrs.get("source", "")).startswith("Mock"):
        rows = calendar.head(8).fillna("—").astype(str).values.tolist()
        tables.append({"columns": list(calendar.columns), "rows": rows})
        paragraphs.append("Upcoming earnings calendar from live Alpha Vantage data.")
    else:
        paragraphs.append(
            calendar.attrs.get("empty_reason")
            if calendar is not None
            else "Earnings calendar information unavailable for this symbol."
        )
        if not paragraphs[0]:
            paragraphs[0] = "Earnings calendar information unavailable for this symbol."
    return {
        "title": "6. Earnings Calendar (Complete)",
        "subtitle": f"{ticker.upper()} upcoming reports",
        "paragraphs": paragraphs,
        "bullets": [],
        "tables": tables,
        "images": [],
    }


def _symbol_insider_chapter(ticker: str) -> dict[str, Any]:
    insider = get_insider_transactions(ticker, limit=25)
    paragraphs = []
    tables = []
    if insider.empty:
        paragraphs.append(
            insider.attrs.get("message")
            or "Insider transactions unavailable from live sources."
        )
    else:
        preview = insider.head(12).fillna("—").astype(str)
        tables.append({"columns": list(preview.columns), "rows": preview.values.tolist()})
        paragraphs.append(f"Insider transactions source: {insider.attrs.get('source', 'Unknown')}.")
    return {
        "title": "7. Insider Transactions (Complete)",
        "subtitle": f"{ticker.upper()} Form 4 / AV tape",
        "paragraphs": paragraphs,
        "bullets": [],
        "tables": tables,
        "images": [],
    }


def _symbol_options_chapter(ticker: str, takeaway: dict[str, Any], depth: str) -> dict[str, Any]:
    opts = takeaway.get("options") or {}
    kpis = get_options_kpis(ticker)
    paragraphs = [str(opts.get("takeaway") or "")]
    bullets = []
    if kpis.get("Source") == "Unavailable" or kpis.get("Error"):
        paragraphs.append(kpis.get("Error") or "Options intelligence unavailable.")
    else:
        bullets.extend(
            [
                f"Put/Call: {kpis.get('Put/Call Ratio')}",
                f"IV Rank: {kpis.get('IV Rank')}",
                f"30D IV: {kpis.get('30D IV')}",
                f"Max Pain: {kpis.get('Max Pain')}",
                f"Primary expiry: {kpis.get('Primary Expiration')} ({kpis.get('Days To Primary Expiration')}d)",
                f"Source: {kpis.get('Source')}",
            ]
        )
    images = []
    oi = get_open_interest_by_strike(ticker)
    if not oi.empty and kpis.get("Max Pain") is not None and oi.attrs.get("source") != "Unavailable":
        images.append(
            {
                "caption": f"{ticker.upper()} max pain / open interest map",
                "png": figure_to_png_bytes(max_pain_chart(oi, float(kpis["Max Pain"]), ticker)),
            }
        )
    if depth == DEPTH_COMPLETE:
        pc = get_put_call_ratio_history(ticker)
        if not pc.empty and pc.attrs.get("source") != "Unavailable":
            x_col = "Expiration" if "Expiration" in pc.columns else pc.columns[0]
            y_col = "Put/Call Ratio" if "Put/Call Ratio" in pc.columns else pc.columns[-1]
            images.append(
                {
                    "caption": f"{ticker.upper()} put/call by expiration",
                    "png": figure_to_png_bytes(
                        options_line_chart(pc, x_col, y_col, f"{ticker} Put/Call by Expiration")
                    ),
                }
            )
    return {
        "title": "4. Options Intelligence",
        "subtitle": f"Lean: {opts.get('label', SIDEWAYS)} ({float(opts.get('score') or 0.0):+.1f})",
        "paragraphs": paragraphs,
        "bullets": bullets,
        "tables": [],
        "images": images,
    }


def _symbol_news_chapter(ticker: str, takeaway: dict[str, Any], depth: str) -> dict[str, Any]:
    sent = takeaway.get("sentiment") or {}
    limit = 20 if depth == DEPTH_COMPLETE else 12
    news = get_news_items(ticker, limit=limit)
    paragraphs = [str(sent.get("takeaway") or "")]
    bullets: list[str] = []
    images = []
    tables = []

    if str(news.attrs.get("source", "")).startswith("Mock") or news.empty:
        paragraphs.append("Live news unavailable for this symbol. Mock headlines are disabled in reports.")
    else:
        focused = filter_ticker_news(news, ticker)
        rows = focused if focused is not None and not focused.empty else news
        for _, row in rows.head(8 if depth == DEPTH_COMPLETE else 5).iterrows():
            bullets.append(
                f"{row.get('Published', '')} · {row.get('Sentiment', '')}: {row.get('Headline', '')}"
            )
        composite = sent.get("composite")
        if composite is not None:
            images.append(
                {
                    "caption": f"{ticker.upper()} news sentiment gauge",
                    "png": figure_to_png_bytes(sentiment_gauge(float(composite))),
                }
            )
        risks = get_key_risks(ticker, news_limit=30, max_items=5 if depth == DEPTH_COMPLETE else 3)
        catalysts = get_market_catalysts(ticker, news_limit=30, max_items=5 if depth == DEPTH_COMPLETE else 3)
        if risks.get("items"):
            paragraphs.append("Key risks derived from live news:")
            bullets.extend([f"Risk — {item}" for item in risks["items"]])
        else:
            paragraphs.append(risks.get("message") or "No clear live risk signals.")
        if catalysts.get("items"):
            paragraphs.append("Market catalysts derived from live news/earnings:")
            bullets.extend([f"Catalyst — {item}" for item in catalysts["items"]])
        else:
            paragraphs.append(catalysts.get("message") or "No clear live catalyst signals.")

    return {
        "title": "5. News & Sentiment",
        "subtitle": f"Lean: {sent.get('label', SIDEWAYS)} ({float(sent.get('score') or 0.0):+.1f})",
        "paragraphs": paragraphs,
        "bullets": bullets,
        "tables": tables,
        "images": images,
    }


def _market_overview_chapter(
    market: dict[str, Any],
    sector: dict[str, Any],
    sector_df: pd.DataFrame,
    depth: str,
) -> dict[str, Any]:
    bullets = [
        f"Market: {market.get('headline')}",
        f"Market composite: {float(market.get('composite') or 0.0):+.2f}",
        f"VIX: {market.get('vix_note')}",
        f"Sector: {sector.get('headline') or sector.get('direction')}",
    ]
    for etf in market.get("etfs") or []:
        bullets.append(
            f"{etf.get('ticker')}: {etf.get('direction')} ({float(etf.get('score') or 0.0):+.1f})"
        )
    tables = []
    if sector_df is not None and not sector_df.empty:
        cols = [c for c in ["Sector", "ETF", "1D %", "1M %", "YTD %", "Momentum"] if c in sector_df.columns]
        if cols:
            preview = sector_df[cols].head(15).fillna("—")
            tables.append({"columns": cols, "rows": preview.astype(str).values.tolist()})
    paragraphs = [
        str(market.get("recommendation") or ""),
        str(sector.get("recommendation") or sector.get("opinion") or ""),
    ]
    if depth == DEPTH_LIGHT:
        paragraphs.append(
            "Light depth stops at the market/sector executive snapshot. "
            "Medium adds SPY/QQQ/DIA chapters; Complete also adds all sector ETF chapters."
        )
    return {
        "title": "1. Market & Sector Overview",
        "subtitle": "Cross-asset lean",
        "paragraphs": paragraphs,
        "bullets": bullets,
        "tables": tables,
        "images": [],
    }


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

    images = []
    history = get_price_history(symbol, days=120, timeframe="Daily")
    if not history.empty and not str(history.attrs.get("source", "")).startswith("Mock"):
        images.append(
            {
                "caption": f"{symbol} daily price chart",
                "png": figure_to_png_bytes(price_line_chart(history, symbol)),
            }
        )

    bullets = [
        f"Technical lean: {tech.get('label', SIDEWAYS)} ({float(tech.get('score') or 0.0):+.1f})",
        f"Options lean: {opts.get('label', SIDEWAYS)} ({float(opts.get('score') or 0.0):+.1f})",
    ]
    if include_news:
        news = get_news_items(symbol, limit=8)
        if news.empty or str(news.attrs.get("source", "")).startswith("Mock"):
            paragraphs.append("News & sentiment unavailable for this ETF in live mode.")
        else:
            focused = filter_ticker_news(news, symbol)
            rows = focused if focused is not None and not focused.empty else news
            for _, row in rows.head(4).iterrows():
                bullets.append(f"News — {row.get('Sentiment', '')}: {row.get('Headline', '')}")

    return {
        "title": f"ETF Chapter — {symbol}",
        "subtitle": f"{summary.get('direction', SIDEWAYS)} · Tech + Options"
        + (" + News" if include_news else ""),
        "paragraphs": paragraphs,
        "bullets": bullets,
        "tables": [],
        "images": images,
    }


def _sector_performance_chapter(
    sector_df: pd.DataFrame,
    sector: dict[str, Any],
    depth: str,
) -> dict[str, Any]:
    paragraphs = [
        str(sector.get("recommendation") or sector.get("opinion") or "Sector rotation summary."),
        "Sector ETF chapters exclude fundamentals by design (same as Sector Analysis UI).",
    ]
    tables = []
    if sector_df is not None and not sector_df.empty:
        cols = [c for c in sector_df.columns if c in {"Sector", "ETF", "Price", "1D %", "1W %", "1M %", "YTD %", "1Y %", "Momentum"}]
        if not cols:
            cols = list(sector_df.columns)[:8]
        preview = sector_df[cols].fillna("—")
        tables.append({"columns": cols, "rows": preview.astype(str).values.tolist()})
    images = []
    if sector_df is not None and not sector_df.empty and "1M %" in sector_df.columns:
        try:
            from ui.components.charts import comparison_bar_chart

            chart_df = sector_df.rename(columns={"ETF": "Ticker"}) if "ETF" in sector_df.columns else sector_df.copy()
            if "Ticker" not in chart_df.columns and "Sector" in chart_df.columns:
                chart_df = chart_df.rename(columns={"Sector": "Ticker"})
            if "Ticker" in chart_df.columns:
                images.append(
                    {
                        "caption": "Sector 1M % performance",
                        "png": figure_to_png_bytes(comparison_bar_chart(chart_df, "1M %")),
                    }
                )
        except Exception:  # noqa: BLE001
            pass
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
