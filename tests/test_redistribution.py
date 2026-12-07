"""Unit tests for Smart Resource Redistribution constraints and matching."""

from __future__ import annotations

import unittest
from datetime import date, timedelta

from medpulse.config import SupplyChainConfig
from medpulse.domain import (
    ConsumptionRecord,
    Facility,
    InventoryBatch,
    MedicineSpec,
    StorageRequirement,
    SupplyScenario,
)
from medpulse.engine.pipeline import analyze_supply_network


class RedistributionTests(unittest.TestCase):
    def test_cold_chain_constraint_blocks_non_cold_chain_facility(self) -> None:
        ref = date(2026, 12, 7)
        facs = (
            Facility("DONOR", "Donor Hub", "Hub", "West", 12.97, 77.59, has_cold_chain=True),
            Facility(
                "NO-COLD", "Clinic No Cold", "Clinic", "East", 12.98, 77.60, has_cold_chain=False
            ),
        )
        meds = (
            MedicineSpec(
                "INS",
                "Insulin",
                "Endo",
                storage=StorageRequirement.COLD_CHAIN,
                unit_cost_usd=20.0,
            ),
        )
        batches = (
            InventoryBatch("B1", "DONOR", "INS", 100, ref + timedelta(days=60)),
            InventoryBatch("B2", "NO-COLD", "INS", 2, ref + timedelta(days=60)),
        )
        records = (
            ConsumptionRecord("DONOR", "INS", (1.0,) * 7),
            ConsumptionRecord("NO-COLD", "INS", (2.0,) * 7),
        )
        scenario = SupplyScenario(
            "cold_test", "Cold Test", "Desc", ref, facs, meds, batches, records
        )
        report = analyze_supply_network(scenario)
        self.assertEqual(len(report.transfer_proposals), 0)

    def test_distance_and_shelf_life_constraints_are_enforced(self) -> None:
        ref = date(2026, 12, 7)
        facs = (
            Facility("DONOR", "Donor", "Hub", "W", 12.97, 77.59, has_cold_chain=True),
            # > 330 km away
            Facility("FAR", "Far Clinic", "Clinic", "N", 16.00, 77.59, has_cold_chain=True),
            Facility("NEAR", "Near Clinic", "Clinic", "S", 12.99, 77.61, has_cold_chain=True),
        )
        meds = (MedicineSpec("MED-A", "Med A", "General", unit_cost_usd=10.0),)
        batches = (
            # Too close to expiry (only 4 days left < min_usable_shelf_life_days=7)
            InventoryBatch("B-SHORT", "DONOR", "MED-A", 80, ref + timedelta(days=4)),
            # Healthy batch
            InventoryBatch("B-GOOD", "DONOR", "MED-A", 80, ref + timedelta(days=45)),
            InventoryBatch("B-FAR", "FAR", "MED-A", 2, ref + timedelta(days=45)),
            InventoryBatch("B-NEAR", "NEAR", "MED-A", 2, ref + timedelta(days=45)),
        )
        records = (
            ConsumptionRecord("DONOR", "MED-A", (1.0,) * 7),
            ConsumptionRecord("FAR", "MED-A", (2.0,) * 7),
            ConsumptionRecord("NEAR", "MED-A", (2.0,) * 7),
        )
        scenario = SupplyScenario(
            "dist_test", "Dist Test", "Desc", ref, facs, meds, batches, records
        )
        cfg = SupplyChainConfig(max_transfer_distance_km=100.0)
        report = analyze_supply_network(scenario, cfg)

        # Far clinic is >100km away, and B-SHORT expires too soon to transfer.
        self.assertEqual(len(report.transfer_proposals), 1)
        proposal = report.transfer_proposals[0]
        self.assertEqual(proposal.target_facility_id, "NEAR")
        self.assertEqual(proposal.batch_id, "B-GOOD")
        self.assertGreaterEqual(proposal.batch_days_to_expiry_at_arrival, 7)


if __name__ == "__main__":
    unittest.main()
