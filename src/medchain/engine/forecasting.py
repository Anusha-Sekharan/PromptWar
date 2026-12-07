"""Predictive Stockout Intelligence engine.

Combines Exponentially Weighted Moving Average (EWMA) smoothing with an Ordinary
Least Squares (OLS) linear trend estimator to forecast daily medicine demand,
estimate days until stockout with two-sided 95% confidence bounds, and classify
risk severity.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from medchain.config import SupplyChainConfig
from medchain.domain import (
    ConsumptionRecord,
    InventoryBatch,
    RiskSeverity,
    StockoutPrediction,
)

# Two-sided 95% normal quantile for confidence bounds on predicted burn rate.
Z_SCORE_95_TWO_SIDED = 1.96


def compute_ewma_and_trend(
    series: tuple[float, ...],
    alpha: float,
    trend_weight: float,
) -> tuple[float, float, float]:
    """Compute EWMA demand, OLS daily trend slope, and sample standard deviation.

    Args:
        series: Chronological daily consumption quantities.
        alpha: EWMA smoothing factor in (0, 1].
        trend_weight: Weight applied to the OLS trend slope when projecting demand.

    Returns:
        Tuple of (projected_daily_demand, std_dev, trend_slope).
    """
    if not series:
        return 0.0, 0.0, 0.0

    n = len(series)
    ewma = float(series[0])
    for value in series[1:]:
        ewma = alpha * float(value) + (1.0 - alpha) * ewma

    if n < 2:
        return max(0.0, ewma), 0.0, 0.0

    mean_x = (n - 1) / 2.0
    mean_y = sum(series) / n
    numerator = 0.0
    denominator = 0.0
    variance_sum = 0.0
    for idx, val in enumerate(series):
        dx = idx - mean_x
        dy = float(val) - mean_y
        numerator += dx * dy
        denominator += dx * dx
        variance_sum += dy * dy

    slope = numerator / denominator if denominator > 0.0 else 0.0
    std_dev = math.sqrt(variance_sum / (n - 1))
    projected = max(0.0, ewma + trend_weight * slope)
    return projected, std_dev, slope


def classify_stockout_severity(
    days_until_stockout: float | None,
    usable_stock: int,
    predicted_demand: float,
    config: SupplyChainConfig,
) -> RiskSeverity:
    """Map predicted days of supply to a standardized RiskSeverity tier."""
    if usable_stock == 0 and predicted_demand > 0.0:
        return RiskSeverity.CRITICAL
    if days_until_stockout is None:
        return RiskSeverity.HEALTHY
    if days_until_stockout <= config.critical_stockout_days:
        return RiskSeverity.CRITICAL
    if days_until_stockout <= config.high_stockout_days:
        return RiskSeverity.HIGH
    if days_until_stockout <= config.moderate_stockout_days:
        return RiskSeverity.MODERATE
    return RiskSeverity.HEALTHY


def predict_stockouts(
    batches: tuple[InventoryBatch, ...],
    consumption_records: tuple[ConsumptionRecord, ...],
    reference_date: date,
    config: SupplyChainConfig,
) -> list[StockoutPrediction]:
    """Generate stockout predictions for every observed facility-medicine pair.

    Complexity: O(B + R * T + K log K) time and O(B + K) space, where B is batch
    count, R is consumption record count, T is history length, and K is unique pairs.
    """
    usable_by_key: dict[tuple[str, str], int] = {}
    expired_by_key: dict[tuple[str, str], int] = {}
    all_keys: set[tuple[str, str]] = set()
    seen_batch_ids: set[str] = set()

    for batch in batches:
        if batch.batch_id in seen_batch_ids:
            raise ValueError(f"Duplicate batch_id detected: '{batch.batch_id}'.")
        seen_batch_ids.add(batch.batch_id)
        key = (batch.facility_id, batch.medicine_id)
        all_keys.add(key)
        if batch.expiry_date > reference_date:
            usable_by_key[key] = usable_by_key.get(key, 0) + batch.quantity
        else:
            expired_by_key[key] = expired_by_key.get(key, 0) + batch.quantity

    usage_by_key: dict[tuple[str, str], tuple[float, ...]] = {}
    for record in consumption_records:
        key = (record.facility_id, record.medicine_id)
        if key in usage_by_key:
            raise ValueError(
                f"Duplicate consumption record for facility '{record.facility_id}' "
                f"and medicine '{record.medicine_id}'."
            )
        all_keys.add(key)
        usage_by_key[key] = record.daily_usage

    predictions: list[StockoutPrediction] = []
    for facility_id, medicine_id in sorted(all_keys):
        key = (facility_id, medicine_id)
        usable = usable_by_key.get(key, 0)
        expired = expired_by_key.get(key, 0)
        series = usage_by_key.get(key, ())

        base_demand, std_dev, slope = compute_ewma_and_trend(
            series, config.ewma_alpha, config.trend_weight
        )
        predicted_demand = base_demand * config.demand_multiplier
        scaled_std = std_dev * config.demand_multiplier

        days_until_stockout: float | None = None
        projected_date: date | None = None
        confidence_interval: tuple[float, float] | None = None

        if predicted_demand > 1e-9:
            days_until_stockout = usable / predicted_demand
            offset_days = int(math.floor(days_until_stockout))
            projected_date = reference_date + timedelta(days=offset_days)
            margin = Z_SCORE_95_TWO_SIDED * (scaled_std / math.sqrt(max(1, len(series))))
            high_demand = predicted_demand + margin
            low_demand = max(0.05 * predicted_demand, predicted_demand - margin)
            confidence_interval = (usable / high_demand, usable / low_demand)

        severity = classify_stockout_severity(
            days_until_stockout, usable, predicted_demand, config
        )

        predictions.append(
            StockoutPrediction(
                facility_id=facility_id,
                medicine_id=medicine_id,
                current_usable_stock=usable,
                expired_stock=expired,
                predicted_daily_demand=predicted_demand,
                demand_std_dev=scaled_std,
                demand_trend_per_day=slope * config.demand_multiplier,
                days_until_stockout=days_until_stockout,
                projected_stockout_date=projected_date,
                confidence_interval_days=confidence_interval,
                severity=severity,
            )
        )

    predictions.sort(
        key=lambda p: (
            p.days_until_stockout if p.days_until_stockout is not None else float("inf"),
            p.facility_id,
            p.medicine_id,
        )
    )
    return predictions
