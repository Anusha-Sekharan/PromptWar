"""Unified intelligence pipeline orchestrating all 5 supply-chain engines."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from medchain.config import SupplyChainConfig
from medchain.domain import (
    DecisionInsight,
    ExpiryRisk,
    Facility,
    MedicineSpec,
    ProcurementRecommendation,
    ProposalStatus,
    RiskSeverity,
    StockoutPrediction,
    SupplyScenario,
    TransferProposal,
)
from medchain.engine.decision_intel import build_decision_insights, generate_executive_briefing
from medchain.engine.expiry import analyze_expiry_risks
from medchain.engine.forecasting import predict_stockouts
from medchain.engine.procurement import generate_procurement_plan
from medchain.engine.redistribution import generate_redistribution_plan


@dataclass(frozen=True, slots=True)
class SupplyIntelligenceReport:
    """Complete analytical report produced by running all 5 MedChain AI engines."""

    scenario: SupplyScenario
    config: SupplyChainConfig
    stockout_predictions: list[StockoutPrediction]
    expiry_risks: list[ExpiryRisk]
    transfer_proposals: list[TransferProposal]
    procurement_recommendations: list[ProcurementRecommendation]
    decision_insights: list[DecisionInsight]
    summary: dict[str, Any]
    executive_briefing: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario.to_dict(),
            "summary": self.summary,
            "executive_briefing": self.executive_briefing,
            "stockout_predictions": [p.to_dict() for p in self.stockout_predictions],
            "expiry_risks": [r.to_dict() for r in self.expiry_risks],
            "transfer_proposals": [t.to_dict() for t in self.transfer_proposals],
            "procurement_recommendations": [
                p.to_dict() for p in self.procurement_recommendations
            ],
            "decision_insights": [d.to_dict() for d in self.decision_insights],
        }


def analyze_supply_network(
    scenario: SupplyScenario,
    config: SupplyChainConfig | None = None,
    *,
    proposal_statuses: dict[str, ProposalStatus] | None = None,
    include_llm_briefing: bool = False,
) -> SupplyIntelligenceReport:
    """Run all five MedChain AI intelligence modules over a SupplyScenario."""
    cfg = config or SupplyChainConfig()
    facilities_map: dict[str, Facility] = {f.facility_id: f for f in scenario.facilities}
    medicines_map: dict[str, MedicineSpec] = {m.medicine_id: m for m in scenario.medicines}

    # 1. Predictive Stockout Intelligence
    stockouts = predict_stockouts(
        scenario.batches,
        scenario.consumption_records,
        scenario.reference_date,
        cfg,
    )
    pred_map = {(p.facility_id, p.medicine_id): p for p in stockouts}

    # 2. Medicine Expiry Intelligence
    expiry_risks = analyze_expiry_risks(
        scenario.batches,
        medicines_map,
        pred_map,
        scenario.reference_date,
        cfg,
    )

    # 3. Smart Resource Redistribution
    transfers = generate_redistribution_plan(
        facilities_map,
        medicines_map,
        scenario.batches,
        pred_map,
        expiry_risks,
        scenario.reference_date,
        cfg,
    )

    if proposal_statuses:
        transfers = [
            replace(t, status=proposal_statuses.get(t.proposal_id, t.status))
            for t in transfers
        ]

    # 4. Intelligent Procurement Planning (credits authorized transfers cleanly)
    procurements = generate_procurement_plan(
        medicines_map,
        pred_map,
        transfers,
        cfg,
    )

    # 5. AI Decision Intelligence
    insights = build_decision_insights(
        facilities_map,
        medicines_map,
        stockouts,
        expiry_risks,
        transfers,
        procurements,
    )

    critical_count = sum(1 for p in stockouts if p.severity == RiskSeverity.CRITICAL)
    high_count = sum(1 for p in stockouts if p.severity == RiskSeverity.HIGH)
    total_waste_units = sum(r.projected_waste_units for r in expiry_risks)
    total_waste_value = sum(r.estimated_waste_value_usd for r in expiry_risks)

    active_transfers = [t for t in transfers if t.status != ProposalStatus.REJECTED]
    total_saved_units = sum(t.units_saved_from_expiry for t in active_transfers)
    total_saved_value = sum(t.estimated_value_saved_usd for t in active_transfers)
    total_transfer_units = sum(t.quantity for t in active_transfers)
    total_procurement_cost = sum(p.estimated_cost_usd for p in procurements)

    mitigated_pairs = {
        (t.target_facility_id, t.medicine_id)
        for t in active_transfers
        if t.target_days_of_supply_after_transfer is not None
        and t.target_days_of_supply_after_transfer > cfg.critical_stockout_days
    }
    urgent_pairs = {
        (p.facility_id, p.medicine_id)
        for p in stockouts
        if p.severity in {RiskSeverity.CRITICAL, RiskSeverity.HIGH}
    }
    shortages_mitigated = len(urgent_pairs & mitigated_pairs)

    summary: dict[str, Any] = {
        "facility_count": len(scenario.facilities),
        "medicine_count": len(scenario.medicines),
        "batch_count": len(scenario.batches),
        "critical_stockout_count": critical_count,
        "high_stockout_count": high_count,
        "shortages_mitigated_by_transfer": shortages_mitigated,
        "expiry_alert_count": len(expiry_risks),
        "projected_waste_units_before_transfer": total_waste_units,
        "projected_waste_value_before_transfer_usd": round(total_waste_value, 2),
        "transfer_proposal_count": len(active_transfers),
        "total_transfer_units": total_transfer_units,
        "total_units_saved_from_expiry": total_saved_units,
        "total_value_saved_usd": round(total_saved_value, 2),
        "procurement_count": len(procurements),
        "total_procurement_cost_usd": round(total_procurement_cost, 2),
        "insight_count": len(insights),
    }

    briefing = (
        generate_executive_briefing(summary, insights)
        if include_llm_briefing
        else (
            f"Network Summary: {critical_count} critical and {high_count} high stockout risks; "
            f"{len(active_transfers)} transfer proposals moving {total_transfer_units} units "
            f"({total_saved_units} rescued from expiry, ${total_saved_value:.2f} saved); "
            f"{len(procurements)} procurement orders (${total_procurement_cost:.2f})."
        )
    )

    return SupplyIntelligenceReport(
        scenario=scenario,
        config=cfg,
        stockout_predictions=stockouts,
        expiry_risks=expiry_risks,
        transfer_proposals=transfers,
        procurement_recommendations=procurements,
        decision_insights=insights,
        summary=summary,
        executive_briefing=briefing,
    )
