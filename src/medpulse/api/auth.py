"""HMAC-SHA256 bearer authentication, verified credentials, and least-privilege RBAC."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_TOKEN_TTL_SECONDS = 3600
MAX_TOKEN_TTL_SECONDS = 86_400
MIN_SIGNING_SECRET_LEN = 32
PBKDF2_MIN_ITERATIONS = 100_000
PBKDF2_DEFAULT_ITERATIONS = 210_000
_PBKDF2_ALGO = "pbkdf2_sha256"
_KEY_DERIVATION_DOMAIN = b"medpulse-ai-hmac-session-v1"
_DISALLOWED_SECRET_EXACT = frozenset(
    {
        "changeme",
        "change-me",
        "default",
        "secret",
        "password",
        "medpulse",
        "test",
        "testing",
        "development",
        "dev",
        "example",
        "placeholder",
    }
)
_DISALLOWED_SECRET_SUBSTRINGS = (
    "changeme",
    "change-me",
    "placeholder",
    "default-secret",
    "dev-secret",
    "test-secret",
)


class OperatorRole(str, Enum):
    """Supported least-privilege authorization roles for MedPulse AI operators."""

    VIEWER = "viewer"
    AUDITOR = "auditor"
    PHARMACIST = "pharmacist"
    LOGISTICS_COORDINATOR = "logistics_coordinator"
    COMPLIANCE_OFFICER = "compliance_officer"
    SUPPLY_DIRECTOR = "supply_director"


class Permission(str, Enum):
    """Granular, least-privilege operational permissions."""

    PROPOSAL_APPROVE = "proposal:approve"
    PROPOSAL_EXECUTE = "proposal:execute"
    PROPOSAL_REJECT = "proposal:reject"
    PROPOSAL_RESET = "proposal:reset"
    AUDIT_READ = "audit:read"


ROLE_PERMISSIONS: dict[OperatorRole, frozenset[Permission]] = {
    OperatorRole.VIEWER: frozenset(),
    OperatorRole.AUDITOR: frozenset({Permission.AUDIT_READ}),
    OperatorRole.PHARMACIST: frozenset({Permission.PROPOSAL_APPROVE}),
    OperatorRole.LOGISTICS_COORDINATOR: frozenset({Permission.PROPOSAL_EXECUTE}),
    OperatorRole.COMPLIANCE_OFFICER: frozenset({Permission.PROPOSAL_REJECT}),
    OperatorRole.SUPPLY_DIRECTOR: frozenset(
        {
            Permission.PROPOSAL_APPROVE,
            Permission.PROPOSAL_EXECUTE,
            Permission.PROPOSAL_REJECT,
            Permission.PROPOSAL_RESET,
            Permission.AUDIT_READ,
        }
    ),
}

PRIVILEGED_ROLES = frozenset(
    {
        OperatorRole.PHARMACIST,
        OperatorRole.LOGISTICS_COORDINATOR,
        OperatorRole.COMPLIANCE_OFFICER,
        OperatorRole.SUPPLY_DIRECTOR,
    }
)


class AuthenticationError(PermissionError):
    """Raised when credentials or bearer tokens are missing, invalid, or expired (HTTP 401)."""


class AuthorizationError(PermissionError):
    """Raised when an authenticated operator lacks required permissions (HTTP 403)."""


class ReplayDetectedError(ValueError):
    """Raised when a request nonce is replayed within the replay protection window (HTTP 409)."""


@dataclass(frozen=True, slots=True)
class OperatorClaims:
    """Verified identity, role, and token metadata extracted from a signed session token."""

    operator_id: str
    role: OperatorRole
    issued_at: int
    expires_at: int
    token_id: str


@dataclass(frozen=True, slots=True)
class OperatorRecord:
    """Trusted server-side operator identity and role record."""

    operator_id: str
    role: OperatorRole
    credential_hash: str
    display_name: str = ""
    active: bool = True


def get_role_permissions(role: OperatorRole) -> frozenset[Permission]:
    """Return the immutable permission set granted to `role`."""
    return ROLE_PERMISSIONS.get(role, frozenset())


def has_permission(role: OperatorRole, permission: Permission) -> bool:
    """Return True if `role` is granted `permission`."""
    return permission in get_role_permissions(role)


def generate_signing_secret() -> bytes:
    """Create a cryptographically strong 256-bit HMAC signing key."""
    return secrets.token_bytes(32)


def validate_and_derive_signing_secret(raw_secret: str) -> bytes:
    """Validate secret strength and derive a 256-bit HMAC signing key."""
    if not isinstance(raw_secret, str) or not raw_secret.strip():
        raise ValueError("MEDPULSE_API_SECRET must be a non-empty string.")

    trimmed = raw_secret.strip()
    if len(trimmed) < MIN_SIGNING_SECRET_LEN:
        raise ValueError(
            f"MEDPULSE_API_SECRET is too weak; must be at least {MIN_SIGNING_SECRET_LEN} chars."
        )

    lowered = trimmed.lower()
    if lowered in _DISALLOWED_SECRET_EXACT or any(
        marker in lowered for marker in _DISALLOWED_SECRET_SUBSTRINGS
    ):
        raise ValueError("MEDPULSE_API_SECRET matches a disallowed placeholder or weak value.")

    if len(set(trimmed)) < 8:
        raise ValueError("MEDPULSE_API_SECRET has insufficient character diversity.")

    return hmac.new(trimmed.encode("utf-8"), _KEY_DERIVATION_DOMAIN, hashlib.sha256).digest()


def is_production_env(env: Mapping[str, str] | None = None) -> bool:
    """Return True when MEDPULSE_ENV selects production enforcement."""
    environ = os.environ if env is None else env
    return environ.get("MEDPULSE_ENV", "development").strip().lower() in {"production", "prod"}


def resolve_signing_secret(env: Mapping[str, str] | None = None) -> bytes:
    """Resolve HMAC signing key from MEDPULSE_API_SECRET with strict production checks."""
    environ = os.environ if env is None else env
    raw_secret = environ.get("MEDPULSE_API_SECRET", "")
    if raw_secret.strip():
        return validate_and_derive_signing_secret(raw_secret)
    if is_production_env(environ):
        raise ValueError(
            "MEDPULSE_API_SECRET is required in production and must be at least 32 characters."
        )
    return generate_signing_secret()


def hash_operator_password(credential: str, *, iterations: int = PBKDF2_DEFAULT_ITERATIONS) -> str:
    """Hash an operator credential using salted PBKDF2-HMAC-SHA256."""
    if not isinstance(credential, str) or len(credential) < 8:
        raise ValueError("Operator credential must be at least 8 characters.")
    if iterations < PBKDF2_MIN_ITERATIONS:
        raise ValueError(f"PBKDF2 iterations must be >= {PBKDF2_MIN_ITERATIONS}.")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", credential.encode("utf-8"), salt, iterations)
    return f"{_PBKDF2_ALGO}${iterations}${salt.hex()}${digest.hex()}"


def is_valid_password_hash(encoded_hash: str) -> bool:
    """Validate format and parameters of a PBKDF2-HMAC-SHA256 credential hash."""
    if not isinstance(encoded_hash, str):
        return False
    parts = encoded_hash.split("$")
    if len(parts) != 4 or parts[0] != _PBKDF2_ALGO:
        return False
    try:
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    return iterations >= PBKDF2_MIN_ITERATIONS and len(salt) >= 8 and len(expected) == 32


def verify_operator_password(credential: str, encoded_hash: str) -> bool:
    """Verify an operator credential against a PBKDF2-HMAC-SHA256 hash in constant time."""
    if (
        not isinstance(credential, str)
        or not credential
        or not is_valid_password_hash(encoded_hash)
    ):
        return False
    _, raw_iters, raw_salt, raw_expected = encoded_hash.split("$")
    iterations = int(raw_iters)
    salt = bytes.fromhex(raw_salt)
    expected = bytes.fromhex(raw_expected)
    actual = hashlib.pbkdf2_hmac("sha256", credential.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


class OperatorRegistry:
    """Trusted server-side registry mapping operator IDs to verified credentials and roles."""

    def __init__(self, records: list[OperatorRecord] | tuple[OperatorRecord, ...] = ()) -> None:
        self._records: dict[str, OperatorRecord] = {}
        self._dummy_hash = hash_operator_password(secrets.token_urlsafe(24))
        for record in records:
            clean_id = record.operator_id.strip()
            if not clean_id or len(clean_id) > 64:
                raise ValueError("operator_id must be between 1 and 64 characters.")
            if clean_id in self._records:
                raise ValueError(f"Duplicate operator_id '{clean_id}'.")
            if not is_valid_password_hash(record.credential_hash):
                raise ValueError(f"Operator '{clean_id}' must use a valid PBKDF2-SHA256 hash.")
            self._records[clean_id] = OperatorRecord(
                operator_id=clean_id,
                role=record.role,
                credential_hash=record.credential_hash,
                display_name=record.display_name or clean_id,
                active=record.active,
            )

    def authenticate(self, operator_id: str, credential: str) -> OperatorRecord:
        """Verify credentials and return the trusted server-side OperatorRecord."""
        clean_id = operator_id.strip() if isinstance(operator_id, str) else ""
        secret_input = credential if isinstance(credential, str) else ""
        record = self._records.get(clean_id)
        if record is None:
            verify_operator_password(secret_input, self._dummy_hash)
            raise AuthenticationError("Invalid operator credentials.")

        verified = verify_operator_password(secret_input, record.credential_hash)
        if not verified:
            raise AuthenticationError("Invalid operator credentials.")
        if not record.active:
            raise AuthorizationError("Operator account is disabled.")
        return record

    def list_operator_ids(self) -> tuple[str, ...]:
        """Return registered operator IDs (never exposing credential hashes)."""
        return tuple(self._records.keys())

    @classmethod
    def from_json(cls, raw_json: str) -> OperatorRegistry:
        """Construct an OperatorRegistry from JSON config without plaintext secrets."""
        parsed = json.loads(raw_json)
        items = parsed.get("operators") if isinstance(parsed, dict) else parsed
        if not isinstance(items, list) or not items:
            raise ValueError("Operator configuration must define a non-empty list of operators.")

        records: list[OperatorRecord] = []
        for entry in items:
            if not isinstance(entry, dict):
                raise ValueError("Each operator entry must be a JSON object.")
            raw_id = entry.get("operator_id")
            raw_role = entry.get("role")
            raw_hash = entry.get("credential_hash") or entry.get("password_hash")
            if (
                not isinstance(raw_id, str)
                or not isinstance(raw_role, str)
                or not isinstance(raw_hash, str)
            ):
                raise ValueError(
                    "Operator entry requires string fields: operator_id, role, password_hash."
                )
            role = OperatorRole(raw_role.strip().lower())
            active = entry.get("active", True)
            if not isinstance(active, bool):
                raise ValueError("Operator 'active' field must be a boolean.")
            display_name = entry.get("display_name", raw_id)
            if not isinstance(display_name, str):
                raise ValueError("Operator 'display_name' must be a string.")
            records.append(
                OperatorRecord(
                    operator_id=raw_id.strip(),
                    role=role,
                    credential_hash=raw_hash.strip(),
                    display_name=display_name.strip(),
                    active=active,
                )
            )
        return cls(records)


def build_ephemeral_dev_registry() -> tuple[OperatorRegistry, dict[str, tuple[OperatorRole, str]]]:
    """Generate non-production ephemeral credentials for local development only."""
    dev_specs: tuple[tuple[str, OperatorRole, str], ...] = (
        ("pharm-1", OperatorRole.PHARMACIST, "Duty Pharmacist (Approve)"),
        ("logistics-1", OperatorRole.LOGISTICS_COORDINATOR, "Logistics Coordinator (Execute)"),
        ("compliance-1", OperatorRole.COMPLIANCE_OFFICER, "Compliance Officer (Reject)"),
        ("auditor-1", OperatorRole.AUDITOR, "Supply Auditor (Audit Log)"),
        ("director-1", OperatorRole.SUPPLY_DIRECTOR, "Supply Director (Full Control)"),
        ("viewer-1", OperatorRole.VIEWER, "Network Viewer (Read-Only)"),
    )
    records: list[OperatorRecord] = []
    issued_creds: dict[str, tuple[OperatorRole, str]] = {}
    for op_id, role, display in dev_specs:
        ephemeral_secret = secrets.token_urlsafe(12)
        records.append(
            OperatorRecord(
                operator_id=op_id,
                role=role,
                credential_hash=hash_operator_password(ephemeral_secret),
                display_name=display,
                active=True,
            )
        )
        issued_creds[op_id] = (role, ephemeral_secret)
    return OperatorRegistry(records), issued_creds


def resolve_operator_registry(
    env: Mapping[str, str] | None = None,
) -> tuple[OperatorRegistry, dict[str, tuple[OperatorRole, str]]]:
    """Load operator registry from env/file or generate ephemeral dev accounts outside prod."""
    environ = os.environ if env is None else env
    ops_json = environ.get("MEDPULSE_OPERATORS_JSON", "").strip()
    ops_file = environ.get("MEDPULSE_OPERATORS_FILE", "").strip()

    if ops_json:
        return OperatorRegistry.from_json(ops_json), {}
    if ops_file:
        path = Path(ops_file)
        if not path.is_file():
            raise ValueError(f"MEDPULSE_OPERATORS_FILE not found: {ops_file}")
        return OperatorRegistry.from_json(path.read_text(encoding="utf-8")), {}

    if is_production_env(environ):
        raise ValueError(
            "Operator registry must be configured via MEDPULSE_OPERATORS_JSON or "
            "MEDPULSE_OPERATORS_FILE in production."
        )
    return build_ephemeral_dev_registry()


class TokenReplayGuard:
    """Thread-safe bounded store for revoked token JTIs and single-use request nonces."""

    def __init__(self, max_entries: int = 10_000) -> None:
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._revoked_tokens: OrderedDict[str, int] = OrderedDict()
        self._seen_nonces: OrderedDict[tuple[str, str], float] = OrderedDict()

    def revoke_token(self, token_id: str, expires_at: int) -> None:
        """Mark `token_id` as revoked until `expires_at`."""
        now = int(time.time())
        with self._lock:
            self._prune_revoked_locked(now)
            self._revoked_tokens[token_id] = expires_at
            self._revoked_tokens.move_to_end(token_id)
            while len(self._revoked_tokens) > self._max_entries:
                self._revoked_tokens.popitem(last=False)

    def is_token_revoked(self, token_id: str) -> bool:
        """Return True if `token_id` has been explicitly revoked."""
        now = int(time.time())
        with self._lock:
            self._prune_revoked_locked(now)
            return token_id in self._revoked_tokens

    def consume_nonce(self, scope: str, nonce: str, ttl_seconds: float = 300.0) -> None:
        """Record a request nonce; raise ReplayDetectedError if replayed within TTL."""
        clean_nonce = nonce.strip()
        if not clean_nonce or len(clean_nonce) > 128:
            raise ValueError("X-Request-Nonce must be between 1 and 128 characters.")
        now = time.monotonic()
        key = (scope, clean_nonce)
        with self._lock:
            self._prune_nonces_locked(now)
            if key in self._seen_nonces:
                raise ReplayDetectedError("Duplicate request nonce rejected (replay detected).")
            self._seen_nonces[key] = now + ttl_seconds
            while len(self._seen_nonces) > self._max_entries:
                self._seen_nonces.popitem(last=False)

    def _prune_revoked_locked(self, now: int) -> None:
        expired = [jti for jti, exp in self._revoked_tokens.items() if exp <= now]
        for jti in expired:
            del self._revoked_tokens[jti]

    def _prune_nonces_locked(self, now: float) -> None:
        expired = [key for key, exp in self._seen_nonces.items() if exp <= now]
        for key in expired:
            del self._seen_nonces[key]


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(f"{encoded}{padding}".encode("ascii"))


def issue_session_token(
    operator_id: str,
    role: OperatorRole,
    secret: bytes,
    ttl_seconds: int = DEFAULT_TOKEN_TTL_SECONDS,
) -> str:
    """Issue a signed, time-bounded HMAC-SHA256 session token with unique JTI."""
    clean_id = operator_id.strip()
    if not clean_id or len(clean_id) > 64:
        raise ValueError("operator_id must be between 1 and 64 characters.")
    if ttl_seconds <= 0 or ttl_seconds > MAX_TOKEN_TTL_SECONDS:
        raise ValueError(f"ttl_seconds must be in 1..{MAX_TOKEN_TTL_SECONDS}.")

    now = int(time.time())
    payload = {
        "sub": clean_id,
        "role": role.value,
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": secrets.token_hex(16),
    }
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = hmac.new(secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = _b64url_encode(signature)
    return f"{payload_b64}.{sig_b64}"


def verify_session_token(
    token: str,
    secret: bytes,
    *,
    replay_guard: TokenReplayGuard | None = None,
    now: int | None = None,
) -> OperatorClaims:
    """Verify token signature, timestamps, revocation status, and claims."""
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
        operator_id = str(claims["sub"]).strip()
        role = OperatorRole(str(claims["role"]))
        issued_at = int(claims["iat"])
        expires_at = int(claims["exp"])
        token_id = str(claims["jti"]).strip()
    except (KeyError, TypeError, ValueError, UnicodeDecodeError) as exc:
        raise AuthenticationError("Invalid token claims.") from exc

    if not operator_id or not token_id or expires_at <= issued_at:
        raise AuthenticationError("Invalid token claim bounds.")

    current_ts = int(time.time()) if now is None else now
    if issued_at > current_ts + 30:
        raise AuthenticationError("Authentication token issued in the future.")
    if current_ts >= expires_at:
        raise AuthenticationError("Authentication token has expired.")
    if replay_guard is not None and replay_guard.is_token_revoked(token_id):
        raise AuthenticationError("Authentication token has been revoked.")

    return OperatorClaims(
        operator_id=operator_id,
        role=role,
        issued_at=issued_at,
        expires_at=expires_at,
        token_id=token_id,
    )


def extract_bearer_token(headers: Mapping[str, str]) -> str:
    """Extract bearer token from Authorization or X-MedPulse-Token header."""
    normalized = {k.lower(): v for k, v in headers.items()}
    auth_header = normalized.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    alt_token = normalized.get("x-medpulse-token", "").strip()
    if alt_token:
        return alt_token
    raise AuthenticationError("Missing bearer authentication token.")


def authorize_operator(
    headers: Mapping[str, str],
    secret: bytes,
    allowed_roles: frozenset[OperatorRole] | None = None,
    *,
    required_permission: Permission | None = None,
    replay_guard: TokenReplayGuard | None = None,
) -> OperatorClaims:
    """Authenticate token and verify operator role and granular permission."""
    token = extract_bearer_token(headers)
    claims = verify_session_token(token, secret, replay_guard=replay_guard)
    if allowed_roles is not None and claims.role not in allowed_roles:
        raise AuthorizationError(
            f"Role '{claims.role.value}' is not authorized for this operation."
        )
    if required_permission is not None and not has_permission(claims.role, required_permission):
        raise AuthorizationError(
            f"Role '{claims.role.value}' lacks required permission '{required_permission.value}'."
        )
    if (
        allowed_roles is None
        and required_permission is None
        and claims.role not in PRIVILEGED_ROLES
    ):
        raise AuthorizationError(
            f"Role '{claims.role.value}' is not authorized for this operation."
        )
    return claims


def verify_same_origin(headers: Mapping[str, str]) -> None:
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
