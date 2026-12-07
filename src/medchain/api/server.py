"""Secure HTTP REST API and static web dashboard server for MedChain AI."""

from __future__ import annotations

import json
import mimetypes
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from medchain.api.security import (
    MAX_REQUEST_BODY_BYTES,
    SECURITY_HEADERS,
    InputValidationError,
    parse_custom_scenario,
    safe_static_path,
    validate_config_overrides,
    validate_proposal_action,
)
from medchain.data import get_scenario, list_scenarios
from medchain.domain import ProposalStatus
from medchain.engine import analyze_supply_network

WEB_ROOT = Path(__file__).resolve().parent.parent / "web"


class NetworkStateStore:
    """Thread-safe in-memory store for proposal authorization workflow."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proposal_statuses: dict[str, ProposalStatus] = {}

    def get_status(self, proposal_id: str, default: ProposalStatus) -> ProposalStatus:
        with self._lock:
            return self._proposal_statuses.get(proposal_id, default)

    def set_status(self, proposal_id: str, status: ProposalStatus) -> None:
        with self._lock:
            self._proposal_statuses[proposal_id] = status

    def reset(self) -> None:
        with self._lock:
            self._proposal_statuses.clear()


def _apply_proposal_statuses(
    report_dict: dict[str, Any],
    store: NetworkStateStore,
) -> dict[str, Any]:
    for item in report_dict.get("transfer_proposals", []):
        pid = item["proposal_id"]
        default_status = ProposalStatus(item["status"])
        item["status"] = store.get_status(pid, default_status).value
    return report_dict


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


def _handle_get(
    raw_path: str, state_store: NetworkStateStore, web_root: Path
) -> tuple[HTTPStatus, dict[str, str], bytes]:
    parsed = urlparse(raw_path)
    path = parsed.path

    if path == "/api/health":
        return _json_response(HTTPStatus.OK, {"status": "ok", "service": "medchain-ai"})
    if path == "/api/scenarios":
        return _json_response(HTTPStatus.OK, {"scenarios": list_scenarios()})
    if path == "/api/analyze":
        params = parse_qs(parsed.query)
        scenario_id = params.get("scenario", ["challenge_baseline"])[0]
        try:
            scenario = get_scenario(scenario_id)
        except KeyError:
            return _json_response(
                HTTPStatus.NOT_FOUND, {"error": f"Unknown scenario '{scenario_id}'."}
            )
        report = analyze_supply_network(scenario)
        return _json_response(HTTPStatus.OK, _apply_proposal_statuses(report.to_dict(), state_store))

    static_file = safe_static_path(web_root, path)
    if static_file is None:
        return _json_response(HTTPStatus.NOT_FOUND, {"error": "Resource not found."})

    mime_type, _ = mimetypes.guess_type(str(static_file))
    content_type = mime_type or "application/octet-stream"
    if content_type.startswith("text/") or content_type == "application/javascript":
        content_type = f"{content_type}; charset=utf-8"

    data = static_file.read_bytes()
    headers = {
        "Content-Type": content_type,
        "Content-Length": str(len(data)),
        **SECURITY_HEADERS,
    }
    return HTTPStatus.OK, headers, data


def _handle_post(
    raw_path: str, body_bytes: bytes, state_store: NetworkStateStore
) -> tuple[HTTPStatus, dict[str, str], bytes]:
    path = urlparse(raw_path).path
    try:
        body = _parse_json_bytes(body_bytes)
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
            report = analyze_supply_network(scenario, config, include_llm_briefing=include_llm)
            return _json_response(
                HTTPStatus.OK, _apply_proposal_statuses(report.to_dict(), state_store)
            )

        if path == "/api/analyze-custom":
            if not isinstance(body, dict):
                raise InputValidationError("Request payload must be a JSON object.")
            scenario = parse_custom_scenario(body.get("scenario"))
            config = validate_config_overrides(body.get("config"))
            report = analyze_supply_network(scenario, config)
            return _json_response(
                HTTPStatus.OK, _apply_proposal_statuses(report.to_dict(), state_store)
            )

        if path == "/api/proposals/action":
            proposal_id, new_status = validate_proposal_action(body)
            state_store.set_status(proposal_id, new_status)
            return _json_response(
                HTTPStatus.OK, {"proposal_id": proposal_id, "status": new_status.value}
            )

        if path == "/api/proposals/reset":
            state_store.reset()
            return _json_response(HTTPStatus.OK, {"reset": True})

        return _json_response(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})
    except InputValidationError as exc:
        return _json_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)})


def dispatch_request(
    method: str,
    raw_path: str,
    body_bytes: bytes,
    state_store: NetworkStateStore,
    web_root: Path = WEB_ROOT,
) -> tuple[HTTPStatus, dict[str, str], bytes]:
    """Route an HTTP request purely in-memory and return (status, headers, body)."""
    if method == "GET":
        return _handle_get(raw_path, state_store, web_root)
    if method == "POST":
        return _handle_post(raw_path, body_bytes, state_store)
    return _json_response(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Method not allowed."})


def create_handler_class(state_store: NetworkStateStore) -> type[BaseHTTPRequestHandler]:
    """Build a request handler bound to a specific NetworkStateStore instance."""

    class MedChainRequestHandler(BaseHTTPRequestHandler):
        """REST API & static UI adapter delegating to `dispatch_request`."""

        server_version = "MedChainAI/1.0"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _write_response(self, status: HTTPStatus, headers: dict[str, str], body: bytes) -> None:
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            status, headers, body = dispatch_request("GET", self.path, b"", state_store)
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
            status, headers, body = dispatch_request("POST", self.path, body_bytes, state_store)
            self._write_response(status, headers, body)

    return MedChainRequestHandler


def create_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer ready to serve API and dashboard."""
    store = NetworkStateStore()
    handler_cls = create_handler_class(store)
    return ThreadingHTTPServer((host, port), handler_cls)
