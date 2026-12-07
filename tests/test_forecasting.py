"""Unit tests for the Predictive Stockout Intelligence engine."""

from __future__ import annotations

import unittest
from datetime import date, timedelta

from medchain.config import SupplyChainConfig
from medchain.domain import ConsumptionRecord, InventoryBatch, RiskSeverity
from medchain.engine.forecasting import compute_ewma_and_trend, predict_stockouts


class ForecastingTests(unittest.TestCase):
    def test_constant_demand_yields_exact_days_until_stockout(self) -> None:
        ref = date(2026, 12, 7)
        batches = (InventoryBatch("B1", "FAC-A", "MED-X", 5, ref + timedelta(days=30)),)
        records = (ConsumptionRecord("FAC-A", "MED-X", (1.25,) * 10),)

        preds = predict_stockouts(batches, records, ref, SupplyChainConfig())
        self.assertEqual(len(preds), 1)
        pred = preds[0]
        self.assertAlmostEqual(pred.predicted_daily_demand, 1.25, places=3)
        self.assertAlmostEqual(pred.days_until_stockout or 0.0, 4.0, places=2)
        self.assertEqual(pred.severity, RiskSeverity.CRITICAL)
        self.assertEqual(pred.projected_stockout_date, ref + timedelta(days=4))

    def test_rising_trend_increases_projected_demand(self) -> None:
        series = (2.0, 3.0, 4.0, 5.0, 6.0, 7.0)
        projected, std_dev, slope = compute_ewma_and_trend(series, alpha=0.4, trend_weight=0.3)
        self.assertGreater(slope, 0.9)
        self.assertGreater(std_dev, 1.0)
        self.assertGreater(projected, 5.0)

    def test_expired_batches_excluded_from_usable_stock(self) -> None:
        ref = date(2026, 12, 7)
        batches = (
            InventoryBatch("OLD", "FAC-A", "MED-X", 50, ref - timedelta(days=1)),
            InventoryBatch("NEW", "FAC-A", "MED-X", 10, ref + timedelta(days=20)),
        )
        records = (ConsumptionRecord("FAC-A", "MED-X", (2.0,) * 7),)
        preds = predict_stockouts(batches, records, ref, SupplyChainConfig())
        self.assertEqual(preds[0].current_usable_stock, 10)
        self.assertEqual(preds[0].expired_stock, 50)
        self.assertAlmostEqual(preds[0].days_until_stockout or 0.0, 5.0, places=2)

    def test_zero_demand_reports_healthy_no_stockout(self) -> None:
        ref = date(2026, 12, 7)
        batches = (InventoryBatch("B1", "FAC-A", "MED-X", 25, ref + timedelta(days=30)),)
        preds = predict_stockouts(batches, (), ref, SupplyChainConfig())
        self.assertIsNone(preds[0].days_until_stockout)
        self.assertEqual(preds[0].severity, RiskSeverity.HEALTHY)

    def test_demand_multiplier_scales_days_until_stockout(self) -> None:
        ref = date(2026, 12, 7)
        batches = (InventoryBatch("B1", "FAC-A", "MED-X", 20, ref + timedelta(days=60)),)
        records = (ConsumptionRecord("FAC-A", "MED-X", (2.0,) * 7),)
        cfg = SupplyChainConfig(demand_multiplier=2.0)
        preds = predict_stockouts(batches, records, ref, cfg)
        self.assertAlmostEqual(preds[0].predicted_daily_demand, 4.0, places=3)
        self.assertAlmostEqual(preds[0].days_until_stockout or 0.0, 5.0, places=2)


if __name__ == "__main__":
    unittest.main()
