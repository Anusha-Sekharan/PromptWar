"""Medicine Expiry Intelligence engine.

Evaluates lot-tracked inventory using First-Expired, First-Out (FEFO) consumption
simulation to identify batches projected to expire before utilization and recommend
targeted wastage-prevention actions.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date

from medchain.config import SupplyChainConfig
from medchain.domain import (
    ExpiryMitigationAction,
    ExpiryRisk,
    InventoryBatch,
    MedicineSpec,
    RiskSeverity,
    StockoutPrediction,
)


def _classify_expiry_severity(days_until_expiry: int, waste_units: int) -> RiskSeverity:
    if days_until_expiry <= 0:
        return RiskSeverity.CRITICAL
    if waste_units > 0 and days_until_expiry <= 10:
        return RiskSeverity.CRITICAL
    if waste_units > 0 and days_until_expiry <= 21:
        return RiskSeverity.HIGH
    if waste_units > 0 or days_until_expiry <= 14:
        return RiskSeverity.MODERATE
    return RiskSeverity.LOW


def _choose_mitigation_action(
    days_until_expiry: int,
    waste_units: int,
    min_usable_shelf_life_days: int,
) -> ExpiryMitigationAction:
    if days_until_expiry <= 0:
        return ExpiryMitigationAction.QUARANTINE_EXPIRED
    if waste_units > 0:
        # Leave at least a narrow transfer buffer beyond transit + minimum arrival shelf life.
        if days_until_expiry > min_usable_shelf_life_days + 2:
            return ExpiryMitigationAction.REDISTRIBUTE_PRIORITY
        return ExpiryMitigationAction.SUPPLIER_RETURN_OR_CREDIT
    return ExpiryMitigationAction.PRIORITIZE_FEFO_DISPENSING


def analyze_expiry_risks(
    batches: tuple[InventoryBatch, ...],
    medicines: dict[str, MedicineSpec],
    predictions: dict[tuple[str, str], StockoutPrediction],
    reference_date: date,
    config: SupplyChainConfig,
) -> list[ExpiryRisk]:
    """Simulate FEFO dispensing per facility-medicine pair and flag expiring stock.

    Complexity: O(B log B) time and O(B) space across B inventory batches.

    Args:
        batches: Lot-tracked inventory across facilities.
        medicines: Catalog lookup keyed by medicine_id.
        predictions: Forecasted daily demand keyed by (facility_id, medicine_id).
        reference_date: Current evaluation date.
        config: Validated supply-chain parameters.

    Returns:
        List of ExpiryRisk objects sorted by severity and days until expiry.
    """
    grouped: dict[tuple[str, str], list[InventoryBatch]] = defaultdict(list)
    for batch in batches:
        if batch.quantity > 0:
            grouped[(batch.facility_id, batch.medicine_id)].append(batch)

    risks: list[ExpiryRisk] = []
    for (facility_id, medicine_id), facility_batches in grouped.items():
        # FEFO order: earliest expiry first.
        facility_batches.sort(key=lambda b: (b.expiry_date, b.batch_id))
        prediction = predictions.get((facility_id, medicine_id))
        daily_demand = prediction.predicted_daily_demand if prediction else 0.0
        unit_cost = medicines[medicine_id].unit_cost_usd if medicine_id in medicines else 0.0

        cumulative_days_consumed = 0.0
        for batch in facility_batches:
            days_until_expiry = (batch.expiry_date - reference_date).days
            if days_until_expiry <= 0:
                risks.append(
                    ExpiryRisk(
                        batch_id=batch.batch_id,
                        facility_id=facility_id,
                        medicine_id=medicine_id,
                        quantity=batch.quantity,
                        expiry_date=batch.expiry_date,
                        days_until_expiry=days_until_expiry,
                        projected_consumed_before_expiry=0,
                        projected_waste_units=batch.quantity,
                        estimated_waste_value_usd=batch.quantity * unit_cost,
                        severity=RiskSeverity.CRITICAL,
                        recommended_action=ExpiryMitigationAction.QUARANTINE_EXPIRED,
                    )
                )
                continue

            if daily_demand > 1e-9:
                remaining_dispense_days = max(0.0, days_until_expiry - cumulative_days_consumed)
                consumed = min(
                    batch.quantity,
                    int(math.floor(remaining_dispense_days * daily_demand)),
                )
                cumulative_days_consumed += consumed / daily_demand
            else:
                consumed = 0

            waste_units = batch.quantity - consumed
            if waste_units > 0 or days_until_expiry <= config.expiry_warning_days:
                severity = _classify_expiry_severity(days_until_expiry, waste_units)
                action = _choose_mitigation_action(
                    days_until_expiry, waste_units, config.min_usable_shelf_life_days
                )
                risks.append(
                    ExpiryRisk(
                        batch_id=batch.batch_id,
                        facility_id=facility_id,
                        medicine_id=medicine_id,
                        quantity=batch.quantity,
                        expiry_date=batch.expiry_date,
                        days_until_expiry=days_until_expiry,
                        projected_consumed_before_expiry=consumed,
                        projected_waste_units=waste_units,
                        estimated_waste_value_usd=waste_units * unit_cost,
                        severity=severity,
                        recommended_action=action,
                    )
                )

    severity_rank = {
        RiskSeverity.CRITICAL: 0,
        RiskSeverity.HIGH: 1,
        RiskSeverity.MODERATE: 2,
        RiskSeverity.LOW: 3,
        RiskSeverity.HEALTHY: 4,
    }
    risks.sort(
        key=lambda r: (severity_rank[r.severity], r.days_until_expiry, -r.projected_waste_units)
    )
    return risks
