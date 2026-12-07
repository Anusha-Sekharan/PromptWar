"""Unit tests for the Medicine Expiry Intelligence (FEFO) engine."""

from __future__ import annotations

import unittest
from datetime import date, timedelta

from medchain.config import SupplyChainConfig
from medchain.domain import (
    ConsumptionRecord,
    ExpiryMitigationAction,
    InventoryBatch,
    MedicineSpec,
    RiskSeverity,
)
from medchain.engine.expiry import analyze_expiry_risks
from medchain.engine.forecasting import predict_stockouts


class ExpiryTests(unittest.TestCase):
    def test_fefo_consumption_calculates_exact_projected_waste(self) -> None:
        ref = date(2026, 12, 7)
        meds = {"MED-X": MedicineSpec("MED-X", "Med X", "General", unit_cost_usd=10.0)}
        # 50 units expiring in 20 days at 2.0/day demand -> 40 consumed, 10 wasted.
        batches = (
            InventoryBatch("B-EARLY", "FAC-B", "MED-X", 50, ref + timedelta(days=20)),
            InventoryBatch("B-LATE", "FAC-B", "MED-X", 60, ref + timedelta(days=120)),
        )
        records = (ConsumptionRecord("FAC-B", "MED-X", (2.0,) * 10),)
        cfg = SupplyChainConfig()
        preds = {
            (p.facility_id, p.medicine_id): p
            for p in predict_stockouts(batches, records, ref, cfg)
        }

        risks = analyze_expiry_risks(batches, meds, preds, ref, cfg)
        early = [r for r in risks if r.batch_id == "B-EARLY"]
        self.assertEqual(len(early), 1)
        self.assertEqual(early[0].projected_consumed_before_expiry, 40)
        self.assertEqual(early[0].projected_waste_units, 10)
        self.assertAlmostEqual(early[0].estimated_waste_value_usd, 100.0)
        self.assertEqual(early[0].recommended_action, ExpiryMitigationAction.REDISTRIBUTE_PRIORITY)

    def test_already_expired_batch_flagged_for_quarantine(self) -> None:
        ref = date(2026, 12, 7)
        meds = {"MED-X": MedicineSpec("MED-X", "Med X", "General", unit_cost_usd=5.0)}
        batches = (InventoryBatch("B-EXP", "FAC-A", "MED-X", 12, ref - timedelta(days=3)),)
        cfg = SupplyChainConfig()

        risks = analyze_expiry_risks(batches, meds, {}, ref, cfg)
        self.assertEqual(len(risks), 1)
        self.assertEqual(risks[0].severity, RiskSeverity.CRITICAL)
        self.assertEqual(risks[0].recommended_action, ExpiryMitigationAction.QUARANTINE_EXPIRED)
        self.assertEqual(risks[0].projected_waste_units, 12)


if __name__ == "__main__":
    unittest.main()
