"""Intelligent Procurement Planning engine.

Computes Reorder Points (ROP) and order-up-to quantities using forecasted demand,
demand variability (one-sided 95% service level, z = 1.645), supplier lead times,
and authorized inter-facility redistributions.

Only APPROVED and EXECUTED transfers reduce immediate purchase order quantities;
PENDING proposals are surfaced as contingent offsets until authorized so an
unapproved transfer never silently masks a clinical shortage.
"""

from __future__ import annotations

import math
from collections import defaultdict

from medchain.config import SupplyChainConfig
from medchain.domain import (
    MedicineSpec,
    ProcurementRecommendation,
    ProposalStatus,
    RiskSeverity,
    StockoutPrediction,
    TransferProposal,
)

# One-sided 95% cycle service level normal quantile.
SERVICE_LEVEL_Z_95_ONE_SIDED = 1.645


def generate_procurement_plan(
    medicines: dict[str, MedicineSpec],
    predictions: dict[tuple[str, str], StockoutPrediction],
    transfer_proposals: list[TransferProposal],
    config: SupplyChainConfig,
) -> list[ProcurementRecommendation]:
    """Recommend supplier purchase orders factoring in authorized transfers."""
    authorized_in: dict[tuple[str, str], int] = defaultdict(int)
    authorized_out: dict[tuple[str, str], int] = defaultdict(int)
    pending_in: dict[tuple[str, str], int] = defaultdict(int)

    for proposal in transfer_proposals:
        target_key = (proposal.target_facility_id, proposal.medicine_id)
        source_key = (proposal.source_facility_id, proposal.medicine_id)
        if proposal.status in {ProposalStatus.APPROVED, ProposalStatus.EXECUTED}:
            authorized_in[target_key] += proposal.quantity
            authorized_out[source_key] += proposal.quantity
        elif proposal.status == ProposalStatus.PENDING:
            pending_in[target_key] += proposal.quantity

    recommendations: list[ProcurementRecommendation] = []
    for (facility_id, medicine_id), pred in sorted(predictions.items()):
        demand = pred.predicted_daily_demand
        if demand <= 1e-9:
            continue

        medicine = medicines.get(medicine_id)
        if medicine is None:
            continue

        effective_lead_time = max(
            1, int(math.ceil(medicine.lead_time_days * config.lead_time_multiplier))
        )
        key = (facility_id, medicine_id)
        inbound = authorized_in.get(key, 0)
        outbound = authorized_out.get(key, 0)
        pending_units = pending_in.get(key, 0)
        effective_stock = max(0, pred.current_usable_stock + inbound - outbound)

        stat_safety = (
            SERVICE_LEVEL_Z_95_ONE_SIDED * pred.demand_std_dev * math.sqrt(effective_lead_time)
        )
        policy_safety = config.safety_stock_days * demand
        safety_stock = max(stat_safety, policy_safety)

        lead_time_demand = demand * effective_lead_time
        reorder_point = int(math.ceil(lead_time_demand + safety_stock))

        if effective_stock > reorder_point:
            continue

        target_stock = demand * (config.target_coverage_days + effective_lead_time) + safety_stock
        raw_order = max(0, int(math.ceil(target_stock - effective_stock)))
        order_qty = max(medicine.min_order_quantity, raw_order)

        if effective_stock <= lead_time_demand:
            urgency = RiskSeverity.CRITICAL
        elif effective_stock <= reorder_point * 0.75:
            urgency = RiskSeverity.HIGH
        else:
            urgency = RiskSeverity.MODERATE

        offset_note = (
            f" after crediting +{inbound} authorized transfer units" if inbound > 0 else ""
        )
        pending_note = (
            f" Pending inbound transfer (+{pending_units} {medicine.unit}) will reduce/waive "
            f"this order once approved."
            if pending_units > 0
            else ""
        )
        rationale = (
            f"Authorized effective stock ({effective_stock} {medicine.unit}{offset_note}) is at "
            f"or below ROP ({reorder_point} {medicine.unit}) for {effective_lead_time}-day lead "
            f"time at {demand:.2f} {medicine.unit}/day demand.{pending_note}"
        )

        recommendations.append(
            ProcurementRecommendation(
                facility_id=facility_id,
                medicine_id=medicine_id,
                current_usable_stock=pred.current_usable_stock,
                planned_inbound_transfer_units=inbound,
                planned_outbound_transfer_units=outbound,
                effective_stock=effective_stock,
                reorder_point_units=reorder_point,
                recommended_order_quantity=order_qty,
                lead_time_days=effective_lead_time,
                estimated_cost_usd=order_qty * medicine.unit_cost_usd,
                urgency=urgency,
                rationale=rationale,
            )
        )

    urgency_rank = {
        RiskSeverity.CRITICAL: 0,
        RiskSeverity.HIGH: 1,
        RiskSeverity.MODERATE: 2,
        RiskSeverity.LOW: 3,
        RiskSeverity.HEALTHY: 4,
    }
    recommendations.sort(
        key=lambda r: (urgency_rank[r.urgency], -r.estimated_cost_usd, r.facility_id)
    )
    return recommendations
