"""Unit tests for the AI Decision Intelligence engine."""

from __future__ import annotations

import os
import unittest

from medchain.data import build_challenge_baseline
from medchain.engine.decision_intel import generate_executive_briefing
from medchain.engine.pipeline import analyze_supply_network


class DecisionIntelTests(unittest.TestCase):
    def test_insights_explain_root_cause_facilities_and_impact(self) -> None:
        report = analyze_supply_network(build_challenge_baseline())
        self.assertGreaterEqual(len(report.decision_insights), 1)

        med_x_insights = [
            ins
            for ins in report.decision_insights
            if ins.medicine_id == "MED-X" and "FAC-A" in ins.affected_facilities
        ]
        self.assertTrue(med_x_insights)
        insight = med_x_insights[0]
        self.assertIn("4.0 days", insight.why_it_occurs)
        self.assertIn("FAC-B", insight.affected_facilities)
        self.assertIn("transfer", insight.recommended_action.lower())
        self.assertIn("extends", insight.quantified_impact.lower())

    def test_offline_executive_briefing_without_api_key(self) -> None:
        previous = os.environ.pop("GEMINI_API_KEY", None)
        try:
            report = analyze_supply_network(build_challenge_baseline())
            briefing = generate_executive_briefing(report.summary, report.decision_insights)
            self.assertIn("Network Summary:", briefing)
        finally:
            if previous is not None:
                os.environ["GEMINI_API_KEY"] = previous


if __name__ == "__main__":
    unittest.main()
