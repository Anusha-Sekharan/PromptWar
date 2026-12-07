"""Efficiency and scalability benchmark tests for MedChain AI."""

from __future__ import annotations

import time
import unittest
from datetime import date, timedelta

from medchain.domain import (
    ConsumptionRecord,
    Facility,
    InventoryBatch,
    MedicineSpec,
    SupplyScenario,
)
from medchain.engine import analyze_supply_network


class EfficiencyTests(unittest.TestCase):
    def test_large_network_1000_batches_completes_under_250ms(self) -> None:
        ref = date(2026, 12, 7)
        facilities = tuple(
            Facility(
                facility_id=f"FAC-{i:03d}",
                name=f"Facility {i}",
                facility_type="Hospital",
                region="Metro",
                latitude=12.9 + (i % 10) * 0.03,
                longitude=77.5 + (i // 10) * 0.03,
                has_cold_chain=True,
            )
            for i in range(50)
        )
        medicines = tuple(
            MedicineSpec(
                medicine_id=f"MED-{m:02d}",
                name=f"Medicine {m}",
                category="Essential",
                unit_cost_usd=10.0 + m,
            )
            for m in range(20)
        )

        batches: list[InventoryBatch] = []
        records: list[ConsumptionRecord] = []
        for fi in range(50):
            for mi in range(20):
                qty = 4 if (fi + mi) % 4 == 0 else 120
                batches.append(
                    InventoryBatch(
                        batch_id=f"B-{fi}-{mi}",
                        facility_id=f"FAC-{fi:03d}",
                        medicine_id=f"MED-{mi:02d}",
                        quantity=qty,
                        expiry_date=ref + timedelta(days=15 + ((fi + mi) % 60)),
                    )
                )
                records.append(
                    ConsumptionRecord(
                        facility_id=f"FAC-{fi:03d}",
                        medicine_id=f"MED-{mi:02d}",
                        daily_usage=(2.0,) * 14,
                    )
                )

        scenario = SupplyScenario(
            scenario_id="perf_1000",
            name="Benchmark 1000 Batches",
            description="Performance test network",
            reference_date=ref,
            facilities=facilities,
            medicines=medicines,
            batches=tuple(batches),
            consumption_records=tuple(records),
        )

        start = time.perf_counter()
        report = analyze_supply_network(scenario)
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        self.assertEqual(report.summary["batch_count"], 1000)
        self.assertLess(elapsed_ms, 250.0, f"Pipeline took {elapsed_ms:.1f} ms")


if __name__ == "__main__":
    unittest.main()
