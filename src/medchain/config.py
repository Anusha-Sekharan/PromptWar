"""Centralized, validated configuration for MedChain AI supply-chain engines."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SupplyChainConfig:
    """Configuration thresholds and model hyperparameters.

    Attributes:
        critical_stockout_days: Days of supply threshold for CRITICAL alerts.
        high_stockout_days: Days of supply threshold for HIGH alerts.
        moderate_stockout_days: Days of supply threshold for MODERATE alerts.
        expiry_warning_days: Lookahead window in days for expiry risk analysis.
        min_usable_shelf_life_days: Minimum days remaining after transit to permit transfer.
        safety_stock_days: Buffer days maintained at donor facilities and for procurement ROP.
        target_coverage_days: Desired post-procurement inventory coverage in days.
        ewma_alpha: Smoothing factor (0 < alpha <= 1) for exponential moving average demand.
        trend_weight: Weight blended from linear regression slope into projected burn rate.
        max_transfer_distance_km: Hard upper distance limit for inter-facility transfers.
        transit_speed_km_per_day: Effective road transport speed including dispatch overhead.
        demand_multiplier: Simulation multiplier for what-if surge/reduction modeling.
        lead_time_multiplier: Simulation multiplier for supplier lead-time delays.
    """

    critical_stockout_days: float = 5.0
    high_stockout_days: float = 10.0
    moderate_stockout_days: float = 18.0
    expiry_warning_days: int = 30
    min_usable_shelf_life_days: int = 7
    safety_stock_days: float = 7.0
    target_coverage_days: float = 30.0
    ewma_alpha: float = 0.35
    trend_weight: float = 0.25
    max_transfer_distance_km: float = 250.0
    transit_speed_km_per_day: float = 300.0
    demand_multiplier: float = 1.0
    lead_time_multiplier: float = 1.0

    def __post_init__(self) -> None:
        if not (0.0 < self.ewma_alpha <= 1.0):
            raise ValueError("ewma_alpha must be in (0.0, 1.0].")
        if not (0.0 <= self.trend_weight <= 1.0):
            raise ValueError("trend_weight must be in [0.0, 1.0].")
        if (
            self.critical_stockout_days <= 0
            or self.high_stockout_days < self.critical_stockout_days
        ):
            raise ValueError("Stockout thresholds must be positive and non-decreasing.")
        if self.moderate_stockout_days < self.high_stockout_days:
            raise ValueError("moderate_stockout_days must be >= high_stockout_days.")
        if self.expiry_warning_days <= 0 or self.min_usable_shelf_life_days < 0:
            raise ValueError("Expiry thresholds must be valid non-negative integers.")
        if self.safety_stock_days < 0 or self.target_coverage_days <= self.safety_stock_days:
            raise ValueError("target_coverage_days must exceed safety_stock_days.")
        if self.max_transfer_distance_km <= 0 or self.transit_speed_km_per_day <= 0:
            raise ValueError("Transport distance and speed limits must be positive.")
        if self.demand_multiplier <= 0 or self.lead_time_multiplier <= 0:
            raise ValueError("Simulation multipliers must be strictly positive.")
