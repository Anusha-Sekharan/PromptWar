"""Simulated healthcare supply-chain scenarios.

Includes:
1. `challenge_baseline`: Exact three-facility, three-medicine scenario from the
   challenge specification (Facility A/B/C with Medicine X/Y/Z).
2. `metro_network`: Multi-tier regional healthcare network featuring cold-chain
   constraints, rising outbreak demand trends, and near-expiry batches.
"""

from __future__ import annotations

from datetime import date, timedelta

from medchain.domain import (
    ConsumptionRecord,
    Facility,
    InventoryBatch,
    MedicineSpec,
    StorageRequirement,
    SupplyScenario,
)

DEFAULT_REFERENCE_DATE = date(2026, 12, 7)


def build_challenge_baseline(reference_date: date = DEFAULT_REFERENCE_DATE) -> SupplyScenario:
    """Construct the exact Facility A/B/C and Medicine X/Y/Z challenge scenario."""
    facilities = (
        Facility(
            facility_id="FAC-A",
            name="Facility A (City General)",
            facility_type="General Hospital",
            region="Central District",
            latitude=12.9716,
            longitude=77.5946,
            has_cold_chain=True,
            max_inbound_capacity_units=1200,
        ),
        Facility(
            facility_id="FAC-B",
            name="Facility B (Westside Medical)",
            facility_type="Regional Hospital",
            region="West District",
            latitude=12.9980,
            longitude=77.4820,
            has_cold_chain=True,
            max_inbound_capacity_units=1500,
        ),
        Facility(
            facility_id="FAC-C",
            name="Facility C (South Community Clinic)",
            facility_type="Community Hospital",
            region="South District",
            latitude=12.8850,
            longitude=77.6100,
            has_cold_chain=True,
            max_inbound_capacity_units=1000,
        ),
    )

    medicines = (
        MedicineSpec(
            medicine_id="MED-X",
            name="Medicine X (Essential Antibiotic)",
            category="Anti-Infective",
            unit="units",
            unit_cost_usd=15.0,
            lead_time_days=6,
            min_order_quantity=25,
            storage=StorageRequirement.AMBIENT,
            criticality_weight=1.5,
        ),
        MedicineSpec(
            medicine_id="MED-Y",
            name="Medicine Y (Cardiac Stabilizer)",
            category="Cardiovascular",
            unit="units",
            unit_cost_usd=22.0,
            lead_time_days=5,
            min_order_quantity=20,
            storage=StorageRequirement.AMBIENT,
            criticality_weight=1.4,
        ),
        MedicineSpec(
            medicine_id="MED-Z",
            name="Medicine Z (Emergency Analgesic)",
            category="Analgesic",
            unit="units",
            unit_cost_usd=12.0,
            lead_time_days=5,
            min_order_quantity=30,
            storage=StorageRequirement.AMBIENT,
            criticality_weight=1.2,
        ),
    )

    # Exact inventory totals:
    # Medicine X: Facility A = 5, Facility B = 100 (40 expiring soon + 60 long-dated), C = 20
    # Medicine Y: Facility A = 80 (35 expiring soon + 45 long-dated), Facility B = 10, C = 15
    # Medicine Z: Facility A = 20, Facility B = 15, Facility C = 120 (45 expiring + 75 long)
    batches = (
        InventoryBatch("BX-A1", "FAC-A", "MED-X", 5, reference_date + timedelta(days=60)),
        InventoryBatch("BX-B1", "FAC-B", "MED-X", 40, reference_date + timedelta(days=18)),
        InventoryBatch("BX-B2", "FAC-B", "MED-X", 60, reference_date + timedelta(days=120)),
        InventoryBatch("BX-C1", "FAC-C", "MED-X", 20, reference_date + timedelta(days=75)),
        InventoryBatch("BY-A1", "FAC-A", "MED-Y", 35, reference_date + timedelta(days=20)),
        InventoryBatch("BY-A2", "FAC-A", "MED-Y", 45, reference_date + timedelta(days=110)),
        InventoryBatch("BY-B1", "FAC-B", "MED-Y", 10, reference_date + timedelta(days=50)),
        InventoryBatch("BY-C1", "FAC-C", "MED-Y", 15, reference_date + timedelta(days=65)),
        InventoryBatch("BZ-A1", "FAC-A", "MED-Z", 20, reference_date + timedelta(days=80)),
        InventoryBatch("BZ-B1", "FAC-B", "MED-Z", 15, reference_date + timedelta(days=55)),
        InventoryBatch("BZ-C1", "FAC-C", "MED-Z", 45, reference_date + timedelta(days=19)),
        InventoryBatch("BZ-C2", "FAC-C", "MED-Z", 75, reference_date + timedelta(days=130)),
    )

    # Consumption histories calibrated to realistic daily burn rates:
    # Facility A Medicine X = 1.25/day -> 5 / 1.25 = 4.0 days until stockout!
    consumption_records = (
        ConsumptionRecord("FAC-A", "MED-X", (1.25,) * 14),
        ConsumptionRecord(
            "FAC-B",
            "MED-X",
            (1.4, 1.5, 1.5, 1.6, 1.4, 1.5, 1.5, 1.6, 1.4, 1.5, 1.5, 1.5, 1.5, 1.5),
        ),
        ConsumptionRecord(
            "FAC-C",
            "MED-X",
            (1.8, 1.9, 2.0, 2.1, 2.0, 1.9, 2.0, 2.1, 2.0, 2.0, 2.1, 2.0, 2.0, 2.0),
        ),
        ConsumptionRecord("FAC-A", "MED-Y", (1.2,) * 14),
        ConsumptionRecord(
            "FAC-B",
            "MED-Y",
            (2.0, 2.2, 2.0, 2.3, 2.1, 2.4, 2.2, 2.5, 2.3, 2.4, 2.5, 2.5, 2.5, 2.5),
        ),
        ConsumptionRecord(
            "FAC-C",
            "MED-Y",
            (1.4, 1.5, 1.5, 1.6, 1.5, 1.4, 1.5, 1.6, 1.5, 1.5, 1.5, 1.6, 1.5, 1.5),
        ),
        ConsumptionRecord("FAC-A", "MED-Z", (1.0,) * 14),
        ConsumptionRecord(
            "FAC-B",
            "MED-Z",
            (2.4, 2.5, 2.6, 2.5, 2.7, 2.8, 2.8, 2.9, 3.0, 3.0, 3.0, 3.1, 3.0, 3.0),
        ),
        ConsumptionRecord("FAC-C", "MED-Z", (1.5,) * 14),
    )

    return SupplyScenario(
        scenario_id="challenge_baseline",
        name="Challenge Baseline (Facilities A, B, C)",
        description=(
            "Three-facility reference scenario demonstrating imminent 4-day stockout of "
            "Medicine X at Facility A, surplus expiring stock at Facility B, and balanced "
            "redistribution across Medicines X, Y, and Z."
        ),
        reference_date=reference_date,
        facilities=facilities,
        medicines=medicines,
        batches=batches,
        consumption_records=consumption_records,
    )


def build_metro_network(reference_date: date = DEFAULT_REFERENCE_DATE) -> SupplyScenario:
    """Construct a rich 6-facility, 6-medicine regional healthcare supply scenario."""
    facilities = (
        Facility(
            facility_id="HOSP-METRO",
            name="Metro Central Hospital",
            facility_type="Tertiary Hospital",
            region="Central",
            latitude=12.9716,
            longitude=77.5946,
            has_cold_chain=True,
            max_inbound_capacity_units=3000,
        ),
        Facility(
            facility_id="HOSP-NORTH",
            name="North Valley Trauma Center",
            facility_type="Trauma Hospital",
            region="North",
            latitude=13.0827,
            longitude=77.5877,
            has_cold_chain=True,
            max_inbound_capacity_units=2500,
        ),
        Facility(
            facility_id="CLIN-EAST",
            name="Eastside Primary Clinic",
            facility_type="Outpatient Clinic",
            region="East",
            latitude=12.9698,
            longitude=77.7499,
            has_cold_chain=False,
            max_inbound_capacity_units=800,
        ),
        Facility(
            facility_id="HOSP-SOUTH",
            name="South Bay General",
            facility_type="General Hospital",
            region="South",
            latitude=12.8452,
            longitude=77.6602,
            has_cold_chain=True,
            max_inbound_capacity_units=2000,
        ),
        Facility(
            facility_id="DEPOT-WEST",
            name="West Regional Pharmacy Hub",
            facility_type="Distribution Hub",
            region="West",
            latitude=12.9900,
            longitude=77.4500,
            has_cold_chain=True,
            max_inbound_capacity_units=6000,
        ),
        Facility(
            facility_id="CLIN-RURAL",
            name="Hillcrest Rural Health Post",
            facility_type="Rural Clinic",
            region="Outskirts",
            latitude=15.3647,
            longitude=75.1240,  # ~360 km away: intentionally exceeds 250 km max radius!
            has_cold_chain=False,
            max_inbound_capacity_units=500,
        ),
    )

    medicines = (
        MedicineSpec(
            medicine_id="INS-GLAR",
            name="Insulin Glargine 100U/mL",
            category="Endocrinology",
            unit="vials",
            unit_cost_usd=28.5,
            lead_time_days=5,
            min_order_quantity=25,
            storage=StorageRequirement.COLD_CHAIN,
            criticality_weight=1.8,
        ),
        MedicineSpec(
            medicine_id="CEF-1G",
            name="Ceftriaxone 1g IV",
            category="Antibiotic",
            unit="vials",
            unit_cost_usd=6.75,
            lead_time_days=4,
            min_order_quantity=50,
            storage=StorageRequirement.AMBIENT,
            criticality_weight=1.6,
        ),
        MedicineSpec(
            medicine_id="EPI-PEN",
            name="Epinephrine 0.3mg Auto-Injector",
            category="Emergency",
            unit="pens",
            unit_cost_usd=45.0,
            lead_time_days=7,
            min_order_quantity=15,
            storage=StorageRequirement.AMBIENT,
            criticality_weight=2.0,
        ),
        MedicineSpec(
            medicine_id="OXY-10",
            name="Oxytocin 10 IU/mL",
            category="Maternal Care",
            unit="ampoules",
            unit_cost_usd=4.2,
            lead_time_days=5,
            min_order_quantity=40,
            storage=StorageRequirement.COLD_CHAIN,
            criticality_weight=1.9,
        ),
        MedicineSpec(
            medicine_id="AMOX-500",
            name="Amoxicillin 500mg Capsules",
            category="Antibiotic",
            unit="packs",
            unit_cost_usd=3.5,
            lead_time_days=3,
            min_order_quantity=60,
            storage=StorageRequirement.AMBIENT,
            criticality_weight=1.2,
        ),
        MedicineSpec(
            medicine_id="PARA-IV",
            name="Paracetamol 1000mg IV",
            category="Analgesic",
            unit="bottles",
            unit_cost_usd=5.0,
            lead_time_days=4,
            min_order_quantity=40,
            storage=StorageRequirement.AMBIENT,
            criticality_weight=1.1,
        ),
    )

    batches = (
        # Insulin Glargine (Cold Chain)
        InventoryBatch("IG-M1", "HOSP-METRO", "INS-GLAR", 14, reference_date + timedelta(days=45)),
        InventoryBatch("IG-N1", "HOSP-NORTH", "INS-GLAR", 18, reference_date + timedelta(days=50)),
        InventoryBatch("IG-W1", "DEPOT-WEST", "INS-GLAR", 90, reference_date + timedelta(days=16)),
        InventoryBatch("IG-W2", "DEPOT-WEST", "INS-GLAR", 120, reference_date + timedelta(days=95)),
        InventoryBatch("IG-S1", "HOSP-SOUTH", "INS-GLAR", 48, reference_date + timedelta(days=70)),
        # Ceftriaxone 1g IV
        InventoryBatch("CF-N1", "HOSP-NORTH", "CEF-1G", 22, reference_date + timedelta(days=40)),
        InventoryBatch("CF-E1", "CLIN-EAST", "CEF-1G", 12, reference_date + timedelta(days=30)),
        InventoryBatch("CF-S1", "HOSP-SOUTH", "CEF-1G", 150, reference_date + timedelta(days=15)),
        InventoryBatch("CF-W1", "DEPOT-WEST", "CEF-1G", 220, reference_date + timedelta(days=120)),
        InventoryBatch("CF-R1", "CLIN-RURAL", "CEF-1G", 8, reference_date + timedelta(days=25)),
        # Epinephrine Auto-Injector
        InventoryBatch("EP-M1", "HOSP-METRO", "EPI-PEN", 6, reference_date + timedelta(days=60)),
        InventoryBatch("EP-S1", "HOSP-SOUTH", "EPI-PEN", 45, reference_date + timedelta(days=22)),
        InventoryBatch("EP-W1", "DEPOT-WEST", "EPI-PEN", 60, reference_date + timedelta(days=150)),
        InventoryBatch("EP-E1", "CLIN-EAST", "EPI-PEN", 5, reference_date + timedelta(days=40)),
        # Oxytocin 10 IU (Cold Chain)
        InventoryBatch("OX-S1", "HOSP-SOUTH", "OXY-10", 12, reference_date + timedelta(days=35)),
        InventoryBatch("OX-M1", "HOSP-METRO", "OXY-10", 110, reference_date + timedelta(days=14)),
        InventoryBatch("OX-W1", "DEPOT-WEST", "OXY-10", 85, reference_date + timedelta(days=90)),
        # Amoxicillin 500mg
        InventoryBatch("AM-E1", "CLIN-EAST", "AMOX-500", 18, reference_date + timedelta(days=60)),
        InventoryBatch(
            "AM-W1", "DEPOT-WEST", "AMOX-500", 300, reference_date + timedelta(days=180)
        ),
        InventoryBatch("AM-N1", "HOSP-NORTH", "AMOX-500", 95, reference_date + timedelta(days=90)),
        # Paracetamol IV (includes an already-expired batch to verify quarantine detection)
        InventoryBatch("PA-M1", "HOSP-METRO", "PARA-IV", 15, reference_date - timedelta(days=2)),
        InventoryBatch("PA-M2", "HOSP-METRO", "PARA-IV", 110, reference_date + timedelta(days=75)),
        InventoryBatch("PA-N1", "HOSP-NORTH", "PARA-IV", 16, reference_date + timedelta(days=45)),
        InventoryBatch("PA-W1", "DEPOT-WEST", "PARA-IV", 180, reference_date + timedelta(days=110)),
    )

    consumption_records = (
        ConsumptionRecord(
            "HOSP-METRO", "INS-GLAR", (4.0, 4.2, 4.5, 4.6, 4.8, 5.0, 5.1, 5.2, 5.4, 5.5)
        ),
        ConsumptionRecord(
            "HOSP-NORTH", "INS-GLAR", (3.0, 3.1, 3.2, 3.0, 3.3, 3.2, 3.4, 3.5, 3.4, 3.5)
        ),
        ConsumptionRecord("DEPOT-WEST", "INS-GLAR", (2.0,) * 10),
        ConsumptionRecord("HOSP-SOUTH", "INS-GLAR", (2.5,) * 10),
        ConsumptionRecord(
            "HOSP-NORTH", "CEF-1G", (6.5, 6.8, 7.0, 7.2, 7.5, 7.8, 8.0, 8.1, 8.2, 8.5)
        ),
        ConsumptionRecord(
            "CLIN-EAST", "CEF-1G", (3.5, 3.8, 4.0, 4.0, 4.2, 4.1, 4.3, 4.2, 4.4, 4.5)
        ),
        ConsumptionRecord("HOSP-SOUTH", "CEF-1G", (3.0,) * 10),
        ConsumptionRecord("DEPOT-WEST", "CEF-1G", (4.0,) * 10),
        ConsumptionRecord(
            "CLIN-RURAL", "CEF-1G", (2.8, 3.0, 2.9, 3.1, 3.0, 3.0, 3.1, 3.0, 3.1, 3.0)
        ),
        ConsumptionRecord(
            "HOSP-METRO", "EPI-PEN", (1.8, 2.0, 2.0, 2.1, 2.2, 2.2, 2.3, 2.4, 2.4, 2.5)
        ),
        ConsumptionRecord("HOSP-SOUTH", "EPI-PEN", (0.8,) * 10),
        ConsumptionRecord("DEPOT-WEST", "EPI-PEN", (0.5,) * 10),
        ConsumptionRecord(
            "CLIN-EAST", "EPI-PEN", (1.2, 1.3, 1.2, 1.4, 1.3, 1.4, 1.5, 1.4, 1.5, 1.5)
        ),
        ConsumptionRecord(
            "HOSP-SOUTH", "OXY-10", (3.8, 4.0, 4.0, 4.2, 4.3, 4.4, 4.5, 4.5, 4.6, 4.8)
        ),
        ConsumptionRecord("HOSP-METRO", "OXY-10", (2.5,) * 10),
        ConsumptionRecord("DEPOT-WEST", "OXY-10", (1.5,) * 10),
        ConsumptionRecord(
            "CLIN-EAST", "AMOX-500", (5.5, 5.8, 6.0, 6.2, 6.4, 6.5, 6.6, 6.8, 7.0, 7.2)
        ),
        ConsumptionRecord("DEPOT-WEST", "AMOX-500", (4.0,) * 10),
        ConsumptionRecord("HOSP-NORTH", "AMOX-500", (3.2,) * 10),
        ConsumptionRecord("HOSP-METRO", "PARA-IV", (4.5,) * 10),
        ConsumptionRecord(
            "HOSP-NORTH", "PARA-IV", (4.8, 5.0, 5.0, 5.2, 5.3, 5.4, 5.5, 5.5, 5.6, 5.8)
        ),
        ConsumptionRecord("DEPOT-WEST", "PARA-IV", (2.5,) * 10),
    )

    return SupplyScenario(
        scenario_id="metro_network",
        name="Metro Regional Healthcare Network (6 Facilities)",
        description=(
            "Regional multi-tier hospital network modeling cold-chain routing constraints, "
            "outbreak demand acceleration, quarantine of expired batches, and distance limits."
        ),
        reference_date=reference_date,
        facilities=facilities,
        medicines=medicines,
        batches=batches,
        consumption_records=consumption_records,
    )


SCENARIO_BUILDERS = {
    "challenge_baseline": build_challenge_baseline,
    "metro_network": build_metro_network,
}


def get_scenario(scenario_id: str) -> SupplyScenario:
    """Return a built-in SupplyScenario by ID or raise KeyError."""
    if scenario_id not in SCENARIO_BUILDERS:
        raise KeyError(f"Unknown scenario_id: {scenario_id}")
    return SCENARIO_BUILDERS[scenario_id]()


def list_scenarios() -> list[dict[str, str]]:
    """Return lightweight metadata for all built-in scenarios."""
    items: list[dict[str, str]] = []
    for scenario_id, builder in SCENARIO_BUILDERS.items():
        sc = builder()
        items.append(
            {
                "scenario_id": scenario_id,
                "name": sc.name,
                "description": sc.description,
                "reference_date": sc.reference_date.isoformat(),
            }
        )
    return items
