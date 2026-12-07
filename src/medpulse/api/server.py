"""Secure HTTP REST API, bounded persistent proposal store, and static server."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import secrets
import tempfile
import threading
from collections import OrderedDict
from collections.abc import Mapping
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from medpulse.api.auth import (
    DEFAULT_TOKEN_TTL_SECONDS,
    PRIVILEGED_ROLES,
    AuthenticationError,
    AuthorizationError,
    OperatorRegistry,
    OperatorRole,
    Permission,
    ReplayDetectedError,
    TokenReplayGuard,
    authorize_operator,
    extract_bearer_token,
    get_role_permissions,
    has_permission,
    issue_session_token,
    resolve_operator_registry,
    resolve_signing_secret,
    verify_same_origin,
    verify_session_token,
)
from medpulse.api.security import (
    MAX_REQUEST_BODY_BYTES,
    SECURITY_HEADERS,
    InputValidationError,
    SlidingWindowRateLimiter,
    parse_custom_scenario,
    safe_static_path,
    validate_config_overrides,
    validate_proposal_action,
)
from medpulse.config import SupplyChainConfig
from medpulse.data import get_scenario, list_scenarios
from medpulse.domain import ProposalStatus, SupplyScenario, TransferProposal
from medpulse.engine import analyze_supply_network

WEB_ROOT = Path(__file__).resolve().parent.parent / "web"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

VALID_STATUS_TRANSITIONS: dict[ProposalStatus, frozenset[ProposalStatus]] = {
    ProposalStatus.PENDING: frozenset({ProposalStatus.APPROVED, ProposalStatus.REJECTED}),
    ProposalStatus.APPROVED: frozenset({ProposalStatus.EXECUTED, ProposalStatus.REJECTED}),
    ProposalStatus.REJECTED: frozenset(),
    ProposalStatus.EXECUTED: frozenset(),
}

ACTION_PERMISSIONS: dict[ProposalStatus, Permission] = {
    ProposalStatus.APPROVED: Permission.PROPOSAL_APPROVE,
    ProposalStatus.EXECUTED: Permission.PROPOSAL_EXECUTE,
    ProposalStatus.REJECTED: Permission.PROPOSAL_REJECT,
}


class ProposalNotFoundError(LookupError):
    """Raised when attempting to act on an unregistered proposal ID (HTTP 404)."""


class InvalidTransitionError(ValueError):
    """Raised when a proposal transition violates the lifecycle FSM (HTTP 409)."""


class MedPulseHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying non-production ephemeral dev credentials if generated."""

    dev_credentials: dict[str, tuple[OperatorRole, str]] = {}


def compute_scenario_key(scenario: SupplyScenario, config: SupplyChainConfig) -> str:
    """Compute a deterministic key isolating proposals per scenario and configuration."""
    fingerprint_data = json.dumps(
        {
            "scenario_id": scenario.scenario_id,
            "demand_multiplier": config.demand_multiplier,
            "lead_time_multiplier": config.lead_time_multiplier,
            "max_transfer_distance_km": config.max_transfer_distance_km,
            "safety_stock_days": config.safety_stock_days,
            "batch_count": len(scenario.batches),
        },
        sort_keys=True,
    ).encode("utf-8")
    digest = hashlib.sha256(fingerprint_data).hexdigest()[:12]
    return f"{scenario.scenario_id}:{digest}"


class NetworkStateStore:
    """Thread-safe, bounded, file-persistent store for proposal lifecycle and audit logs."""

    def __init__(
        self,
        state_file: Path | None = None,
        max_proposals: int = 5000,
        max_audit_entries: int = 5000,
        signing_secret: bytes | None = None,
        operator_registry: OperatorRegistry | None = None,
        replay_guard: TokenReplayGuard | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._state_file = state_file
        self._max_proposals = max_proposals
        self._max_audit_entries = max_audit_entries
        self.signing_secret = signing_secret or resolve_signing_secret()
        self.operator_registry = (
            operator_registry if operator_registry is not None else OperatorRegistry()
        )
        self.replay_guard = replay_guard if replay_guard is not None else TokenReplayGuard()
        self._statuses: OrderedDict[tuple[str, str], ProposalStatus] = OrderedDict()
        self._audit_log: list[dict[str, str]] = []
        if self._state_file is not None and self._state_file.exists():
            self._load_from_disk()

    def _load_from_disk(self) -> None:
        if self._state_file is None:
            return
        try:
            raw = json.loads(self._state_file.read_text(encoding="utf-8"))
            for key_str, status_str in raw.get("statuses", {}).items():
                scenario_key, proposal_id = key_str.split("|", 1)
                self._statuses[(scenario_key, proposal_id)] = ProposalStatus(status_str)
            self._audit_log = list(raw.get("audit_log", []))[-self._max_audit_entries :]
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            self._statuses.clear()
            self._audit_log.clear()

    def _persist_locked(self) -> None:
        if self._state_file is None:
            return
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "statuses": {f"{sk}|{pid}": st.value for (sk, pid), st in self._statuses.items()},
            "audit_log": self._audit_log,
        }
        serialized = json.dumps(payload, indent=2)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(self._state_file.parent),
            delete=False,
        ) as tmp:
            tmp.write(serialized)
            tmp_path = Path(tmp.name)
        os.replace(tmp_path, self._state_file)

    def _evict_if_needed_locked(self) -> None:
        while len(self._statuses) > self._max_proposals:
            self._statuses.popitem(last=False)
        if len(self._audit_log) > self._max_audit_entries:
            self._audit_log = self._audit_log[-self._max_audit_entries :]

    def register_proposals(
        self, scenario_key: str, proposals: list[TransferProposal]
    ) -> dict[str, ProposalStatus]:
        """Register generated proposals for `scenario_key` and return known statuses."""
        with self._lock:
            result: dict[str, ProposalStatus] = {}
            for prop in proposals:
                composite = (scenario_key, prop.proposal_id)
                if composite not in self._statuses:
                    self._statuses[composite] = prop.status
                else:
                    self._statuses.move_to_end(composite)
                result[prop.proposal_id] = self._statuses[composite]
            self._evict_if_needed_locked()
            self._persist_locked()
            return result

    def get_statuses_for_scenario(self, scenario_key: str) -> dict[str, ProposalStatus]:
        """Return stored statuses keyed by proposal_id for `scenario_key`."""
        with self._lock:
            return {pid: st for (sk, pid), st in self._statuses.items() if sk == scenario_key}

    def transition_proposal(
        self,
        scenario_key: str,
        proposal_id: str,
        target_status: ProposalStatus,
        *,
        operator_id: str,
        role: str,
        request_id: str | None = None,
    ) -> ProposalStatus:
        """Atomically validate FSM rules, update status, and append audit entry."""
        req_id = request_id or f"req-{secrets.token_hex(12)}"
        with self._lock:
            composite = (scenario_key, proposal_id)
            if composite not in self._statuses:
                raise ProposalNotFoundError(
                    f"Unknown proposal '{proposal_id}' for scenario '{scenario_key}'."
                )

            current = self._statuses[composite]
            if current == ProposalStatus.EXECUTED and target_status == ProposalStatus.EXECUTED:
                raise InvalidTransitionError(
                    f"Proposal '{proposal_id}' is already executed; duplicate execution blocked."
                )

            allowed = VALID_STATUS_TRANSITIONS.get(current, frozenset())
            if target_status not in allowed:
                raise InvalidTransitionError(
                    f"Invalid transition from '{current.value}' to '{target_status.value}'."
                )

            self._statuses[composite] = target_status
            self._statuses.move_to_end(composite)
            self._audit_log.append(
                {
                    "event": "proposal_transition",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "request_id": req_id,
                    "operator_id": operator_id,
                    "role": role,
                    "scenario_key": scenario_key,
                    "proposal_id": proposal_id,
                    "from_status": current.value,
                    "to_status": target_status.value,
                }
            )
            self._evict_if_needed_locked()
            self._persist_locked()
            return target_status

    def reset(self, *, operator_id: str, role: str, request_id: str | None = None) -> None:
        """Reset all tracked proposal statuses to pending and record audit event."""
        req_id = request_id or f"req-{secrets.token_hex(12)}"
        with self._lock:
            for composite in list(self._statuses.keys()):
                self._statuses[composite] = ProposalStatus.PENDING
            self._audit_log.append(
                {
                    "event": "proposal_reset",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "request_id": req_id,
                    "operator_id": operator_id,
                    "role": role,
                    "scenario_key": "*",
                    "proposal_id": "*",
                    "from_status": "any",
                    "to_status": ProposalStatus.PENDING.value,
                }
            )
            self._evict_if_needed_locked()
            self._persist_locked()

    def get_audit_log(self) -> list[dict[str, str]]:
        """Return a snapshot copy of the bounded proposal audit trail."""
        with self._lock:
            return list(self._audit_log)


def _resolve_request_id(headers: Mapping[str, str]) -> str:
    normalized = {k.lower(): v for k, v in headers.items()}
    candidate = normalized.get("x-request-id", "").strip()
    if candidate and _REQUEST_ID_RE.match(candidate):
        return candidate
    return f"req-{secrets.token_hex(12)}"


def _enforce_optional_nonce(
    headers: Mapping[str, str],
    scope: str,
    replay_guard: TokenReplayGuard,
) -> None:
    normalized = {k.lower(): v for k, v in headers.items()}
    nonce = normalized.get("x-request-nonce", "").strip()
    if nonce:
        replay_guard.consume_nonce(scope, nonce)


def _json_response(
    status: HTTPStatus,
    payload: dict[str, Any],
    *,
    request_id: str | None = None,
) -> tuple[HTTPStatus, dict[str, str], bytes]:
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Content-Length": str(len(body)),
        "Cache-Control": "no-store",
        **SECURITY_HEADERS,
    }
    if request_id:
        headers["X-Request-Id"] = request_id
    return status, headers, body


def _parse_json_bytes(raw_bytes: bytes) -> Any:
    if not raw_bytes or len(raw_bytes) > MAX_REQUEST_BODY_BYTES:
        raise InputValidationError(
            f"Request body size must be between 1 and {MAX_REQUEST_BODY_BYTES} bytes."
        )
    try:
        return json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputValidationError("Malformed JSON request body.") from exc


def _run_and_register(
    scenario: SupplyScenario,
    config: SupplyChainConfig,
    state_store: NetworkStateStore,
    *,
    include_llm: bool = False,
) -> dict[str, Any]:
    scenario_key = compute_scenario_key(scenario, config)
    known_statuses = state_store.get_statuses_for_scenario(scenario_key)
    report = analyze_supply_network(
        scenario,
        config,
        proposal_statuses=known_statuses,
        include_llm_briefing=include_llm,
    )
    state_store.register_proposals(scenario_key, report.transfer_proposals)
    payload = report.to_dict()
    payload["scenario_key"] = scenario_key
    return payload


def _handle_get(
    raw_path: str,
    headers: Mapping[str, str],
    state_store: NetworkStateStore,
    web_root: Path,
    request_id: str,
) -> tuple[HTTPStatus, dict[str, str], bytes]:
    parsed = urlparse(raw_path)
    path = parsed.path

    if path == "/api/health":
        return _json_response(
            HTTPStatus.OK, {"status": "ok", "service": "medpulse-ai"}, request_id=request_id
        )
    if path == "/api/scenarios":
        return _json_response(HTTPStatus.OK, {"scenarios": list_scenarios()}, request_id=request_id)
    if path == "/api/proposals/audit":
        try:
            authorize_operator(
                headers,
                state_store.signing_secret,
                required_permission=Permission.AUDIT_READ,
                replay_guard=state_store.replay_guard,
            )
        except AuthenticationError as exc:
            return _json_response(
                HTTPStatus.UNAUTHORIZED, {"error": str(exc)}, request_id=request_id
            )
        except AuthorizationError as exc:
            return _json_response(HTTPStatus.FORBIDDEN, {"error": str(exc)}, request_id=request_id)
        return _json_response(
            HTTPStatus.OK,
            {"audit_log": state_store.get_audit_log(), "request_id": request_id},
            request_id=request_id,
        )

    if path == "/api/analyze":
        params = parse_qs(parsed.query)
        scenario_id = params.get("scenario", ["challenge_baseline"])[0]
        try:
            scenario = get_scenario(scenario_id)
        except KeyError:
            return _json_response(
                HTTPStatus.NOT_FOUND,
                {"error": f"Unknown scenario '{scenario_id}'."},
                request_id=request_id,
            )
        payload = _run_and_register(scenario, SupplyChainConfig(), state_store)
        return _json_response(HTTPStatus.OK, payload, request_id=request_id)

    static_file = safe_static_path(web_root, path)
    if static_file is None:
        return _json_response(
            HTTPStatus.NOT_FOUND, {"error": "Resource not found."}, request_id=request_id
        )

    mime_type, _ = mimetypes.guess_type(str(static_file))
    content_type = mime_type or "application/octet-stream"
    if content_type.startswith("text/") or content_type == "application/javascript":
        content_type = f"{content_type}; charset=utf-8"

    data = static_file.read_bytes()
    resp_headers = {
        "Content-Type": content_type,
        "Content-Length": str(len(data)),
        "Cache-Control": "public, max-age=300",
        "X-Request-Id": request_id,
        **SECURITY_HEADERS,
    }
    return HTTPStatus.OK, resp_headers, data


def _handle_post(
    raw_path: str,
    headers: Mapping[str, str],
    body_bytes: bytes,
    state_store: NetworkStateStore,
    request_id: str,
) -> tuple[HTTPStatus, dict[str, str], bytes]:
    path = urlparse(raw_path).path
    try:
        verify_same_origin(headers)
        normalized_headers = {k.lower(): v for k, v in headers.items()}
        content_type = normalized_headers.get("content-type", "")
        if content_type and "application/json" not in content_type.lower():
            return _json_response(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                {"error": "Content-Type must be application/json."},
                request_id=request_id,
            )
        body = _parse_json_bytes(body_bytes)

        if path == "/api/auth/session":
            if not isinstance(body, dict):
                raise InputValidationError("Request payload must be a JSON object.")
            if "role" in body:
                raise AuthorizationError(
                    "Client-controlled role assignment is prohibited; roles are server-assigned."
                )
            operator_id = body.get("operator_id")
            credential = body.get("password")
            if not isinstance(operator_id, str) or not operator_id.strip():
                raise InputValidationError("Field 'operator_id' must be a non-empty string.")
            if not isinstance(credential, str) or not credential:
                raise AuthenticationError("Valid operator credentials are required.")

            record = state_store.operator_registry.authenticate(operator_id, credential)
            token = issue_session_token(record.operator_id, record.role, state_store.signing_secret)
            perms = sorted(perm.value for perm in get_role_permissions(record.role))
            return _json_response(
                HTTPStatus.OK,
                {
                    "token": token,
                    "operator_id": record.operator_id,
                    "display_name": record.display_name,
                    "role": record.role.value,
                    "permissions": perms,
                    "expires_in": DEFAULT_TOKEN_TTL_SECONDS,
                    "request_id": request_id,
                },
                request_id=request_id,
            )

        if path == "/api/auth/logout":
            token = extract_bearer_token(headers)
            claims = verify_session_token(
                token, state_store.signing_secret, replay_guard=state_store.replay_guard
            )
            state_store.replay_guard.revoke_token(claims.token_id, claims.expires_at)
            return _json_response(
                HTTPStatus.OK,
                {"revoked": True, "operator_id": claims.operator_id, "request_id": request_id},
                request_id=request_id,
            )

        if path == "/api/analyze":
            if not isinstance(body, dict):
                raise InputValidationError("Request payload must be a JSON object.")
            scenario_id = body.get("scenario_id", "challenge_baseline")
            if not isinstance(scenario_id, str):
                raise InputValidationError("Field 'scenario_id' must be a string.")
            include_llm = body.get("include_llm_briefing", False)
            if not isinstance(include_llm, bool):
                raise InputValidationError("Field 'include_llm_briefing' must be a boolean.")
            try:
                scenario = get_scenario(scenario_id)
            except KeyError as exc:
                raise InputValidationError(f"Unknown scenario_id '{scenario_id}'.") from exc
            config = validate_config_overrides(body.get("config"))
            payload = _run_and_register(scenario, config, state_store, include_llm=include_llm)
            return _json_response(HTTPStatus.OK, payload, request_id=request_id)

        if path == "/api/analyze-custom":
            if not isinstance(body, dict):
                raise InputValidationError("Request payload must be a JSON object.")
            scenario = parse_custom_scenario(body.get("scenario"))
            config = validate_config_overrides(body.get("config"))
            payload = _run_and_register(scenario, config, state_store)
            return _json_response(HTTPStatus.OK, payload, request_id=request_id)

        if path == "/api/proposals/action":
            token = extract_bearer_token(headers)
            claims = verify_session_token(
                token, state_store.signing_secret, replay_guard=state_store.replay_guard
            )
            scenario_key, proposal_id, new_status = validate_proposal_action(body)
            required_perm = ACTION_PERMISSIONS.get(new_status)
            if required_perm is not None:
                if not has_permission(claims.role, required_perm):
                    raise AuthorizationError(
                        f"Role '{claims.role.value}' lacks permission '{required_perm.value}'."
                    )
            elif claims.role not in PRIVILEGED_ROLES:
                raise AuthorizationError(
                    f"Role '{claims.role.value}' is not authorized for this operation."
                )

            _enforce_optional_nonce(
                headers, f"{claims.operator_id}:proposal_action", state_store.replay_guard
            )
            updated = state_store.transition_proposal(
                scenario_key,
                proposal_id,
                new_status,
                operator_id=claims.operator_id,
                role=claims.role.value,
                request_id=request_id,
            )
            return _json_response(
                HTTPStatus.OK,
                {
                    "scenario_key": scenario_key,
                    "proposal_id": proposal_id,
                    "status": updated.value,
                    "operator_id": claims.operator_id,
                    "role": claims.role.value,
                    "request_id": request_id,
                },
                request_id=request_id,
            )

        if path == "/api/proposals/reset":
            claims = authorize_operator(
                headers,
                state_store.signing_secret,
                required_permission=Permission.PROPOSAL_RESET,
                replay_guard=state_store.replay_guard,
            )
            _enforce_optional_nonce(
                headers, f"{claims.operator_id}:proposal_reset", state_store.replay_guard
            )
            state_store.reset(
                operator_id=claims.operator_id,
                role=claims.role.value,
                request_id=request_id,
            )
            return _json_response(
                HTTPStatus.OK,
                {"reset": True, "operator_id": claims.operator_id, "request_id": request_id},
                request_id=request_id,
            )

        return _json_response(
            HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."}, request_id=request_id
        )
    except AuthenticationError as exc:
        return _json_response(HTTPStatus.UNAUTHORIZED, {"error": str(exc)}, request_id=request_id)
    except AuthorizationError as exc:
        return _json_response(HTTPStatus.FORBIDDEN, {"error": str(exc)}, request_id=request_id)
    except ProposalNotFoundError as exc:
        return _json_response(HTTPStatus.NOT_FOUND, {"error": str(exc)}, request_id=request_id)
    except (InvalidTransitionError, ReplayDetectedError) as exc:
        return _json_response(HTTPStatus.CONFLICT, {"error": str(exc)}, request_id=request_id)
    except (InputValidationError, ValueError) as exc:
        return _json_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id=request_id)


def dispatch_request(
    method: str,
    raw_path: str,
    body_bytes: bytes,
    state_store: NetworkStateStore,
    *,
    headers: Mapping[str, str] | None = None,
    web_root: Path = WEB_ROOT,
    rate_limiter: SlidingWindowRateLimiter | None = None,
    client_ip: str = "127.0.0.1",
) -> tuple[HTTPStatus, dict[str, str], bytes]:
    """Route an HTTP request purely in-memory and return (status, headers, body)."""
    req_headers = headers or {}
    request_id = _resolve_request_id(req_headers)
    if rate_limiter is not None and not rate_limiter.allow(client_ip):
        return _json_response(
            HTTPStatus.TOO_MANY_REQUESTS,
            {"error": "Rate limit exceeded. Please retry shortly."},
            request_id=request_id,
        )
    if method == "GET":
        return _handle_get(raw_path, req_headers, state_store, web_root, request_id)
    if method == "POST":
        return _handle_post(raw_path, req_headers, body_bytes, state_store, request_id)
    return _json_response(
        HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Method not allowed."}, request_id=request_id
    )


def create_handler_class(
    state_store: NetworkStateStore,
    rate_limiter: SlidingWindowRateLimiter | None = None,
) -> type[BaseHTTPRequestHandler]:
    """Build a request handler bound to a specific NetworkStateStore instance."""

    limiter = rate_limiter or SlidingWindowRateLimiter()

    class MedPulseRequestHandler(BaseHTTPRequestHandler):
        """REST API & static UI adapter delegating to `dispatch_request`."""

        server_version = "MedPulseAI/1.0"
        timeout = 10.0

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _write_response(self, status: HTTPStatus, headers: dict[str, str], body: bytes) -> None:
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            status, headers, body = dispatch_request(
                "GET",
                self.path,
                b"",
                state_store,
                headers=dict(self.headers),
                rate_limiter=limiter,
                client_ip=self.client_address[0],
            )
            self._write_response(status, headers, body)

        def do_POST(self) -> None:  # noqa: N802
            raw_len = self.headers.get("Content-Length", "0")
            try:
                content_length = int(raw_len)
            except ValueError:
                content_length = -1

            if content_length <= 0 or content_length > MAX_REQUEST_BODY_BYTES:
                status, headers, body = _json_response(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "error": (
                            f"Request body size must be between 1 and "
                            f"{MAX_REQUEST_BODY_BYTES} bytes."
                        )
                    },
                )
                self._write_response(status, headers, body)
                return

            body_bytes = self.rfile.read(content_length)
            status, headers, body = dispatch_request(
                "POST",
                self.path,
                body_bytes,
                state_store,
                headers=dict(self.headers),
                rate_limiter=limiter,
                client_ip=self.client_address[0],
            )
            self._write_response(status, headers, body)

    return MedPulseRequestHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    state_file: Path | None = None,
    *,
    operator_registry: OperatorRegistry | None = None,
    signing_secret: bytes | None = None,
) -> MedPulseHTTPServer:
    """Create a configured MedPulseHTTPServer ready to serve API and dashboard."""
    resolved_state = state_file
    if resolved_state is None:
        env_state = os.environ.get("MEDPULSE_STATE_FILE", "").strip()
        if env_state:
            resolved_state = Path(env_state)
        else:
            resolved_state = Path(tempfile.gettempdir()) / "medpulse_state.json"

    secret_bytes = signing_secret if signing_secret is not None else resolve_signing_secret()
    if operator_registry is not None:
        registry = operator_registry
        dev_creds: dict[str, tuple[OperatorRole, str]] = {}
    else:
        registry, dev_creds = resolve_operator_registry()

    store = NetworkStateStore(
        state_file=resolved_state,
        signing_secret=secret_bytes,
        operator_registry=registry,
    )
    handler_cls = create_handler_class(store)
    server = MedPulseHTTPServer((host, port), handler_cls)
    server.dev_credentials = dev_creds
    return server
