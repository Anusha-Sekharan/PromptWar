"""Security utilities for HTTP handling, path confinement, and payload validation."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from datetime import date
from pathlib import Path
from typing import Any

from medchain.config import SupplyChainConfig
from medchain.domain import (
    ConsumptionRecord,
    Facility,
    InventoryBatch,
    MedicineSpec,
    ProposalStatus,
    StorageRequirement,
    SupplyScenario,
)

MAX_REQUEST_BODY_BYTES = 1_048_576  # 1 MiB hard cap against payload DoS
MAX_STRING_LEN = 160
MAX_LIST_ITEMS = 2000

SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Permitted-Cross-Domain-Policies": "none",
}


class InputValidationError(ValueError):
    """Raised when an untrusted API request fails schema or bounds validation."""


class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-client sliding-window rate limiter."""

    def __init__(self, max_requests: int = 120, window_seconds: float = 60.0) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def allow(self, client_key: str) -> bool:
        """Return True if `client_key` is within quota, False if rate-limited."""
        now = time.monotonic()
        cutoff = now - self._window_seconds
        with self._lock:
            bucket = self._hits.setdefault(client_key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._max_requests:
                return False
            bucket.append(now)
            if len(self._hits) > 4096:
                stale = [k for k, q in self._hits.items() if not q or q[-1] <= cutoff]
                for key in stale:
                    del self._hits[key]
            return True


def safe_static_path(web_root: Path, request_path: str) -> Path | None:
    """Resolve a static file path strictly inside `web_root` to prevent traversal."""
    clean = request_path.split("?", 1)[0].split("#", 1)[0]
    if clean in {"", "/"}:
        clean = "/index.html"

    relative = clean.lstrip("/")
    if not relative or "\x00" in relative:
        return None

    resolved_root = web_root.resolve()
    candidate = (resolved_root / relative).resolve()
    if not candidate.is_relative_to(resolved_root) or not candidate.is_file():
        return None
    return candidate


def _require_str(obj: dict[str, Any], key: str, max_len: int = MAX_STRING_LEN) -> str:
    val = obj.get(key)
    if not isinstance(val, str) or not val.strip():
        raise InputValidationError(f"Field '{key}' must be a non-empty string.")
    if len(val) > max_len:
        raise InputValidationError(f"Field '{key}' exceeds maximum length of {max_len}.")
    return val.strip()


def _require_finite_float(
    obj: dict[str, Any],
    key: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    default: float | None = None,
) -> float:
    if key not in obj and default is not None:
        return default
    raw = obj.get(key)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise InputValidationError(f"Field '{key}' must be a finite number.")
    value = float(raw)
    if not math.isfinite(value):
        raise InputValidationError(f"Field '{key}' must be finite.")
    if min_value is not None and value < min_value:
        raise InputValidationError(f"Field '{key}' must be >= {min_value}.")
    if max_value is not None and value > max_value:
        raise InputValidationError(f"Field '{key}' must be <= {max_value}.")
    return value


def _require_int(
    obj: dict[str, Any],
    key: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
    default: int | None = None,
) -> int:
    if key not in obj and default is not None:
        return default
    raw = obj.get(key)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise InputValidationError(f"Field '{key}' must be an integer.")
    if min_value is not None and raw < min_value:
        raise InputValidationError(f"Field '{key}' must be >= {min_value}.")
    if max_value is not None and raw > max_value:
        raise InputValidationError(f"Field '{key}' must be <= {max_value}.")
    return raw


def _require_list(payload: dict[str, Any], key: str) -> list[Any]:
    seq = payload.get(key)
    if not isinstance(seq, list) or len(seq) > MAX_LIST_ITEMS:
        raise InputValidationError(
            f"Field '{key}' must be a list with <= {MAX_LIST_ITEMS} items."
        )
    return seq


def _parse_iso_date(raw: Any, field_name: str) -> date:
    if not isinstance(raw, str):
        raise InputValidationError(f"Field '{field_name}' must be an ISO date string.")
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise InputValidationError(
            f"Field '{field_name}' is not a valid YYYY-MM-DD date."
        ) from exc


def validate_config_overrides(payload: Any) -> SupplyChainConfig:
    """Validate optional simulation parameter overrides and build a SupplyChainConfig."""
    if payload is None:
        return SupplyChainConfig()
    if not isinstance(payload, dict):
        raise InputValidationError("Config overrides must be a JSON object.")

    try:
        return SupplyChainConfig(
            demand_multiplier=_require_finite_float(
                payload, "demand_multiplier", min_value=0.1, max_value=5.0, default=1.0
            ),
            lead_time_multiplier=_require_finite_float(
                payload, "lead_time_multiplier", min_value=0.25, max_value=4.0, default=1.0
            ),
            max_transfer_distance_km=_require_finite_float(
                payload,
                "max_transfer_distance_km",
                min_value=10.0,
                max_value=2000.0,
                default=250.0,
            ),
            safety_stock_days=_require_finite_float(
                payload, "safety_stock_days", min_value=0.0, max_value=30.0, default=7.0
            ),
            min_usable_shelf_life_days=_require_int(
                payload, "min_usable_shelf_life_days", min_value=1, max_value=90, default=7
            ),
            expiry_warning_days=_require_int(
                payload, "expiry_warning_days", min_value=5, max_value=180, default=30
            ),
        )
    except ValueError as exc:
        raise InputValidationError(str(exc)) from exc


def validate_proposal_action(payload: Any) -> tuple[str, str, ProposalStatus]:
    """Validate transfer proposal status transition payloads."""
    if not isinstance(payload, dict):
        raise InputValidationError("Request payload must be a JSON object.")
    scenario_key = _require_str(payload, "scenario_key", max_len=128)
    proposal_id = _require_str(payload, "proposal_id", max_len=40)
    action_raw = _require_str(payload, "status", max_len=20).lower()
    allowed = {
        "approved": ProposalStatus.APPROVED,
        "rejected": ProposalStatus.REJECTED,
        "executed": ProposalStatus.EXECUTED,
        "pending": ProposalStatus.PENDING,
    }
    if action_raw not in allowed:
        raise InputValidationError(
            "Invalid status; must be pending, approved, rejected, or executed."
        )
    return scenario_key, proposal_id, allowed[action_raw]


def _parse_facilities(raw_facilities: list[Any]) -> tuple[tuple[Facility, ...], set[str]]:
    facilities: list[Facility] = []
    facility_ids: set[str] = set()
    for item in raw_facilities:
        if not isinstance(item, dict):
            raise InputValidationError("Each facility must be a JSON object.")
        fid = _require_str(item, "facility_id", max_len=40)
        if fid in facility_ids:
            raise InputValidationError(f"Duplicate facility_id '{fid}'.")
        facility_ids.add(fid)
        has_cold = item.get("has_cold_chain", True)
        if not isinstance(has_cold, bool):
            raise InputValidationError("Field 'has_cold_chain' must be a boolean.")
        facilities.append(
            Facility(
                facility_id=fid,
                name=_require_str(item, "name"),
                facility_type=_require_str(item, "facility_type"),
                region=_require_str(item, "region"),
                latitude=_require_finite_float(
                    item, "latitude", min_value=-90.0, max_value=90.0
                ),
                longitude=_require_finite_float(
                    item, "longitude", min_value=-180.0, max_value=180.0
                ),
                has_cold_chain=has_cold,
                max_inbound_capacity_units=_require_int(
                    item,
                    "max_inbound_capacity_units",
                    min_value=0,
                    max_value=1_000_000,
                    default=5000,
                ),
            )
        )
    return tuple(facilities), facility_ids


def _parse_medicines(raw_medicines: list[Any]) -> tuple[tuple[MedicineSpec, ...], set[str]]:
    medicines: list[MedicineSpec] = []
    medicine_ids: set[str] = set()
    for item in raw_medicines:
        if not isinstance(item, dict):
            raise InputValidationError("Each medicine must be a JSON object.")
        mid = _require_str(item, "medicine_id", max_len=40)
        if mid in medicine_ids:
            raise InputValidationError(f"Duplicate medicine_id '{mid}'.")
        medicine_ids.add(mid)
        storage_raw = str(item.get("storage", "ambient")).strip().lower()
        try:
            storage = StorageRequirement(storage_raw)
        except ValueError as exc:
            raise InputValidationError(f"Invalid storage requirement '{storage_raw}'.") from exc
        medicines.append(
            MedicineSpec(
                medicine_id=mid,
                name=_require_str(item, "name"),
                category=_require_str(item, "category"),
                unit=_require_str(item, "unit", max_len=30) if "unit" in item else "units",
                unit_cost_usd=_require_finite_float(
                    item, "unit_cost_usd", min_value=0.0, max_value=100_000.0, default=10.0
                ),
                lead_time_days=_require_int(
                    item, "lead_time_days", min_value=1, max_value=180, default=5
                ),
                min_order_quantity=_require_int(
                    item, "min_order_quantity", min_value=1, max_value=100_000, default=20
                ),
                storage=storage,
                criticality_weight=_require_finite_float(
                    item, "criticality_weight", min_value=0.1, max_value=10.0, default=1.0
                ),
            )
        )
    return tuple(medicines), medicine_ids


def _parse_batches(
    raw_batches: list[Any], facility_ids: set[str], medicine_ids: set[str]
) -> tuple[InventoryBatch, ...]:
    batches: list[InventoryBatch] = []
    seen_batch_ids: set[str] = set()
    for item in raw_batches:
        if not isinstance(item, dict):
            raise InputValidationError("Each batch must be a JSON object.")
        bid = _require_str(item, "batch_id", max_len=40)
        if bid in seen_batch_ids:
            raise InputValidationError(f"Duplicate batch_id '{bid}'.")
        seen_batch_ids.add(bid)

        fid = _require_str(item, "facility_id", max_len=40)
        mid = _require_str(item, "medicine_id", max_len=40)
        if fid not in facility_ids or mid not in medicine_ids:
            raise InputValidationError("Batch references unknown facility_id or medicine_id.")
        batches.append(
            InventoryBatch(
                batch_id=bid,
                facility_id=fid,
                medicine_id=mid,
                quantity=_require_int(item, "quantity", min_value=0, max_value=1_000_000),
                expiry_date=_parse_iso_date(item.get("expiry_date"), "expiry_date"),
            )
        )
    return tuple(batches)


def _parse_consumption_records(
    raw_records: list[Any], facility_ids: set[str], medicine_ids: set[str]
) -> tuple[ConsumptionRecord, ...]:
    records: list[ConsumptionRecord] = []
    seen_pairs: set[tuple[str, str]] = set()
    for item in raw_records:
        if not isinstance(item, dict):
            raise InputValidationError("Each consumption record must be a JSON object.")
        fid = _require_str(item, "facility_id", max_len=40)
        mid = _require_str(item, "medicine_id", max_len=40)
        if fid not in facility_ids or mid not in medicine_ids:
            raise InputValidationError(
                "Consumption record references unknown facility_id or medicine_id."
            )
        pair = (fid, mid)
        if pair in seen_pairs:
            raise InputValidationError(
                f"Duplicate consumption record for facility '{fid}' and medicine '{mid}'."
            )
        seen_pairs.add(pair)

        usage_raw = item.get("daily_usage")
        if not isinstance(usage_raw, list) or len(usage_raw) > 365:
            raise InputValidationError("Field 'daily_usage' must be a list of <= 365 numbers.")
        parsed_usage: list[float] = []
        for num in usage_raw:
            if isinstance(num, bool) or not isinstance(num, (int, float)):
                raise InputValidationError("Each daily_usage value must be numeric.")
            val = float(num)
            if not math.isfinite(val) or val < 0 or val > 1_000_000:
                raise InputValidationError("Each daily_usage value must be finite and >= 0.")
            parsed_usage.append(val)
        records.append(ConsumptionRecord(fid, mid, tuple(parsed_usage)))
    return tuple(records)


def parse_custom_scenario(payload: Any) -> SupplyScenario:
    """Strictly validate and parse a user-submitted SupplyScenario JSON object."""
    if not isinstance(payload, dict):
        raise InputValidationError("Scenario payload must be a JSON object.")

    raw_facilities = _require_list(payload, "facilities")
    raw_medicines = _require_list(payload, "medicines")
    if not raw_facilities or not raw_medicines:
        raise InputValidationError("Scenario must define at least one facility and one medicine.")

    facilities, facility_ids = _parse_facilities(raw_facilities)
    medicines, medicine_ids = _parse_medicines(raw_medicines)
    batches = _parse_batches(_require_list(payload, "batches"), facility_ids, medicine_ids)
    records = _parse_consumption_records(
        _require_list(payload, "consumption_records"), facility_ids, medicine_ids
    )

    return SupplyScenario(
        scenario_id=_require_str(payload, "scenario_id", max_len=64),
        name=_require_str(payload, "name", max_len=120),
        description=_require_str(payload, "description", max_len=400),
        reference_date=_parse_iso_date(payload.get("reference_date"), "reference_date"),
        facilities=facilities,
        medicines=medicines,
        batches=batches,
        consumption_records=records,
    )
