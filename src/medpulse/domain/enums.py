"""Domain enumerations for MedPulse AI."""

from __future__ import annotations

from enum import Enum


class RiskSeverity(str, Enum):
    """Severity classification for stockout, expiry, and network risks."""

    CRITICAL = "critical"
    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"
    HEALTHY = "healthy"


class StorageRequirement(str, Enum):
    """Storage and transport handling constraints for a medicine."""

    AMBIENT = "ambient"
    COLD_CHAIN = "cold_chain"
    CONTROLLED = "controlled"


class ExpiryMitigationAction(str, Enum):
    """Recommended operational action for batches at risk of expiry."""

    REDISTRIBUTE_PRIORITY = "redistribute_priority"
    PRIORITIZE_FEFO_DISPENSING = "prioritize_fefo_dispensing"
    SUPPLIER_RETURN_OR_CREDIT = "supplier_return_or_credit"
    QUARANTINE_EXPIRED = "quarantine_expired"


class ProposalStatus(str, Enum):
    """Lifecycle status of an inter-facility transfer proposal."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
