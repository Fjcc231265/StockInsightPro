"""Multi-source High Yield OAS / FRED series loader.

Primary live path no longer depends on a single FRED CSV URL (often times out).
Cascade for ICE BofA US High Yield OAS (BAMLH0A0HYM2, percent):

1. GovSpending FRED mirror CSV (fast)
2. GraphiQuestor HY OAS export CSV
3. Official FRED API JSON (optional FRED_API_KEY)
4. FRED graph CSV (short window) with retries
5. Stale on-disk cache from any prior success
"""

from __future__ import annotations

import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from typing import Callable

import pandas as pd

from data import disk_cache
from utils.config import get_fred_api_key

DISK_CACHE_NAMESPACE = "fred"
CACHE_TTL_SECONDS = 3600
HY_OAS_SERIES_ID = "BAMLH0A0HYM2"
_CACHE: dict[str, tuple[float, pd.DataFrame]] = {}
_USER_AGENT = "StockInsightPro/1.0 (market research; educational use)"


class FredError(RuntimeError):
    """Raised when no live or cached source can supply the series."""


def get_series(series_id: str, *, limit: int = 60) -> pd.DataFrame:
    """Return Date/Value for a FRED-compatible series id (newest `limit` points)."""
    series_id = str(series_id).strip().upper()
    if not series_id:
        raise FredError("FRED series id is required.")

    if series_id == HY_OAS_SERIES_ID:
        return get_high_yield_oas_series(limit=limit)

    # Generic path: FRED API (if keyed) then graph CSV, then stale cache.
    cached = _memory_hit(series_id, limit)
    if cached is not None:
        return cached

    params = {"id": series_id}
    errors: list[str] = []
    for label, fetcher in (
        ("FRED API", lambda: _fetch_fred_api(series_id)),
        ("FRED CSV", lambda: _fetch_fred_graph_csv(series_id)),
    ):
        try:
            payload, source = fetcher()
            frame = _parse_percent_series(payload, series_id, source=source)
            return _store_and_tail(series_id, params, payload, frame, limit)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {exc}")

    stale = _stale_frame(series_id, params, limit, errors)
    if stale is not None:
        return stale
    raise FredError(f"Series {series_id} unavailable. " + " | ".join(errors[:3]))


def get_high_yield_oas_series(limit: int = 60) -> pd.DataFrame:
    """ICE BofA US High Yield OAS in percent, with multi-source failover."""
    series_id = HY_OAS_SERIES_ID
    cached = _memory_hit(series_id, limit)
    if cached is not None:
        return cached

    params = {"id": series_id}
    fresh_disk = disk_cache.get_text(DISK_CACHE_NAMESPACE, params, CACHE_TTL_SECONDS)
    if fresh_disk is not None:
        try:
            frame = _parse_percent_series(fresh_disk, series_id, source="disk-cache")
            _CACHE[series_id] = (time.time(), frame)
            return frame.tail(max(int(limit), 2)).copy()
        except Exception:  # noqa: BLE001
            pass

    errors: list[str] = []
    fetchers: list[tuple[str, Callable[[], tuple[str, str]]]] = [
        ("GovSpending mirror", _fetch_govspending_hy_oas),
        ("GraphiQuestor", _fetch_graphiquestor_hy_oas),
        ("FRED API", lambda: _fetch_fred_api(series_id)),
        ("FRED CSV (short window)", lambda: _fetch_fred_graph_csv(series_id, years=2)),
    ]

    for label, fetcher in fetchers:
        try:
            payload, source = fetcher()
            frame = _parse_percent_series(payload, series_id, source=source)
            out = _store_and_tail(series_id, params, payload, frame, limit)
            out.attrs["source_attempts"] = errors + [f"{label}: ok"]
            return out
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {exc}")

    stale = _stale_frame(series_id, params, limit, errors)
    if stale is not None:
        return stale
    raise FredError(
        "High Yield OAS unavailable from all sources. " + " | ".join(errors[:4])
    )


def _memory_hit(series_id: str, limit: int) -> pd.DataFrame | None:
    cached = _CACHE.get(series_id)
    if cached and time.time() - cached[0] < CACHE_TTL_SECONDS:
        return cached[1].tail(max(int(limit), 2)).copy()
    return None


def _store_and_tail(
    series_id: str,
    params: dict[str, str],
    payload: str,
    frame: pd.DataFrame,
    limit: int,
) -> pd.DataFrame:
    try:
        disk_cache.set_text(DISK_CACHE_NAMESPACE, params, payload, CACHE_TTL_SECONDS)
    except Exception:  # noqa: BLE001
        pass
    _CACHE[series_id] = (time.time(), frame)
    return frame.tail(max(int(limit), 2)).copy()


def _stale_frame(
    series_id: str,
    params: dict[str, str],
    limit: int,
    errors: list[str],
) -> pd.DataFrame | None:
    stale = disk_cache.get_text_stale(DISK_CACHE_NAMESPACE, params)
    if not stale:
        return None
    try:
        frame = _parse_percent_series(
            stale,
            series_id,
            source="stale disk-cache (live sources failed)",
        )
        frame.attrs["cache_warning"] = " | ".join(errors[:4])
        _CACHE[series_id] = (time.time(), frame)
        return frame.tail(max(int(limit), 2)).copy()
    except Exception:  # noqa: BLE001
        return None


def _http_get(url: str, *, timeout: float = 12.0, retries: int = 2) -> str:
    last_exc: Exception | None = None
    for attempt in range(max(retries, 1)):
        try:
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": _USER_AGENT,
                    "Accept": "text/csv,application/json,*/*",
                },
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8", "ignore")
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            time.sleep(0.35 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def _fetch_govspending_hy_oas() -> tuple[str, str]:
    url = f"https://govspending.org/api/export/fred/{HY_OAS_SERIES_ID}.csv"
    payload = _http_get(url, timeout=10, retries=2)
    if "BAMLH0A0HYM2" not in payload and "date," not in payload.lower():
        raise FredError("GovSpending payload missing expected columns.")
    # Normalize comment-prefixed CSV into a plain CSV the shared parser accepts.
    rows = [line for line in payload.splitlines() if line.strip() and not line.strip().startswith("#")]
    if not rows:
        raise FredError("GovSpending CSV empty after stripping comments.")
    normalized = "\n".join(rows)
    return normalized, "GovSpending mirror of FRED BAMLH0A0HYM2"


def _fetch_graphiquestor_hy_oas() -> tuple[str, str]:
    url = "https://graphiquestor.com/api/v1/metrics/US_HY_CREDIT_OAS_BPS/export?format=csv"
    payload = _http_get(url, timeout=12, retries=2)
    if "as_of_date" not in payload or "value" not in payload:
        raise FredError("GraphiQuestor payload missing as_of_date/value.")
    # Convert to FRED-like CSV (percent). Values are already in percent (e.g. 3.51).
    frame = pd.read_csv(io.StringIO(payload))
    out = pd.DataFrame(
        {
            "observation_date": pd.to_datetime(frame["as_of_date"], errors="coerce"),
            HY_OAS_SERIES_ID: pd.to_numeric(frame["value"], errors="coerce"),
        }
    ).dropna()
    if out.empty:
        raise FredError("GraphiQuestor returned no usable rows.")
    csv_text = out.sort_values("observation_date").to_csv(index=False)
    return csv_text, "GraphiQuestor (upstream FRED BAMLH0A0HYM2)"


def _fetch_fred_api(series_id: str) -> tuple[str, str]:
    api_key = get_fred_api_key()
    if not api_key:
        raise FredError("FRED_API_KEY not configured.")
    start = (date.today() - timedelta(days=800)).isoformat()
    query = urllib.parse.urlencode(
        {
            "series_id": series_id,
            "api_key": api_key,
            "file_type": "json",
            "observation_start": start,
            "sort_order": "asc",
        }
    )
    url = f"https://api.stlouisfed.org/fred/series/observations?{query}"
    payload = _http_get(url, timeout=15, retries=2)
    data = json.loads(payload)
    observations = data.get("observations")
    if not isinstance(observations, list) or not observations:
        raise FredError("FRED API returned no observations.")
    rows = ["observation_date," + series_id]
    for item in observations:
        value = item.get("value")
        if value in (None, "."):
            continue
        rows.append(f"{item.get('date')},{value}")
    if len(rows) < 3:
        raise FredError("FRED API returned too few numeric points.")
    return "\n".join(rows), f"FRED API {series_id}"


def _fetch_fred_graph_csv(series_id: str, *, years: int = 2) -> tuple[str, str]:
    start = (date.today() - timedelta(days=365 * max(years, 1))).isoformat()
    url = (
        "https://fred.stlouisfed.org/graph/fredgraph.csv?"
        + urllib.parse.urlencode({"id": series_id, "cosd": start})
    )
    # Keep individual attempt short so failover stays snappy.
    payload = _http_get(url, timeout=8, retries=2)
    if "observation_date" not in payload.splitlines()[0].lower() and "DATE" not in payload.splitlines()[0]:
        raise FredError("FRED graph CSV missing header.")
    return payload, f"FRED graph CSV {series_id}"


def _parse_percent_series(payload: str, series_id: str, *, source: str) -> pd.DataFrame:
    text = (payload or "").strip()
    if not text:
        raise FredError(f"Empty payload for {series_id}.")
    if "<html" in text[:200].lower():
        raise FredError(f"HTML payload instead of CSV/JSON for {series_id}.")

    # Allow JSON observations shape if a caller stored API JSON raw.
    if text.lstrip().startswith("{"):
        data = json.loads(text)
        observations = data.get("observations") or []
        frame = pd.DataFrame(observations)
        if "date" in frame.columns and "value" in frame.columns:
            out = pd.DataFrame(
                {
                    "Date": pd.to_datetime(frame["date"], errors="coerce"),
                    "Value": pd.to_numeric(frame["value"], errors="coerce"),
                }
            ).dropna()
        else:
            raise FredError(f"Unrecognized JSON shape for {series_id}.")
    else:
        lines = [line for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
        frame = pd.read_csv(io.StringIO("\n".join(lines)))
        if frame.empty:
            raise FredError(f"Empty CSV for {series_id}.")
        date_col = next(
            (c for c in frame.columns if str(c).lower() in {"observation_date", "date", "as_of_date"}),
            None,
        )
        value_col = next((c for c in frame.columns if str(c).upper() == series_id.upper()), None)
        if value_col is None:
            value_col = next(
                (c for c in frame.columns if str(c).lower() in {"value", "oas", "spread"}),
                None,
            )
        if value_col is None:
            non_date = [c for c in frame.columns if c != date_col]
            value_col = non_date[0] if non_date else None
        if date_col is None or value_col is None:
            raise FredError(f"CSV for {series_id} missing date/value columns.")
        out = pd.DataFrame(
            {
                "Date": pd.to_datetime(frame[date_col], errors="coerce"),
                "Value": pd.to_numeric(frame[value_col], errors="coerce"),
            }
        ).dropna()

    out = out.sort_values("Date").reset_index(drop=True)
    if out.empty:
        raise FredError(f"No usable numeric points for {series_id}.")
    # Guard: HY OAS should be a percent-like level (roughly 1–20), not already bp.
    median = float(out["Value"].median())
    if median > 50:
        out["Value"] = out["Value"] / 100.0
    out.attrs["source"] = source
    out.attrs["series_id"] = series_id
    out.attrs["unit"] = "Percent"
    out.attrs["name"] = (
        "ICE BofA US High Yield OAS" if series_id.upper() == HY_OAS_SERIES_ID else series_id
    )
    return out
