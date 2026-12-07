"""Typed domain models for healthcare facilities, inventory batches, and intelligence outputs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from medpulse.domain.enums import (
    ExpiryMitigationAction,
    ProposalStatus,
    RiskSeverity,
    StorageRequirement,
)


@dataclass(frozen=True, slots=True)
class Facility:
    """A healthcare facility (hospital, clinic, or regional pharmacy hub)."""

    facility_id: str
    name: str
    facility_type: str
    region: str
    latitude: float
    longitude: float
    has_cold_chain: bool = True
    max_inbound_capacity_units: int = 5000

    def to_dict(self) -> dict[str, Any]:
        return {
            "facility_id": self.facility_id,
            "name": self.name,
            "facility_type": self.facility_type,
            "region": self.region,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "has_cold_chain": self.has_cold_chain,
            "max_inbound_capacity_units": self.max_inbound_capacity_units,
        }


@dataclass(frozen=True, slots=True)
class MedicineSpec:
    """Catalog metadata and supply-chain parameters for a medicine."""

    medicine_id: str
    name: str
    category: str
    unit: str = "units"
    unit_cost_usd: float = 10.0
    lead_time_days: int = 5
    min_order_quantity: int = 20
    storage: StorageRequirement = StorageRequirement.AMBIENT
    criticality_weight: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "medicine_id": self.medicine_id,
            "name": self.name,
            "category": self.category,
            "unit": self.unit,
            "unit_cost_usd": self.unit_cost_usd,
            "lead_time_days": self.lead_time_days,
            "min_order_quantity": self.min_order_quantity,
            "storage": self.storage.value,
            "criticality_weight": self.criticality_weight,
        }


@dataclass(frozen=True, slots=True)
class InventoryBatch:
    """A lot-tracked inventory batch located at a specific facility."""

    batch_id: str
    facility_id: str
    medicine_id: str
    quantity: int
    expiry_date: date

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "facility_id": self.facility_id,
            "medicine_id": self.medicine_id,
            "quantity": self.quantity,
            "expiry_date": self.expiry_date.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class ConsumptionRecord:
    """Historical daily consumption series for a facility-medicine pair."""

    facility_id: str
    medicine_id: str
    daily_usage: tuple[float, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "facility_id": self.facility_id,
            "medicine_id": self.medicine_id,
            "daily_usage": list(self.daily_usage),
        }


@dataclass(frozen=True, slots=True)
class StockoutPrediction:
    """Output of Predictive Stockout Intelligence for a facility-medicine pair."""

    facility_id: str
    medicine_id: str
    current_usable_stock: int
    expired_stock: int
    predicted_daily_demand: float
    demand_std_dev: float
    demand_trend_per_day: float
    days_until_stockout: float | None
    projected_stockout_date: date | None
    confidence_interval_days: tuple[float, float] | None
    severity: RiskSeverity

    def to_dict(self) -> dict[str, Any]:
        return {
            "facility_id": self.facility_id,
            "medicine_id": self.medicine_id,
            "current_usable_stock": self.current_usable_stock,
            "expired_stock": self.expired_stock,
            "predicted_daily_demand": round(self.predicted_daily_demand, 2),
            "demand_std_dev": round(self.demand_std_dev, 2),
            "demand_trend_per_day": round(self.demand_trend_per_day, 3),
            "days_until_stockout": (
                round(self.days_until_stockout, 1) if self.days_until_stockout is not None else None
            ),
            "projected_stockout_date": (
                self.projected_stockout_date.isoformat()
                if self.projected_stockout_date is not None
                else None
            ),
            "confidence_interval_days": (
                [
                    round(self.confidence_interval_days[0], 1),
                    round(self.confidence_interval_days[1], 1),
                ]
                if self.confidence_interval_days is not None
                else None
            ),
            "severity": self.severity.value,
        }


@dataclass(frozen=True, slots=True)
class ExpiryRisk:
    """Output of Medicine Expiry Intelligence for an at-risk batch."""

    batch_id: str
    facility_id: str
    medicine_id: str
    quantity: int
    expiry_date: date
    days_until_expiry: int
    projected_consumed_before_expiry: int
    projected_waste_units: int
    estimated_waste_value_usd: float
    severity: RiskSeverity
    recommended_action: ExpiryMitigationAction

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "facility_id": self.facility_id,
            "medicine_id": self.medicine_id,
            "quantity": self.quantity,
            "expiry_date": self.expiry_date.isoformat(),
            "days_until_expiry": self.days_until_expiry,
            "projected_consumed_before_expiry": self.projected_consumed_before_expiry,
            "projected_waste_units": self.projected_waste_units,
            "estimated_waste_value_usd": round(self.estimated_waste_value_usd, 2),
            "severity": self.severity.value,
            "recommended_action": self.recommended_action.value,
        }


@dataclass(frozen=True, slots=True)
class TransferProposal:
    """Output of Smart Resource Redistribution matching surplus to deficit."""

    proposal_id: str
    medicine_id: str
    source_facility_id: str
    target_facility_id: str
    batch_id: str
    quantity: int
    distance_km: float
    estimated_transit_days: float
    batch_days_to_expiry_at_arrival: int
    donor_days_of_supply_after_transfer: float | None
    target_days_of_supply_after_transfer: float | None
    units_saved_from_expiry: int
    estimated_value_saved_usd: float
    feasibility_score: float
    status: ProposalStatus = ProposalStatus.PENDING

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "medicine_id": self.medicine_id,
            "source_facility_id": self.source_facility_id,
            "target_facility_id": self.target_facility_id,
            "batch_id": self.batch_id,
            "quantity": self.quantity,
            "distance_km": round(self.distance_km, 1),
            "estimated_transit_days": round(self.estimated_transit_days, 2),
            "batch_days_to_expiry_at_arrival": self.batch_days_to_expiry_at_arrival,
            "donor_days_of_supply_after_transfer": (
                round(self.donor_days_of_supply_after_transfer, 1)
                if self.donor_days_of_supply_after_transfer is not None
                else None
            ),
            "target_days_of_supply_after_transfer": (
                round(self.target_days_of_supply_after_transfer, 1)
                if self.target_days_of_supply_after_transfer is not None
                else None
            ),
            "units_saved_from_expiry": self.units_saved_from_expiry,
            "estimated_value_saved_usd": round(self.estimated_value_saved_usd, 2),
            "feasibility_score": round(self.feasibility_score, 1),
            "status": self.status.value,
        }


@dataclass(frozen=True, slots=True)
class ProcurementRecommendation:
    """Output of Intelligent Procurement Planning factoring in transfers and lead time."""

    facility_id: str
    medicine_id: str
    current_usable_stock: int
    planned_inbound_transfer_units: int
    planned_outbound_transfer_units: int
    effective_stock: int
    reorder_point_units: int
    recommended_order_quantity: int
    lead_time_days: int
    estimated_cost_usd: float
    urgency: RiskSeverity
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "facility_id": self.facility_id,
            "medicine_id": self.medicine_id,
            "current_usable_stock": self.current_usable_stock,
            "planned_inbound_transfer_units": self.planned_inbound_transfer_units,
            "planned_outbound_transfer_units": self.planned_outbound_transfer_units,
            "effective_stock": self.effective_stock,
            "reorder_point_units": self.reorder_point_units,
            "recommended_order_quantity": self.recommended_order_quantity,
            "lead_time_days": self.lead_time_days,
            "estimated_cost_usd": round(self.estimated_cost_usd, 2),
            "urgency": self.urgency.value,
            "rationale": self.rationale,
        }


@dataclass(frozen=True, slots=True)
class DecisionInsight:
    """Output of AI Decision Intelligence explaining causes, scope, and impact."""

    insight_id: str
    title: str
    severity: RiskSeverity
    medicine_id: str
    affected_facilities: tuple[str, ...]
    why_it_occurs: str
    recommended_action: str
    quantified_impact: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "insight_id": self.insight_id,
            "title": self.title,
            "severity": self.severity.value,
            "medicine_id": self.medicine_id,
            "affected_facilities": list(self.affected_facilities),
            "why_it_occurs": self.why_it_occurs,
            "recommended_action": self.recommended_action,
            "quantified_impact": self.quantified_impact,
            "evidence": self.evidence,
        }


@dataclass(frozen=True, slots=True)
class SupplyScenario:
    """Complete snapshot of a healthcare supply network ready for analysis."""

    scenario_id: str
    name: str
    description: str
    reference_date: date
    facilities: tuple[Facility, ...]
    medicines: tuple[MedicineSpec, ...]
    batches: tuple[InventoryBatch, ...]
    consumption_records: tuple[ConsumptionRecord, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "name": self.name,
            "description": self.description,
            "reference_date": self.reference_date.isoformat(),
            "facilities": [f.to_dict() for f in self.facilities],
            "medicines": [m.to_dict() for m in self.medicines],
            "batches": [b.to_dict() for b in self.batches],
            "consumption_records": [c.to_dict() for c in self.consumption_records],
        }
