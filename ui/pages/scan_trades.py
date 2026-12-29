"""Scan Trades page — multi-criteria trade scanners."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from analytics.technical.breakout_scan import BreakoutScanConfig, evaluate_breakout_setup, score_breakout_refinement
from analytics.technical.going_up_scan import GoingUpScanConfig, evaluate_going_up_metrics
from analytics.technical.pullback_scan import PullbackScanConfig, evaluate_pullback_setup, score_pullback_refinement
from data.providers import alpha_vantage_provider
from services.market_data_service import save_favorite_symbols
from services.report_summary_service import (
    GOING_DOWN,
    GOING_UP,
    verify_going_down_symbols,
    verify_going_up_symbols,
)
from services.universe_service import (
    get_stock_universe_symbols,
    import_stock_universe_csv,
    load_stock_universe,
    save_stock_universe,
    universe_file_status,
)
from ui.components.page_router import render_submenu_page

RSI_SCAN_RESULTS_FILE = Path(__file__).resolve().parents[2] / "data" / "rsi_scan_results.csv"
PULLBACK_SCAN_RESULTS_FILE = Path(__file__).resolve().parents[2] / "data" / "pullback_scan_results.csv"
BREAKOUT_SCAN_RESULTS_FILE = Path(__file__).resolve().parents[2] / "data" / "breakout_scan_results.csv"
GOING_UP_SCAN_RESULTS_FILE = Path(__file__).resolve().parents[2] / "data" / "going_up_scan_results.csv"
GOING_UP_SCAN_META_FILE = Path(__file__).resolve().parents[2] / "data" / "going_up_scan_results.meta.json"
GOING_UP_SCAN_WORKERS = 4
GOING_UP_METRICS_REUSE_HOURS = 18
GOING_UP_RSI_MAX_OPTIONS = {
    "RSI < 50": 50.0,
    "RSI < 45": 45.0,
    "RSI < 40": 40.0,
    "RSI < 35": 35.0,
    "RSI < 30": 30.0,
    "RSI < 25": 25.0,
}
GOING_DOWN_RSI_MIN_OPTIONS = {
    "RSI > 50": 50.0,
    "RSI > 55": 55.0,
    "RSI > 60": 60.0,
    "RSI > 65": 65.0,
    "RSI > 70": 70.0,
    "RSI > 75": 75.0,
}


def render(submenu: str) -> None:
    """Route Scan Trades submenu."""
    handlers = {
        "Going Up": _going_up_scan,
        "Going Down": _going_down_scan,
        "Bottom Phising": _bottom_phising,
        "Breakout scan": _breakout_scan,
        "Pullback scan": _pullback_scan,
        "Volume surge scan": _volume_surge_scan,
    }
    render_submenu_page(
        "Scan Trades",
        submenu,
        handlers,
        default_handler=_going_up_scan,
        subtitle="Run technical scans against your symbol universe and shortlist trade ideas.",
    )


def _going_up_scan() -> None:
    """One-step Going Up scan: MA uptrend → RSI/price/volume filters → report verify on shortlist."""
    st.markdown("**Going Up**")
    st.caption(
        "One run loads live metrics for the uploaded universe, keeps symbols above MA20 and MA40, "
        "applies RSI / price / volume filters, then verifies full reports only on that shortlist. "
        "Favorites update only if you check the box below."
    )

    if not alpha_vantage_provider.is_configured():
        st.error("Alpha Vantage API key is required for live scans. Mock data is not used here.")
        return

    _render_universe_manager()

    scan_symbols = _resolve_scan_universe()
    if not scan_symbols:
        return

    st.markdown("#### Scan filters")
    col1, col2, col3 = st.columns(3)
    with col1:
        rsi_max_label = st.selectbox(
            "RSI max bucket",
            options=list(GOING_UP_RSI_MAX_OPTIONS.keys()),
            index=0,
            key="going_up_rsi_max_bucket",
            help="Keep symbols whose RSI is strictly below this level.",
        )
        rsi_max = float(GOING_UP_RSI_MAX_OPTIONS[rsi_max_label])
    with col2:
        price_min = st.number_input(
            "Minimum price",
            min_value=0.0,
            value=0.0,
            step=1.0,
            key="going_up_price_min",
        )
        price_max = st.number_input(
            "Maximum price",
            min_value=0.0,
            value=10_000.0,
            step=1.0,
            key="going_up_price_max",
        )
    with col3:
        min_volume = st.number_input(
            "Minimum latest volume",
            min_value=0,
            value=0,
            step=100_000,
            key="going_up_min_volume",
        )
        update_favorites = st.checkbox(
            "Also update Favorites",
            value=False,
            key="going_up_update_favorites",
            help="When checked, Favorites are replaced with symbols whose verified report lean is Going Up.",
        )
        reuse_metrics = st.checkbox(
            "Reuse recent metrics cache",
            value=True,
            key="going_up_reuse_metrics",
            help="Skip reloading history when a metrics file from the last 18 hours is available.",
        )

    if price_max < price_min:
        st.warning("Maximum price must be greater than or equal to minimum price.")
        return

    with st.expander("Advanced scan settings", expanded=False):
        adv1, adv2, adv3 = st.columns(3)
        with adv1:
            rsi_period = st.number_input(
                "RSI period",
                min_value=2,
                max_value=50,
                value=9,
                step=1,
                key="going_up_rsi_period",
            )
        with adv2:
            pause_every = st.number_input(
                "Pause after this many symbols",
                min_value=25,
                max_value=1000,
                value=250,
                step=25,
                key="going_up_pause_every",
            )
        with adv3:
            pause_seconds = st.number_input(
                "Pause duration in seconds",
                min_value=0,
                max_value=600,
                value=0,
                step=5,
                key="going_up_pause_seconds",
            )

    scan_config = GoingUpScanConfig(rsi_period=int(rsi_period))
    cached_metrics = (
        _load_reusable_going_up_metrics(scan_symbols, rsi_period=int(rsi_period))
        if reuse_metrics
        else None
    )
    estimate_seconds = _estimate_going_up_scan_seconds(
        len(scan_symbols),
        reuse_available=cached_metrics is not None,
    )
    st.caption(
        f"Ready to scan **{len(scan_symbols)}** symbols · uptrend = price above MA20 & MA40 · "
        f"{rsi_max_label} · price ${price_min:,.2f}–${price_max:,.2f} · min volume {int(min_volume):,}."
    )
    if cached_metrics is not None:
        st.caption(
            f"Recent metrics cache found ({len(cached_metrics)} symbols). "
            f"Estimated run time with reuse: about {_format_scan_duration(estimate_seconds)}."
        )
    else:
        st.caption(
            f"Estimated first-pass time: about {_format_scan_duration(estimate_seconds)} "
            f"for {len(scan_symbols)} symbols (history load in parallel; sector only on the shortlist)."
        )

    if st.button("Run Going Up Scan", type="primary", key="going_up_run_scan"):
        clock = _GoingUpScanClock()
        run_started = time.perf_counter()
        if reuse_metrics and cached_metrics is not None:
            metrics = cached_metrics
            unavailable = pd.DataFrame()
            clock.update(
                done=1,
                total=1,
                phase="Reusing recent metrics cache",
                detail=f"{len(metrics)} symbols loaded from cache",
                remaining_override=max(8.0, len(metrics) * 0.002),
            )
        else:
            metrics, unavailable = _scan_universe_for_going_up_metrics(
                scan_symbols,
                scan_config,
                pause_every=int(pause_every),
                pause_seconds=int(pause_seconds),
                clock=clock,
            )
        st.session_state.going_up_scan_results = metrics
        st.session_state.going_up_scan_unavailable = unavailable
        st.session_state.going_up_scan_rsi_period = int(rsi_period)
        if not metrics.empty:
            GOING_UP_SCAN_RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
            metrics.to_csv(GOING_UP_SCAN_RESULTS_FILE, index=False)
            GOING_UP_SCAN_META_FILE.write_text(
                json.dumps({"rsi_period": int(rsi_period), "saved_at": time.time()}),
                encoding="utf-8",
            )

        above_ma = _filter_going_up_above_mas(metrics)
        filtered = _filter_going_up_metrics(
            above_ma,
            rsi_max=rsi_max,
            price_min=float(price_min),
            price_max=float(price_max),
            min_volume=int(min_volume),
        )
        filtered = _attach_going_up_sectors(filtered, clock=clock)
        if not filtered.empty and "Sector" in filtered.columns and not metrics.empty:
            sector_map = dict(zip(filtered["Ticker"].astype(str), filtered["Sector"].astype(str)))
            metrics = metrics.copy()
            if "Sector" not in metrics.columns:
                metrics["Sector"] = "Unknown"
            metrics["Sector"] = metrics.apply(
                lambda row: sector_map.get(str(row.get("Ticker")), row.get("Sector") or "Unknown"),
                axis=1,
            )
            st.session_state.going_up_scan_results = metrics
            metrics.to_csv(GOING_UP_SCAN_RESULTS_FILE, index=False)

        verified, going_up = _verify_going_up_shortlist(filtered, clock=clock)
        merged = _merge_going_up_metrics_and_verification(filtered, verified)

        if update_favorites:
            st.session_state.watchlist = save_favorite_symbols(going_up)

        elapsed = time.perf_counter() - run_started
        clock.finish(elapsed)
        st.session_state.going_up_last_run = {
            "metrics_count": int(len(metrics)),
            "above_ma_count": int(len(above_ma)),
            "filtered_count": int(len(filtered)),
            "going_up_count": int(len(going_up)),
            "going_up": going_up,
            "verified": merged,
            "filtered_metrics": filtered,
            "rsi_max": rsi_max,
            "rsi_max_label": rsi_max_label,
            "price_min": float(price_min),
            "price_max": float(price_max),
            "min_volume": int(min_volume),
            "update_favorites": bool(update_favorites),
            "elapsed_seconds": elapsed,
        }
        st.session_state.pop("going_up_going_up_results", None)

        st.success(
            f"Scanned {len(metrics)} · above MAs {len(above_ma)} · after filters {len(filtered)} · "
            f"Going Up verified {len(going_up)} · {_format_scan_duration(elapsed)}."
        )
        if update_favorites:
            if going_up:
                st.info(f"Favorites replaced with {len(going_up)} Going Up symbol(s): {', '.join(going_up)}.")
            else:
                st.warning("No Going Up symbols after verification. Favorites were cleared for this run.")
        elif going_up:
            st.caption(
                f"Verified Going Up (Favorites unchanged): {', '.join(going_up)}."
            )

    _render_going_up_one_step_results(
        rsi_max=rsi_max,
        rsi_max_label=rsi_max_label,
        price_min=float(price_min),
        price_max=float(price_max),
        min_volume=int(min_volume),
    )


def _format_scan_duration(seconds: float) -> str:
    """Format seconds as a compact remaining/elapsed duration."""
    total = max(0, int(round(float(seconds or 0))))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def _estimate_going_up_scan_seconds(symbol_count: int, *, reuse_available: bool) -> float:
    """Rough pre-run estimate so the user knows what to expect."""
    if reuse_available:
        return max(12.0, symbol_count * 0.01 + 20.0)
    # Parallel history load is paced near the provider interval, plus later shortlist work.
    return max(20.0, symbol_count * 0.42 + 25.0)


class _GoingUpScanClock:
    """Live elapsed / remaining / finish-time display for the Going Up scan."""

    def __init__(self, label: str = "Going Up") -> None:
        self.label = label
        self.started_at = time.perf_counter()
        self.phase_started_at = self.started_at
        self.phase_name = ""
        self.boxes = st.columns(4)
        self.elapsed_box = self.boxes[0].empty()
        self.remaining_box = self.boxes[1].empty()
        self.finish_box = self.boxes[2].empty()
        self.phase_box = self.boxes[3].empty()
        self.progress = st.progress(0.0, text=f"Starting {label} scan...")
        self.status = st.empty()
        self._render(elapsed=0.0, remaining=None, phase="Starting", detail="Preparing scan...")

    def update(
        self,
        *,
        done: int,
        total: int,
        phase: str,
        detail: str,
        remaining_override: float | None = None,
        overall_fraction: float | None = None,
    ) -> None:
        if phase != self.phase_name:
            self.phase_name = phase
            self.phase_started_at = time.perf_counter()
        elapsed = time.perf_counter() - self.started_at
        if remaining_override is not None:
            remaining = max(0.0, float(remaining_override))
        elif done <= 0 or total <= 0:
            remaining = None
        else:
            phase_elapsed = max(time.perf_counter() - self.phase_started_at, 0.001)
            rate = done / phase_elapsed
            remaining = max(0.0, (total - done) / rate) if rate > 0 else None
        fraction = overall_fraction
        if fraction is None:
            fraction = (done / total) if total else 0.0
        self.progress.progress(min(max(float(fraction), 0.0), 1.0), text=phase)
        self.status.caption(detail)
        self._render(elapsed=elapsed, remaining=remaining, phase=phase, detail=detail)

    def finish(self, elapsed: float) -> None:
        self.progress.progress(1.0, text=f"{self.label} scan complete")
        self.status.caption(f"Finished in {_format_scan_duration(elapsed)}.")
        self._render(elapsed=elapsed, remaining=0.0, phase="Complete", detail="Scan finished")

    def _render(self, *, elapsed: float, remaining: float | None, phase: str, detail: str) -> None:
        self.elapsed_box.metric("Elapsed", _format_scan_duration(elapsed))
        if remaining is None:
            self.remaining_box.metric("Remaining", "Estimating...")
            self.finish_box.metric("ETA", "—")
        else:
            self.remaining_box.metric("Remaining", _format_scan_duration(remaining))
            finish_at = datetime.now() + timedelta(seconds=max(0.0, remaining))
            self.finish_box.metric("ETA", finish_at.strftime("%H:%M:%S"))
        self.phase_box.metric("Phase", phase)


def _estimate_scan_seconds(symbol_count: int, *, seconds_per_symbol: float = 0.9) -> float:
    """Rough pre-run estimate for sequential universe searches."""
    return max(8.0, max(int(symbol_count), 0) * float(seconds_per_symbol))


def _tick_scan_clock(
    clock: _GoingUpScanClock | None,
    *,
    done: int,
    total: int,
    phase: str,
    detail: str,
    started_at: float,
    extra_remaining: float = 0.0,
) -> None:
    """Update elapsed / remaining / ETA while a search loop is running."""
    if clock is None or total <= 0:
        return
    elapsed = max(time.perf_counter() - started_at, 0.001)
    remaining = None
    if done > 0:
        remaining = max(0.0, (total - done) * (elapsed / done) + extra_remaining)
    if done == 1 or done >= total or done % 2 == 0:
        clock.update(
            done=done,
            total=total,
            phase=phase,
            detail=detail,
            remaining_override=remaining,
        )


def _load_reusable_going_up_metrics(symbols: list[str], *, rsi_period: int) -> pd.DataFrame | None:
    """Reuse a recent metrics CSV when it still covers the current universe."""
    if not GOING_UP_SCAN_RESULTS_FILE.exists():
        return None
    age_hours = (time.time() - GOING_UP_SCAN_RESULTS_FILE.stat().st_mtime) / 3600.0
    if age_hours > GOING_UP_METRICS_REUSE_HOURS:
        return None
    if GOING_UP_SCAN_META_FILE.exists():
        try:
            meta = json.loads(GOING_UP_SCAN_META_FILE.read_text(encoding="utf-8"))
            if int(meta.get("rsi_period", rsi_period)) != int(rsi_period):
                return None
        except Exception:  # noqa: BLE001
            pass
    try:
        frame = pd.read_csv(GOING_UP_SCAN_RESULTS_FILE)
    except Exception:  # noqa: BLE001
        return None
    required = {"Ticker", "Price", "Volume", "RSI", "% Above MA20", "% Above MA40"}
    if frame.empty or not required.issubset(set(frame.columns)):
        return None
    wanted = {str(symbol).upper() for symbol in symbols}
    have = set(frame["Ticker"].astype(str).str.upper())
    if len(wanted & have) < max(1, int(0.8 * len(wanted))):
        return None
    if "Sector" not in frame.columns:
        frame["Sector"] = "Unknown"
    return frame.reset_index(drop=True)


def _load_going_up_symbol_metrics(symbol: str, config: GoingUpScanConfig) -> tuple[str, dict | None, str | None]:
    """Load one symbol history and compute Going Up metrics. Safe for worker threads."""
    try:
        history = alpha_vantage_provider.get_price_history(
            symbol,
            periods=config.history_periods,
            timeframe="Daily",
        )
        metrics = evaluate_going_up_metrics(history, config)
    except Exception as exc:  # noqa: BLE001
        return symbol, None, _short_unavailable_reason(str(exc))
    if metrics is None:
        return symbol, None, "Insufficient history for MA/RSI metrics"
    metrics["Ticker"] = symbol
    metrics["Sector"] = "Unknown"
    return symbol, metrics, None


def _scan_universe_for_going_up_metrics(
    symbols: list[str],
    config: GoingUpScanConfig,
    pause_every: int,
    pause_seconds: int,
    clock: _GoingUpScanClock | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Collect Going Up metrics in parallel; sector is filled later for the shortlist only."""
    rows = []
    unavailable_rows = []
    started_at = time.perf_counter()
    total = max(len(symbols), 1)
    workers = min(GOING_UP_SCAN_WORKERS, max(1, len(symbols)))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(_load_going_up_symbol_metrics, symbol, config): symbol
            for symbol in symbols
        }
        for index, future in enumerate(as_completed(futures), start=1):
            symbol, metrics, reason = future.result()
            if reason:
                unavailable_rows.append({"Symbol": symbol, "Reason": reason})
            elif metrics is not None:
                rows.append(metrics)

            remaining_metrics = None
            if index >= 3:
                phase_elapsed = max(time.perf_counter() - started_at, 0.001)
                remaining_metrics = (total - index) * (phase_elapsed / index)
                # Leave room for sector + verification after metrics.
                remaining_metrics += 12.0

            if clock is not None and (index == 1 or index == total or index % 2 == 0):
                clock.update(
                    done=index,
                    total=total,
                    phase="Loading metrics",
                    detail=(
                        f"{symbol} ({index}/{len(symbols)}) · "
                        f"{len(rows)} loaded · {len(unavailable_rows)} unavailable"
                    ),
                    remaining_override=remaining_metrics,
                    overall_fraction=0.72 * (index / total),
                )

            if (
                pause_every > 0
                and pause_seconds > 0
                and index % pause_every == 0
                and index < len(symbols)
            ):
                if clock is not None:
                    clock.update(
                        done=index,
                        total=total,
                        phase="Paused",
                        detail=f"Paused after {index} symbols for {pause_seconds}s to respect API limits.",
                        remaining_override=(remaining_metrics or 0) + pause_seconds,
                        overall_fraction=0.72 * (index / total),
                    )
                time.sleep(pause_seconds)

    if not rows:
        frame = pd.DataFrame(rows)
    else:
        frame = (
            pd.DataFrame(rows)
            .sort_values(["% Above MA20", "% Above MA40", "RSI"], ascending=[False, False, False])
            .reset_index(drop=True)
        )
    frame.attrs["elapsed_seconds"] = time.perf_counter() - started_at
    return frame, pd.DataFrame(unavailable_rows)


def _going_up_sector_for_symbol(symbol: str) -> str:
    """Fetch sector from Alpha Vantage overview; never fail the metrics row."""
    try:
        overview = alpha_vantage_provider.get_company_overview(symbol)
        sector = str(overview.get("sector") or "").strip()
        return sector or "Unknown"
    except Exception:  # noqa: BLE001
        return "Unknown"


def _attach_going_up_sectors(frame: pd.DataFrame, clock: _GoingUpScanClock | None = None) -> pd.DataFrame:
    """Fill Sector only for shortlist rows that still need it."""
    if frame is None or frame.empty:
        return frame if frame is not None else pd.DataFrame()
    result = frame.copy()
    if "Sector" not in result.columns:
        result["Sector"] = "Unknown"
    pending_idx = [
        idx
        for idx, row in result.iterrows()
        if str(row.get("Sector") or "").strip() in {"", "Unknown", "nan", "None"}
    ]
    total = max(len(pending_idx), 1)
    started_at = time.perf_counter()
    for step, idx in enumerate(pending_idx, start=1):
        symbol = str(result.at[idx, "Ticker"])
        result.at[idx, "Sector"] = _going_up_sector_for_symbol(symbol)
        if clock is not None:
            phase_elapsed = max(time.perf_counter() - started_at, 0.001)
            remaining = (len(pending_idx) - step) * (phase_elapsed / step) + max(4.0, len(result) * 1.5)
            clock.update(
                done=step,
                total=total,
                phase="Loading sectors",
                detail=f"Sector for {symbol} ({step}/{len(pending_idx)})",
                remaining_override=remaining,
                overall_fraction=0.72 + 0.08 * (step / total),
            )
    return result


def _filter_going_up_above_mas(results: pd.DataFrame) -> pd.DataFrame:
    """Keep symbols with price above both MA20 and MA40."""
    if results is None or results.empty:
        return pd.DataFrame()
    return results[
        (results["% Above MA20"] > 0) & (results["% Above MA40"] > 0)
    ].reset_index(drop=True)


def _filter_going_up_metrics(
    results: pd.DataFrame,
    *,
    rsi_max: float,
    price_min: float,
    price_max: float,
    min_volume: int,
) -> pd.DataFrame:
    """Apply RSI max / price / volume filters on an already MA-prefiltered frame."""
    if results is None or results.empty:
        return pd.DataFrame()
    upper = max(float(price_max), float(price_min))
    return results[
        (results["RSI"] < float(rsi_max))
        & (results["Price"].between(float(price_min), upper))
        & (results["Volume"] >= int(min_volume))
    ].reset_index(drop=True)


def _verify_going_up_shortlist(
    shortlist: pd.DataFrame,
    clock: _GoingUpScanClock | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    """Run full report verification only on the filtered shortlist."""
    if shortlist is None or shortlist.empty or "Ticker" not in shortlist.columns:
        return pd.DataFrame(), []

    symbols = [str(symbol).upper() for symbol in shortlist["Ticker"].tolist() if str(symbol).strip()]
    symbols = list(dict.fromkeys(symbols))
    if not symbols:
        return pd.DataFrame(), []

    rows: list[dict] = []
    going_up: list[str] = []
    started_at = time.perf_counter()
    total = len(symbols)
    for index, symbol in enumerate(symbols, start=1):
        batch_rows, batch_going_up = verify_going_up_symbols([symbol])
        rows.extend(batch_rows)
        going_up.extend(batch_going_up)
        if clock is not None:
            phase_elapsed = max(time.perf_counter() - started_at, 0.001)
            remaining = (total - index) * (phase_elapsed / index)
            clock.update(
                done=index,
                total=total,
                phase="Verifying reports",
                detail=f"Verifying {symbol} ({index}/{total})",
                remaining_override=remaining,
                overall_fraction=0.80 + 0.20 * (index / total),
            )

    verified = pd.DataFrame(rows)
    if not verified.empty:
        direction_rank = {
            GOING_UP: 0,
            "Sideways": 1,
            "Going down": 2,
            "Unavailable": 3,
        }
        verified["_rank"] = verified["Direction"].map(direction_rank).fillna(9)
        verified = verified.sort_values(["_rank", "Score"], ascending=[True, False]).drop(columns=["_rank"])
        verified = verified.reset_index(drop=True)
    return verified, going_up


def _merge_going_up_metrics_and_verification(
    filtered_metrics: pd.DataFrame,
    verified: pd.DataFrame,
) -> pd.DataFrame:
    """Attach report lean columns onto the filtered metrics shortlist (keeps Price/Sector)."""
    if filtered_metrics is None or filtered_metrics.empty:
        return pd.DataFrame()
    base = filtered_metrics.copy()
    if verified is None or verified.empty:
        for col in ("Direction", "Score", "Technical", "Fundamental", "Options", "Sentiment", "Notes"):
            if col not in base.columns:
                base[col] = pd.NA
        return _order_going_up_result_columns(base)

    merge_cols = [c for c in ("Ticker", "Direction", "Score", "Technical", "Fundamental", "Options", "Sentiment", "Notes") if c in verified.columns]
    merged = base.merge(verified[merge_cols], on="Ticker", how="left")
    if "Direction" in merged.columns:
        direction_rank = {
            GOING_UP: 0,
            "Sideways": 1,
            "Going down": 2,
            "Unavailable": 3,
        }
        merged["_rank"] = merged["Direction"].map(direction_rank).fillna(9)
        merged = merged.sort_values(["_rank", "Score"], ascending=[True, False], na_position="last")
        merged = merged.drop(columns=["_rank"]).reset_index(drop=True)
    return _order_going_up_result_columns(merged)


def _order_going_up_result_columns(frame: pd.DataFrame) -> pd.DataFrame:
    preferred = [
        "Ticker",
        "Price",
        "Sector",
        "RSI",
        "Volume",
        "Avg Volume 20D",
        "% Above MA20",
        "% Above MA40",
        "Direction",
        "Score",
        "Technical",
        "Fundamental",
        "Options",
        "Sentiment",
        "Date",
        "MA20",
        "MA40",
        "Notes",
    ]
    ordered = [col for col in preferred if col in frame.columns]
    ordered.extend([col for col in frame.columns if col not in ordered])
    return frame[ordered]


def _render_going_up_one_step_results(
    *,
    rsi_max: float,
    rsi_max_label: str,
    price_min: float,
    price_max: float,
    min_volume: int,
) -> None:
    """Show last-run verified table, plus live refilter of cached metrics without re-verify."""
    metrics = st.session_state.get("going_up_scan_results")
    unavailable = st.session_state.get("going_up_scan_unavailable", pd.DataFrame())
    last_run = st.session_state.get("going_up_last_run")

    if metrics is None or getattr(metrics, "empty", True):
        _render_unavailable_symbols(unavailable)
        st.info("Set filters and click **Run Going Up Scan** to load metrics, filter, and verify.")
        return

    above_ma = _filter_going_up_above_mas(metrics)
    live_filtered = _filter_going_up_metrics(
        above_ma,
        rsi_max=rsi_max,
        price_min=price_min,
        price_max=price_max,
        min_volume=min_volume,
    )

    st.caption(
        f"Cached scan: **{len(metrics)}** loaded · **{len(above_ma)}** above MA20/MA40 · "
        f"**{len(live_filtered)}** match current filters ({rsi_max_label}, "
        f"${price_min:,.2f}–${price_max:,.2f}, vol ≥ {min_volume:,}). "
        "Changing filters refilters cached metrics only — click Run to re-verify reports."
    )

    if isinstance(last_run, dict) and isinstance(last_run.get("verified"), pd.DataFrame):
        verified = last_run["verified"]
        going_up = last_run.get("going_up") or []
        st.markdown("#### Last run — verified shortlist")
        st.caption(
            f"Run filters: {last_run.get('rsi_max_label', '—')} · "
            f"${float(last_run.get('price_min', 0)):,.2f}–${float(last_run.get('price_max', 0)):,.2f} · "
            f"min vol {int(last_run.get('min_volume', 0)):,} · "
            f"Going Up {int(last_run.get('going_up_count', 0))} · "
            f"Favorites {'updated' if last_run.get('update_favorites') else 'unchanged'}."
        )
        if verified is None or verified.empty:
            st.warning("Last run produced no shortlist after filters.")
        else:
            _render_going_up_dataframe(verified)
            if going_up:
                st.caption(f"Verified Going Up: {', '.join(going_up)}")

    st.markdown("#### Live filter preview (cached metrics)")
    if live_filtered.empty:
        st.warning("No cached symbols match the current filters.")
    else:
        preview_cols = [
            c
            for c in (
                "Ticker",
                "Price",
                "Sector",
                "RSI",
                "Volume",
                "Avg Volume 20D",
                "% Above MA20",
                "% Above MA40",
                "Date",
            )
            if c in live_filtered.columns
        ]
        _render_going_up_dataframe(live_filtered[preview_cols] if preview_cols else live_filtered)

    _render_unavailable_symbols(unavailable)


def _render_going_up_dataframe(frame: pd.DataFrame) -> None:
    """Shared dataframe formatting for Going Up results."""
    st.dataframe(
        frame,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Price": st.column_config.NumberColumn("Price", format="$%.2f"),
            "Volume": st.column_config.NumberColumn("Volume", format="%d"),
            "Avg Volume 20D": st.column_config.NumberColumn("Avg Volume 20D", format="%d"),
            "RSI": st.column_config.NumberColumn("RSI", format="%.2f"),
            "MA20": st.column_config.NumberColumn("MA20", format="$%.2f"),
            "MA40": st.column_config.NumberColumn("MA40", format="$%.2f"),
            "% Above MA20": st.column_config.NumberColumn("% Above MA20", format="%.2f%%"),
            "% Above MA40": st.column_config.NumberColumn("% Above MA40", format="%.2f%%"),
            "Score": st.column_config.NumberColumn("Score", format="%+.1f"),
        },
    )


def _going_down_scan() -> None:
    """One-step Going Down scan: MA downtrend → RSI/price/volume filters → report verify on shortlist."""
    st.markdown("**Going Down**")
    st.caption(
        "One run loads live metrics for the uploaded universe, keeps symbols below MA20 and MA40, "
        "applies RSI / price / volume filters, then verifies technical, fundamental, options, and "
        "sentiment/news reports only on that shortlist. Favorites update only if you check the box below."
    )

    if not alpha_vantage_provider.is_configured():
        st.error("Alpha Vantage API key is required for live scans. Mock data is not used here.")
        return

    _render_universe_manager()

    scan_symbols = _resolve_scan_universe()
    if not scan_symbols:
        return

    st.markdown("#### Scan filters")
    col1, col2, col3 = st.columns(3)
    with col1:
        rsi_min_label = st.selectbox(
            "RSI min bucket",
            options=list(GOING_DOWN_RSI_MIN_OPTIONS.keys()),
            index=0,
            key="going_down_rsi_min_bucket",
            help="Keep symbols whose RSI is strictly above this level (mirror of the Going Up RSI max buckets).",
        )
        rsi_min = float(GOING_DOWN_RSI_MIN_OPTIONS[rsi_min_label])
    with col2:
        price_min = st.number_input(
            "Minimum price",
            min_value=0.0,
            value=0.0,
            step=1.0,
            key="going_down_price_min",
        )
        price_max = st.number_input(
            "Maximum price",
            min_value=0.0,
            value=10_000.0,
            step=1.0,
            key="going_down_price_max",
        )
    with col3:
        min_volume = st.number_input(
            "Minimum latest volume",
            min_value=0,
            value=0,
            step=100_000,
            key="going_down_min_volume",
        )
        update_favorites = st.checkbox(
            "Also update Favorites",
            value=False,
            key="going_down_update_favorites",
            help="When checked, Favorites are replaced with symbols whose verified report lean is Going Down.",
        )
        reuse_metrics = st.checkbox(
            "Reuse recent metrics cache",
            value=True,
            key="going_down_reuse_metrics",
            help="Skip reloading history when a metrics file from the last 18 hours is available.",
        )

    if price_max < price_min:
        st.warning("Maximum price must be greater than or equal to minimum price.")
        return

    with st.expander("Advanced scan settings", expanded=False):
        adv1, adv2, adv3 = st.columns(3)
        with adv1:
            rsi_period = st.number_input(
                "RSI period",
                min_value=2,
                max_value=50,
                value=9,
                step=1,
                key="going_down_rsi_period",
            )
        with adv2:
            pause_every = st.number_input(
                "Pause after this many symbols",
                min_value=25,
                max_value=1000,
                value=250,
                step=25,
                key="going_down_pause_every",
            )
        with adv3:
            pause_seconds = st.number_input(
                "Pause duration in seconds",
                min_value=0,
                max_value=600,
                value=0,
                step=5,
                key="going_down_pause_seconds",
            )

    scan_config = GoingUpScanConfig(rsi_period=int(rsi_period))
    cached_metrics = (
        _load_reusable_going_up_metrics(scan_symbols, rsi_period=int(rsi_period))
        if reuse_metrics
        else None
    )
    estimate_seconds = _estimate_going_up_scan_seconds(
        len(scan_symbols),
        reuse_available=cached_metrics is not None,
    )
    st.caption(
        f"Ready to scan **{len(scan_symbols)}** symbols · downtrend = price below MA20 & MA40 · "
        f"{rsi_min_label} · price ${price_min:,.2f}–${price_max:,.2f} · min volume {int(min_volume):,}."
    )
    if cached_metrics is not None:
        st.caption(
            f"Recent metrics cache found ({len(cached_metrics)} symbols). "
            f"Estimated run time with reuse: about {_format_scan_duration(estimate_seconds)}."
        )
    else:
        st.caption(
            f"Estimated first-pass time: about {_format_scan_duration(estimate_seconds)} "
            f"for {len(scan_symbols)} symbols (history load in parallel; sector only on the shortlist)."
        )

    if st.button("Run Going Down Scan", type="primary", key="going_down_run_scan"):
        clock = _GoingUpScanClock(label="Going Down")
        run_started = time.perf_counter()
        if reuse_metrics and cached_metrics is not None:
            metrics = cached_metrics
            unavailable = pd.DataFrame()
            clock.update(
                done=1,
                total=1,
                phase="Reusing recent metrics cache",
                detail=f"{len(metrics)} symbols loaded from cache",
                remaining_override=max(8.0, len(metrics) * 0.002),
            )
        else:
            metrics, unavailable = _scan_universe_for_going_up_metrics(
                scan_symbols,
                scan_config,
                pause_every=int(pause_every),
                pause_seconds=int(pause_seconds),
                clock=clock,
            )
        st.session_state.going_down_scan_results = metrics
        st.session_state.going_down_scan_unavailable = unavailable
        if not metrics.empty:
            GOING_UP_SCAN_RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
            metrics.to_csv(GOING_UP_SCAN_RESULTS_FILE, index=False)
            GOING_UP_SCAN_META_FILE.write_text(
                json.dumps({"rsi_period": int(rsi_period), "saved_at": time.time()}),
                encoding="utf-8",
            )

        below_ma = _filter_going_down_below_mas(metrics)
        filtered = _filter_going_down_metrics(
            below_ma,
            rsi_min=rsi_min,
            price_min=float(price_min),
            price_max=float(price_max),
            min_volume=int(min_volume),
        )
        filtered = _attach_going_up_sectors(filtered, clock=clock)
        if not filtered.empty and "Sector" in filtered.columns and not metrics.empty:
            sector_map = dict(zip(filtered["Ticker"].astype(str), filtered["Sector"].astype(str)))
            metrics = metrics.copy()
            if "Sector" not in metrics.columns:
                metrics["Sector"] = "Unknown"
            metrics["Sector"] = metrics.apply(
                lambda row: sector_map.get(str(row.get("Ticker")), row.get("Sector") or "Unknown"),
                axis=1,
            )
            st.session_state.going_down_scan_results = metrics
            metrics.to_csv(GOING_UP_SCAN_RESULTS_FILE, index=False)

        verified, going_down = _verify_going_down_shortlist(filtered, clock=clock)
        merged = _merge_going_down_metrics_and_verification(filtered, verified)

        if update_favorites:
            st.session_state.watchlist = save_favorite_symbols(going_down)

        elapsed = time.perf_counter() - run_started
        clock.finish(elapsed)
        st.session_state.going_down_last_run = {
            "metrics_count": int(len(metrics)),
            "below_ma_count": int(len(below_ma)),
            "filtered_count": int(len(filtered)),
            "going_down_count": int(len(going_down)),
            "going_down": going_down,
            "verified": merged,
            "filtered_metrics": filtered,
            "rsi_min": rsi_min,
            "rsi_min_label": rsi_min_label,
            "price_min": float(price_min),
            "price_max": float(price_max),
            "min_volume": int(min_volume),
            "update_favorites": bool(update_favorites),
            "elapsed_seconds": elapsed,
        }

        st.success(
            f"Scanned {len(metrics)} · below MAs {len(below_ma)} · after filters {len(filtered)} · "
            f"Going Down verified {len(going_down)} · {_format_scan_duration(elapsed)}."
        )
        if update_favorites:
            if going_down:
                st.info(
                    f"Favorites replaced with {len(going_down)} Going Down symbol(s): {', '.join(going_down)}."
                )
            else:
                st.warning("No Going Down symbols after verification. Favorites were cleared for this run.")
        elif going_down:
            st.caption(f"Verified Going Down (Favorites unchanged): {', '.join(going_down)}.")

    _render_going_down_one_step_results(
        rsi_min=rsi_min,
        rsi_min_label=rsi_min_label,
        price_min=float(price_min),
        price_max=float(price_max),
        min_volume=int(min_volume),
    )


def _filter_going_down_below_mas(results: pd.DataFrame) -> pd.DataFrame:
    """Keep symbols with price below both MA20 and MA40."""
    if results is None or results.empty:
        return pd.DataFrame()
    return results[
        (results["% Above MA20"] < 0) & (results["% Above MA40"] < 0)
    ].reset_index(drop=True)


def _filter_going_down_metrics(
    results: pd.DataFrame,
    *,
    rsi_min: float,
    price_min: float,
    price_max: float,
    min_volume: int,
) -> pd.DataFrame:
    """Apply RSI min / price / volume filters on an already MA-prefiltered frame."""
    if results is None or results.empty:
        return pd.DataFrame()
    upper = max(float(price_max), float(price_min))
    return results[
        (results["RSI"] > float(rsi_min))
        & (results["Price"].between(float(price_min), upper))
        & (results["Volume"] >= int(min_volume))
    ].reset_index(drop=True)


def _verify_going_down_shortlist(
    shortlist: pd.DataFrame,
    clock: _GoingUpScanClock | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    """Run full report verification only on the filtered Going Down shortlist."""
    if shortlist is None or shortlist.empty or "Ticker" not in shortlist.columns:
        return pd.DataFrame(), []

    symbols = [str(symbol).upper() for symbol in shortlist["Ticker"].tolist() if str(symbol).strip()]
    symbols = list(dict.fromkeys(symbols))
    if not symbols:
        return pd.DataFrame(), []

    rows: list[dict] = []
    going_down: list[str] = []
    started_at = time.perf_counter()
    total = len(symbols)
    for index, symbol in enumerate(symbols, start=1):
        batch_rows, batch_going_down = verify_going_down_symbols([symbol])
        rows.extend(batch_rows)
        going_down.extend(batch_going_down)
        if clock is not None:
            phase_elapsed = max(time.perf_counter() - started_at, 0.001)
            remaining = (total - index) * (phase_elapsed / index)
            clock.update(
                done=index,
                total=total,
                phase="Verifying reports",
                detail=f"Verifying {symbol} ({index}/{total})",
                remaining_override=remaining,
                overall_fraction=0.80 + 0.20 * (index / total),
            )

    verified = pd.DataFrame(rows)
    if not verified.empty:
        direction_rank = {
            GOING_DOWN: 0,
            "Sideways": 1,
            GOING_UP: 2,
            "Unavailable": 3,
        }
        verified["_rank"] = verified["Direction"].map(direction_rank).fillna(9)
        verified = verified.sort_values(["_rank", "Score"], ascending=[True, True]).drop(columns=["_rank"])
        verified = verified.reset_index(drop=True)
    return verified, going_down


def _merge_going_down_metrics_and_verification(
    filtered_metrics: pd.DataFrame,
    verified: pd.DataFrame,
) -> pd.DataFrame:
    """Attach report lean columns onto the filtered Going Down shortlist."""
    if filtered_metrics is None or filtered_metrics.empty:
        return pd.DataFrame()
    base = filtered_metrics.copy()
    if verified is None or verified.empty:
        for col in ("Direction", "Score", "Technical", "Fundamental", "Options", "Sentiment", "Notes"):
            if col not in base.columns:
                base[col] = pd.NA
        return _order_going_up_result_columns(base)

    merge_cols = [
        c
        for c in ("Ticker", "Direction", "Score", "Technical", "Fundamental", "Options", "Sentiment", "Notes")
        if c in verified.columns
    ]
    merged = base.merge(verified[merge_cols], on="Ticker", how="left")
    if "Direction" in merged.columns:
        direction_rank = {
            GOING_DOWN: 0,
            "Sideways": 1,
            GOING_UP: 2,
            "Unavailable": 3,
        }
        merged["_rank"] = merged["Direction"].map(direction_rank).fillna(9)
        merged = merged.sort_values(["_rank", "Score"], ascending=[True, True], na_position="last")
        merged = merged.drop(columns=["_rank"]).reset_index(drop=True)
    return _order_going_up_result_columns(merged)


def _render_going_down_one_step_results(
    *,
    rsi_min: float,
    rsi_min_label: str,
    price_min: float,
    price_max: float,
    min_volume: int,
) -> None:
    """Show last-run Going Down verified table, plus live refilter of cached metrics."""
    metrics = st.session_state.get("going_down_scan_results")
    unavailable = st.session_state.get("going_down_scan_unavailable", pd.DataFrame())
    last_run = st.session_state.get("going_down_last_run")

    if metrics is None or getattr(metrics, "empty", True):
        _render_unavailable_symbols(unavailable)
        st.info("Set filters and click **Run Going Down Scan** to load metrics, filter, and verify.")
        return

    below_ma = _filter_going_down_below_mas(metrics)
    live_filtered = _filter_going_down_metrics(
        below_ma,
        rsi_min=rsi_min,
        price_min=price_min,
        price_max=price_max,
        min_volume=min_volume,
    )

    st.caption(
        f"Cached scan: **{len(metrics)}** loaded · **{len(below_ma)}** below MA20/MA40 · "
        f"**{len(live_filtered)}** match current filters ({rsi_min_label}, "
        f"${price_min:,.2f}–${price_max:,.2f}, vol ≥ {min_volume:,}). "
        "Changing filters refilters cached metrics only — click Run to re-verify reports."
    )

    if isinstance(last_run, dict) and isinstance(last_run.get("verified"), pd.DataFrame):
        verified = last_run["verified"]
        going_down = last_run.get("going_down") or []
        st.markdown("#### Last run — verified shortlist")
        st.caption(
            f"Run filters: {last_run.get('rsi_min_label', '—')} · "
            f"${float(last_run.get('price_min', 0)):,.2f}–${float(last_run.get('price_max', 0)):,.2f} · "
            f"min vol {int(last_run.get('min_volume', 0)):,} · "
            f"Going Down {int(last_run.get('going_down_count', 0))} · "
            f"Favorites {'updated' if last_run.get('update_favorites') else 'unchanged'}."
        )
        if verified is None or verified.empty:
            st.warning("Last run produced no shortlist after filters.")
        else:
            _render_going_up_dataframe(verified)
            if going_down:
                st.caption(f"Verified Going Down: {', '.join(going_down)}")

    st.markdown("#### Live filter preview (cached metrics)")
    if live_filtered.empty:
        st.warning("No cached symbols match the current filters.")
    else:
        preview_cols = [
            c
            for c in (
                "Ticker",
                "Price",
                "Sector",
                "RSI",
                "Volume",
                "Avg Volume 20D",
                "% Above MA20",
                "% Above MA40",
                "Date",
            )
            if c in live_filtered.columns
        ]
        _render_going_up_dataframe(live_filtered[preview_cols] if preview_cols else live_filtered)

    _render_unavailable_symbols(unavailable)


def _bottom_phising() -> None:
    """Screen symbols for low-to-high RSI bottom-fishing candidates."""
    st.markdown("**Bottom Phising**")
    st.caption(
        "Four-stage bottom-fishing workflow: scan the universe for low RSI, filter by price/RSI/volume, "
        "score the shortlist, then verify technical/fundamental/options reports and keep only Going Up in favorites."
    )

    if not alpha_vantage_provider.is_configured():
        st.error("Alpha Vantage API key is required for live scans. Mock data is not used here.")
        return

    _render_universe_manager()

    scan_symbols = _resolve_scan_universe()
    if not scan_symbols:
        return

    st.markdown("#### Stage 1 — Scan for low-RSI candidates")
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        rsi_limit = st.number_input(
            "Candidate when RSI is <= ",
            min_value=0.0,
            max_value=100.0,
            value=30.0,
            step=1.0,
            key="scan_bottom_rsi_limit",
        )
    with col2:
        rsi_period = st.number_input(
            "RSI period",
            min_value=2,
            max_value=50,
            value=9,
            step=1,
            help="Matches your standalone script by default: RSI(9).",
            key="scan_bottom_rsi_period",
        )
    with col3:
        pause_every = st.number_input(
            "Pause after this many symbols",
            min_value=25,
            max_value=1000,
            value=250,
            step=25,
            help="The scan pauses after each batch to reduce the risk of exceeding Alpha Vantage limits.",
            key="scan_bottom_pause_every",
        )
    with col4:
        pause_seconds = st.number_input(
            "Pause duration in seconds",
            min_value=0,
            max_value=600,
            value=0,
            step=5,
            key="scan_bottom_pause_seconds",
        )

    st.caption(
        f"Ready to scan **{len(scan_symbols)}** symbols from the CSV file. "
        "This first pass calls only Alpha Vantage RSI, updates the UI in batches, and saves the full RSI table to disk."
    )
    st.caption(
        f"Estimated RSI pass time: about {_format_scan_duration(_estimate_scan_seconds(len(scan_symbols), seconds_per_symbol=0.7))}."
    )

    if st.button("Scan CSV RSI for Candidates", type="primary", key="scan_bottom_run_stage1"):
        clock = _GoingUpScanClock(label="Bottom Phishing RSI")
        started = time.perf_counter()
        candidates, unavailable, all_rsi = _scan_csv_for_rsi_candidates(
            scan_symbols,
            rsi_limit=float(rsi_limit),
            time_period=int(rsi_period),
            pause_every=int(pause_every),
            pause_seconds=int(pause_seconds),
            clock=clock,
        )
        clock.finish(time.perf_counter() - started)
        if not all_rsi.empty:
            RSI_SCAN_RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
            all_rsi.to_csv(RSI_SCAN_RESULTS_FILE, index=False)
        st.session_state.rsi_all_results = all_rsi
        st.session_state.rsi_candidate_results = candidates
        st.session_state.rsi_screener_unavailable = unavailable
        st.session_state.pop("rsi_screener_results", None)
        st.session_state.pop("rsi_stage3_scores", None)
        st.session_state.pop("scan_bottom_going_up_results", None)
        elapsed = all_rsi.attrs.get("elapsed_seconds", 0)
        st.success(
            f"Found {len(candidates)} RSI candidates at or below {rsi_limit:.0f}. "
            f"Favorites are not updated yet — that happens after the Going Up verification. "
            f"RSI pass completed in {_format_scan_duration(elapsed)}."
        )
        if not all_rsi.empty:
            st.caption(f"Saved full RSI scan to `{RSI_SCAN_RESULTS_FILE}`.")

    all_rsi = st.session_state.get("rsi_all_results")
    if all_rsi is not None and not all_rsi.empty:
        with st.expander(f"Latest full RSI-only scan ({len(all_rsi)} symbols)", expanded=False):
            st.dataframe(
                all_rsi.head(25),
                use_container_width=True,
                hide_index=True,
                column_config={"RSI Daily": st.column_config.NumberColumn("RSI Daily", format="%.1f")},
            )

    candidates = st.session_state.get("rsi_candidate_results")
    unavailable = st.session_state.get("rsi_screener_unavailable", pd.DataFrame())
    if candidates is not None and not candidates.empty:
        st.caption(f"Latest RSI-only candidates at or below {rsi_limit:.2f}.")
        st.dataframe(
            candidates.sort_values("RSI", ascending=True).reset_index(drop=True),
            use_container_width=True,
            hide_index=True,
            column_config={"RSI": st.column_config.NumberColumn("RSI", format="%.2f")},
        )
    _render_unavailable_symbols(unavailable)

    st.divider()
    st.markdown("#### Stage 2 — Load candidate details and filter")
    candidate_symbols = (
        candidates["Ticker"].tolist()
        if candidates is not None and not candidates.empty
        else []
    )
    st.caption(f"RSI candidates available for details: **{len(candidate_symbols)}**")
    if candidate_symbols:
        st.caption(
            f"Estimated detail load: about {_format_scan_duration(_estimate_scan_seconds(len(candidate_symbols), seconds_per_symbol=1.6))}."
        )
    if st.button("Load Candidate Details", key="scan_bottom_run_stage2", disabled=not candidate_symbols):
        clock = _GoingUpScanClock(label="Bottom Phishing details")
        started = time.perf_counter()
        results, detail_unavailable = _load_favorite_details(
            candidate_symbols,
            time_period=int(rsi_period),
            clock=clock,
        )
        clock.finish(time.perf_counter() - started)
        st.session_state.rsi_screener_results = results
        st.session_state.rsi_favorite_detail_unavailable = detail_unavailable
        st.session_state.pop("rsi_stage3_scores", None)
        st.session_state.pop("scan_bottom_going_up_results", None)

    screener = st.session_state.get("rsi_screener_results")
    detail_unavailable = st.session_state.get("rsi_favorite_detail_unavailable", pd.DataFrame())
    if screener is None or screener.empty:
        _render_unavailable_symbols(detail_unavailable)
        st.info("Load candidate details to populate the price / RSI / volume filters.")
        return

    _render_screener_results(screener)
    _render_unavailable_symbols(detail_unavailable)


def _breakout_scan() -> None:
    """Scan for closes above the prior N-day high with expanding volume and momentum."""
    st.markdown("**Breakout scan**")
    st.caption(
        "Find symbols closing above the prior lookback high with expanding volume. "
        "Stage 1 detects the breakout; Stage 2 filters by price/RSI/volume; Stage 3 refines; "
        "Stage 4 verifies reports and keeps only Going Up in favorites."
    )

    if not alpha_vantage_provider.is_configured():
        st.error("Alpha Vantage API key is required for live scans. Mock data is not used here.")
        return

    _render_universe_manager()

    scan_symbols = _resolve_scan_universe()
    if not scan_symbols:
        return

    st.markdown("#### Scan settings")
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        rsi_period = st.number_input("RSI period", min_value=2, max_value=50, value=9, step=1, key="breakout_rsi_period")
        breakout_lookback = st.number_input(
            "Prior high lookback (days)",
            min_value=10,
            max_value=60,
            value=20,
            step=1,
            key="breakout_lookback",
        )
    with col2:
        min_volume_multiple = st.number_input(
            "Minimum volume vs 20D avg",
            min_value=1.0,
            max_value=5.0,
            value=1.5,
            step=0.1,
            key="breakout_min_volume_multiple",
        )
        require_above_mas = st.checkbox(
            "Require price above MA20 and MA40",
            value=True,
            key="breakout_require_above_mas",
        )
    with col3:
        rsi_min = st.number_input(
            "Preferred RSI min",
            min_value=40.0,
            max_value=80.0,
            value=55.0,
            step=1.0,
            key="breakout_rsi_min",
        )
        rsi_max = st.number_input(
            "Preferred RSI max",
            min_value=50.0,
            max_value=90.0,
            value=75.0,
            step=1.0,
            key="breakout_rsi_max",
        )
    with col4:
        pause_every = st.number_input(
            "Pause after this many symbols",
            min_value=25,
            max_value=1000,
            value=250,
            step=25,
            key="breakout_pause_every",
        )
        pause_seconds = st.number_input(
            "Pause duration in seconds",
            min_value=0,
            max_value=600,
            value=0,
            step=5,
            key="breakout_pause_seconds",
        )

    scan_config = BreakoutScanConfig(
        rsi_period=int(rsi_period),
        breakout_lookback=int(breakout_lookback),
        min_volume_multiple=float(min_volume_multiple),
        rsi_min=float(rsi_min),
        rsi_max=float(rsi_max),
        require_above_mas=require_above_mas,
    )

    st.caption(
        f"Ready to scan **{len(scan_symbols)}** symbols. "
        "Each symbol uses daily OHLC to test a close above the prior lookback high, volume expansion, and MA structure."
    )
    st.caption(
        f"Estimated breakout scan time: about {_format_scan_duration(_estimate_scan_seconds(len(scan_symbols), seconds_per_symbol=0.9))}."
    )

    if st.button("Run Breakout Scan", type="primary", key="breakout_run_scan"):
        clock = _GoingUpScanClock(label="Breakout")
        started = time.perf_counter()
        results, unavailable = _scan_universe_for_breakouts(
            scan_symbols,
            scan_config,
            pause_every=int(pause_every),
            pause_seconds=int(pause_seconds),
            clock=clock,
        )
        clock.finish(time.perf_counter() - started)
        st.session_state.breakout_scan_results = results
        st.session_state.breakout_scan_unavailable = unavailable
        st.session_state.pop("breakout_refined_results", None)
        st.session_state.pop("breakout_going_up_results", None)
        if not results.empty:
            BREAKOUT_SCAN_RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
            results.to_csv(BREAKOUT_SCAN_RESULTS_FILE, index=False)
        elapsed = results.attrs.get("elapsed_seconds", 0)
        st.success(
            f"Found {len(results)} breakout matches out of {len(scan_symbols)} symbols in {_format_scan_duration(elapsed)}."
        )
        if not results.empty:
            st.caption(f"Saved breakout scan to `{BREAKOUT_SCAN_RESULTS_FILE}`.")

    results = st.session_state.get("breakout_scan_results")
    unavailable = st.session_state.get("breakout_scan_unavailable", pd.DataFrame())
    if results is None or results.empty:
        _render_unavailable_symbols(unavailable)
        st.info("Run the breakout scan to populate matches.")
        return

    _render_breakout_results(results)
    _render_unavailable_symbols(unavailable)


def _scan_universe_for_breakouts(
    symbols: list[str],
    config: BreakoutScanConfig,
    pause_every: int,
    pause_seconds: int,
    clock: _GoingUpScanClock | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Scan the symbol universe for breakout setups."""
    rows = []
    unavailable_rows = []
    started_at = time.perf_counter()
    total = max(len(symbols), 1)

    for index, symbol in enumerate(symbols):
        _tick_scan_clock(
            clock,
            done=index + 1,
            total=total,
            phase="Scanning breakouts",
            detail=(
                f"Checking {symbol} ({index + 1}/{len(symbols)}) · "
                f"{len(rows)} matches · {len(unavailable_rows)} unavailable"
            ),
            started_at=started_at,
        )

        try:
            history = alpha_vantage_provider.get_price_history(
                symbol,
                periods=config.history_periods,
                timeframe="Daily",
            )
            metrics = evaluate_breakout_setup(history, config)
        except Exception as exc:  # noqa: BLE001
            unavailable_rows.append({"Symbol": symbol, "Reason": _short_unavailable_reason(str(exc))})
            continue

        if metrics is None:
            continue

        metrics["Ticker"] = symbol
        rows.append(metrics)

        if pause_every > 0 and pause_seconds > 0 and (index + 1) % pause_every == 0 and index + 1 < len(symbols):
            _tick_scan_clock(
                clock,
                done=index + 1,
                total=total,
                phase="Paused",
                detail=f"Paused after {index + 1} symbols for {pause_seconds} seconds to respect Alpha Vantage limits.",
                started_at=started_at,
                extra_remaining=float(pause_seconds),
            )
            time.sleep(pause_seconds)

    if not rows:
        frame = pd.DataFrame(rows)
    else:
        frame = (
            pd.DataFrame(rows)
            .sort_values(
                ["Total Score", "Volume Multiple", "Distance Above Resistance %"],
                ascending=[False, False, False],
            )
            .reset_index(drop=True)
        )
    frame.attrs["elapsed_seconds"] = time.perf_counter() - started_at
    return frame, pd.DataFrame(unavailable_rows)


def _render_breakout_results(results: pd.DataFrame) -> None:
    """Render breakout filters, refinement scoring, and Going Up verification."""
    st.markdown("#### Stage 2 — Filter by price, RSI, and volume")
    price_min = float(results["Price"].min())
    price_max = float(results["Price"].max())
    slider_max = price_max if price_max > price_min else price_min + 1.0
    rsi_min = float(results["RSI"].min())
    rsi_max = float(results["RSI"].max())
    setup_types = sorted(results["Setup Type"].dropna().unique().tolist())

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        price_range = st.slider(
            "Price range",
            min_value=price_min,
            max_value=slider_max,
            value=(price_min, slider_max),
            step=1.0,
            key="breakout_price_range",
        )
    with col2:
        rsi_range = st.slider(
            "RSI range",
            min_value=max(0.0, rsi_min),
            max_value=min(100.0, max(rsi_max, rsi_min + 1)),
            value=(max(0.0, rsi_min), min(100.0, max(rsi_max, rsi_min + 1))),
            step=1.0,
            key="breakout_rsi_range",
        )
    with col3:
        min_volume = st.number_input(
            "Minimum latest volume",
            min_value=0,
            value=0,
            step=100_000,
            key="breakout_min_volume",
        )
    with col4:
        min_volume_multiple = st.number_input(
            "Minimum volume multiple",
            min_value=1.0,
            max_value=5.0,
            value=1.5,
            step=0.1,
            key="breakout_filter_volume_multiple",
        )

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        min_pattern_score = st.slider(
            "Minimum pattern score",
            min_value=0,
            max_value=65,
            value=40,
            step=5,
            key="breakout_min_pattern_score",
        )
    with col2:
        setup_filter = st.multiselect(
            "Setup type",
            options=setup_types,
            default=setup_types,
            key="breakout_setup_filter",
        )
    with col3:
        above_mas_only = st.checkbox("Above MAs only", value=False, key="breakout_above_mas_only")
    with col4:
        rsi_band_only = st.checkbox("RSI in breakout band only", value=False, key="breakout_rsi_band_only")

    filtered = results[
        (results["Price"].between(price_range[0], price_range[1]))
        & (results["RSI"].between(rsi_range[0], rsi_range[1]))
        & (results["Volume"] >= min_volume)
        & (results["Volume Multiple"] >= min_volume_multiple)
        & (results["Pattern Score"] >= min_pattern_score)
    ]
    if setup_filter:
        filtered = filtered[filtered["Setup Type"].isin(setup_filter)]
    if above_mas_only:
        filtered = filtered[filtered["Above MAs"]]
    if rsi_band_only:
        filtered = filtered[filtered["RSI In Breakout Band"]]

    filtered = filtered.reset_index(drop=True)
    if filtered.empty:
        st.warning("No symbols match the current filters.")
        return

    st.caption(f"Showing {len(filtered)} of {len(results)} breakout matches.")

    st.markdown("#### Stage 3 — Refine with MACD, ADX, and RSI")
    refine_col1, refine_col2, refine_col3 = st.columns(3)
    with refine_col1:
        refinement_rsi_min = st.number_input(
            "Refinement RSI min",
            min_value=0.0,
            max_value=100.0,
            value=55.0,
            step=1.0,
            key="breakout_refine_rsi_min",
        )
    with refine_col2:
        refinement_rsi_max = st.number_input(
            "Refinement RSI max",
            min_value=0.0,
            max_value=100.0,
            value=80.0,
            step=1.0,
            key="breakout_refine_rsi_max",
        )
    with refine_col3:
        min_total_score = st.slider(
            "Minimum total score after refinement",
            min_value=0,
            max_value=100,
            value=70,
            step=5,
            key="breakout_min_total_score",
        )

    refine_config = BreakoutScanConfig(
        refinement_rsi_min=float(refinement_rsi_min),
        refinement_rsi_max=float(refinement_rsi_max),
    )

    st.caption(
        f"Estimated refinement time: about {_format_scan_duration(_estimate_scan_seconds(len(filtered), seconds_per_symbol=1.2))}."
    )
    if st.button("Refine & Score Filtered Shortlist", type="primary", key="breakout_refine_score"):
        clock = _GoingUpScanClock(label="Breakout refinement")
        started = time.perf_counter()
        st.session_state.breakout_refined_results = _score_breakout_refinements(
            filtered,
            refine_config,
            clock=clock,
        )
        clock.finish(time.perf_counter() - started)
        st.session_state.pop("breakout_going_up_results", None)

    display_source = st.session_state.get("breakout_refined_results")
    if display_source is not None and not display_source.empty:
        display_frame = display_source[display_source["Total Score"] >= min_total_score].reset_index(drop=True)
        st.caption(
            "Refinement adds up to 40 points: MACD positive turn (15), ADX rising (15), RSI momentum zone (10)."
        )
    else:
        display_frame = filtered
        st.info(
            "Run Stage 3 refinement to add MACD, ADX, and RSI scoring, "
            "or verify Going Up on the filtered shortlist directly."
        )

    if display_frame.empty:
        st.warning("No symbols remain after the total-score threshold.")
        return

    display = display_frame.copy()
    for column in ("Above MAs", "RSI In Breakout Band", "MACD Positive Turn", "ADX Rising", "RSI Momentum Zone"):
        if column in display.columns and display[column].dtype == bool:
            display[column] = display[column].map({True: "Yes", False: "No"})

    st.dataframe(
        display,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Price": st.column_config.NumberColumn("Price", format="$%.2f"),
            "Change %": st.column_config.NumberColumn("Change %", format="%.2f%%"),
            "Volume": st.column_config.NumberColumn("Volume", format="%d"),
            "Avg Volume 20D": st.column_config.NumberColumn("Avg Volume 20D", format="%d"),
            "Volume Multiple": st.column_config.NumberColumn("Volume Multiple", format="%.2f"),
            "RSI": st.column_config.NumberColumn("RSI", format="%.2f"),
            "MA20": st.column_config.NumberColumn("MA20", format="$%.2f"),
            "MA40": st.column_config.NumberColumn("MA40", format="$%.2f"),
            "Resistance": st.column_config.NumberColumn("Resistance", format="$%.2f"),
            "Distance Above Resistance %": st.column_config.NumberColumn(
                "Distance Above Resistance %",
                format="%.2f%%",
            ),
            "Pattern Score": st.column_config.NumberColumn("Pattern Score", format="%d"),
            "Refinement Score": st.column_config.NumberColumn("Refinement Score", format="%d"),
            "Total Score": st.column_config.NumberColumn("Total Score", format="%d"),
            "MACD": st.column_config.NumberColumn("MACD", format="%.4f"),
            "MACD Signal": st.column_config.NumberColumn("MACD Signal", format="%.4f"),
            "MACD Hist": st.column_config.NumberColumn("MACD Hist", format="%.4f"),
            "ADX": st.column_config.NumberColumn("ADX", format="%.2f"),
        },
    )

    _render_going_up_verification(
        display_frame,
        key_prefix="breakout",
        stage_label="Stage 4",
    )


def _score_breakout_refinements(
    filtered: pd.DataFrame,
    config: BreakoutScanConfig,
    clock: _GoingUpScanClock | None = None,
) -> pd.DataFrame:
    """Score filtered breakout matches with MACD, ADX, and RSI refinement."""
    rows = []
    started_at = time.perf_counter()
    total = max(len(filtered), 1)

    for index, row in filtered.reset_index(drop=True).iterrows():
        symbol = row["Ticker"]
        _tick_scan_clock(
            clock,
            done=int(index) + 1,
            total=total,
            phase="Refining breakouts",
            detail=f"Refining {symbol} ({int(index) + 1}/{len(filtered)})",
            started_at=started_at,
        )

        try:
            history = alpha_vantage_provider.get_price_history(
                symbol,
                periods=config.history_periods,
                timeframe="Daily",
            )
            refined = score_breakout_refinement(history, row.to_dict(), config)
        except Exception as exc:  # noqa: BLE001
            refined = {
                **row.to_dict(),
                "Refinement Score": 0,
                "Total Score": int(row.get("Pattern Score", 0) or 0),
                "MACD Positive Turn": False,
                "ADX Rising": False,
                "RSI Momentum Zone": False,
                "Stage 3 Notes": _short_unavailable_reason(str(exc)),
            }
        rows.append(refined)

    if not rows:
        return pd.DataFrame(rows)
    return (
        pd.DataFrame(rows)
        .sort_values(
            ["Total Score", "Volume Multiple", "Distance Above Resistance %"],
            ascending=[False, False, False],
        )
        .reset_index(drop=True)
    )


def _pullback_scan() -> None:
    """Scan for bullish pullbacks into the 20/40 MA zone with support and hammer confirmation."""
    st.markdown("**Pullback scan**")
    st.caption(
        "Find uptrend pullbacks into the 20/40 MA zone or sideways names retesting support. "
        "Stage 1 detects the pattern; Stage 2 filters by price/RSI/volume; Stage 3 refines; "
        "Stage 4 verifies reports and keeps only Going Up in favorites."
    )

    if not alpha_vantage_provider.is_configured():
        st.error("Alpha Vantage API key is required for live scans. Mock data is not used here.")
        return

    _render_universe_manager()

    scan_symbols = _resolve_scan_universe()
    if not scan_symbols:
        return

    st.markdown("#### Scan settings")
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        rsi_period = st.number_input("RSI period", min_value=2, max_value=50, value=9, step=1, key="pullback_rsi_period")
        min_red_candles = st.number_input(
            "Minimum recent red candles",
            min_value=1,
            max_value=10,
            value=3,
            step=1,
            key="pullback_min_reds",
        )
    with col2:
        ma_proximity_pct = st.number_input(
            "MA20 proximity %",
            min_value=0.5,
            max_value=8.0,
            value=2.5,
            step=0.5,
            help="How close price must be to the 20 MA, or inside the 20/40 MA pullback zone.",
            key="pullback_ma_proximity",
        )
        min_prior_rsi = st.number_input(
            "Prior RSI high threshold",
            min_value=45.0,
            max_value=85.0,
            value=55.0,
            step=1.0,
            key="pullback_min_prior_rsi",
        )
    with col3:
        support_proximity_pct = st.number_input(
            "Support proximity %",
            min_value=1.0,
            max_value=10.0,
            value=4.0,
            step=0.5,
            key="pullback_support_proximity",
        )
        red_candle_lookback = st.number_input(
            "Red-candle lookback (days)",
            min_value=3,
            max_value=15,
            value=8,
            step=1,
            key="pullback_red_lookback",
        )
    with col4:
        include_sideways = st.checkbox(
            "Include sideways support setups",
            value=True,
            help="Also scan range-bound stocks sitting near support, even without a rising 20/40 MA trend.",
            key="pullback_include_sideways",
        )
        pause_every = st.number_input(
            "Pause after this many symbols",
            min_value=25,
            max_value=1000,
            value=250,
            step=25,
            key="pullback_pause_every",
        )
        pause_seconds = st.number_input(
            "Pause duration in seconds",
            min_value=0,
            max_value=600,
            value=0,
            step=5,
            key="pullback_pause_seconds",
        )

    scan_config = PullbackScanConfig(
        rsi_period=int(rsi_period),
        min_red_candles=int(min_red_candles),
        ma_proximity_pct=float(ma_proximity_pct),
        min_prior_rsi=float(min_prior_rsi),
        support_proximity_pct=float(support_proximity_pct),
        red_candle_lookback=int(red_candle_lookback),
        include_sideways_support=include_sideways,
    )

    st.caption(
        f"Ready to scan **{len(scan_symbols)}** symbols. "
        "Each symbol uses daily OHLC history to test trend, MA pullback, red candles, support, and hammer shape."
    )
    st.caption(
        f"Estimated pullback scan time: about {_format_scan_duration(_estimate_scan_seconds(len(scan_symbols), seconds_per_symbol=0.9))}."
    )

    if st.button("Run Pullback Scan", type="primary", key="pullback_run_scan"):
        clock = _GoingUpScanClock(label="Pullback")
        started = time.perf_counter()
        results, unavailable = _scan_universe_for_pullbacks(
            scan_symbols,
            scan_config,
            pause_every=int(pause_every),
            pause_seconds=int(pause_seconds),
            clock=clock,
        )
        clock.finish(time.perf_counter() - started)
        st.session_state.pullback_scan_results = results
        st.session_state.pullback_scan_unavailable = unavailable
        st.session_state.pop("pullback_refined_results", None)
        st.session_state.pop("pullback_going_up_results", None)
        if not results.empty:
            PULLBACK_SCAN_RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
            results.to_csv(PULLBACK_SCAN_RESULTS_FILE, index=False)
        elapsed = results.attrs.get("elapsed_seconds", 0)
        st.success(
            f"Found {len(results)} pullback matches out of {len(scan_symbols)} symbols in {_format_scan_duration(elapsed)}."
        )
        if not results.empty:
            st.caption(f"Saved pullback scan to `{PULLBACK_SCAN_RESULTS_FILE}`.")

    results = st.session_state.get("pullback_scan_results")
    unavailable = st.session_state.get("pullback_scan_unavailable", pd.DataFrame())
    if results is None or results.empty:
        _render_unavailable_symbols(unavailable)
        st.info("Run the pullback scan to populate matches.")
        return

    _render_pullback_results(results)
    _render_unavailable_symbols(unavailable)


def _scan_universe_for_pullbacks(
    symbols: list[str],
    config: PullbackScanConfig,
    pause_every: int,
    pause_seconds: int,
    clock: _GoingUpScanClock | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Scan the symbol universe for pullback setups."""
    rows = []
    unavailable_rows = []
    started_at = time.perf_counter()
    total = max(len(symbols), 1)

    for index, symbol in enumerate(symbols):
        _tick_scan_clock(
            clock,
            done=index + 1,
            total=total,
            phase="Scanning pullbacks",
            detail=(
                f"Checking {symbol} ({index + 1}/{len(symbols)}) · "
                f"{len(rows)} matches · {len(unavailable_rows)} unavailable"
            ),
            started_at=started_at,
        )

        try:
            history = alpha_vantage_provider.get_price_history(symbol, periods=config.history_periods, timeframe="Daily")
            metrics = evaluate_pullback_setup(history, config)
        except Exception as exc:  # noqa: BLE001
            unavailable_rows.append({"Symbol": symbol, "Reason": _short_unavailable_reason(str(exc))})
            continue

        if metrics is None:
            continue

        metrics["Ticker"] = symbol
        rows.append(metrics)

        if pause_every > 0 and pause_seconds > 0 and (index + 1) % pause_every == 0 and index + 1 < len(symbols):
            _tick_scan_clock(
                clock,
                done=index + 1,
                total=total,
                phase="Paused",
                detail=f"Paused after {index + 1} symbols for {pause_seconds} seconds to respect Alpha Vantage limits.",
                started_at=started_at,
                extra_remaining=float(pause_seconds),
            )
            time.sleep(pause_seconds)

    if not rows:
        frame = pd.DataFrame(rows)
    else:
        frame = (
            pd.DataFrame(rows)
            .sort_values(["Total Score", "Hammer", "Prior Support Hammers"], ascending=[False, False, False])
            .reset_index(drop=True)
        )
    frame.attrs["elapsed_seconds"] = time.perf_counter() - started_at
    return frame, pd.DataFrame(unavailable_rows)


def _render_pullback_results(results: pd.DataFrame) -> None:
    """Render pullback scan filters, refinement scoring, and ranked shortlist."""
    st.markdown("#### Stage 2 — Filter by price, RSI, and volume")
    price_min = float(results["Price"].min())
    price_max = float(results["Price"].max())
    slider_max = price_max if price_max > price_min else price_min + 1.0
    rsi_min = float(results["RSI"].min())
    rsi_max = float(results["RSI"].max())
    setup_types = sorted(results["Setup Type"].dropna().unique().tolist())

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        price_range = st.slider(
            "Price range",
            min_value=price_min,
            max_value=slider_max,
            value=(price_min, slider_max),
            step=1.0,
            key="pullback_price_range",
        )
    with col2:
        rsi_range = st.slider(
            "RSI range",
            min_value=max(0.0, rsi_min),
            max_value=min(100.0, max(rsi_max, rsi_min + 1)),
            value=(max(0.0, rsi_min), min(100.0, max(rsi_max, rsi_min + 1))),
            step=1.0,
            key="pullback_rsi_range",
        )
    with col3:
        min_volume = st.number_input(
            "Minimum latest volume",
            min_value=0,
            value=0,
            step=100_000,
            key="pullback_min_volume",
        )
    with col4:
        min_pattern_score = st.slider(
            "Minimum pattern score",
            min_value=0,
            max_value=65,
            value=40,
            step=5,
            key="pullback_min_pattern_score",
        )

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        setup_filter = st.multiselect(
            "Setup type",
            options=setup_types,
            default=setup_types,
            key="pullback_setup_filter",
        )
    with col2:
        min_prior_hammers = st.number_input(
            "Minimum prior support hammers",
            min_value=0,
            max_value=5,
            value=0,
            step=1,
            key="pullback_min_prior_hammers",
        )
    with col3:
        hammer_only = st.checkbox("Latest hammer only", value=False, key="pullback_hammer_only")
    with col4:
        support_only = st.checkbox("Near support only", value=False, key="pullback_support_only")

    col1, col2 = st.columns(2)
    with col1:
        prior_rsi_only = st.checkbox("Prior RSI was elevated only", value=False, key="pullback_prior_rsi_only")
    with col2:
        sideways_only = st.checkbox("Sideways support setups only", value=False, key="pullback_sideways_only")

    filtered = results[
        (results["Price"].between(price_range[0], price_range[1]))
        & (results["RSI"].between(rsi_range[0], rsi_range[1]))
        & (results["Volume"] >= min_volume)
        & (results["Pattern Score"] >= min_pattern_score)
    ]
    if setup_filter:
        filtered = filtered[filtered["Setup Type"].isin(setup_filter)]
    if min_prior_hammers > 0:
        filtered = filtered[filtered["Prior Support Hammers"] >= min_prior_hammers]
    if hammer_only:
        filtered = filtered[filtered["Hammer"]]
    if support_only:
        filtered = filtered[filtered["Near Support"]]
    if prior_rsi_only:
        filtered = filtered[filtered["Prior RSI High"].notna()]
    if sideways_only:
        filtered = filtered[filtered["Setup Type"].str.contains("Sideways", na=False)]

    filtered = filtered.reset_index(drop=True)
    if filtered.empty:
        st.warning("No symbols match the current filters.")
        return

    hammer_count = int(filtered["Hammer"].sum())
    prior_hammer_symbols = int((filtered["Prior Support Hammers"] > 0).sum())
    st.caption(
        f"Showing {len(filtered)} of {len(results)} pullback matches · "
        f"{hammer_count} with latest hammer · {prior_hammer_symbols} with prior support hammers."
    )

    st.markdown("#### Stage 3 — Refine with MACD, ADX, and RSI")
    refine_col1, refine_col2, refine_col3 = st.columns(3)
    with refine_col1:
        refinement_rsi_min = st.number_input(
            "Refinement RSI min",
            min_value=0.0,
            max_value=100.0,
            value=30.0,
            step=1.0,
            key="pullback_refine_rsi_min",
        )
    with refine_col2:
        refinement_rsi_max = st.number_input(
            "Refinement RSI max",
            min_value=0.0,
            max_value=100.0,
            value=58.0,
            step=1.0,
            key="pullback_refine_rsi_max",
        )
    with refine_col3:
        min_total_score = st.slider(
            "Minimum total score after refinement",
            min_value=0,
            max_value=100,
            value=70,
            step=5,
            key="pullback_min_total_score",
        )

    refine_config = PullbackScanConfig(
        refinement_rsi_min=float(refinement_rsi_min),
        refinement_rsi_max=float(refinement_rsi_max),
    )

    st.caption(
        f"Estimated refinement time: about {_format_scan_duration(_estimate_scan_seconds(len(filtered), seconds_per_symbol=1.2))}."
    )
    if st.button("Refine & Score Filtered Shortlist", type="primary", key="pullback_refine_score"):
        clock = _GoingUpScanClock(label="Pullback refinement")
        started = time.perf_counter()
        st.session_state.pullback_refined_results = _score_pullback_refinements(
            filtered,
            refine_config,
            clock=clock,
        )
        clock.finish(time.perf_counter() - started)
        st.session_state.pop("pullback_going_up_results", None)

    display_source = st.session_state.get("pullback_refined_results")
    if display_source is not None and not display_source.empty:
        display_frame = display_source[display_source["Total Score"] >= min_total_score].reset_index(drop=True)
        st.caption(
            "Refinement adds up to 40 points: MACD reversal (15), ADX rising (15), RSI in pullback zone (10)."
        )
    else:
        display_frame = filtered
        st.info(
            "Run Stage 3 refinement to add MACD, ADX, and RSI scoring, "
            "or verify Going Up on the filtered shortlist directly."
        )

    if display_frame.empty:
        st.warning("No symbols remain after the total-score threshold.")
        return

    display = display_frame.copy()
    for column in ("Hammer", "Near Support", "MACD Reversal", "ADX Rising", "RSI In Pullback Zone"):
        if column in display.columns and display[column].dtype == bool:
            display[column] = display[column].map({True: "Yes", False: "No"})

    st.dataframe(
        display,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Price": st.column_config.NumberColumn("Price", format="$%.2f"),
            "Change %": st.column_config.NumberColumn("Change %", format="%.2f%%"),
            "Volume": st.column_config.NumberColumn("Volume", format="%d"),
            "Avg Volume 20D": st.column_config.NumberColumn("Avg Volume 20D", format="%d"),
            "RSI": st.column_config.NumberColumn("RSI", format="%.2f"),
            "Prior RSI High": st.column_config.NumberColumn("Prior RSI High", format="%.2f"),
            "MA20": st.column_config.NumberColumn("MA20", format="$%.2f"),
            "MA40": st.column_config.NumberColumn("MA40", format="$%.2f"),
            "Distance to MA20 %": st.column_config.NumberColumn("Distance to MA20 %", format="%.2f%%"),
            "Support Level": st.column_config.NumberColumn("Support Level", format="$%.2f"),
            "Distance to Support %": st.column_config.NumberColumn("Distance to Support %", format="%.2f%%"),
            "Range Position %": st.column_config.NumberColumn("Range Position %", format="%.2f%%"),
            "Pattern Score": st.column_config.NumberColumn("Pattern Score", format="%d"),
            "Refinement Score": st.column_config.NumberColumn("Refinement Score", format="%d"),
            "Total Score": st.column_config.NumberColumn("Total Score", format="%d"),
            "MACD": st.column_config.NumberColumn("MACD", format="%.4f"),
            "MACD Signal": st.column_config.NumberColumn("MACD Signal", format="%.4f"),
            "MACD Hist": st.column_config.NumberColumn("MACD Hist", format="%.4f"),
            "ADX": st.column_config.NumberColumn("ADX", format="%.2f"),
        },
    )

    if hammer_count:
        st.success(
            f"{hammer_count} filtered symbol(s) show a latest hammer candle, suggesting buyers defended the pullback."
        )
    if prior_hammer_symbols:
        st.info(
            f"{prior_hammer_symbols} symbol(s) also had earlier hammer candles testing support, "
            "which can strengthen the reversal case."
        )

    _render_going_up_verification(
        display_frame,
        key_prefix="pullback",
        stage_label="Stage 4",
    )


def _score_pullback_refinements(
    filtered: pd.DataFrame,
    config: PullbackScanConfig,
    clock: _GoingUpScanClock | None = None,
) -> pd.DataFrame:
    """Score filtered pullback matches with MACD, ADX, and RSI refinement."""
    rows = []
    started_at = time.perf_counter()
    total = max(len(filtered), 1)

    for index, row in filtered.reset_index(drop=True).iterrows():
        symbol = row["Ticker"]
        _tick_scan_clock(
            clock,
            done=int(index) + 1,
            total=total,
            phase="Refining pullbacks",
            detail=f"Refining {symbol} ({int(index) + 1}/{len(filtered)})",
            started_at=started_at,
        )

        try:
            history = alpha_vantage_provider.get_price_history(symbol, periods=config.history_periods, timeframe="Daily")
            refined = score_pullback_refinement(history, row.to_dict(), config)
        except Exception as exc:  # noqa: BLE001
            refined = {
                **row.to_dict(),
                "Refinement Score": 0,
                "Total Score": int(row.get("Pattern Score", 0) or 0),
                "MACD Reversal": False,
                "ADX Rising": False,
                "RSI In Pullback Zone": False,
                "Stage 3 Notes": _short_unavailable_reason(str(exc)),
            }
        rows.append(refined)

    if not rows:
        return pd.DataFrame(rows)
    return (
        pd.DataFrame(rows)
        .sort_values(["Total Score", "Hammer", "Prior Support Hammers"], ascending=[False, False, False])
        .reset_index(drop=True)
    )


def _volume_surge_scan() -> None:
    """Placeholder for unusual-volume scans."""
    st.markdown("**Volume surge scan**")
    st.caption("Find symbols with abnormal volume that may signal institutional participation.")
    st.info(
        "Planned criteria: today's volume at least 2x the 20-day average, "
        "price change above a minimum threshold, and liquidity filter for tradable names."
    )
    st.markdown(
        """
**Planned workflow (same final gate as other scans)**

1. Compare latest volume to the 20-day average.
2. Filter by **price**, **RSI**, and **volume**.
3. Rank by volume ratio and price change together.
4. Verify technical / fundamental / options reports and keep **only Going Up** symbols in favorites.
"""
    )
    st.warning("Volume surge scan is not live yet. Use Bottom Phising or Pullback scan for the full filter + Going Up workflow.")


def _render_going_up_verification(
    shortlist: pd.DataFrame,
    *,
    key_prefix: str,
    stage_label: str = "Final stage",
) -> None:
    """Verify filtered symbols with combined reports and keep only Going Up in favorites."""
    st.markdown(f"#### {stage_label} — Verify reports and keep only Going Up")
    st.caption(
        "Runs the same technical + fundamental + options wrap-up used in Reports. "
        f"Favorites are replaced with symbols whose overall opinion is **{GOING_UP}**."
    )

    if shortlist is None or shortlist.empty or "Ticker" not in shortlist.columns:
        st.info("No filtered shortlist is available for report verification.")
        return

    symbols = [str(symbol).upper() for symbol in shortlist["Ticker"].tolist() if str(symbol).strip()]
    symbols = list(dict.fromkeys(symbols))
    if not symbols:
        st.info("No tickers remain in the filtered shortlist.")
        return

    st.caption(f"Ready to verify **{len(symbols)}** filtered symbol(s).")
    st.caption(
        f"Estimated report verification time: about {_format_scan_duration(_estimate_scan_seconds(len(symbols), seconds_per_symbol=8.0))}."
    )
    result_key = f"{key_prefix}_going_up_results"
    if st.button(
        f"Verify reports and keep Going Up only ({len(symbols)})",
        type="primary",
        key=f"{key_prefix}_verify_going_up",
    ):
        clock = _GoingUpScanClock(label="Going Up verification")
        started_at = time.perf_counter()
        rows = []
        going_up: list[str] = []
        for index, symbol in enumerate(symbols):
            _tick_scan_clock(
                clock,
                done=index + 1,
                total=max(len(symbols), 1),
                phase="Verifying reports",
                detail=f"Verifying {symbol} ({index + 1}/{len(symbols)})",
                started_at=started_at,
            )
            batch_rows, batch_going_up = verify_going_up_symbols([symbol])
            rows.extend(batch_rows)
            going_up.extend(batch_going_up)
        clock.finish(time.perf_counter() - started_at)

        results = pd.DataFrame(rows)
        if not results.empty:
            direction_rank = {
                GOING_UP: 0,
                "Sideways": 1,
                "Going down": 2,
                "Unavailable": 3,
            }
            results["_rank"] = results["Direction"].map(direction_rank).fillna(9)
            results = results.sort_values(["_rank", "Score"], ascending=[True, False]).drop(columns=["_rank"])
            results = results.reset_index(drop=True)

        st.session_state[result_key] = {
            "results": results,
            "going_up": going_up,
        }
        st.session_state.watchlist = save_favorite_symbols(going_up)
        if going_up:
            st.success(
                f"Kept **{len(going_up)}** Going Up symbol(s) in favorites: {', '.join(going_up)}."
            )
        else:
            st.warning(
                "No filtered symbols have an overall report opinion of Going Up. "
                "Favorites were cleared for this verification pass."
            )

    payload = st.session_state.get(result_key)
    if not isinstance(payload, dict):
        return

    results = payload.get("results")
    going_up = payload.get("going_up", [])
    if results is None or getattr(results, "empty", True):
        return

    st.dataframe(
        results,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Score": st.column_config.NumberColumn("Score", format="%+.1f"),
        },
    )
    if going_up:
        st.caption(f"Current favorites after verification: {', '.join(going_up)}")
    else:
        st.caption("Current favorites after verification: none (no Going Up matches).")


def _render_universe_manager() -> None:
    """Manage the saved stock universe used by scanners."""
    status = universe_file_status()
    import_message = st.session_state.pop("scan_universe_import_message", None)
    with st.expander("Symbol CSV file", expanded=True):
        if import_message:
            st.success(import_message)
        if status["exists"]:
            st.success(f"Loaded **{status['count']:,}** symbols from `{status['path']}`.")
            if status.get("parse_method") == "lenient_text":
                st.info(
                    "The symbol file was read in lenient mode because it is not a strict one-column CSV. "
                    "Use **Rewrite as clean CSV** to save one symbol per row."
                )
                if st.button("Rewrite as clean CSV", key="scan_rewrite_universe_csv"):
                    cleaned = save_stock_universe(load_stock_universe())
                    st.session_state.scan_universe_import_message = (
                        f"Saved {len(cleaned):,} symbols in clean CSV format."
                    )
                    st.rerun()
        else:
            st.warning(f"No symbol file found yet. Add or upload a CSV at `{status['path']}`.")

        uploaded = st.file_uploader(
            "Upload symbol CSV",
            type=["csv"],
            help=(
                "Prefer a CSV with a Symbol or Ticker column (Nasdaq/Yahoo style). "
                "The Name/company column is ignored. One-column symbol lists also work."
            ),
            key="scan_universe_upload",
        )
        if uploaded is not None:
            # Streamlit keeps the uploaded file across reruns. Import only once per unique upload
            # or the page will flicker in an endless import → rerun loop.
            upload_id = (uploaded.name, int(uploaded.size), uploaded.getvalue()[:64])
            if st.session_state.get("scan_universe_upload_id") != upload_id:
                try:
                    imported = import_stock_universe_csv(uploaded.getvalue())
                    st.session_state.scan_universe_upload_id = upload_id
                    st.session_state.scan_universe_import_message = (
                        f"Imported {len(imported):,} symbols from `{uploaded.name}` and saved a clean CSV."
                    )
                    _clear_scan_results_after_universe_change()
                    st.rerun()
                except Exception as exc:  # noqa: BLE001
                    st.error(f"CSV import failed: {exc}")

        preview = load_stock_universe().head(20)
        if not preview.empty:
            st.markdown("**Symbol file preview (first 20 rows)**")
            st.dataframe(preview, use_container_width=True, hide_index=True)


def _clear_scan_results_after_universe_change() -> None:
    """Drop cached scan shortlists so they cannot mix with a newly imported universe."""
    for key in (
        "going_up_scan_results",
        "going_up_scan_unavailable",
        "going_up_going_up_results",
        "going_up_last_run",
        "going_down_scan_results",
        "going_down_scan_unavailable",
        "going_down_last_run",
        "breakout_scan_results",
        "breakout_scan_unavailable",
        "breakout_refined_results",
        "breakout_going_up_results",
        "pullback_scan_results",
        "pullback_scan_unavailable",
        "pullback_refined_results",
        "pullback_going_up_results",
        "rsi_all_results",
        "rsi_candidate_results",
        "rsi_screener_unavailable",
        "rsi_screener_results",
        "rsi_favorite_detail_unavailable",
        "rsi_stage3_scores",
        "scan_bottom_going_up_results",
    ):
        st.session_state.pop(key, None)


def _resolve_scan_universe() -> list[str]:
    """Resolve all symbols from the local CSV file."""
    universe_status = universe_file_status()
    if not universe_status["exists"]:
        st.warning("Add symbols to the CSV file or upload one before running the scan.")
        return []

    symbols = get_stock_universe_symbols()
    if not symbols:
        st.warning("The symbol CSV is empty.")
    return symbols


def _render_screener_results(screener: pd.DataFrame) -> None:
    """Render post-scan filters, scoring, and Going Up report verification."""
    st.markdown("#### Stage 2 filters — Price, RSI, and volume")
    price_min = float(screener["Price"].min())
    price_max = float(screener["Price"].max())
    slider_max = price_max if price_max > price_min else price_min + 1.0

    col1, col2, col3 = st.columns(3)
    with col1:
        price_range = st.slider(
            "Price range",
            min_value=price_min,
            max_value=slider_max,
            value=(price_min, slider_max),
            step=1.0,
            key="scan_bottom_price_range",
        )
    with col2:
        min_volume = st.number_input(
            "Minimum volume",
            min_value=0,
            value=0,
            step=100_000,
            key="scan_bottom_min_volume",
        )
    with col3:
        max_rsi = st.slider(
            "Maximum RSI",
            min_value=0.0,
            max_value=100.0,
            value=100.0,
            step=1.0,
            key="scan_bottom_max_rsi",
        )

    sector_options = sorted(sector for sector in screener["Sector"].dropna().unique() if sector and sector != "Unknown")
    market_options = sorted(market for market in screener["Market"].dropna().unique() if market and market != "Unknown")
    sector_filter = st.multiselect(
        "Sector filter",
        options=sector_options,
        default=sector_options,
        help="Sector is filled when Alpha Vantage company overview is available for the scanned symbol.",
        key="scan_bottom_sector_filter",
    )
    market_filter = st.multiselect(
        "Market filter",
        options=market_options,
        default=market_options,
        key="scan_bottom_market_filter",
    )

    sector_mask = screener["Sector"].isin(sector_filter) if sector_filter else True
    market_mask = screener["Market"].isin(market_filter) if market_filter else True
    filtered = screener[
        (screener["Price"].between(price_range[0], price_range[1]))
        & (screener["Volume"] >= min_volume)
        & (screener["RSI"] <= max_rsi)
        & sector_mask
        & market_mask
    ].sort_values("RSI", ascending=True)

    selected = filtered.head(20).reset_index(drop=True)
    st.caption(
        f"Scanned {len(screener)} symbols with live data · "
        f"Showing {len(selected)} of {len(filtered)} matches, sorted by lowest RSI first."
    )
    st.dataframe(
        selected,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Price": st.column_config.NumberColumn("Price", format="$%.2f"),
            "Change %": st.column_config.NumberColumn("Change %", format="%.2f%%"),
            "Volume": st.column_config.NumberColumn("Volume", format="%d"),
            "RSI": st.column_config.NumberColumn("RSI", format="%.2f"),
        },
    )

    st.markdown("#### Stage 3 — Score filtered shortlist")
    st.caption(
        "Scores the current Stage 2 filtered symbols out of 60: "
        "20 for RSI within the selected filter, 20 for MACD bullish below zero, "
        "and 20 for rising ADX."
    )
    if filtered.empty:
        st.info("Adjust Stage 2 filters until at least one symbol remains before scoring.")
        return

    st.caption(
        f"Estimated scoring time: about {_format_scan_duration(_estimate_scan_seconds(len(filtered), seconds_per_symbol=1.2))}."
    )
    if st.button("Score Current Filtered Shortlist", key="scan_bottom_run_stage3"):
        clock = _GoingUpScanClock(label="Bottom Phishing scoring")
        started = time.perf_counter()
        st.session_state.rsi_stage3_scores = _score_stage3_candidates(
            filtered.reset_index(drop=True),
            max_rsi=float(max_rsi),
            clock=clock,
        )
        clock.finish(time.perf_counter() - started)
        st.session_state.pop("scan_bottom_going_up_results", None)

    scored = st.session_state.get("rsi_stage3_scores")
    if scored is not None and not scored.empty:
        st.caption(f"Stage 3 scored {len(scored)} symbols, sorted by highest score first.")
        st.dataframe(
            scored,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Score": st.column_config.NumberColumn("Score", format="%d"),
                "Price": st.column_config.NumberColumn("Price", format="$%.2f"),
                "Change %": st.column_config.NumberColumn("Change %", format="%.2f%%"),
                "Volume": st.column_config.NumberColumn("Volume", format="%d"),
                "RSI": st.column_config.NumberColumn("RSI", format="%.2f"),
                "ADX": st.column_config.NumberColumn("ADX", format="%.2f"),
                "MACD": st.column_config.NumberColumn("MACD", format="%.4f"),
                "MACD Signal": st.column_config.NumberColumn("MACD Signal", format="%.4f"),
                "MACD Hist": st.column_config.NumberColumn("MACD Hist", format="%.4f"),
            },
        )
        verification_source = scored
    else:
        verification_source = selected
        st.info("Optional: run Stage 3 scoring before the Going Up report check, or verify the current filtered shortlist directly.")

    _render_going_up_verification(
        verification_source,
        key_prefix="scan_bottom",
        stage_label="Stage 4",
    )


def _scan_csv_for_rsi_candidates(
    symbols: list[str],
    rsi_limit: float,
    time_period: int,
    pause_every: int,
    pause_seconds: int,
    clock: _GoingUpScanClock | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Scan CSV symbols using only Alpha Vantage RSI and return favorites candidates."""
    rows = []
    all_rows = []
    unavailable_rows = []
    started_at = time.perf_counter()
    total = max(len(symbols), 1)

    for index, symbol in enumerate(symbols):
        _tick_scan_clock(
            clock,
            done=index + 1,
            total=total,
            phase="Scanning RSI",
            detail=(
                f"Checking RSI for {symbol} ({index + 1}/{len(symbols)}) · "
                f"{len(all_rows)} valid · {len(unavailable_rows)} unavailable"
            ),
            started_at=started_at,
        )
        try:
            latest_rsi = alpha_vantage_provider.get_latest_rsi(symbol, time_period=time_period)
        except Exception as exc:  # noqa: BLE001 - skip unavailable symbols in screeners
            unavailable_rows.append(
                {
                    "Symbol": symbol,
                    "Reason": _short_unavailable_reason(str(exc)),
                }
            )
            continue

        rsi_value = float(latest_rsi["rsi"])
        rsi_date = latest_rsi["date"]
        all_rows.append(
            {
                "date": rsi_date,
                "RSI Daily": round(rsi_value, 1),
                "Symbol": symbol,
            }
        )
        if rsi_value <= rsi_limit:
            rows.append(
                {
                    "Ticker": symbol,
                    "Date": rsi_date,
                    "RSI": round(rsi_value, 1),
                    "Source": "Daily OHLC RSI",
                }
            )

        if pause_every > 0 and pause_seconds > 0 and (index + 1) % pause_every == 0 and index + 1 < len(symbols):
            _tick_scan_clock(
                clock,
                done=index + 1,
                total=total,
                phase="Paused",
                detail=f"Paused after {index + 1} symbols for {pause_seconds} seconds to respect Alpha Vantage limits.",
                started_at=started_at,
                extra_remaining=float(pause_seconds),
            )
            time.sleep(pause_seconds)

    candidates = pd.DataFrame(rows).sort_values("RSI", ascending=True) if rows else pd.DataFrame(rows)
    all_rsi = pd.DataFrame(all_rows).sort_values("RSI Daily", ascending=True).reset_index(drop=True) if all_rows else pd.DataFrame(all_rows)
    all_rsi.attrs["elapsed_seconds"] = time.perf_counter() - started_at
    return candidates, pd.DataFrame(unavailable_rows), all_rsi


def _score_stage3_candidates(
    candidates: pd.DataFrame,
    max_rsi: float,
    clock: _GoingUpScanClock | None = None,
) -> pd.DataFrame:
    """Score filtered favorites with RSI, MACD, and ADX signals."""
    rows = []
    unique_candidates = candidates.drop_duplicates(subset=["Ticker"]).reset_index(drop=True)
    started_at = time.perf_counter()
    total = max(len(unique_candidates), 1)

    for index, row in unique_candidates.iterrows():
        symbol = row["Ticker"]
        _tick_scan_clock(
            clock,
            done=int(index) + 1,
            total=total,
            phase="Scoring shortlist",
            detail=f"Scoring {symbol} ({int(index) + 1}/{len(unique_candidates)})",
            started_at=started_at,
        )

        notes = []
        rsi_value = float(row["RSI"])
        rsi_pass = rsi_value <= max_rsi
        macd_signal = False
        adx_rising = False
        macd_latest = pd.Series(dtype="float64")
        adx_latest = pd.Series(dtype="float64")

        try:
            history = alpha_vantage_provider.get_price_history(symbol, periods=60, timeframe="Daily").sort_values("Date")
            macd_history = alpha_vantage_provider.macd_from_history(history, days=5)
            macd_latest = macd_history.iloc[-1]
            macd_signal = _has_macd_oversold_signal(macd_history)
            adx_history = alpha_vantage_provider.adx_from_history(history, days=5)
            adx_latest = adx_history.iloc[-1]
            adx_rising = _is_adx_rising(adx_history)
        except Exception as exc:  # noqa: BLE001 - show partial scores instead of dropping symbols
            notes.append(f"Indicators unavailable: {_short_unavailable_reason(str(exc))}")

        rsi_score = 20 if rsi_pass else 0
        macd_score = 20 if macd_signal else 0
        adx_score = 20 if adx_rising else 0
        rows.append(
            {
                **row.to_dict(),
                "Score": rsi_score + macd_score + adx_score,
                "RSI Score": rsi_score,
                "MACD Score": macd_score,
                "ADX Score": adx_score,
                "RSI Filter Match": rsi_pass,
                "MACD Oversold Signal": macd_signal,
                "ADX Rising": adx_rising,
                "MACD": _optional_round(macd_latest.get("MACD")),
                "MACD Signal": _optional_round(macd_latest.get("MACD Signal")),
                "MACD Hist": _optional_round(macd_latest.get("MACD Hist")),
                "ADX": _optional_round(adx_latest.get("ADX")),
                "Stage 3 Notes": "; ".join(notes) if notes else "",
            }
        )

    if not rows:
        return pd.DataFrame(rows)
    return (
        pd.DataFrame(rows)
        .sort_values(["Score", "RSI"], ascending=[False, True])
        .reset_index(drop=True)
    )


def _has_macd_oversold_signal(macd_history: pd.DataFrame) -> bool:
    """Treat bullish MACD momentum below zero as an oversold reversal signal."""
    if macd_history.empty:
        return False

    latest = macd_history.iloc[-1]
    macd_value = float(latest["MACD"])
    signal_value = float(latest["MACD Signal"])
    hist_value = float(latest["MACD Hist"])
    return macd_value < 0 and macd_value > signal_value and hist_value > 0


def _is_adx_rising(adx_history: pd.DataFrame) -> bool:
    """Return True when the latest ADX is above the prior ADX value."""
    if len(adx_history) < 2:
        return False

    latest_adx = float(adx_history["ADX"].iloc[-1])
    previous_adx = float(adx_history["ADX"].iloc[-2])
    return latest_adx > previous_adx


def _optional_round(value: object, digits: int = 4) -> float | None:
    """Round numeric indicator values while preserving unavailable values."""
    if value is None or pd.isna(value):
        return None
    return round(float(value), digits)


def _load_favorite_details(
    symbols: list[str],
    time_period: int,
    clock: _GoingUpScanClock | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load quote, overview, and RSI details for current favorites only."""
    rows = []
    unavailable_rows = []
    unique_symbols = list(dict.fromkeys(symbols))
    if not unique_symbols:
        return pd.DataFrame(), pd.DataFrame()

    started_at = time.perf_counter()
    total = max(len(unique_symbols), 1)
    for index, symbol in enumerate(unique_symbols):
        _tick_scan_clock(
            clock,
            done=index + 1,
            total=total,
            phase="Loading details",
            detail=f"Loading details for {symbol} ({index + 1}/{len(unique_symbols)})",
            started_at=started_at,
        )
        try:
            quote = alpha_vantage_provider.get_quote(symbol)
            rsi_history = alpha_vantage_provider.get_rsi_history(symbol, days=1, time_period=time_period)
            overview = alpha_vantage_provider.get_company_overview(symbol)
        except Exception as exc:  # noqa: BLE001 - keep favorites but show unavailable details
            unavailable_rows.append({"Symbol": symbol, "Reason": _short_unavailable_reason(str(exc))})
            continue

        if rsi_history.empty:
            unavailable_rows.append({"Symbol": symbol, "Reason": "Alpha Vantage returned no RSI values."})
            continue

        rows.append(
            {
                "Ticker": symbol,
                "Name": overview.get("name") or quote.get("name") or symbol,
                "Price": round(float(quote.get("price", 0)), 2),
                "Change %": round(float(quote.get("change_pct", 0)), 2),
                "Volume": int(quote.get("volume", 0) or 0),
                "RSI": round(float(rsi_history["RSI"].iloc[-1]), 2),
                "Sector": overview.get("sector") or "Unknown",
                "Market": overview.get("exchange") or "Unknown",
                "Source": "Alpha Vantage quote/overview · RSI from daily OHLC",
            }
        )

    return pd.DataFrame(rows), pd.DataFrame(unavailable_rows)


def _render_unavailable_symbols(unavailable: pd.DataFrame) -> None:
    """Show symbols skipped because Alpha Vantage did not return complete data."""
    if unavailable is None or unavailable.empty:
        return

    with st.expander(f"Unavailable symbols skipped ({len(unavailable)})", expanded=True):
        st.warning("These symbols were skipped. Remove or correct them in `data/rsi_screener_symbols.csv`.")
        st.dataframe(unavailable, use_container_width=True, hide_index=True)


def _short_unavailable_reason(reason: str) -> str:
    """Keep provider errors readable in the cleanup table."""
    if len(reason) <= 180:
        return reason
    return f"{reason[:177]}..."
