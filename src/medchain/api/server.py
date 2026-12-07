"""Secure HTTP REST API, bounded persistent proposal store, and static server."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import tempfile
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from medchain.api.auth import (
    PRIVILEGED_ROLES,
    AuthenticationError,
    AuthorizationError,
    OperatorRole,
    authorize_operator,
    generate_signing_secret,
    issue_session_token,
    verify_same_origin,
)
from medchain.api.security import (
    MAX_REQUEST_BODY_BYTES,
    SECURITY_HEADERS,
    InputValidationError,
    SlidingWindowRateLimiter,
    parse_custom_scenario,
    safe_static_path,
    validate_config_overrides,
    validate_proposal_action,
)
from medchain.config import SupplyChainConfig
from medchain.data import get_scenario, list_scenarios
from medchain.domain import ProposalStatus, SupplyScenario, TransferProposal
from medchain.engine import analyze_supply_network

WEB_ROOT = Path(__file__).resolve().parent.parent / "web"

VALID_STATUS_TRANSITIONS: dict[ProposalStatus, frozenset[ProposalStatus]] = {
    ProposalStatus.PENDING: frozenset({ProposalStatus.APPROVED, ProposalStatus.REJECTED}),
    ProposalStatus.APPROVED: frozenset({ProposalStatus.EXECUTED, ProposalStatus.REJECTED}),
    ProposalStatus.REJECTED: frozenset(),
    ProposalStatus.EXECUTED: frozenset(),
}


class ProposalNotFoundError(LookupError):
    """Raised when attempting to act on an unregistered proposal ID (HTTP 404)."""


class InvalidTransitionError(ValueError):
    """Raised when a proposal transition violates the lifecycle FSM (HTTP 409)."""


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
    ) -> None:
        self._lock = threading.Lock()
        self._state_file = state_file
        self._max_proposals = max_proposals
        self._max_audit_entries = max_audit_entries
        self.signing_secret = signing_secret or generate_signing_secret()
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
            return {
                pid: st for (sk, pid), st in self._statuses.items() if sk == scenario_key
            }

    def transition_proposal(
        self,
        scenario_key: str,
        proposal_id: str,
        target_status: ProposalStatus,
        *,
        operator_id: str,
        role: str,
    ) -> ProposalStatus:
        """Validate existence and FSM rules before updating proposal status and audit log."""
        with self._lock:
            composite = (scenario_key, proposal_id)
            if composite not in self._statuses:
                raise ProposalNotFoundError(
                    f"Unknown proposal '{proposal_id}' for scenario '{scenario_key}'."
                )

            current = self._statuses[composite]
            allowed = VALID_STATUS_TRANSITIONS.get(current, frozenset())
            if target_status not in allowed:
                raise InvalidTransitionError(
                    f"Invalid transition from '{current.value}' to '{target_status.value}'."
                )

            self._statuses[composite] = target_status
            self._statuses.move_to_end(composite)
            self._audit_log.append(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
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

    def reset(self, *, operator_id: str, role: str) -> None:
        """Reset all tracked proposal statuses to pending and record audit event."""
        with self._lock:
            for composite in list(self._statuses.keys()):
                self._statuses[composite] = ProposalStatus.PENDING
            self._audit_log.append(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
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


def _json_response(
    status: HTTPStatus, payload: dict[str, Any]
) -> tuple[HTTPStatus, dict[str, str], bytes]:
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Content-Length": str(len(body)),
        "Cache-Control": "no-store",
        **SECURITY_HEADERS,
    }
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
    headers: dict[str, str],
    state_store: NetworkStateStore,
    web_root: Path,
) -> tuple[HTTPStatus, dict[str, str], bytes]:
    parsed = urlparse(raw_path)
    path = parsed.path

    if path == "/api/health":
        return _json_response(HTTPStatus.OK, {"status": "ok", "service": "medchain-ai"})
    if path == "/api/scenarios":
        return _json_response(HTTPStatus.OK, {"scenarios": list_scenarios()})
    if path == "/api/proposals/audit":
        try:
            authorize_operator(
                headers,
                state_store.signing_secret,
                allowed_roles=frozenset(
                    {OperatorRole.VIEWER, OperatorRole.PHARMACIST, OperatorRole.SUPPLY_DIRECTOR}
                ),
            )
        except AuthenticationError as exc:
            return _json_response(HTTPStatus.UNAUTHORIZED, {"error": str(exc)})
        except AuthorizationError as exc:
            return _json_response(HTTPStatus.FORBIDDEN, {"error": str(exc)})
        return _json_response(HTTPStatus.OK, {"audit_log": state_store.get_audit_log()})

    if path == "/api/analyze":
        params = parse_qs(parsed.query)
        scenario_id = params.get("scenario", ["challenge_baseline"])[0]
        try:
            scenario = get_scenario(scenario_id)
        except KeyError:
            return _json_response(
                HTTPStatus.NOT_FOUND, {"error": f"Unknown scenario '{scenario_id}'."}
            )
        payload = _run_and_register(scenario, SupplyChainConfig(), state_store)
        return _json_response(HTTPStatus.OK, payload)

    static_file = safe_static_path(web_root, path)
    if static_file is None:
        return _json_response(HTTPStatus.NOT_FOUND, {"error": "Resource not found."})

    mime_type, _ = mimetypes.guess_type(str(static_file))
    content_type = mime_type or "application/octet-stream"
    if content_type.startswith("text/") or content_type == "application/javascript":
        content_type = f"{content_type}; charset=utf-8"

    data = static_file.read_bytes()
    resp_headers = {
        "Content-Type": content_type,
        "Content-Length": str(len(data)),
        "Cache-Control": "public, max-age=300",
        **SECURITY_HEADERS,
    }
    return HTTPStatus.OK, resp_headers, data


def _handle_post(
    raw_path: str,
    headers: dict[str, str],
    body_bytes: bytes,
    state_store: NetworkStateStore,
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
            )
        body = _parse_json_bytes(body_bytes)

        if path == "/api/auth/session":
            if not isinstance(body, dict):
                raise InputValidationError("Request payload must be a JSON object.")
            operator_id = body.get("operator_id", "duty-pharmacist")
            role_raw = body.get("role", OperatorRole.PHARMACIST.value)
            if not isinstance(operator_id, str) or not isinstance(role_raw, str):
                raise InputValidationError("operator_id and role must be strings.")
            try:
                role = OperatorRole(role_raw.strip().lower())
            except ValueError as exc:
                raise InputValidationError("Invalid operator role.") from exc
            token = issue_session_token(operator_id, role, state_store.signing_secret)
            return _json_response(
                HTTPStatus.OK,
                {"token": token, "operator_id": operator_id.strip(), "role": role.value},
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
            return _json_response(HTTPStatus.OK, payload)

        if path == "/api/analyze-custom":
            if not isinstance(body, dict):
                raise InputValidationError("Request payload must be a JSON object.")
            scenario = parse_custom_scenario(body.get("scenario"))
            config = validate_config_overrides(body.get("config"))
            payload = _run_and_register(scenario, config, state_store)
            return _json_response(HTTPStatus.OK, payload)

        if path == "/api/proposals/action":
            claims = authorize_operator(
                headers, state_store.signing_secret, allowed_roles=PRIVILEGED_ROLES
            )
            scenario_key, proposal_id, new_status = validate_proposal_action(body)
            updated = state_store.transition_proposal(
                scenario_key,
                proposal_id,
                new_status,
                operator_id=claims.operator_id,
                role=claims.role.value,
            )
            return _json_response(
                HTTPStatus.OK,
                {
                    "scenario_key": scenario_key,
                    "proposal_id": proposal_id,
                    "status": updated.value,
                    "operator_id": claims.operator_id,
                },
            )

        if path == "/api/proposals/reset":
            claims = authorize_operator(
                headers, state_store.signing_secret, allowed_roles=PRIVILEGED_ROLES
            )
            state_store.reset(operator_id=claims.operator_id, role=claims.role.value)
            return _json_response(
                HTTPStatus.OK, {"reset": True, "operator_id": claims.operator_id}
            )

        return _json_response(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})
    except AuthenticationError as exc:
        return _json_response(HTTPStatus.UNAUTHORIZED, {"error": str(exc)})
    except AuthorizationError as exc:
        return _json_response(HTTPStatus.FORBIDDEN, {"error": str(exc)})
    except ProposalNotFoundError as exc:
        return _json_response(HTTPStatus.NOT_FOUND, {"error": str(exc)})
    except InvalidTransitionError as exc:
        return _json_response(HTTPStatus.CONFLICT, {"error": str(exc)})
    except (InputValidationError, ValueError) as exc:
        return _json_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)})


def dispatch_request(
    method: str,
    raw_path: str,
    body_bytes: bytes,
    state_store: NetworkStateStore,
    *,
    headers: dict[str, str] | None = None,
    web_root: Path = WEB_ROOT,
    rate_limiter: SlidingWindowRateLimiter | None = None,
    client_ip: str = "127.0.0.1",
) -> tuple[HTTPStatus, dict[str, str], bytes]:
    """Route an HTTP request purely in-memory and return (status, headers, body)."""
    if rate_limiter is not None and not rate_limiter.allow(client_ip):
        return _json_response(
            HTTPStatus.TOO_MANY_REQUESTS,
            {"error": "Rate limit exceeded. Please retry shortly."},
        )
    req_headers = headers or {}
    if method == "GET":
        return _handle_get(raw_path, req_headers, state_store, web_root)
    if method == "POST":
        return _handle_post(raw_path, req_headers, body_bytes, state_store)
    return _json_response(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Method not allowed."})


def create_handler_class(
    state_store: NetworkStateStore,
    rate_limiter: SlidingWindowRateLimiter | None = None,
) -> type[BaseHTTPRequestHandler]:
    """Build a request handler bound to a specific NetworkStateStore instance."""

    limiter = rate_limiter or SlidingWindowRateLimiter()

    class MedChainRequestHandler(BaseHTTPRequestHandler):
        """REST API & static UI adapter delegating to `dispatch_request`."""

        server_version = "MedChainAI/1.0"
        timeout = 10.0

        def setup(self) -> None:
            self.connection.settimeout(self.timeout)
            super().setup()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _write_response(
            self, status: HTTPStatus, headers: dict[str, str], body: bytes
        ) -> None:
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

    return MedChainRequestHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    state_file: Path | None = None,
) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer ready to serve API and dashboard."""
    resolved_state = state_file
    if resolved_state is None:
        env_state = os.environ.get("MEDCHAIN_STATE_FILE", "").strip()
        if env_state:
            resolved_state = Path(env_state)
        else:
            resolved_state = Path(tempfile.gettempdir()) / "medchain_state.json"

    env_secret = os.environ.get("MEDCHAIN_API_SECRET", "").strip()
    secret_bytes = hashlib.sha256(env_secret.encode("utf-8")).digest() if env_secret else None
    store = NetworkStateStore(state_file=resolved_state, signing_secret=secret_bytes)
    handler_cls = create_handler_class(store)
    return ThreadingHTTPServer((host, port), handler_cls)
