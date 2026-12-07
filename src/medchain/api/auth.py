"""HMAC-SHA256 bearer authentication and role-based access control (RBAC)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlparse


class OperatorRole(str, Enum):
    """Supported authorization roles for MedChain AI operators."""

    VIEWER = "viewer"
    PHARMACIST = "pharmacist"
    SUPPLY_DIRECTOR = "supply_director"


PRIVILEGED_ROLES = frozenset({OperatorRole.PHARMACIST, OperatorRole.SUPPLY_DIRECTOR})


class AuthenticationError(PermissionError):
    """Raised when a bearer token is missing, malformed, or expired (HTTP 401)."""


class AuthorizationError(PermissionError):
    """Raised when an authenticated operator lacks required permissions (HTTP 403)."""


@dataclass(frozen=True, slots=True)
class OperatorClaims:
    """Verified identity and role extracted from a signed session token."""

    operator_id: str
    role: OperatorRole
    expires_at: int


def generate_signing_secret() -> bytes:
    """Create a cryptographically strong 256-bit HMAC signing key."""
    return secrets.token_bytes(32)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(f"{encoded}{padding}".encode("ascii"))


def issue_session_token(
    operator_id: str,
    role: OperatorRole,
    secret: bytes,
    ttl_seconds: int = 3600,
) -> str:
    """Issue a signed, time-bounded HMAC-SHA256 session token."""
    clean_id = operator_id.strip()
    if not clean_id or len(clean_id) > 64:
        raise ValueError("operator_id must be between 1 and 64 characters.")
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive.")

    payload = {
        "sub": clean_id,
        "role": role.value,
        "exp": int(time.time()) + ttl_seconds,
    }
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = hmac.new(secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = _b64url_encode(signature)
    return f"{payload_b64}.{sig_b64}"


def verify_session_token(token: str, secret: bytes) -> OperatorClaims:
    """Verify token signature, expiry, and role claims using constant-time comparison."""
    parts = token.strip().split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise AuthenticationError("Malformed authentication token.")

    payload_b64, sig_b64 = parts
    expected_sig = hmac.new(secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
    except ValueError as exc:
        raise AuthenticationError("Invalid token encoding.") from exc

    if not hmac.compare_digest(expected_sig, actual_sig):
        raise AuthenticationError("Invalid token signature.")

    try:
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        operator_id = str(claims["sub"])
        role = OperatorRole(str(claims["role"]))
        expires_at = int(claims["exp"])
    except (KeyError, TypeError, ValueError, UnicodeDecodeError) as exc:
        raise AuthenticationError("Invalid token claims.") from exc

    if int(time.time()) >= expires_at:
        raise AuthenticationError("Authentication token has expired.")

    return OperatorClaims(operator_id=operator_id, role=role, expires_at=expires_at)


def extract_bearer_token(headers: dict[str, str]) -> str:
    """Extract bearer token from Authorization or X-MedChain-Token header."""
    normalized = {k.lower(): v for k, v in headers.items()}
    auth_header = normalized.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    alt_token = normalized.get("x-medchain-token", "").strip()
    if alt_token:
        return alt_token
    raise AuthenticationError("Missing bearer authentication token.")


def authorize_operator(
    headers: dict[str, str],
    secret: bytes,
    allowed_roles: frozenset[OperatorRole] = PRIVILEGED_ROLES,
) -> OperatorClaims:
    """Authenticate token and verify operator role is permitted."""
    token = extract_bearer_token(headers)
    claims = verify_session_token(token, secret)
    if claims.role not in allowed_roles:
        raise AuthorizationError(
            f"Role '{claims.role.value}' is not authorized for this operation."
        )
    return claims


def verify_same_origin(headers: dict[str, str]) -> None:
    """Reject cross-origin state-changing requests when an Origin header is supplied."""
    normalized = {k.lower(): v for k, v in headers.items()}
    origin = normalized.get("origin", "").strip()
    if not origin:
        return
    host = normalized.get("host", "").strip()
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AuthorizationError("Invalid Origin header.")
    if host and parsed.netloc.lower() != host.lower():
        raise AuthorizationError("Cross-origin state-changing request rejected.")
