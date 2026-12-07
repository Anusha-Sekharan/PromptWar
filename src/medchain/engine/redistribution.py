"""Smart Resource Redistribution engine.

Matches surplus facility batches with facilities facing predicted shortages while
enforcing geographic distance, transit time, cold-chain compatibility, minimum
remaining shelf life at arrival, and donor safety-stock protection.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from medchain.config import SupplyChainConfig
from medchain.domain import (
    ExpiryRisk,
    Facility,
    InventoryBatch,
    MedicineSpec,
    ProposalStatus,
    StockoutPrediction,
    StorageRequirement,
    TransferProposal,
)

EARTH_RADIUS_KM = 6371.0
BASE_DISPATCH_OVERHEAD_DAYS = 0.25


@dataclass(frozen=True, slots=True)
class _CandidateTransfer:
    score: float
    donor_id: str
    batch_id: str
    quantity: int
    distance_km: float
    transit_days: float
    days_at_arrival: int


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometers between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_KM * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def estimate_transit_days(distance_km: float, speed_km_per_day: float) -> float:
    """Estimate door-to-door transit duration including dispatch handling."""
    return BASE_DISPATCH_OVERHEAD_DAYS + (distance_km / speed_km_per_day)


def _build_distance_matrix(facilities: dict[str, Facility]) -> dict[tuple[str, str], float]:
    """Precompute symmetric pairwise Haversine distances once for O(1) lookups."""
    distances: dict[tuple[str, str], float] = {}
    facility_ids = list(facilities.keys())
    for idx, f1 in enumerate(facility_ids):
        fac1 = facilities[f1]
        for f2 in facility_ids[idx + 1 :]:
            fac2 = facilities[f2]
            dist = haversine_km(fac1.latitude, fac1.longitude, fac2.latitude, fac2.longitude)
            distances[(f1, f2)] = dist
            distances[(f2, f1)] = dist
    return distances


def _compute_donor_surplus_by_batch(
    facility_batches: list[InventoryBatch],
    donor_daily_demand: float,
    expiry_waste_by_batch: dict[str, int],
    reference_date: date,
    config: SupplyChainConfig,
) -> dict[str, int]:
    """Determine transferable units per batch without jeopardizing donor safety stock."""
    usable_batches = [
        b for b in facility_batches if b.quantity > 0 and b.expiry_date > reference_date
    ]
    total_usable = sum(b.quantity for b in usable_batches)
    required_buffer = math.ceil(config.safety_stock_days * donor_daily_demand)
    remaining_surplus = max(0, total_usable - required_buffer)

    # Sort earliest-expiry first so soon-to-expire surplus is rescued before healthy stock.
    usable_batches.sort(key=lambda b: (b.expiry_date, b.batch_id))
    allocatable: dict[str, int] = {}
    for batch in usable_batches:
        waste_units = expiry_waste_by_batch.get(batch.batch_id, 0)
        from_general = min(batch.quantity, remaining_surplus)
        remaining_surplus -= from_general
        transferable = min(batch.quantity, max(from_general, waste_units))
        if transferable > 0:
            allocatable[batch.batch_id] = transferable
    return allocatable


def _score_candidate(
    target_days: float,
    distance_km: float,
    max_distance_km: float,
    expiry_rescue_ratio: float,
    coverage_gain_days: float,
) -> float:
    """Compute a 0-100 feasibility and impact score for a candidate transfer."""
    urgency_score = max(0.0, 35.0 * (1.0 - min(target_days, 18.0) / 18.0))
    proximity_score = max(0.0, 25.0 * (1.0 - min(distance_km, max_distance_km) / max_distance_km))
    expiry_score = 25.0 * min(1.0, expiry_rescue_ratio)
    impact_score = 15.0 * min(1.0, coverage_gain_days / 14.0)
    return min(100.0, urgency_score + proximity_score + expiry_score + impact_score)


def _partition_deficits_and_donors(
    medicine: MedicineSpec,
    facilities: dict[str, Facility],
    batches_by_fm: dict[tuple[str, str], list[InventoryBatch]],
    predictions: dict[tuple[str, str], StockoutPrediction],
    expiry_waste_by_batch: dict[str, int],
    reference_date: date,
    config: SupplyChainConfig,
) -> tuple[list[tuple[float, str, int]], dict[str, dict[str, int]]]:
    """Separate facilities needing stock from eligible donor facilities for one medicine."""
    requires_cold_chain = medicine.storage == StorageRequirement.COLD_CHAIN
    deficits: list[tuple[float, str, int]] = []
    donors: dict[str, dict[str, int]] = {}

    for facility_id, facility in facilities.items():
        if requires_cold_chain and not facility.has_cold_chain:
            continue
        pred = predictions.get((facility_id, medicine.medicine_id))
        if pred is None:
            continue

        demand = pred.predicted_daily_demand
        dos = pred.days_until_stockout
        if demand > 1e-9 and dos is not None and dos < config.moderate_stockout_days:
            desired_stock = math.ceil(demand * config.moderate_stockout_days)
            needed = max(0, desired_stock - pred.current_usable_stock)
            if needed > 0:
                deficits.append((dos, facility_id, needed))
        else:
            surplus = _compute_donor_surplus_by_batch(
                batches_by_fm.get((facility_id, medicine.medicine_id), []),
                demand,
                expiry_waste_by_batch,
                reference_date,
                config,
            )
            if surplus:
                donors[facility_id] = surplus

    deficits.sort(key=lambda item: (item[0], item[1]))
    return deficits, donors


def _select_best_candidate(
    target_id: str,
    medicine_id: str,
    remaining_need: int,
    inbound_capacity: int,
    target_demand: float,
    current_target_stock: int,
    donors: dict[str, dict[str, int]],
    batch_lookup: dict[str, InventoryBatch],
    distance_cache: dict[tuple[str, str], float],
    expiry_waste_by_batch: dict[str, int],
    reference_date: date,
    config: SupplyChainConfig,
) -> _CandidateTransfer | None:
    """Evaluate all feasible donor batches for `target_id` and return the highest-scoring one."""
    best: _CandidateTransfer | None = None
    for donor_id, batch_surplus in donors.items():
        if donor_id == target_id:
            continue
        dist_km = distance_cache.get((donor_id, target_id), float("inf"))
        if dist_km > config.max_transfer_distance_km:
            continue
        transit_days = estimate_transit_days(dist_km, config.transit_speed_km_per_day)

        for batch_id, available_qty in batch_surplus.items():
            if available_qty <= 0:
                continue
            batch = batch_lookup[batch_id]
            days_at_arrival = (batch.expiry_date - reference_date).days - math.ceil(transit_days)
            if days_at_arrival < config.min_usable_shelf_life_days:
                continue

            qty = min(remaining_need, available_qty, inbound_capacity)
            if qty <= 0:
                continue

            rescued = min(qty, expiry_waste_by_batch.get(batch_id, 0))
            score = _score_candidate(
                current_target_stock / target_demand,
                dist_km,
                config.max_transfer_distance_km,
                rescued / qty,
                qty / target_demand,
            )
            if best is None or score > best.score:
                best = _CandidateTransfer(
                    score=score,
                    donor_id=donor_id,
                    batch_id=batch_id,
                    quantity=qty,
                    distance_km=dist_km,
                    transit_days=transit_days,
                    days_at_arrival=days_at_arrival,
                )
    return best


def generate_redistribution_plan(
    facilities: dict[str, Facility],
    medicines: dict[str, MedicineSpec],
    batches: tuple[InventoryBatch, ...],
    predictions: dict[tuple[str, str], StockoutPrediction],
    expiry_risks: list[ExpiryRisk],
    reference_date: date,
    config: SupplyChainConfig,
) -> list[TransferProposal]:
    """Match surplus medicine batches to deficit facilities under real-world constraints.

    Complexity: O(F^2 + M * D * B_m) worst-case time with precomputed Haversine matrix
    and exhausted-batch pruning, and O(F^2 + B) space.
    """
    batches_by_fm: dict[tuple[str, str], list[InventoryBatch]] = defaultdict(list)
    for batch in batches:
        batches_by_fm[(batch.facility_id, batch.medicine_id)].append(batch)

    expiry_waste_by_batch = {r.batch_id: r.projected_waste_units for r in expiry_risks}
    stock_tracker = {key: pred.current_usable_stock for key, pred in predictions.items()}
    capacity_left = {fid: fac.max_inbound_capacity_units for fid, fac in facilities.items()}
    distance_cache = _build_distance_matrix(facilities)

    proposals: list[TransferProposal] = []
    proposal_counter = 1

    for medicine_id, medicine in sorted(medicines.items()):
        deficits, donors = _partition_deficits_and_donors(
            medicine,
            facilities,
            batches_by_fm,
            predictions,
            expiry_waste_by_batch,
            reference_date,
            config,
        )
        batch_lookup = {
            b.batch_id: b for fid in donors for b in batches_by_fm.get((fid, medicine_id), [])
        }

        for _, target_id, remaining_need in deficits:
            target_demand = predictions[(target_id, medicine_id)].predicted_daily_demand
            while remaining_need > 0 and capacity_left.get(target_id, 0) > 0:
                candidate = _select_best_candidate(
                    target_id=target_id,
                    medicine_id=medicine_id,
                    remaining_need=remaining_need,
                    inbound_capacity=capacity_left[target_id],
                    target_demand=target_demand,
                    current_target_stock=stock_tracker[(target_id, medicine_id)],
                    donors=donors,
                    batch_lookup=batch_lookup,
                    distance_cache=distance_cache,
                    expiry_waste_by_batch=expiry_waste_by_batch,
                    reference_date=reference_date,
                    config=config,
                )
                if candidate is None:
                    break

                donors[candidate.donor_id][candidate.batch_id] -= candidate.quantity
                if donors[candidate.donor_id][candidate.batch_id] <= 0:
                    del donors[candidate.donor_id][candidate.batch_id]
                if not donors[candidate.donor_id]:
                    del donors[candidate.donor_id]
                remaining_need -= candidate.quantity
                capacity_left[target_id] -= candidate.quantity
                stock_tracker[(candidate.donor_id, medicine_id)] -= candidate.quantity
                stock_tracker[(target_id, medicine_id)] += candidate.quantity

                rescued = min(candidate.quantity, expiry_waste_by_batch.get(candidate.batch_id, 0))
                if rescued > 0:
                    expiry_waste_by_batch[candidate.batch_id] -= rescued

                donor_demand = predictions[(candidate.donor_id, medicine_id)].predicted_daily_demand
                donor_dos_after = (
                    stock_tracker[(candidate.donor_id, medicine_id)] / donor_demand
                    if donor_demand > 1e-9
                    else None
                )
                proposals.append(
                    TransferProposal(
                        proposal_id=f"TRF-{proposal_counter:04d}",
                        medicine_id=medicine_id,
                        source_facility_id=candidate.donor_id,
                        target_facility_id=target_id,
                        batch_id=candidate.batch_id,
                        quantity=candidate.quantity,
                        distance_km=candidate.distance_km,
                        estimated_transit_days=candidate.transit_days,
                        batch_days_to_expiry_at_arrival=candidate.days_at_arrival,
                        donor_days_of_supply_after_transfer=donor_dos_after,
                        target_days_of_supply_after_transfer=(
                            stock_tracker[(target_id, medicine_id)] / target_demand
                        ),
                        units_saved_from_expiry=rescued,
                        estimated_value_saved_usd=rescued * medicine.unit_cost_usd,
                        feasibility_score=candidate.score,
                        status=ProposalStatus.PENDING,
                    )
                )
                proposal_counter += 1

    proposals.sort(key=lambda p: (-p.feasibility_score, p.proposal_id))
    return proposals
