"""Unit tests for the Intelligent Procurement Planning engine."""

from __future__ import annotations

import unittest

from medchain.config import SupplyChainConfig
from medchain.domain import (
    MedicineSpec,
    ProposalStatus,
    RiskSeverity,
    StockoutPrediction,
    TransferProposal,
)
from medchain.engine.procurement import generate_procurement_plan


class ProcurementTests(unittest.TestCase):
    def test_inbound_transfers_offset_procurement_need(self) -> None:
        meds = {
            "MED-X": MedicineSpec(
                "MED-X", "Med X", "General", unit_cost_usd=10.0, lead_time_days=5, min_order_quantity=20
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
        # Large inbound transfer of 80 units puts effective stock (85) above ROP (24).
        transfers = [
            TransferProposal(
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
                status=ProposalStatus.PENDING,
            )
        ]

        plan_with_transfer = generate_procurement_plan(meds, preds, transfers, SupplyChainConfig())
        self.assertEqual(len(plan_with_transfer), 0)

        plan_without_transfer = generate_procurement_plan(meds, preds, [], SupplyChainConfig())
        self.assertEqual(len(plan_without_transfer), 1)
        self.assertEqual(plan_without_transfer[0].urgency, RiskSeverity.CRITICAL)
        self.assertGreaterEqual(plan_without_transfer[0].recommended_order_quantity, 20)


if __name__ == "__main__":
    unittest.main()
