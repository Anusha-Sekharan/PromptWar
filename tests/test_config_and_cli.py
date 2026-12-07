"""Unit tests for SupplyChainConfig validation and CLI entry point."""

from __future__ import annotations

import contextlib
import io
import json
import unittest

from medpulse.__main__ import main
from medpulse.config import SupplyChainConfig


class ConfigAndCliTests(unittest.TestCase):
    def test_config_rejects_invalid_hyperparameters(self) -> None:
        with self.assertRaises(ValueError):
            SupplyChainConfig(ewma_alpha=0.0)
        with self.assertRaises(ValueError):
            SupplyChainConfig(trend_weight=1.5)
        with self.assertRaises(ValueError):
            SupplyChainConfig(critical_stockout_days=12.0, high_stockout_days=8.0)
        with self.assertRaises(ValueError):
            SupplyChainConfig(safety_stock_days=20.0, target_coverage_days=10.0)
        with self.assertRaises(ValueError):
            SupplyChainConfig(demand_multiplier=0.0)

    def test_cli_json_and_invalid_scenario_exit_codes(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main(["--cli", "--json", "--scenario", "challenge_baseline"])
        self.assertEqual(code, 0)
        parsed = json.loads(stdout.getvalue())
        self.assertEqual(parsed["scenario"]["scenario_id"], "challenge_baseline")
        self.assertIn("transfer_proposals", parsed)

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            bad_code = main(["--cli", "--scenario", "does_not_exist"])
        self.assertEqual(bad_code, 1)
        self.assertIn("Unknown scenario", stderr.getvalue())

    def test_cli_text_report_outputs_all_intelligence_sections(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main(["--cli", "--scenario", "challenge_baseline"])
        self.assertEqual(code, 0)
        text = stdout.getvalue()
        self.assertIn("Predictive Stockout Alerts", text)
        self.assertIn("Smart Redistribution Proposals", text)
        self.assertIn("Procurement Recommendations", text)
        self.assertIn("AI Decision Intelligence", text)


if __name__ == "__main__":
    unittest.main()
