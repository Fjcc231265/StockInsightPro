"""Market data service facade.

UI code should use this module instead of importing mock data directly. Future
implementations can swap these functions for API/database-backed providers.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd

from data import mock_data
from data import snapshot_store
from data.providers import alpha_vantage_provider
from data.providers import fred_provider
from services.settings_service import get_effective_market_provider_label, should_use_alpha_vantage

DEFAULT_WATCHLIST = ["AAPL", "MSFT", "NVDA", "GOOGL"]
WATCHLIST_FILE = Path(__file__).resolve().parents[1] / "data" / "favorite_symbols.json"
INDEX_PROXY_TICKERS = [symbol for _, symbol in alpha_vantage_provider.INDEX_PROXIES]
SECTOR_PROXY_TICKERS = [item["symbol"] for item in alpha_vantage_provider.SECTOR_ETF_PROXIES]
SECTOR_PERFORMANCE_CACHE_TTL_SECONDS = 900
SECTOR_SNAPSHOT_NAME = "sector_performance"
SECTOR_ROTATION_SNAPSHOT_NAME = "sector_rotation"
_SECTOR_PERFORMANCE_CACHE: tuple[float, pd.DataFrame] | None = None
_SECTOR_ROTATION_CACHE: tuple[float, pd.DataFrame] | None = None
_MARKET_OVERVIEW_CACHE: tuple[float, pd.DataFrame] | None = None
_QUOTE_SUMMARY_CACHE: dict[str, tuple[float, dict]] = {}
_COST_OF_MONEY_CACHE: tuple[float, dict] | None = None
_CREDIT_STRESS_CACHE: tuple[float, dict] | None = None
_TOP_MOVERS_ERROR: str | None = None
QUOTE_SUMMARY_CACHE_TTL_SECONDS = 300
MARKET_OVERVIEW_CACHE_TTL_SECONDS = 900
COST_OF_MONEY_CACHE_TTL_SECONDS = 900
CREDIT_STRESS_CACHE_TTL_SECONDS = 900


def get_market_data_status() -> str:
    """Return the active market data source label."""
    return get_effective_market_provider_label()


def clear_sector_caches() -> None:
    """Clear in-memory and on-disk sector snapshot caches."""
    global _SECTOR_PERFORMANCE_CACHE, _SECTOR_ROTATION_CACHE, _MARKET_OVERVIEW_CACHE, _QUOTE_SUMMARY_CACHE, _TOP_MOVERS_ERROR, _COST_OF_MONEY_CACHE
    _SECTOR_PERFORMANCE_CACHE = None
    _SECTOR_ROTATION_CACHE = None
    _MARKET_OVERVIEW_CACHE = None
    _QUOTE_SUMMARY_CACHE.clear()
    _TOP_MOVERS_ERROR = None
    _COST_OF_MONEY_CACHE = None
    snapshot_store.clear_snapshot(SECTOR_SNAPSHOT_NAME)
    snapshot_store.clear_snapshot(SECTOR_ROTATION_SNAPSHOT_NAME)


def get_available_tickers() -> list[str]:
    """Return supported ticker symbols."""
    return list(
        dict.fromkeys(
            [
                *load_favorite_symbols(),
                *mock_data.AVAILABLE_TICKERS,
                *INDEX_PROXY_TICKERS,
                *SECTOR_PROXY_TICKERS,
            ]
        )
    )


def load_favorite_symbols() -> list[str]:
    """Load favorite symbols from disk, falling back to defaults only when missing/invalid."""
    if not WATCHLIST_FILE.exists():
        return DEFAULT_WATCHLIST.copy()
    try:
        data = json.loads(WATCHLIST_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return DEFAULT_WATCHLIST.copy()
    if not isinstance(data, dict) or "symbols" not in data:
        return DEFAULT_WATCHLIST.copy()
    symbols = data.get("symbols", [])
    if not isinstance(symbols, list):
        return DEFAULT_WATCHLIST.copy()
    normalized = [str(symbol).strip().upper() for symbol in symbols if str(symbol).strip()]
    return list(dict.fromkeys(normalized))


def save_favorite_symbols(symbols: list[str]) -> list[str]:
    """Persist favorite symbols to disk and return normalized symbols."""
    normalized = list(dict.fromkeys(str(symbol).strip().upper() for symbol in symbols if str(symbol).strip()))
    WATCHLIST_FILE.parent.mkdir(parents=True, exist_ok=True)
    WATCHLIST_FILE.write_text(json.dumps({"symbols": normalized}, indent=2), encoding="utf-8")
    return normalized


def add_favorite_symbol(symbol: str, symbols: list[str] | None = None, persist: bool = True) -> list[str]:
    """Add a symbol to favorites, optionally persisting to disk."""
    current = list(symbols if symbols is not None else load_favorite_symbols())
    normalized = symbol.strip().upper()
    if normalized and normalized not in current:
        current.append(normalized)
    return save_favorite_symbols(current) if persist else current


def remove_favorite_symbol(symbol: str, symbols: list[str] | None = None, persist: bool = True) -> list[str]:
    """Remove a symbol from favorites, optionally persisting to disk."""
    normalized = symbol.strip().upper()
    current = [item for item in (symbols if symbols is not None else load_favorite_symbols()) if item != normalized]
    return save_favorite_symbols(current) if persist else current


def validate_symbol(symbol: str) -> dict:
    """Validate that a symbol exists in Alpha Vantage."""
    normalized = symbol.strip().upper()
    if not normalized:
        return {"valid": False, "symbol": normalized, "message": "Enter a symbol first."}
    if not alpha_vantage_provider.is_configured():
        return {
            "valid": False,
            "symbol": normalized,
            "message": "Alpha Vantage API key is required to validate symbols.",
        }
    try:
        quote = alpha_vantage_provider.get_quote(normalized)
    except alpha_vantage_provider.AlphaVantageError as exc:
        return {"valid": False, "symbol": normalized, "message": f"{normalized} was not found in Alpha Vantage: {exc}"}
    return {
        "valid": True,
        "symbol": normalized,
        "message": f"{normalized} found in Alpha Vantage.",
        "quote": quote,
    }


def get_quote_summary(ticker: str) -> dict:
    """Return normalized quote summary."""
    cache_key = ticker.strip().upper()
    cached = _QUOTE_SUMMARY_CACHE.get(cache_key)
    if cached and time.time() - cached[0] < QUOTE_SUMMARY_CACHE_TTL_SECONDS:
        return dict(cached[1])

    fallback = {
        **mock_data.get_quote_summary(ticker),
        "price_source": "Mock fallback",
        "metadata_source": "Mock fallback",
    }
    if not should_use_alpha_vantage("market") or not alpha_vantage_provider.is_configured():
        result = {**fallback, "price_source": "Mock data", "metadata_source": "Mock data"}
        _QUOTE_SUMMARY_CACHE[cache_key] = (time.time(), result)
        return result

    try:
        quote = {
            **alpha_vantage_provider.get_quote(ticker),
            "price_source": "Alpha Vantage Global Quote",
        }
    except alpha_vantage_provider.AlphaVantageError:
        quote = _quote_from_daily_history(ticker) or {**fallback, "name": ticker}

    try:
        overview = {
            **alpha_vantage_provider.get_company_overview(ticker),
            "metadata_source": "Alpha Vantage Company Overview",
        }
    except alpha_vantage_provider.AlphaVantageError:
        overview = {
            "name": ticker,
            "description": "Company overview unavailable from Alpha Vantage right now.",
            "exchange": "Unknown",
            "currency": "USD",
            "country": "Unknown",
            "sector": mock_data.SECTOR_LABELS.get(
                ticker,
                "ETF / Index Proxy" if ticker in INDEX_PROXY_TICKERS else "Unknown",
            ),
            "industry": "Unknown",
            "market_cap": fallback["market_cap"],
            "pe_ratio": None,
            "peg_ratio": None,
            "beta": None,
            "dividend_yield": None,
            "profit_margin": None,
            "52_week_high": None,
            "52_week_low": None,
        }

    result = {
        **fallback,
        **quote,
        **overview,
    }
    _QUOTE_SUMMARY_CACHE[cache_key] = (time.time(), result)
    return result


def get_price_history(ticker: str, days: int = 90, timeframe: str = "Daily") -> pd.DataFrame:
    """Return historical OHLCV data."""
    if should_use_alpha_vantage("market") and alpha_vantage_provider.is_configured():
        try:
            return alpha_vantage_provider.get_price_history(ticker, periods=days, timeframe=timeframe)
        except alpha_vantage_provider.AlphaVantageError:
            pass
    history = mock_data.get_price_history(ticker, days)
    history.attrs["source"] = f"Mock data ({timeframe})"
    return history


def _quote_from_daily_history(ticker: str) -> dict | None:
    """Build a quote from Alpha Vantage daily history when GLOBAL_QUOTE is unavailable."""
    try:
        history = alpha_vantage_provider.get_daily_history(ticker, days=2)
    except alpha_vantage_provider.AlphaVantageError:
        return None

    if len(history) < 2:
        return None

    latest = history.iloc[-1]
    previous = history.iloc[-2]
    price = float(latest["Close"])
    previous_close = float(previous["Close"])
    change_abs = price - previous_close
    change_pct = (change_abs / previous_close * 100) if previous_close else 0
    return {
        "ticker": ticker,
        "name": ticker,
        "price": round(price, 2),
        "change_pct": round(change_pct, 2),
        "change_abs": round(change_abs, 2),
        "volume": int(latest["Volume"]),
        "price_source": "Alpha Vantage Daily History",
    }


def get_market_overview() -> pd.DataFrame:
    """Return market index overview."""
    global _MARKET_OVERVIEW_CACHE

    if _MARKET_OVERVIEW_CACHE:
        cached_at, cached_df = _MARKET_OVERVIEW_CACHE
        if time.time() - cached_at < MARKET_OVERVIEW_CACHE_TTL_SECONDS:
            return cached_df.copy()

    if should_use_alpha_vantage("market") and alpha_vantage_provider.is_configured():
        try:
            overview = alpha_vantage_provider.get_market_overview()
            _MARKET_OVERVIEW_CACHE = (time.time(), overview.copy())
            return overview
        except alpha_vantage_provider.AlphaVantageError as exc:
            fallback = mock_data.get_market_overview()
            fallback.attrs["source"] = f"Mock fallback - Alpha Vantage ETF proxy data unavailable: {exc}"
            _MARKET_OVERVIEW_CACHE = (time.time(), fallback.copy())
            return fallback
    fallback = mock_data.get_market_overview()
    fallback.attrs["source"] = "Mock data - Alpha Vantage API key not configured"
    _MARKET_OVERVIEW_CACHE = (time.time(), fallback.copy())
    return fallback


def get_sector_performance(
    force_refresh: bool = False,
    fetch_if_missing: bool = True,
) -> pd.DataFrame:
    """Return sector performance snapshot from memory, disk, or Alpha Vantage."""
    global _SECTOR_PERFORMANCE_CACHE

    if not force_refresh:
        if _SECTOR_PERFORMANCE_CACHE:
            cached_at, cached_df = _SECTOR_PERFORMANCE_CACHE
            if time.time() - cached_at < SECTOR_PERFORMANCE_CACHE_TTL_SECONDS:
                return cached_df.copy()

        disk_cached = snapshot_store.load_snapshot(SECTOR_SNAPSHOT_NAME)
        if disk_cached is not None:
            _SECTOR_PERFORMANCE_CACHE = (time.time(), disk_cached.copy())
            return disk_cached

    if not fetch_if_missing and not force_refresh:
        return pd.DataFrame()

    if should_use_alpha_vantage("market") and alpha_vantage_provider.is_configured():
        try:
            sector_df = alpha_vantage_provider.get_sector_performance()
            _cache_sector_performance(sector_df)
            return sector_df
        except alpha_vantage_provider.AlphaVantageError:
            pass

    sector_df = mock_data.get_sector_performance()
    sector_df.attrs["source"] = "Mock fallback"
    _cache_sector_performance(sector_df)
    return sector_df


def _cache_sector_performance(sector_df: pd.DataFrame) -> None:
    """Store sector performance in memory and on disk."""
    global _SECTOR_PERFORMANCE_CACHE
    _SECTOR_PERFORMANCE_CACHE = (time.time(), sector_df.copy())
    snapshot_store.save_snapshot(SECTOR_SNAPSHOT_NAME, sector_df, SECTOR_PERFORMANCE_CACHE_TTL_SECONDS)


def get_sector_rotation_history(
    days: int = 60,
    force_refresh: bool = False,
    fetch_if_missing: bool = True,
) -> pd.DataFrame:
    """Return sector rotation RSI history from memory, disk, or Alpha Vantage."""
    global _SECTOR_ROTATION_CACHE

    if not force_refresh:
        if _SECTOR_ROTATION_CACHE:
            cached_at, cached_df = _SECTOR_ROTATION_CACHE
            if time.time() - cached_at < SECTOR_PERFORMANCE_CACHE_TTL_SECONDS:
                return cached_df.copy()

        disk_cached = snapshot_store.load_snapshot(SECTOR_ROTATION_SNAPSHOT_NAME)
        if disk_cached is not None:
            _SECTOR_ROTATION_CACHE = (time.time(), disk_cached.copy())
            return disk_cached

    if not fetch_if_missing and not force_refresh:
        return pd.DataFrame()

    live_error = None
    if should_use_alpha_vantage("market") and alpha_vantage_provider.is_configured():
        try:
            rotation = alpha_vantage_provider.get_sector_rsi_history(days=days)
            _cache_sector_rotation(rotation)
            return rotation
        except alpha_vantage_provider.AlphaVantageError as exc:
            live_error = str(exc)

    rotation = mock_data.get_sector_rotation_history(days)
    rotation.attrs["source"] = "Mock fallback"
    if live_error:
        rotation.attrs["error"] = live_error
    _cache_sector_rotation(rotation)
    return rotation


def _cache_sector_rotation(rotation: pd.DataFrame) -> None:
    """Store sector rotation in memory and on disk."""
    global _SECTOR_ROTATION_CACHE
    _SECTOR_ROTATION_CACHE = (time.time(), rotation.copy())
    snapshot_store.save_snapshot(SECTOR_ROTATION_SNAPSHOT_NAME, rotation, SECTOR_PERFORMANCE_CACHE_TTL_SECONDS)


def _fetch_live_top_movers(limit: int = 10) -> dict | None:
    """Return live top movers payload, recording the latest Alpha Vantage error."""
    global _TOP_MOVERS_ERROR
    if not should_use_alpha_vantage("market") or not alpha_vantage_provider.is_configured():
        _TOP_MOVERS_ERROR = "Alpha Vantage is not configured for market data."
        return None
    try:
        payload = alpha_vantage_provider.get_top_movers(limit)
    except alpha_vantage_provider.AlphaVantageError as exc:
        _TOP_MOVERS_ERROR = str(exc)
        return None
    _TOP_MOVERS_ERROR = None
    return payload


def get_market_breadth() -> pd.DataFrame:
    """Return market breadth indicators."""
    global _TOP_MOVERS_ERROR
    if should_use_alpha_vantage("market") and alpha_vantage_provider.is_configured():
        try:
            breadth = alpha_vantage_provider.get_market_breadth()
            _TOP_MOVERS_ERROR = None
            return breadth
        except alpha_vantage_provider.AlphaVantageError as exc:
            _TOP_MOVERS_ERROR = str(exc)

    breadth = mock_data.get_market_breadth()
    breadth.attrs["source"] = "Mock fallback"
    breadth.attrs["last_updated"] = "Mock data"
    if _TOP_MOVERS_ERROR:
        breadth.attrs["error"] = _TOP_MOVERS_ERROR
    return breadth


def get_top_movers() -> pd.DataFrame:
    """Return top mover snapshot."""
    return mock_data.get_top_movers()


def get_top_movers_by_direction(limit: int = 10) -> dict:
    """Return top gainers and losers with source metadata."""
    live_payload = _fetch_live_top_movers(limit)
    if live_payload is not None:
        return live_payload

    movers = mock_data.get_top_movers().copy()
    gainers = movers[movers["Change %"] > 0].sort_values("Change %", ascending=False).head(limit)
    losers = movers[movers["Change %"] < 0].sort_values("Change %", ascending=True).head(limit)
    return {
        "last_updated": "Mock data",
        "source": "Mock fallback",
        "error": _TOP_MOVERS_ERROR or "Alpha Vantage top movers request failed.",
        "gainers": gainers,
        "losers": losers,
        "most_active": movers.sort_values("Volume", ascending=False).head(limit) if "Volume" in movers else movers.head(limit),
    }


def get_watchlist() -> pd.DataFrame:
    """Return default watchlist data."""
    return mock_data.get_watchlist()


def get_vix_market_read(periods: int = 90) -> dict:
    """
    Fear/volatility read for Market Snapshot.
    Prefers spot VIX; falls back to VIXY proxy with relative regime.
    """
    history = None
    source = "Unavailable"
    is_spot = False
    label = "VIX"

    if should_use_alpha_vantage("market") and alpha_vantage_provider.is_configured():
        try:
            history = alpha_vantage_provider.get_vix_history(periods=periods)
            source = history.attrs.get("source", "Alpha Vantage")
            is_spot = bool(history.attrs.get("is_spot_vix", False))
            label = str(history.attrs.get("label", "VIX" if is_spot else "VIXY"))
        except alpha_vantage_provider.AlphaVantageError as exc:
            source = f"Mock fallback — live VIX unavailable: {exc}"

    if history is None or history.empty or "Close" not in history.columns:
        history = mock_data.get_vix_history(periods=periods)
        source = history.attrs.get("source", source)
        is_spot = bool(history.attrs.get("is_spot_vix", True))
        label = str(history.attrs.get("label", "VIX (mock)"))

    closes = pd.to_numeric(history["Close"], errors="coerce").dropna()
    level = float(closes.iloc[-1])
    previous = float(closes.iloc[-2]) if len(closes) > 1 else level
    change_pct = ((level - previous) / previous * 100) if previous else 0.0
    percentile = float((closes <= level).mean() * 100) if not closes.empty else None
    regime = _classify_vix_regime(level, closes, is_spot=is_spot, percentile=percentile)

    return {
        "level": round(level, 2),
        "change_pct": round(change_pct, 2),
        "percentile": None if percentile is None else round(percentile, 1),
        "source": source,
        "is_spot_vix": is_spot,
        "label": label,
        "regime": regime["name"],
        "regime_color": regime["color"],
        "market_lean": regime["lean"],
        "interpretation": regime["interpretation"],
        "spot_band_hint": regime.get("spot_band_hint"),
        "history": history,
    }


def _classify_vix_regime(
    level: float,
    closes: pd.Series,
    *,
    is_spot: bool,
    percentile: float | None = None,
) -> dict:
    """Map VIX (or proxy) level into calm→fear regimes for the Market Snapshot."""
    if is_spot:
        if level < 15:
            return {
                "name": "Calm",
                "color": "#1a7f4e",
                "lean": "Risk-on backdrop — low fear / low expected volatility",
                "interpretation": (
                    f"Spot VIX at {level:.2f} is in the calm zone (<15). "
                    "Equity markets usually treat this as a lower-protection, risk-tolerant backdrop."
                ),
            }
        if level < 20:
            return {
                "name": "Normal",
                "color": "#5a9e6f",
                "lean": "Balanced volatility — neither complacent nor stressed",
                "interpretation": (
                    f"Spot VIX at {level:.2f} is in a normal band (15–20). "
                    "Expected moves are moderate; watch whether VIX is rising or falling from here."
                ),
            }
        if level < 25:
            return {
                "name": "Elevated",
                "color": "#c9a227",
                "lean": "Caution — protection demand is picking up",
                "interpretation": (
                    f"Spot VIX at {level:.2f} is elevated (20–25). "
                    "Option premiums are richer and equity breakouts can become less reliable."
                ),
            }
        if level < 30:
            return {
                "name": "High fear",
                "color": "#d35400",
                "lean": "Risk-off pressure — markets pricing larger downside swings",
                "interpretation": (
                    f"Spot VIX at {level:.2f} signals high fear (25–30). "
                    "This typically accompanies stress, hedging demand, and weaker risk appetite."
                ),
            }
        return {
            "name": "Extreme",
            "color": "#c0392b",
            "lean": "Crisis-style volatility — defensive posture dominates",
            "interpretation": (
                f"Spot VIX at {level:.2f} is extreme (≥30). "
                "The options market is pricing very large near-term moves; treat equity risk as elevated."
            ),
        }

    # Proxy path (VIXY): percentile vs recent history — NOT the absolute spot-VIX bands (<15, <20, …).
    if percentile is None:
        percentile = float((closes <= level).mean() * 100) if not closes.empty else 50.0
    spot_band_hint = _spot_vix_band_label(level)

    if percentile < 25:
        name, color, lean = "Calm (proxy)", "#1a7f4e", "Relative calm vs recent VIXY history"
    elif percentile < 55:
        name, color, lean = "Normal (proxy)", "#5a9e6f", "Typical volatility proxy reading"
    elif percentile < 75:
        name, color, lean = "Elevated (proxy)", "#c9a227", "Vol proxy warming — caution rising"
    elif percentile < 90:
        name, color, lean = "High fear (proxy)", "#d35400", "Stress building in the vol proxy"
    else:
        name, color, lean = "Extreme (proxy)", "#c0392b", "Severe stress in the vol proxy"

    return {
        "name": name,
        "color": color,
        "lean": lean,
        "spot_band_hint": spot_band_hint,
        "interpretation": (
            f"VIXY proxy price {level:.2f} is at the **{percentile:.0f}th percentile** of its recent history — "
            f"that relative reading is **{name}**. "
            f"This is **not** scored with spot-VIX absolute bands. "
            f"If {level:.2f} were spot VIX, the absolute band would be **{spot_band_hint}**."
        ),
    }


def _spot_vix_band_label(level: float) -> str:
    """Absolute spot-VIX band label (for education when showing a proxy price)."""
    if level < 15:
        return "Calm (<15)"
    if level < 20:
        return "Normal (15–20)"
    if level < 25:
        return "Elevated (20–25)"
    if level < 30:
        return "High fear (25–30)"
    return "Extreme (≥30)"


def get_cost_of_money_read(*, force_refresh: bool = False) -> dict:
    """
    Cost-of-money / discount-rate backdrop for Market Snapshot.

    Live inputs (Alpha Vantage / FRED-backed):
    - 10Y & 2Y Treasury yields
    - Federal funds rate
    - CPI (YoY derived; Core PCE is not in the AV feed)
    - Brent crude

    Never invents mock rate levels when live data is unavailable.
    """
    global _COST_OF_MONEY_CACHE

    if (
        not force_refresh
        and _COST_OF_MONEY_CACHE
        and time.time() - _COST_OF_MONEY_CACHE[0] < COST_OF_MONEY_CACHE_TTL_SECONDS
    ):
        return dict(_COST_OF_MONEY_CACHE[1])

    if not should_use_alpha_vantage("market") or not alpha_vantage_provider.is_configured():
        result = _unavailable_cost_of_money(
            "Alpha Vantage API key is required for live Treasury / inflation / Brent data."
        )
        _COST_OF_MONEY_CACHE = (time.time(), result)
        return dict(result)

    errors: list[str] = []
    treasury_10y = _safe_series(lambda: alpha_vantage_provider.get_treasury_yield("10year", "daily", 60), errors, "10Y")
    treasury_2y = _safe_series(lambda: alpha_vantage_provider.get_treasury_yield("2year", "daily", 60), errors, "2Y")
    fed_funds = _safe_series(lambda: alpha_vantage_provider.get_federal_funds_rate("monthly", 24), errors, "Fed funds")
    cpi = _safe_series(lambda: alpha_vantage_provider.get_cpi_series("monthly", 24), errors, "CPI")
    brent = _safe_series(lambda: alpha_vantage_provider.get_brent_series("daily", 40), errors, "Brent")
    nfp = _safe_series(lambda: alpha_vantage_provider.get_nonfarm_payroll_series(24), errors, "Nonfarm payrolls")
    unemployment = _safe_series(lambda: alpha_vantage_provider.get_unemployment_series(24), errors, "Unemployment")

    if treasury_10y is None and treasury_2y is None and fed_funds is None:
        result = _unavailable_cost_of_money(
            "Live cost-of-money series unavailable. " + (" | ".join(errors[:3]) if errors else "")
        )
        _COST_OF_MONEY_CACHE = (time.time(), result)
        return dict(result)

    t10 = _point_with_change_bp(treasury_10y)
    t2 = _point_with_change_bp(treasury_2y)
    fed = _point_with_change_bp(fed_funds)
    brent_pt = _point_with_change_pct(brent)
    cpi_yoy = _cpi_yoy_pair(cpi)
    labor = _labor_market_read(nfp, unemployment)

    spread = None
    curve_shape = "Unavailable"
    if t10.get("value") is not None and t2.get("value") is not None:
        spread = round(float(t10["value"]) - float(t2["value"]), 3)
        if spread < -0.15:
            curve_shape = "Inverted"
        elif spread <= 0.25:
            curve_shape = "Flat"
        else:
            curve_shape = "Upward sloping"

    ten_year = t10.get("value")
    elevated_10y = ten_year is not None and float(ten_year) >= 5.0
    score, regime, color = _score_cost_of_money(t10, t2, fed, spread, cpi_yoy, brent_pt)
    illustrative_wacc = _illustrative_wacc(t10.get("value"))
    interpretation = _cost_of_money_interpretation(
        t10=t10,
        t2=t2,
        fed=fed,
        spread=spread,
        curve_shape=curve_shape,
        cpi_yoy=cpi_yoy,
        brent_pt=brent_pt,
        elevated_10y=elevated_10y,
        regime=regime,
        illustrative_wacc=illustrative_wacc,
    )

    sources = []
    for frame in (treasury_10y, treasury_2y, fed_funds, cpi, brent, nfp, unemployment):
        if frame is not None:
            src = str(frame.attrs.get("source") or "")
            if src and src not in sources:
                sources.append(src)

    result = {
        "available": True,
        "source": " · ".join(sources) if sources else "Alpha Vantage",
        "errors": errors,
        "fed_funds": fed,
        "treasury_10y": t10,
        "treasury_2y": t2,
        "curve_10y_2y": {"spread": spread, "shape": curve_shape},
        "cpi_yoy": cpi_yoy,
        "brent": brent_pt,
        "labor": labor,
        "elevated_10y": elevated_10y,
        "regime": regime,
        "regime_color": color,
        "score": score,
        "headline": f"Cost of money: {regime}",
        "interpretation": interpretation,
        "illustrative_wacc": illustrative_wacc,
        "transmission_table": _rate_transmission_table(),
        "labor_paradox_table": _labor_paradox_table(),
        "note": (
            "Inflation uses CPI year-over-year derived from Alpha Vantage CPI (FRED-backed). "
            "Core PCE is not in this feed — treat CPI as the inflation proxy. "
            "Labor uses official BLS nonfarm payrolls + unemployment (ADP private payrolls are not in this feed; "
            "treat NFP as the Friday jobs print and the Fed's employment mandate proxy). "
            "Illustrative WACC uses 10Y Treasury + 5% equity risk premium (market backdrop, not firm-specific)."
        ),
    }
    _COST_OF_MONEY_CACHE = (time.time(), result)
    return dict(result)


def _safe_series(fetcher, errors: list[str], label: str):
    try:
        return fetcher()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{label}: {exc}")
        return None


def _unavailable_cost_of_money(message: str) -> dict:
    return {
        "available": False,
        "source": "Unavailable",
        "errors": [message],
        "fed_funds": {},
        "treasury_10y": {},
        "treasury_2y": {},
        "curve_10y_2y": {"spread": None, "shape": "Unavailable"},
        "cpi_yoy": {},
        "brent": {},
        "labor": _empty_labor_read(message),
        "elevated_10y": False,
        "regime": "Unavailable",
        "regime_color": "yellow",
        "score": 0.0,
        "headline": "Cost of money: unavailable",
        "interpretation": message,
        "illustrative_wacc": _illustrative_wacc(None),
        "transmission_table": _rate_transmission_table(),
        "labor_paradox_table": _labor_paradox_table(),
        "note": message,
    }


def _empty_labor_read(message: str = "Labor series unavailable") -> dict:
    return {
        "available": False,
        "score": 0.0,
        "regime": "Unavailable",
        "regime_color": "yellow",
        "scenario": "Unavailable",
        "headline": "Labor market: unavailable",
        "interpretation": message,
        "nonfarm_payroll": {},
        "unemployment": {},
        "note": message,
    }


def _labor_paradox_table() -> list[dict]:
    return [
        {
            "Labor scenario": "Employment too strong",
            "Likely market consequence": "More pressure to keep policy tight or hike — higher discount-rate risk",
        },
        {
            "Labor scenario": "Employment moderate (soft landing)",
            "Likely market consequence": "Room for growth without further tightening — Goldilocks for risk assets",
        },
        {
            "Labor scenario": "Employment too weak",
            "Likely market consequence": "Recession / earnings risk — demand and corporate profits can deteriorate",
        },
    ]


def _labor_market_read(nfp: pd.DataFrame | None, unemployment: pd.DataFrame | None) -> dict:
    """Official labor pulse for the Fed dual mandate / soft-landing paradox."""
    payroll = _payroll_change_point(nfp)
    jobless = _unemployment_point(unemployment)
    if payroll.get("change_k") is None and jobless.get("value") is None:
        return _empty_labor_read("Live nonfarm payrolls / unemployment unavailable from Alpha Vantage.")

    score, regime, color, scenario = _score_labor_market(payroll, jobless)
    interpretation = _labor_market_interpretation(payroll, jobless, regime=regime, scenario=scenario)
    return {
        "available": True,
        "score": score,
        "regime": regime,
        "regime_color": color,
        "scenario": scenario,
        "headline": f"Labor market: {regime}",
        "interpretation": interpretation,
        "nonfarm_payroll": payroll,
        "unemployment": jobless,
        "note": (
            "Uses BLS total nonfarm payrolls (official Friday jobs print) and the unemployment rate. "
            "ADP private payrolls are not in this Alpha Vantage feed — use NFP as the official labor anchor; "
            "ADP is typically the mid-week private-sector preview of the same soft-landing paradox."
        ),
    }


def _payroll_change_point(series: pd.DataFrame | None) -> dict:
    """NFP is a level in thousands; markets care about the month-over-month change."""
    if series is None or series.empty:
        return {
            "level": None,
            "prior_level": None,
            "change_k": None,
            "prior_change_k": None,
            "date": None,
            "label": "Nonfarm payrolls (MoM)",
        }
    latest = series.iloc[-1]
    prior = series.iloc[-2] if len(series) >= 2 else latest
    earlier = series.iloc[-3] if len(series) >= 3 else prior
    level = float(latest["Value"])
    prior_level = float(prior["Value"])
    earlier_level = float(earlier["Value"])
    change_k = round(level - prior_level, 0)
    prior_change_k = round(prior_level - earlier_level, 0)
    return {
        "level": round(level, 0),
        "prior_level": round(prior_level, 0),
        "change_k": change_k,
        "prior_change_k": prior_change_k,
        "date": str(pd.Timestamp(latest["Date"]).date()),
        "label": "Nonfarm payrolls (MoM)",
    }


def _unemployment_point(series: pd.DataFrame | None) -> dict:
    if series is None or series.empty:
        return {"value": None, "prior": None, "change_pp": None, "date": None, "label": "Unemployment rate"}
    latest = series.iloc[-1]
    prior = series.iloc[-2] if len(series) >= 2 else latest
    value = float(latest["Value"])
    prior_value = float(prior["Value"])
    return {
        "value": round(value, 2),
        "prior": round(prior_value, 2),
        "change_pp": round(value - prior_value, 2),
        "date": str(pd.Timestamp(latest["Date"]).date()),
        "label": "Unemployment rate",
    }


def _score_labor_market(payroll: dict, jobless: dict) -> tuple[float, str, str, str]:
    """
    Soft-landing / Goldilocks scoring for the labor paradox.
    Too hot → hawkish (negative). Too cold → earnings risk (negative). Moderate → supportive.
    """
    score = 0.0
    change_k = payroll.get("change_k")
    u_rate = jobless.get("value")
    u_chg = jobless.get("change_pp")
    scenario = "Moderate / soft-landing lane"

    if change_k is not None:
        if change_k >= 300:
            score -= 0.55
            scenario = "Too strong / overheating risk"
        elif change_k >= 220:
            score -= 0.35
            scenario = "Too strong / overheating risk"
        elif change_k >= 180:
            score -= 0.15
            scenario = "Firm / still above soft-landing comfort"
        elif 50 <= change_k < 180:
            score += 0.25
            scenario = "Moderate / soft-landing lane"
        elif 0 <= change_k < 50:
            score += 0.05
            scenario = "Cooling / watch for demand slip"
        elif change_k > -100:
            score -= 0.25
            scenario = "Too weak / demand risk"
        else:
            score -= 0.5
            scenario = "Too weak / demand risk"

    if u_chg is not None:
        if u_chg >= 0.3:
            score -= 0.35
            if "strong" not in scenario.lower():
                scenario = "Too weak / demand risk"
        elif u_chg >= 0.1:
            score -= 0.15
        elif u_chg <= -0.2 and change_k is not None and change_k >= 180:
            score -= 0.1  # falling unemployment + hot jobs = extra hawkish lean

    if u_rate is not None and u_rate >= 5.0 and (u_chg or 0) > 0:
        score -= 0.1

    score = max(-1.0, min(1.0, round(score, 2)))
    if score <= -0.45 or "too strong" in scenario.lower() or "too weak" in scenario.lower():
        color = "red" if score <= -0.35 else "yellow"
        if "too strong" in scenario.lower():
            return score, "Hawkish labor / rate-pressure risk", color, scenario
        if "too weak" in scenario.lower():
            return score, "Soft labor / earnings-demand risk", color, scenario
        return score, "Uncomfortable labor backdrop", "yellow", scenario
    if score >= 0.15:
        return score, "Ordered cooling / soft-landing supportive", "green", scenario
    return score, "Mixed labor signals", "yellow", scenario


def _labor_market_interpretation(
    payroll: dict,
    jobless: dict,
    *,
    regime: str,
    scenario: str,
) -> str:
    change_k = payroll.get("change_k")
    prior_chg = payroll.get("prior_change_k")
    u_rate = jobless.get("value")
    u_prior = jobless.get("prior")
    u_chg = jobless.get("change_pp")
    nfp_date = payroll.get("date") or "—"
    u_date = jobless.get("date") or "—"

    change_txt = "—" if change_k is None else f"{change_k:+,.0f}k"
    prior_txt = "—" if prior_chg is None else f"{prior_chg:+,.0f}k"
    u_txt = "—" if u_rate is None else f"{u_rate:.2f}%"
    u_prior_txt = "—" if u_prior is None else f"{u_prior:.2f}%"
    u_chg_txt = "—" if u_chg is None else f"{u_chg:+.2f} pp"

    lines = [
        f"**{regime}**",
        "",
        "**Live labor snapshot (official BLS)**",
        f"- **Nonfarm payrolls MoM:** {change_txt} (prior {prior_txt}) · as of {nfp_date}",
        f"- **Unemployment rate:** {u_txt} (prior {u_prior_txt}, {u_chg_txt}) · as of {u_date}",
        f"- **Current lane:** {scenario}",
        "",
        "**The labor-market paradox**",
        "- Markets do **not** want employment that is too hot or too cold.",
        "- **Too strong:** keeps inflation sticky and raises the odds of higher-for-longer rates.",
        "- **Moderate:** supports growth without forcing more tightening — the soft-landing path.",
        "- **Too weak:** protects the rate outlook but raises recession and earnings risk.",
        "- The preferred path is an **orderly slowdown**: cooler inflation pressure without destroying aggregate demand.",
        "",
        "**How to read the next prints**",
        "- Mid-week **ADP** (private payrolls) is often treated as a preview; the official **Friday NFP** is what this panel scores.",
        "- Watch whether payroll gains stay in a moderate band and whether unemployment drifts only gently higher.",
        "- A hot print with falling unemployment leans hawkish for Treasuries and equity multiples; a collapse in hiring leans toward demand destruction.",
    ]
    return "\n".join(lines)


def _point_with_change_bp(series: pd.DataFrame | None) -> dict:
    if series is None or series.empty:
        return {"value": None, "prior": None, "change_bp": None, "date": None}
    latest = series.iloc[-1]
    prior = series.iloc[-2] if len(series) >= 2 else latest
    value = float(latest["Value"])
    prior_value = float(prior["Value"])
    change_bp = round((value - prior_value) * 100, 2)
    return {
        "value": round(value, 3),
        "prior": round(prior_value, 3),
        "change_bp": change_bp,
        "date": str(pd.Timestamp(latest["Date"]).date()),
    }


def _point_with_change_pct(series: pd.DataFrame | None) -> dict:
    if series is None or series.empty:
        return {"value": None, "prior": None, "change_pct": None, "date": None}
    latest = series.iloc[-1]
    prior = series.iloc[-2] if len(series) >= 2 else latest
    value = float(latest["Value"])
    prior_value = float(prior["Value"])
    change_pct = round(((value - prior_value) / prior_value) * 100, 2) if prior_value else None
    return {
        "value": round(value, 2),
        "prior": round(prior_value, 2),
        "change_pct": change_pct,
        "date": str(pd.Timestamp(latest["Date"]).date()),
    }


def _cpi_yoy_pair(cpi: pd.DataFrame | None) -> dict:
    """Derive CPI YoY % from the monthly CPI index series."""
    if cpi is None or len(cpi) < 13:
        return {"value": None, "prior": None, "date": None, "label": "CPI YoY"}
    latest = cpi.iloc[-1]
    year_ago = cpi.iloc[-13]
    prior_month = cpi.iloc[-2]
    prior_year_ago = cpi.iloc[-14] if len(cpi) >= 14 else year_ago
    latest_idx = float(latest["Value"])
    year_ago_idx = float(year_ago["Value"])
    prior_idx = float(prior_month["Value"])
    prior_year_ago_idx = float(prior_year_ago["Value"])
    yoy = ((latest_idx / year_ago_idx) - 1.0) * 100 if year_ago_idx else None
    prior_yoy = ((prior_idx / prior_year_ago_idx) - 1.0) * 100 if prior_year_ago_idx else None
    return {
        "value": None if yoy is None else round(yoy, 2),
        "prior": None if prior_yoy is None else round(prior_yoy, 2),
        "date": str(pd.Timestamp(latest["Date"]).date()),
        "label": "CPI YoY (inflation proxy)",
    }


def _score_cost_of_money(t10, t2, fed, spread, cpi_yoy, brent_pt) -> tuple[float, str, str]:
    score = 0.0
    ten = t10.get("value")
    change_bp = t10.get("change_bp")
    fed_level = fed.get("value")
    cpi = cpi_yoy.get("value")
    brent_chg = brent_pt.get("change_pct")

    if ten is not None:
        if ten >= 5.0:
            score -= 0.55
        elif ten >= 4.5:
            score -= 0.3
        elif ten <= 3.0:
            score += 0.25

    if change_bp is not None:
        if change_bp >= 8:
            score -= 0.25
        elif change_bp >= 3:
            score -= 0.1
        elif change_bp <= -8:
            score += 0.25
        elif change_bp <= -3:
            score += 0.1

    if spread is not None:
        if spread < -0.5:
            score -= 0.35
        elif spread < 0:
            score -= 0.15
        elif spread > 0.75:
            score += 0.1

    if fed_level is not None and fed_level >= 5.0:
        score -= 0.15
    if cpi is not None and cpi >= 3.5:
        score -= 0.15
    elif cpi is not None and cpi <= 2.2:
        score += 0.1
    if brent_chg is not None and brent_chg >= 2.0:
        score -= 0.1

    score = max(-1.0, min(1.0, round(score, 2)))
    if score <= -0.55 or (ten is not None and ten >= 5.0):
        return score, "Elevated / systemic discount-rate risk", "red"
    if score <= -0.2:
        return score, "Restrictive / watch refinancing & multiples", "yellow"
    if score >= 0.25:
        return score, "Supportive / easing financial conditions", "green"
    return score, "Neutral cost-of-capital backdrop", "yellow"


def _rate_transmission_table() -> list[dict]:
    return [
        {"Variable": "Risk-free rate", "Financial consequence": "Raises equity cost of capital"},
        {"Variable": "WACC", "Financial consequence": "Lowers present value of future cash flows"},
        {"Variable": "Corporate financing", "Financial consequence": "Refinancing and new debt become more expensive"},
        {"Variable": "Capital allocation", "Financial consequence": "Fixed income competes harder vs equities"},
        {"Variable": "Financial leverage", "Financial consequence": "Debt-funded strategies lose profitability"},
    ]


def _illustrative_wacc(ten_year: float | None, *, erp_pct: float = 5.0) -> dict:
    """Market-backdrop discount-rate proxy: 10Y + equity risk premium (not firm WACC)."""
    if ten_year is None:
        return {
            "value": None,
            "risk_free": None,
            "erp_pct": erp_pct,
            "method": "Illustrative discount rate = 10Y Treasury + 5.0% ERP (unavailable without 10Y).",
        }
    value = round(float(ten_year) + float(erp_pct), 2)
    return {
        "value": value,
        "risk_free": round(float(ten_year), 3),
        "erp_pct": erp_pct,
        "method": (
            f"Illustrative equity discount ≈ 10Y {float(ten_year):.2f}% + ERP {erp_pct:.1f}% "
            f"= {value:.2f}%. This is a market backdrop proxy, not a company-specific WACC "
            "(which would also reflect beta, debt cost, and capital structure)."
        ),
    }


def _cost_of_money_interpretation(
    *,
    t10,
    t2,
    fed,
    spread,
    curve_shape,
    cpi_yoy,
    brent_pt,
    elevated_10y: bool,
    regime: str,
    illustrative_wacc: dict | None = None,
) -> str:
    """Readable markdown bullets for the Rates detail panel. Avoid bare '$' (Streamlit KaTeX)."""
    ten = t10.get("value")
    two = t2.get("value")
    ten_bp = t10.get("change_bp")
    two_bp = t2.get("change_bp")
    fed_v = fed.get("value")
    cpi_v = cpi_yoy.get("value")
    cpi_prior = cpi_yoy.get("prior")
    brent_v = brent_pt.get("value")
    brent_chg = brent_pt.get("change_pct")
    wacc = illustrative_wacc or {}

    ten_bp_txt = "—" if ten_bp is None else f"{ten_bp:+.2f} bp"
    two_bp_txt = "—" if two_bp is None else f"{two_bp:+.2f} bp"
    cpi_prior_txt = "—" if cpi_prior is None else f"{cpi_prior}%"
    brent_txt = "unavailable" if brent_v is None else f"USD {float(brent_v):.2f}"
    brent_chg_txt = "—" if brent_chg is None else f"{brent_chg:+.2f}%"
    wacc_txt = "unavailable" if wacc.get("value") is None else f"{float(wacc['value']):.2f}%"
    spread_txt = "—" if spread is None else f"{spread:+.2f} pp"

    lines = [
        f"**{regime}**",
        "",
        "**Live snapshot**",
        f"- **10Y Treasury:** {ten if ten is not None else '—'}% ({ten_bp_txt})",
        f"- **2Y Treasury:** {two if two is not None else '—'}% ({two_bp_txt})",
        f"- **Curve (10Y − 2Y):** {spread_txt} · {curve_shape}",
        f"- **Fed funds:** {fed_v if fed_v is not None else '—'}%",
        f"- **CPI YoY (inflation proxy):** {cpi_v if cpi_v is not None else '—'}% · prior {cpi_prior_txt}",
        f"- **Brent:** {brent_txt} ({brent_chg_txt})",
        f"- **Illustrative discount rate:** {wacc_txt} (10Y + 5% equity risk premium; market backdrop, not a company WACC)",
        "",
        "**What this means**",
        "- The **cost of money** is the hurdle rate investors use to discount future cash flows.",
        "- When Treasury yields stay high, that hurdle rate rises — so the same cash flows are worth less in present-value terms.",
        "- Near-term Fed cuts may already be partly priced; the lasting risk is a **structurally higher cost of capital** that re-rates equities even if earnings stay solid.",
        "",
        "**Why equities care**",
    ]
    if elevated_10y:
        lines.extend(
            [
                "- With the **10Y above 5%**, several channels usually tighten together:",
                "  - Higher risk-free rate → higher required returns on stocks",
                "  - Higher discount rates → lower present value of long-dated cash flows",
                "  - Costlier corporate refinancing and new issuance",
                "  - Stronger competition from bonds / cash vs equities",
                "  - Weaker payoffs on leveraged strategies",
                "- **Most exposed:** long-duration growth, high-CAPEX stories, and still-unprofitable models.",
            ]
        )
    else:
        lines.extend(
            [
                "- The 10Y is below the 5% stress marker for now, but the same discount-rate channel still matters.",
                "- Watch for rising yields, sticky inflation, or a deeper curve inversion — any of those can compress multiples without a hit to reported earnings.",
            ]
        )
    return "\n".join(lines)


def get_credit_stress_read(*, force_refresh: bool = False) -> dict:
    """
    Systemic credit-stress backdrop via ICE BofA US High Yield OAS (FRED BAMLH0A0HYM2).

    Asks whether investor worry is migrating from equities into corporate solvency /
    funding markets. Never invents mock spread levels when live FRED data is down.
    """
    global _CREDIT_STRESS_CACHE

    if (
        not force_refresh
        and _CREDIT_STRESS_CACHE
        and time.time() - _CREDIT_STRESS_CACHE[0] < CREDIT_STRESS_CACHE_TTL_SECONDS
    ):
        return dict(_CREDIT_STRESS_CACHE[1])

    try:
        series = fred_provider.get_high_yield_oas_series(limit=40)
    except Exception as exc:  # noqa: BLE001
        result = _unavailable_credit_stress(str(exc))
        _CREDIT_STRESS_CACHE = (time.time(), result)
        return dict(result)

    point = _hy_oas_point(series)
    score, regime, color, band = _score_credit_stress(point)
    interpretation = _credit_stress_interpretation(point, regime=regime, band=band)
    result = {
        "available": point.get("value_bp") is not None,
        "source": str(series.attrs.get("source") or "FRED BAMLH0A0HYM2"),
        "series_id": "BAMLH0A0HYM2",
        "series_name": "ICE BofA US High Yield Option-Adjusted Spread",
        "high_yield_oas": point,
        "score": score,
        "regime": regime,
        "regime_color": color,
        "band": band,
        "headline": f"Credit stress: {regime}",
        "interpretation": interpretation,
        "band_table": _credit_band_table(),
        "note": (
            "High Yield OAS is the option-adjusted spread of US high-yield corporates vs Treasuries "
            "(ICE BofA series BAMLH0A0HYM2). Live loaders try GovSpending mirror → GraphiQuestor → "
            "optional FRED API key → FRED CSV, then stale cache. Rising spreads = credit stress / "
            "solvency worry; falling spreads = risk appetite in credit. Guide bands are orientation "
            "aids, not universal crisis thresholds."
        ),
    }
    _CREDIT_STRESS_CACHE = (time.time(), result)
    return dict(result)


def _unavailable_credit_stress(message: str) -> dict:
    return {
        "available": False,
        "source": "Unavailable",
        "series_id": "BAMLH0A0HYM2",
        "series_name": "ICE BofA US High Yield Option-Adjusted Spread",
        "high_yield_oas": {},
        "score": 0.0,
        "regime": "Unavailable",
        "regime_color": "yellow",
        "band": "Unavailable",
        "headline": "Credit stress: unavailable",
        "interpretation": message,
        "band_table": _credit_band_table(),
        "note": message,
    }


def _hy_oas_point(series: pd.DataFrame | None) -> dict:
    """FRED stores HY OAS in percent; markets usually quote basis points."""
    if series is None or series.empty:
        return {
            "value_pct": None,
            "value_bp": None,
            "prior_bp": None,
            "change_bp": None,
            "change_bp_5d": None,
            "date": None,
            "prior_date": None,
            "label": "High Yield OAS",
        }
    latest = series.iloc[-1]
    prior = series.iloc[-2] if len(series) >= 2 else latest
    lookback = series.iloc[-6] if len(series) >= 6 else series.iloc[0]
    value_pct = float(latest["Value"])
    prior_pct = float(prior["Value"])
    lookback_pct = float(lookback["Value"])
    value_bp = round(value_pct * 100.0, 0)
    prior_bp = round(prior_pct * 100.0, 0)
    lookback_bp = round(lookback_pct * 100.0, 0)
    return {
        "value_pct": round(value_pct, 2),
        "value_bp": value_bp,
        "prior_bp": prior_bp,
        "change_bp": round(value_bp - prior_bp, 0),
        "change_bp_5d": round(value_bp - lookback_bp, 0),
        "date": str(pd.Timestamp(latest["Date"]).date()),
        "prior_date": str(pd.Timestamp(prior["Date"]).date()),
        "lookback_date": str(pd.Timestamp(lookback["Date"]).date()),
        "label": "High Yield OAS",
    }


def _credit_band_table() -> list[dict]:
    return [
        {
            "High Yield Spread": "250–350 bp",
            "Interpretation": "Relatively favorable credit conditions",
        },
        {
            "High Yield Spread": "350–450 bp",
            "Interpretation": "Caution — watch for further widening",
        },
        {
            "High Yield Spread": "450–600 bp",
            "Interpretation": "Growing financial stress",
        },
        {
            "High Yield Spread": "600–800 bp",
            "Interpretation": "Elevated risk of credit contraction",
        },
        {
            "High Yield Spread": "> 800 bp",
            "Interpretation": "Severe financial stress / crisis backdrop",
        },
    ]


def _score_credit_stress(point: dict) -> tuple[float, str, str, str]:
    """Map HY OAS level + recent change into a signed contribution (−1..+1)."""
    value_bp = point.get("value_bp")
    change_5d = point.get("change_bp_5d")
    if value_bp is None:
        return 0.0, "Unavailable", "yellow", "Unavailable"

    if value_bp < 250:
        score = 0.45
        band = "Very tight / favorable (<250 bp)"
        regime = "Credit calm / risk-on in funding markets"
        color = "green"
    elif value_bp <= 350:
        score = 0.25
        band = "Relatively favorable (250–350 bp)"
        regime = "No systemic credit-crisis signal"
        color = "green"
    elif value_bp <= 450:
        score = -0.1
        band = "Caution (350–450 bp)"
        regime = "Cautious credit backdrop"
        color = "yellow"
    elif value_bp <= 600:
        score = -0.4
        band = "Growing stress (450–600 bp)"
        regime = "Rising systemic credit stress"
        color = "red"
    elif value_bp <= 800:
        score = -0.7
        band = "Elevated contraction risk (600–800 bp)"
        regime = "Elevated systemic credit risk"
        color = "red"
    else:
        score = -1.0
        band = "Severe stress (>800 bp)"
        regime = "Severe financial-stress backdrop"
        color = "red"

    # Recent spread moves: tightening supports risk; widening hurts.
    if change_5d is not None:
        if change_5d <= -20:
            score += 0.2
        elif change_5d <= -10:
            score += 0.1
        elif change_5d >= 40:
            score -= 0.25
        elif change_5d >= 20:
            score -= 0.15

    score = max(-1.0, min(1.0, round(score, 2)))
    if score >= 0.15 and color == "yellow" and value_bp <= 380:
        # Mild caution level with clear tightening can still read constructive.
        color = "green"
        regime = "Credit conditions stabilizing / improving"
    return score, regime, color, band


def _credit_stress_interpretation(point: dict, *, regime: str, band: str) -> str:
    value_bp = point.get("value_bp")
    change = point.get("change_bp")
    change_5d = point.get("change_bp_5d")
    date = point.get("date") or "—"
    lookback = point.get("lookback_date") or "—"

    level_txt = "—" if value_bp is None else f"{value_bp:.0f} bp"
    chg_txt = "—" if change is None else f"{change:+.0f} bp"
    chg5_txt = "—" if change_5d is None else f"{change_5d:+.0f} bp"

    lines = [
        f"**{regime}**",
        "",
        "**Live credit snapshot**",
        f"- **ICE BofA US High Yield OAS:** {level_txt} (as of {date})",
        f"- **Day change:** {chg_txt}",
        f"- **~5-session change:** {chg5_txt} (vs {lookback})",
        f"- **Guide band:** {band}",
        "",
        "**What this measures**",
        "- High Yield OAS is the extra yield investors demand to hold junk-rated corporate bonds instead of Treasuries.",
        "- It helps answer: is equity worry staying in stocks, or is stress migrating into **corporate solvency / funding markets**?",
        "- Wider spreads = higher perceived default / liquidity risk. Tighter spreads = calmer credit appetite.",
        "",
        "**How to use it with equities**",
        "- A HY OAS still near the **favorable / early-caution** zone is **not**, by itself, consistent with a severe credit crisis.",
        "- That is one reason not to liquidate equity exposure indiscriminately when stocks wobble but credit remains orderly.",
        "- A sharp multi-day widening toward 450–600+ bp would raise the odds that stress is becoming systemic.",
        "- Guide bands are orientation aids — not universal crisis thresholds.",
    ]
    return "\n".join(lines)
