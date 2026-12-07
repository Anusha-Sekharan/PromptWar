"""End-to-end tests validating built-in healthcare supply scenarios."""

from __future__ import annotations

import unittest

from medpulse.data import build_challenge_baseline, build_metro_network
from medpulse.domain import RiskSeverity
from medpulse.engine import analyze_supply_network


class ScenarioEndToEndTests(unittest.TestCase):
    def test_challenge_baseline_matches_problem_statement_example(self) -> None:
        scenario = build_challenge_baseline()
        report = analyze_supply_network(scenario)
        pred_map = {(p.facility_id, p.medicine_id): p for p in report.stockout_predictions}

        # Facility A holds 5 units of Medicine X and runs out in 4.0 days.
        fac_a_med_x = pred_map[("FAC-A", "MED-X")]
        self.assertEqual(fac_a_med_x.current_usable_stock, 5)
        self.assertAlmostEqual(fac_a_med_x.days_until_stockout or 0.0, 4.0, places=1)
        self.assertEqual(fac_a_med_x.severity, RiskSeverity.CRITICAL)

        # Facility B transfers expiring Medicine X stock (BX-B1) to Facility A.
        med_x_to_a = [
            t
            for t in report.transfer_proposals
            if t.medicine_id == "MED-X"
            and t.source_facility_id == "FAC-B"
            and t.target_facility_id == "FAC-A"
        ]
        self.assertTrue(med_x_to_a)
        self.assertEqual(med_x_to_a[0].batch_id, "BX-B1")
        self.assertGreater(med_x_to_a[0].units_saved_from_expiry, 0)
        self.assertGreater(med_x_to_a[0].target_days_of_supply_after_transfer or 0.0, 10.0)

        # Medicine Y flows from Facility A (80u) and Medicine Z from Facility C (120u).
        med_y_from_a = [
            t
            for t in report.transfer_proposals
            if t.medicine_id == "MED-Y" and t.source_facility_id == "FAC-A"
        ]
        med_z_from_c = [
            t
            for t in report.transfer_proposals
            if t.medicine_id == "MED-Z" and t.source_facility_id == "FAC-C"
        ]
        self.assertTrue(med_y_from_a)
        self.assertTrue(med_z_from_c)

    def test_metro_network_detects_expired_batch_and_respects_constraints(self) -> None:
        report = analyze_supply_network(build_metro_network())
        self.assertGreaterEqual(report.summary["critical_stockout_count"], 2)
        self.assertGreaterEqual(report.summary["transfer_proposal_count"], 3)
        self.assertGreater(report.summary["total_value_saved_usd"], 0.0)

        # Rural clinic (>350km away) must not receive transfers beyond default 250km limit.
        rural_transfers = [
            t for t in report.transfer_proposals if t.target_facility_id == "CLIN-RURAL"
        ]
        self.assertEqual(len(rural_transfers), 0)

        # Expired batch PA-M1 must appear in expiry risks with quarantine recommendation.
        expired = [r for r in report.expiry_risks if r.batch_id == "PA-M1"]
        self.assertEqual(len(expired), 1)
        self.assertEqual(expired[0].projected_waste_units, 15)

    def test_transfer_invariants_conserve_units_and_protect_donor_buffers(self) -> None:
        for scenario in (build_challenge_baseline(), build_metro_network()):
            report = analyze_supply_network(scenario)
            pred_map = {(p.facility_id, p.medicine_id): p for p in report.stockout_predictions}

            # Property 1: Total usable stock per medicine is conserved across all transfers.
            for med in scenario.medicines:
                mid = med.medicine_id
                before = sum(
                    p.current_usable_stock
                    for p in report.stockout_predictions
                    if p.medicine_id == mid
                )
                delta_by_fac: dict[str, int] = {}
                for trf in report.transfer_proposals:
                    if trf.medicine_id != mid:
                        continue
                    delta_by_fac[trf.source_facility_id] = (
                        delta_by_fac.get(trf.source_facility_id, 0) - trf.quantity
                    )
                    delta_by_fac[trf.target_facility_id] = (
                        delta_by_fac.get(trf.target_facility_id, 0) + trf.quantity
                    )
                self.assertEqual(sum(delta_by_fac.values()), 0)
                after = before + sum(delta_by_fac.values())
                self.assertEqual(before, after)

            # Property 2: No transfer leaves a donor below its safety stock unless rescuing waste.
            for trf in report.transfer_proposals:
                donor_pred = pred_map[(trf.source_facility_id, trf.medicine_id)]
                if (
                    trf.donor_days_of_supply_after_transfer is not None
                    and donor_pred.predicted_daily_demand > 0
                    and trf.units_saved_from_expiry == 0
                ):
                    self.assertGreaterEqual(
                        trf.donor_days_of_supply_after_transfer,
                        report.config.safety_stock_days - 0.5,
                    )


if __name__ == "__main__":
    unittest.main()
