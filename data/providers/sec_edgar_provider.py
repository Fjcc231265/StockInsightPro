"""SEC EDGAR Form 4 insider-transaction provider.

Uses free, keyless SEC endpoints only. Never invents prices or executives.
Requires a descriptive User-Agent per SEC fair-access guidance.
"""

from __future__ import annotations

import json
import time
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

import pandas as pd

from data import disk_cache
from utils.helpers import format_large_number, normalize_ticker

DISK_CACHE_NAMESPACE = "sec_edgar"
TICKERS_TTL_SECONDS = 86_400
SUBMISSIONS_TTL_SECONDS = 21_600
FILING_TTL_SECONDS = 86_400
MIN_REQUEST_INTERVAL_SECONDS = 0.15
MAX_FORM4_FILINGS = 25

USER_AGENT = "StockInsightPro/1.0 (research app; contact: support@stockinsightpro.app)"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
ARCHIVES_BASE = "https://www.sec.gov/Archives/edgar/data"

_DIRECT_HTTP_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_LAST_REQUEST_AT = 0.0
_TICKER_CIK_CACHE: dict[str, str] | None = None


class SecEdgarError(RuntimeError):
    """Raised when SEC EDGAR cannot return usable insider data."""


def get_insider_transactions(ticker: str, limit: int = 50) -> pd.DataFrame:
    """Return recent Form 4 non-derivative insider transactions for a ticker."""
    symbol = normalize_ticker(ticker)
    if not symbol:
        raise SecEdgarError("Ticker is required.")

    cik = _resolve_cik(symbol)
    if not cik:
        raise SecEdgarError(f"No SEC CIK found for {symbol}.")

    filings = _recent_form4_filings(cik, max_filings=MAX_FORM4_FILINGS)
    if not filings:
        raise SecEdgarError(f"No Form 4 filings found for {symbol}.")

    rows: list[dict[str, Any]] = []
    for filing in filings:
        if len(rows) >= limit:
            break
        try:
            rows.extend(_transactions_from_filing(symbol, cik, filing, remaining=limit - len(rows)))
        except SecEdgarError:
            continue

    if not rows:
        raise SecEdgarError(
            f"No usable Form 4 transactions for {symbol}. "
            "Foreign issuers and ADRs often do not file Form 4."
        )

    insider_df = pd.DataFrame(rows)
    insider_df.attrs["source"] = "SEC EDGAR Form 4"
    return insider_df


def _resolve_cik(symbol: str) -> str | None:
    mapping = _ticker_to_cik_map()
    return mapping.get(symbol.upper())


def _ticker_to_cik_map() -> dict[str, str]:
    global _TICKER_CIK_CACHE
    if _TICKER_CIK_CACHE is not None:
        return _TICKER_CIK_CACHE

    params = {"resource": "company_tickers"}
    cached = disk_cache.get_json(DISK_CACHE_NAMESPACE, params, TICKERS_TTL_SECONDS)
    if cached is None:
        payload = _get_json(TICKERS_URL)
        disk_cache.set_json(DISK_CACHE_NAMESPACE, params, payload, TICKERS_TTL_SECONDS)
        cached = payload

    mapping: dict[str, str] = {}
    for item in cached.values() if isinstance(cached, dict) else []:
        if not isinstance(item, dict):
            continue
        ticker = str(item.get("ticker") or "").upper().strip()
        cik_raw = item.get("cik_str")
        if not ticker or cik_raw is None:
            continue
        mapping[ticker] = f"{int(cik_raw):010d}"

    _TICKER_CIK_CACHE = mapping
    return mapping


def _recent_form4_filings(cik: str, max_filings: int) -> list[dict[str, str]]:
    params = {"resource": "submissions", "cik": cik}
    cached = disk_cache.get_json(DISK_CACHE_NAMESPACE, params, SUBMISSIONS_TTL_SECONDS)
    if cached is None:
        payload = _get_json(SUBMISSIONS_URL.format(cik=cik))
        disk_cache.set_json(DISK_CACHE_NAMESPACE, params, payload, SUBMISSIONS_TTL_SECONDS)
        cached = payload

    recent = cached.get("filings", {}).get("recent", {}) if isinstance(cached, dict) else {}
    forms = recent.get("form", []) or []
    accessions = recent.get("accessionNumber", []) or []
    filed_dates = recent.get("filingDate", []) or []
    primary_docs = recent.get("primaryDocument", []) or []

    filings: list[dict[str, str]] = []
    for index, form in enumerate(forms):
        if form not in {"4", "4/A"}:
            continue
        if index >= len(accessions):
            break
        filings.append(
            {
                "accession": str(accessions[index]),
                "filed": str(filed_dates[index]) if index < len(filed_dates) else "",
                "primary": str(primary_docs[index]) if index < len(primary_docs) else "",
            }
        )
        if len(filings) >= max_filings:
            break
    return filings


def _transactions_from_filing(
    symbol: str,
    cik: str,
    filing: dict[str, str],
    *,
    remaining: int,
) -> list[dict[str, Any]]:
    accession = filing["accession"]
    accession_nodash = accession.replace("-", "")
    cik_num = str(int(cik))
    index_url = f"{ARCHIVES_BASE}/{cik_num}/{accession_nodash}/index.json"
    params = {"resource": "filing_index", "accession": accession}
    cached = disk_cache.get_json(DISK_CACHE_NAMESPACE, params, FILING_TTL_SECONDS)
    if cached is None:
        cached = _get_json(index_url)
        disk_cache.set_json(DISK_CACHE_NAMESPACE, params, cached, FILING_TTL_SECONDS)

    xml_name = _pick_form4_xml_name(cached)
    if not xml_name:
        raise SecEdgarError(f"No Form 4 XML in filing {accession}.")

    xml_url = f"{ARCHIVES_BASE}/{cik_num}/{accession_nodash}/{xml_name}"
    xml_params = {"resource": "form4_xml", "accession": accession, "doc": xml_name}
    xml_text = disk_cache.get_text(DISK_CACHE_NAMESPACE, xml_params, FILING_TTL_SECONDS)
    if xml_text is None:
        xml_text = _get_text(xml_url)
        disk_cache.set_text(DISK_CACHE_NAMESPACE, xml_params, xml_text, FILING_TTL_SECONDS)

    return _parse_form4_xml(xml_text, symbol=symbol, remaining=remaining)


def _pick_form4_xml_name(index_payload: dict[str, Any]) -> str | None:
    items = index_payload.get("directory", {}).get("item", []) if isinstance(index_payload, dict) else []
    candidates: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        lower = name.lower()
        if not lower.endswith(".xml"):
            continue
        if lower.startswith("xsl") or "/xsl" in lower:
            continue
        if "financial" in lower:
            continue
        candidates.append(name)

    for name in candidates:
        lower = name.lower()
        if "form4" in lower or lower.startswith("wk-form4") or "ownership" in lower:
            return name
    return candidates[0] if candidates else None


def _parse_form4_xml(xml_text: str, *, symbol: str, remaining: int) -> list[dict[str, Any]]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise SecEdgarError(f"Invalid Form 4 XML: {exc}") from exc

    issuer_symbol = (_find_text(root, "issuer", "issuerTradingSymbol") or "").upper().strip()
    if issuer_symbol and issuer_symbol != symbol.upper():
        # Filing may list the company as an insider in another issuer — skip.
        return []

    executive = _find_text(root, "reportingOwner", "reportingOwnerId", "rptOwnerName") or "Unknown"
    title = _owner_title(root)
    rows: list[dict[str, Any]] = []

    for tx in _iter_local(root, "nonDerivativeTransaction"):
        if len(rows) >= remaining:
            break
        shares = _parse_optional_float(
            _find_text(tx, "transactionAmounts", "transactionShares", "value")
            or _find_text(tx, "transactionAmounts", "transactionShares")
        )
        share_price = _parse_optional_float(
            _find_text(tx, "transactionAmounts", "transactionPricePerShare", "value")
            or _find_text(tx, "transactionAmounts", "transactionPricePerShare")
        )
        acquired_disposed = (
            _find_text(tx, "transactionAmounts", "transactionAcquiredDisposedCode", "value")
            or _find_text(tx, "transactionAmounts", "transactionAcquiredDisposedCode")
            or ""
        )
        security = (
            _find_text(tx, "securityTitle", "value")
            or _find_text(tx, "securityTitle")
            or "Common Stock"
        )
        tx_date = (
            _find_text(tx, "transactionDate", "value")
            or _find_text(tx, "transactionDate")
            or "Unknown"
        )
        transaction_value = (
            shares * share_price if shares is not None and share_price is not None else None
        )
        rows.append(
            {
                "Date": tx_date,
                "Executive": executive,
                "Title": title,
                "Security": security,
                "Type": _normalize_type(acquired_disposed),
                "Shares": format_large_number(shares) if shares is not None else "-",
                "Share Price": "-" if share_price is None else f"${share_price:.2f}",
                "Value": "-" if transaction_value is None else f"${transaction_value:,.0f}",
            }
        )
    return rows


def _owner_title(root: ET.Element) -> str:
    title = _find_text(root, "reportingOwner", "reportingOwnerRelationship", "officerTitle")
    if title:
        return title
    relationship = None
    for node in _iter_local(root, "reportingOwnerRelationship"):
        relationship = node
        break
    if relationship is None:
        return "Unknown"
    if _truthy(_find_text(relationship, "isDirector")):
        return "Director"
    if _truthy(_find_text(relationship, "isOfficer")):
        return "Officer"
    if _truthy(_find_text(relationship, "isTenPercentOwner")):
        return "10% Owner"
    return "Unknown"


def _normalize_type(value: str | None) -> str:
    normalized = (value or "").upper().strip()
    if normalized == "A":
        return "Acquisition"
    if normalized == "D":
        return "Disposal"
    return value or "Unknown"


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "y"}


def _parse_optional_float(value: str | None) -> float | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if not text or text in {"-", "N/A", "n/a"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _iter_local(root: ET.Element, name: str):
    for node in root.iter():
        if _local_name(node.tag) == name:
            yield node


def _find_text(node: ET.Element | None, *path: str) -> str | None:
    current: ET.Element | None = node
    for name in path:
        if current is None:
            return None
        next_node = None
        for child in list(current):
            if _local_name(child.tag) == name:
                next_node = child
                break
        current = next_node
    if current is None:
        return None
    text = (current.text or "").strip()
    return text or None


def _throttle() -> None:
    global _LAST_REQUEST_AT
    elapsed = time.time() - _LAST_REQUEST_AT
    if elapsed < MIN_REQUEST_INTERVAL_SECONDS:
        time.sleep(MIN_REQUEST_INTERVAL_SECONDS - elapsed)
    _LAST_REQUEST_AT = time.time()


def _request(url: str, timeout: int = 30) -> bytes:
    _throttle()
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "identity",
        },
    )
    try:
        with _DIRECT_HTTP_OPENER.open(request, timeout=timeout) as response:
            return response.read()
    except Exception as direct_exc:  # noqa: BLE001
        message = str(direct_exc)
        if "nodename nor servname provided" not in message and "Name or service not known" not in message:
            raise SecEdgarError(f"SEC request failed for {url}: {direct_exc}") from direct_exc
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except Exception as proxy_exc:  # noqa: BLE001
            raise SecEdgarError(f"SEC request failed for {url}: {proxy_exc}") from proxy_exc


def _get_json(url: str) -> dict[str, Any]:
    raw = _request(url)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SecEdgarError(f"Invalid JSON from SEC ({url}): {exc}") from exc
    if not isinstance(payload, dict):
        raise SecEdgarError(f"Unexpected SEC JSON payload from {url}.")
    return payload


def _get_text(url: str) -> str:
    raw = _request(url)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")
