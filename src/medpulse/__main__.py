"""CLI and web server entry point for MedPulse AI."""

from __future__ import annotations

import argparse
import json
import os
import sys

from medpulse.api.server import create_server
from medpulse.config import SupplyChainConfig
from medpulse.data import get_scenario, list_scenarios
from medpulse.engine import analyze_supply_network


def _print_cli_report(scenario_id: str, config: SupplyChainConfig, as_json: bool) -> int:
    try:
        scenario = get_scenario(scenario_id)
    except KeyError:
        valid = ", ".join(item["scenario_id"] for item in list_scenarios())
        print(f"Error: Unknown scenario '{scenario_id}'. Available: {valid}", file=sys.stderr)
        return 1

    report = analyze_supply_network(scenario, config)
    if as_json:
        print(json.dumps(report.to_dict(), indent=2))
        return 0

    print(f"=== MedPulse AI Supply Intelligence Report: {scenario.name} ===")
    print(report.executive_briefing)
    print("\n[1] Predictive Stockout Alerts:")
    for pred in report.stockout_predictions:
        dos = f"{pred.days_until_stockout:.1f}d" if pred.days_until_stockout is not None else "inf"
        print(
            f"  - {pred.facility_id} | {pred.medicine_id}: {pred.current_usable_stock} units "
            f"(demand {pred.predicted_daily_demand:.2f}/day, DoS={dos}, "
            f"severity={pred.severity.value})"
        )

    print("\n[2] Medicine Expiry Risks:")
    for risk in report.expiry_risks:
        print(
            f"  - {risk.batch_id} @ {risk.facility_id} ({risk.medicine_id}): "
            f"{risk.projected_waste_units}/{risk.quantity} waste in {risk.days_until_expiry}d "
            f"-> {risk.recommended_action.value}"
        )

    print("\n[3] Smart Redistribution Proposals:")
    for trf in report.transfer_proposals:
        print(
            f"  - {trf.proposal_id}: Move {trf.quantity} {trf.medicine_id} "
            f"({trf.batch_id}) {trf.source_facility_id} -> {trf.target_facility_id} "
            f"[{trf.distance_km:.1f} km, score={trf.feasibility_score:.1f}, "
            f"rescued={trf.units_saved_from_expiry}]"
        )

    print("\n[4] Procurement Recommendations:")
    for proc in report.procurement_recommendations:
        print(
            f"  - {proc.facility_id} | {proc.medicine_id}: Order {proc.recommended_order_quantity} "
            f"(${proc.estimated_cost_usd:.2f}, urgency={proc.urgency.value})"
        )

    print("\n[5] AI Decision Intelligence:")
    for ins in report.decision_insights[:5]:
        print(
            f"  * {ins.title}\n    Why: {ins.why_it_occurs}\n    Action: {ins.recommended_action}"
        )

    return 0


def main(argv: list[str] | None = None) -> int:
    """Launch either the accessible CLI intelligence report or the web dashboard."""
    parser = argparse.ArgumentParser(
        prog="medpulse",
        description="MedPulse AI: Predictive Medicine Supply Intelligence Platform",
    )
    parser.add_argument(
        "--cli",
        action="store_true",
        help="Run an accessible terminal report instead of starting the HTTP server.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output JSON when running in --cli mode.",
    )
    parser.add_argument(
        "--scenario",
        default="challenge_baseline",
        help="Scenario ID to analyze in --cli mode (default: challenge_baseline).",
    )
    parser.add_argument(
        "--demand-multiplier",
        type=float,
        default=1.0,
        help="Demand surge simulation multiplier (default: 1.0).",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("MEDPULSE_HOST", "127.0.0.1"),
        help="HTTP bind host (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("MEDPULSE_PORT", "8000")),
        help="HTTP bind port (default: 8000).",
    )
    args = parser.parse_args(argv)

    config = SupplyChainConfig(demand_multiplier=args.demand_multiplier)
    if args.cli:
        return _print_cli_report(args.scenario, config, args.json)

    server = create_server(host=args.host, port=args.port)
    print(f"MedPulse AI dashboard listening at http://{args.host}:{args.port}")
    if server.dev_credentials:
        print("Ephemeral development operator credentials (disabled in MEDPULSE_ENV=production):")
        for op_id, (role, secret_val) in server.dev_credentials.items():
            print(f"  - {op_id:<12} ({role.value:<21}) password: {secret_val}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down MedPulse AI server.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
