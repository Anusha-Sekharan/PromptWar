"""Unit tests for the Intelligent Procurement Planning engine."""

from __future__ import annotations

import unittest

from medpulse.config import SupplyChainConfig
from medpulse.domain import (
    MedicineSpec,
    ProposalStatus,
    RiskSeverity,
    StockoutPrediction,
    TransferProposal,
)
from medpulse.engine.procurement import generate_procurement_plan


def _sample_transfer(status: ProposalStatus) -> TransferProposal:
    return TransferProposal(
        proposal_id="TRF-0001",
        medicine_id="MED-X",
        source_facility_id="FAC-B",
        target_facility_id="FAC-A",
        batch_id="BX-B1",
        quantity=80,
        distance_km=12.0,
        estimated_transit_days=0.3,
        batch_days_to_expiry_at_arrival=25,
        donor_days_of_supply_after_transfer=20.0,
        target_days_of_supply_after_transfer=42.5,
        units_saved_from_expiry=20,
        estimated_value_saved_usd=200.0,
        feasibility_score=92.0,
        status=status,
    )


class ProcurementTests(unittest.TestCase):
    def test_only_authorized_transfers_reduce_mandatory_procurement(self) -> None:
        meds = {
            "MED-X": MedicineSpec(
                "MED-X",
                "Med X",
                "General",
                unit_cost_usd=10.0,
                lead_time_days=5,
                min_order_quantity=20,
            )
        }
        preds = {
            ("FAC-A", "MED-X"): StockoutPrediction(
                facility_id="FAC-A",
                medicine_id="MED-X",
                current_usable_stock=5,
                expired_stock=0,
                predicted_daily_demand=2.0,
                demand_std_dev=0.2,
                demand_trend_per_day=0.0,
                days_until_stockout=2.5,
                projected_stockout_date=None,
                confidence_interval_days=None,
                severity=RiskSeverity.CRITICAL,
            )
        }

        # Pending transfer must NOT hide the shortage before authorization.
        pending_plan = generate_procurement_plan(
            meds, preds, [_sample_transfer(ProposalStatus.PENDING)], SupplyChainConfig()
        )
        self.assertEqual(len(pending_plan), 1)
        self.assertIn("Pending inbound transfer", pending_plan[0].rationale)

        # Approved transfer offsets effective stock above ROP -> order waived.
        approved_plan = generate_procurement_plan(
            meds, preds, [_sample_transfer(ProposalStatus.APPROVED)], SupplyChainConfig()
        )
        self.assertEqual(len(approved_plan), 0)

        # Rejected transfer leaves full emergency purchase order required.
        rejected_plan = generate_procurement_plan(
            meds, preds, [_sample_transfer(ProposalStatus.REJECTED)], SupplyChainConfig()
        )
        self.assertEqual(len(rejected_plan), 1)
        self.assertEqual(rejected_plan[0].urgency, RiskSeverity.CRITICAL)


if __name__ == "__main__":
    unittest.main()
