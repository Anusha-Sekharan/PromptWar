"""Smart Resource Redistribution engine.

Matches surplus facility batches with facilities facing predicted shortages while
enforcing geographic distance, transit time, cold-chain compatibility, minimum
remaining shelf life at arrival, and donor safety-stock protection.
"""

from __future__ import annotations

import math
from collections import defaultdict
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


def _compute_donor_surplus_by_batch(
    facility_batches: list[InventoryBatch],
    donor_daily_demand: float,
    expiry_waste_by_batch: dict[str, int],
    reference_date: date,
    config: SupplyChainConfig,
) -> dict[str, int]:
    """Determine transferable units per batch without jeopardizing donor safety stock.

    Batches are sorted Latest-Expired-First when protecting safety stock, OR we
    prioritize transferring expiring units first if they would otherwise go to waste.
    Specifically:
    1. Keep `safety_stock = ceil(safety_stock_days * donor_daily_demand)` units
       from the healthiest (longest-shelf-life) stock if possible, or simply
       reserve `safety_stock` from total usable stock and release excess plus
       any units projected to expire unconsumed.
    """
    usable_batches = [
        b for b in facility_batches if b.quantity > 0 and b.expiry_date > reference_date
    ]
    total_usable = sum(b.quantity for b in usable_batches)
    required_buffer = math.ceil(config.safety_stock_days * donor_daily_demand)
    overall_surplus = max(0, total_usable - required_buffer)

    # Sort earliest-expiry first so soon-to-expire surplus is donated first (FEFO rescue).
    usable_batches.sort(key=lambda b: (b.expiry_date, b.batch_id))
    allocatable: dict[str, int] = {}
    remaining_surplus = overall_surplus

    for batch in usable_batches:
        waste_units = expiry_waste_by_batch.get(batch.batch_id, 0)
        # Expiring units that cannot be consumed locally before expiry are always
        # safe to transfer, even when total stock is near the safety buffer.
        from_general_surplus = min(batch.quantity, remaining_surplus)
        remaining_surplus -= from_general_surplus
        from_expiry_rescue = min(batch.quantity, max(from_general_surplus, waste_units))
        if from_expiry_rescue > 0:
            allocatable[batch.batch_id] = from_expiry_rescue

    return allocatable


def _score_candidate(
    target_days: float,
    distance_km: float,
    max_distance_km: float,
    expiry_rescue_ratio: float,
    coverage_gain_days: float,
) -> float:
    """Compute a 0-100 feasibility & impact score for a candidate transfer."""
    urgency_score = max(0.0, 35.0 * (1.0 - min(target_days, 18.0) / 18.0))
    proximity_score = max(0.0, 25.0 * (1.0 - min(distance_km, max_distance_km) / max_distance_km))
    expiry_score = 25.0 * min(1.0, expiry_rescue_ratio)
    impact_score = 15.0 * min(1.0, coverage_gain_days / 14.0)
    return min(100.0, urgency_score + proximity_score + expiry_score + impact_score)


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

    Args:
        facilities: Facility lookup keyed by facility_id.
        medicines: Medicine catalog keyed by medicine_id.
        batches: All inventory batches across the network.
        predictions: Forecasted demand & stockout metrics keyed by (facility_id, medicine_id).
        expiry_risks: Batch-level expiry assessments.
        reference_date: Current evaluation date.
        config: Validated supply-chain parameters.

    Returns:
        Prioritized list of feasible TransferProposal records.
    """
    batches_by_fm: dict[tuple[str, str], list[InventoryBatch]] = defaultdict(list)
    for batch in batches:
        batches_by_fm[(batch.facility_id, batch.medicine_id)].append(batch)

    expiry_waste_by_batch = {r.batch_id: r.projected_waste_units for r in expiry_risks}
    usable_stock_tracker: dict[tuple[str, str], int] = {
        key: pred.current_usable_stock for key, pred in predictions.items()
    }
    inbound_capacity_left: dict[str, int] = {
        fid: fac.max_inbound_capacity_units for fid, fac in facilities.items()
    }

    # Precompute pairwise distances once for O(F^2) lookup efficiency.
    distance_cache: dict[tuple[str, str], float] = {}
    facility_ids = list(facilities.keys())
    for i, f1 in enumerate(facility_ids):
        fac1 = facilities[f1]
        for f2 in facility_ids[i + 1 :]:
            fac2 = facilities[f2]
            dist = haversine_km(fac1.latitude, fac1.longitude, fac2.latitude, fac2.longitude)
            distance_cache[(f1, f2)] = dist
            distance_cache[(f2, f1)] = dist

    proposals: list[TransferProposal] = []
    proposal_counter = 1

    for medicine_id, medicine in sorted(medicines.items()):
        requires_cold_chain = medicine.storage == StorageRequirement.COLD_CHAIN

        # Identify deficit targets: facilities below target coverage (or moderate threshold).
        deficits: list[tuple[float, str, int]] = []
        donors: dict[str, dict[str, int]] = {}

        for facility_id, facility in facilities.items():
            pred = predictions.get((facility_id, medicine_id))
            if pred is None:
                continue
            if requires_cold_chain and not facility.has_cold_chain:
                continue

            demand = pred.predicted_daily_demand
            dos = pred.days_until_stockout

            if demand > 1e-9 and dos is not None and dos < config.moderate_stockout_days:
                desired_stock = math.ceil(demand * config.moderate_stockout_days)
                needed = max(0, desired_stock - pred.current_usable_stock)
                if needed > 0:
                    deficits.append((dos, facility_id, needed))
            else:
                surplus_map = _compute_donor_surplus_by_batch(
                    batches_by_fm.get((facility_id, medicine_id), []),
                    demand,
                    expiry_waste_by_batch,
                    reference_date,
                    config,
                )
                if surplus_map:
                    donors[facility_id] = surplus_map

        # Sort most urgent deficit facilities first.
        deficits.sort(key=lambda item: (item[0], item[1]))
        batch_lookup = {
            b.batch_id: b
            for fid in donors
            for b in batches_by_fm.get((fid, medicine_id), [])
        }

        for _, target_id, remaining_need in deficits:
            if remaining_need <= 0 or inbound_capacity_left.get(target_id, 0) <= 0:
                continue

            target_pred = predictions[(target_id, medicine_id)]
            target_demand = target_pred.predicted_daily_demand

            # Evaluate all feasible donor batches for this target.
            while remaining_need > 0 and inbound_capacity_left.get(target_id, 0) > 0:
                best_candidate: tuple[float, str, str, int, float, float, int] | None = None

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
                        days_at_arrival = (batch.expiry_date - reference_date).days - math.ceil(
                            transit_days
                        )
                        if days_at_arrival < config.min_usable_shelf_life_days:
                            continue

                        transfer_qty = min(
                            remaining_need,
                            available_qty,
                            inbound_capacity_left[target_id],
                        )
                        if transfer_qty <= 0:
                            continue

                        waste_units = expiry_waste_by_batch.get(batch_id, 0)
                        rescued = min(transfer_qty, waste_units)
                        rescue_ratio = rescued / transfer_qty
                        current_target_dos = (
                            usable_stock_tracker[(target_id, medicine_id)] / target_demand
                        )
                        gain_days = transfer_qty / target_demand
                        score = _score_candidate(
                            current_target_dos,
                            dist_km,
                            config.max_transfer_distance_km,
                            rescue_ratio,
                            gain_days,
                        )
                        if best_candidate is None or score > best_candidate[0]:
                            best_candidate = (
                                score,
                                donor_id,
                                batch_id,
                                transfer_qty,
                                dist_km,
                                transit_days,
                                days_at_arrival,
                            )

                if best_candidate is None:
                    break

                score, donor_id, batch_id, transfer_qty, dist_km, transit_days, days_at_arrival = (
                    best_candidate
                )

                # Commit transfer allocation atomically.
                donors[donor_id][batch_id] -= transfer_qty
                remaining_need -= transfer_qty
                inbound_capacity_left[target_id] -= transfer_qty

                usable_stock_tracker[(donor_id, medicine_id)] -= transfer_qty
                usable_stock_tracker[(target_id, medicine_id)] += transfer_qty

                rescued_units = min(transfer_qty, expiry_waste_by_batch.get(batch_id, 0))
                if rescued_units > 0:
                    expiry_waste_by_batch[batch_id] -= rescued_units

                donor_demand = predictions[(donor_id, medicine_id)].predicted_daily_demand
                donor_dos_after = (
                    usable_stock_tracker[(donor_id, medicine_id)] / donor_demand
                    if donor_demand > 1e-9
                    else None
                )
                target_dos_after = usable_stock_tracker[(target_id, medicine_id)] / target_demand

                proposals.append(
                    TransferProposal(
                        proposal_id=f"TRF-{proposal_counter:04d}",
                        medicine_id=medicine_id,
                        source_facility_id=donor_id,
                        target_facility_id=target_id,
                        batch_id=batch_id,
                        quantity=transfer_qty,
                        distance_km=dist_km,
                        estimated_transit_days=transit_days,
                        batch_days_to_expiry_at_arrival=days_at_arrival,
                        donor_days_of_supply_after_transfer=donor_dos_after,
                        target_days_of_supply_after_transfer=target_dos_after,
                        units_saved_from_expiry=rescued_units,
                        estimated_value_saved_usd=rescued_units * medicine.unit_cost_usd,
                        feasibility_score=score,
                        status=ProposalStatus.PENDING,
                    )
                )
                proposal_counter += 1

    proposals.sort(key=lambda p: (-p.feasibility_score, p.proposal_id))
    return proposals
