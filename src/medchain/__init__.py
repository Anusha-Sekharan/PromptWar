"""MedChain AI: Predictive Medicine Supply Intelligence Platform.

Provides predictive stockout detection, FEFO expiry intelligence, constraint-aware
inter-facility redistribution, procurement optimization, and explainable decision
intelligence for healthcare supply networks.
"""

from __future__ import annotations

from medchain.config import SupplyChainConfig
from medchain.engine.pipeline import analyze_supply_network

__all__ = ["SupplyChainConfig", "analyze_supply_network"]
__version__ = "1.0.0"
